"""Align one paper's JATS answer key to its PDF and run the §5.3 quality filter.

``align_paper`` returns ``(gold, report)``: ``gold`` follows ``schema/gold.schema.json``;
``report`` carries per-item diagnostics (what failed and why) for the overlay viewer
and for calibrating thresholds.
"""

from __future__ import annotations

import re
import statistics
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from rapidfuzz import fuzz

from .. import __version__
from ..sources import bookmarks, jats
from . import cites, pdfchars, xrefs
from .matcher import Matcher
from .normalize import norm, normalize
from .regions import Line, build_lines, char_regions, visible

SCHEMA = "cite-drill/gold@0.2"


@dataclass
class Thresholds:
    ref_score: float = 0.9  # per-reference key-field score
    refs_aligned: float = 0.95  # share of references that must align
    xrefs_found: float = 0.90  # share of bibliography xrefs that must be found
    labels_ok: float = 0.95  # numeric styles: share of entries whose printed label matches
    headings_found: float = 0.90
    headings_in_order: float = 0.95
    marker_similarity: float = 80  # rapidfuzz ratio between xref text and the PDF span
    # name+year mentions of a known reference that the publisher left untagged, as a share of
    # all citations; above this the paper's citation gold is too incomplete (2026-11-29)
    untagged_max: float = 0.05
    # "gold-text" (decided in P0, 2026-11-29): only text the gold data is read from counts;
    # "page" is the stricter reading (any bad glyph on a page holding gold data)
    unicode_scope: str = "gold-text"


@dataclass
class _RefState:
    ref: jats.Reference
    mapping_pdf: list[int] = field(default_factory=list)  # pdf char indices of mapped chars
    coverage: float = 0.0
    seed: float = 0.0
    alt: float = 0.0
    nspan: tuple[int, int] | None = None
    norm: str = ""
    conflict: bool = False
    order_consistent: bool = False
    realigned: bool = False
    start: int = -1
    end: int = -1
    chars: list[int] = field(default_factory=list)
    checks: dict = field(default_factory=dict)
    score: float = 0.0
    ok: bool = False
    label_found: str | None = None
    year_dropped: bool = False  # the XML year is not printed in the entry: left out of the gold fields


def align_paper(paper_id: str, xml: Path, pdf_path: Path, entry: dict | None = None,
                th: Thresholds | None = None) -> tuple[dict, dict]:
    th = th or Thresholds()
    jp = jats.parse(xml)
    pdf = pdfchars.load(pdf_path)
    N, n2p = normalize(pdf.chars)
    M = Matcher(N)
    lines = build_lines(pdf)

    keys = {r.id: cites.ref_key(r) for r in jp.references}
    all_names = frozenset().union(*(k.names for k in keys.values())) if keys else frozenset()

    # ------------------------------------------------------------ untagged mentions
    mentions: dict[int, list[cites.Mention]] = {}
    ambiguous_mentions = 0
    for u in jp.units:
        ms, amb = cites.untagged_mentions(u, list(keys.values()))
        ambiguous_mentions += amb
        if ms:
            mentions[u.index] = ms

    # ------------------------------------------------------------ text units
    unit_align: dict[int, tuple[str, list[int], object]] = {}
    formula_units = {t.unit for t in jp.targets.values() if t.unit is not None}
    for u in jp.units:
        need = bool(u.xrefs) or u.direct_in_sec or u.index in mentions
        # cross-references (T6): their own units, the units around floats, untagged mentions
        need = need or bool(u.crossrefs) or u.context != "float" or u.index in formula_units \
            or bool(xrefs.MENTION.search(u.text))
        un, u2x = normalize(u.text)
        if not need or len(un) < 12:
            continue
        unit_align[u.index] = (un, u2x, M.align(un))

    # ------------------------------------------------------------ citations
    numeric_votes = []
    citations, cit_report = [], []
    placed: set[int] = set()
    for u in jp.units:
        for k, x in enumerate(u.xrefs):
            numeric_votes.append(_is_numeric_marker(x, jp))
            rec = {"unit": u.index, "xml_text": x.xml_text, "rids": x.rids, "context": u.context, "k": k}
            found = None
            if u.index in unit_align:
                un, u2x, al = unit_align[u.index]
                # a translated abstract must align as a whole: its names and years alone would
                # otherwise land on the same citations in the original-language abstract
                if not u.optional or al.score >= 0.6:
                    found = _place_xref(pdf, n2p, un, u2x, al, x.start, x.end, x.xml_text, th)
            if found is not None and placed & set(found[0]):
                rec["status"] = "duplicate"
                cit_report.append(rec)
                continue
            if found is None and u.optional:
                rec["status"] = "unprinted"  # a translated abstract this PDF does not print
                cit_report.append(rec)
                continue
            if found is None:
                rec["status"] = "unit-unaligned" if u.index not in unit_align else "not-found"
                rec["unit_score"] = round(unit_align[u.index][2].score, 3) if u.index in unit_align else None
                rec["unit_text"] = u.text[:300]
                cit_report.append(rec)
                continue
            chars, text, sim = found
            placed.update(chars)
            is_num = _is_numeric_marker(x, jp)
            fs, fe = cites.full_span(u, k, [keys[r] for r in x.rids if r in keys], is_num, all_names)
            full = _place_full(pdf, n2p, un, u2x, al, u.text, fs, fe, chars, th)
            rec.update(status="ok", similarity=sim, pdf_text=text, full_xml=u.text[fs:fe], full_pdf=full[1])
            rids, targets_source = x.rids, None
            if not is_num and len(x.rids) == 1 and x.rids[0] in keys:
                better = cites.better_ref(u.text[fs:fe], keys[x.rids[0]], list(keys.values()))
                if better:
                    # the marker names another entry better than its target: the publisher's rid is wrong
                    rids, targets_source = [better], "corrected"
                    rec["corrected_rids"] = [better]
            cit_report.append(rec)
            citations.append({"chars": chars, "text": text, "full_chars": full[0], "full_text": full[1],
                              "rids": rids, "targets_source": targets_source,
                              "numeric": is_num, "unit": u, "full_xml": u.text[fs:fe],
                              "group_xml": u.text[cites.group_start(u.text, fs):fs],
                              "pos": x.start, "source": "xml", "k": k})
    _merge_printed_ranges(jp, pdf, citations, cit_report)
    numeric = bool(numeric_votes) and sum(numeric_votes) / len(numeric_votes) >= 0.8

    # name+year mentions nobody tagged: added as "inferred" citations
    mention_report = []
    for uidx, ms in mentions.items():
        u = jp.units[uidx]
        for mt in ms:
            rec = {"unit": uidx, "xml_text": u.text[mt.start:mt.end], "rids": [mt.ref], "context": u.context}
            found = None
            if uidx in unit_align:
                un, u2x, al = unit_align[uidx]
                found = _place_xref(pdf, n2p, un, u2x, al, mt.start, mt.end, rec["xml_text"], th)
            if found is None or placed & set(found[0]):
                rec["status"] = "not-found" if found is None else "duplicate"
                mention_report.append(rec)
                continue
            placed.update(found[0])
            chars, text, sim = found
            fs = cites.extend_back(u.text, mt.start, 0, [keys[mt.ref]])
            fe = cites.extend_forward(u.text, fs, mt.end, len(u.text))
            full = _place_full(pdf, n2p, un, u2x, al, u.text, fs, fe, chars, th)
            rec.update(status="ok", similarity=sim, pdf_text=text, full_pdf=full[1])
            mention_report.append(rec)
            citations.append({"chars": chars, "text": text, "full_chars": full[0], "full_text": full[1],
                              "rids": [mt.ref], "numeric": False, "unit": u, "pos": mt.start,
                              "full_xml": u.text[fs:fe], "group_xml": "",
                              "source": "inferred"})
    citations.sort(key=lambda c: (c["unit"].index, c["pos"]))

    # ------------------------------------------------------------ references
    states = [_align_ref(M, n2p, r) for r in jp.references]
    _uniqueness(M, states)
    if _realign_by_order(M, n2p, states):
        _uniqueness(M, states)
    line_owner = _assign_lines(pdf, lines, states)
    _claim_author_lines(pdf, lines, line_owner, states)
    _claim_original_script(pdf, lines, line_owner, states)
    for k, st in enumerate(states):
        _extend_ref(pdf, lines, line_owner, k, st)
        _check_ref(pdf, st, th, numeric)

    # ------------------------------------------------------------ headings
    head_states = _align_headings(jp, pdf, N, n2p, M, lines, unit_align)

    # ------------------------------------------------------------ cross-references
    ref_chars = {c for s in states if s.ok for c in s.chars}
    xb = xrefs.CrossrefBuilder(jp, pdf, pdf_path, n2p, M, lines, unit_align, head_states, ref_chars, th)
    xr_targets = xb.place_targets()
    xr_items = xb.place_crossrefs(xr_targets)

    # ------------------------------------------------------------ quality filter
    report = _quality(paper_id, jp, pdf, n2p, states, cit_report, head_states, numeric, unit_align, th,
                      mention_report, ambiguous_mentions)
    report["metrics"]["bookmarks"] = bookmarks.has_bookmarks(pdf_path)
    report["metrics"].update(xrefs.summary(xr_items, xr_targets, xb.report))
    report["crossrefs"] = xb.report
    gold = _assemble(paper_id, jp, pdf, states, citations, head_states, numeric, report, entry, keys,
                     (xr_items, xr_targets))
    return gold, report


# ====================================================================== citations


def _is_numeric_marker(x: jats.XrefRun, jp: jats.JatsPaper) -> bool:
    """The marker is the target's number (label or 1-based position), not e.g. a year."""
    m = re.match(r"\D*(\d+)", x.xml_text)
    if not m or re.search(r"[^\W\d_]{2,}", x.xml_text) or not x.rids:
        return False
    ref = jp.ref_by_id().get(x.rids[0])
    if ref is None:
        return False
    want = {str(ref.index + 1)}
    if ref.label:
        want.add(re.sub(r"\D", "", ref.label))
    return m.group(1) in want


def _place_xref(pdf, n2p, un, u2x, al, start: int, end: int, raw: str, th: Thresholds):
    """PDF characters of the unit text [start, end) (one citation marker), or None.

    Built from the marker's own aligned characters (plus the spaces and punctuation
    directly between them), so a marker broken by a page or column change — with a
    figure caption or a footer in between — yields its two pieces, not the insertion."""
    idxs = [t for t in range(len(un)) if start <= u2x[t] < end]
    if not idxs:
        return None
    mapped = [n2p[al.mapping[t]] for t in idxs if al.mapping[t] >= 0]
    if len(mapped) < max(1, 0.5 * len(idxs)):
        return None
    mapped.sort()
    chars = [mapped[0]]
    for a, b in zip(mapped, mapped[1:]):
        if b - a <= 6:
            chars.extend(range(a + 1, b + 1))
        else:
            chars.append(b)
    lead = re.match(r"^[^\w]*", raw).group(0).strip()
    trail = re.search(r"[^\w]*$", raw).group(0).strip()
    # the xref's own leading / trailing punctuation (e.g. "[12]" or "2015: 9)")
    for ch in reversed(lead):
        j = chars[0] - 1
        while j >= 0 and pdf.chars[j].isspace():
            j -= 1
        if j >= 0 and pdf.chars[j] == ch:
            chars.insert(0, j)
        else:
            break
    for ch in trail:
        j = chars[-1] + 1
        while j < len(pdf) and pdf.chars[j].isspace():
            j += 1
        if j < len(pdf) and pdf.chars[j] == ch:
            chars.append(j)
        else:
            break
    text = _chars_text(pdf, chars)
    sim = fuzz.ratio(norm(text), norm(raw))
    if sim < th.marker_similarity:
        return None
    return chars, text, round(sim, 1)


def _merge_printed_ranges(jp, pdf, citations: list[dict], cit_report: list[dict]) -> None:
    """MDPI's XML lists "[12,13,14,15,16,17]" where the PDF prints "[12–17]": the inner numbers
    can't be found. When the xrefs between two placed numbers are missing, consecutive and
    comma-separated in the XML, and the PDF has a dash between the two, they become one range
    citation with every target. Chinese journals mark each hidden member with "⇓" instead:
    "[3⇓-5]" is printed "[3-5]"."""
    recs = {(r["unit"], r["k"]): r for r in cit_report}
    cits = {(c["unit"].index, c["k"]): c for c in citations if c["source"] == "xml"}
    drop = set()

    def num(x):
        m = re.fullmatch(r"\W*(\d+)\W*", x.xml_text)
        return int(m.group(1)) if m and _is_numeric_marker(x, jp) else None

    for u in jp.units:
        xs = u.xrefs
        vals: list[int | None] = []
        for x in xs:  # a "⇓" member is the number after the one before it
            v = num(x)
            if v is None and x.xml_text.strip() == "⇓" and vals and vals[-1] is not None:
                v = vals[-1] + 1
            vals.append(v)
        sep = lambda k: u.text[xs[k - 1].end:xs[k].start]  # noqa: E731
        a = 0
        while a < len(xs):
            ca = cits.get((u.index, a))
            if ca is None or vals[a] is None:
                a += 1
                continue
            # the PDF right after the placed number: "–17"
            e = ca["chars"][-1] + 1
            m = re.match(r"\s*[–—‒−－-]\s*(\d+)", pdf.text(e, e + 12))
            if not m:
                a += 1
                continue
            last = int(m.group(1))
            j = a + 1
            while (j < len(xs) and vals[j] is not None and vals[j] == vals[j - 1] + 1 and vals[j] <= last
                   and (re.fullmatch(r"\s*,\s*", sep(j))
                        or (xs[j].xml_text.strip() == "⇓" or xs[j - 1].xml_text.strip() == "⇓")
                        and re.fullmatch(r"\s*[–—‒−－-]?\s*", sep(j)))
                   and (recs.get((u.index, j), {}).get("status") == "not-found" or vals[j] == last)):
                j += 1
            j -= 1
            if j <= a or vals[j] != last:
                a += 1
                continue
            end_chars = list(range(e, e + m.end()))
            end_chars = [c for c in end_chars if not pdf.chars[c].isspace()]
            cb = cits.get((u.index, j))
            if cb is not None:
                drop.add(id(cb))
            ca["chars"] = sorted(set(ca["chars"]) | set(end_chars))
            ca["text"] = _chars_text(pdf, ca["chars"])
            full = set(ca["full_chars"]) | set(end_chars) | set(cb["full_chars"] if cb else ())
            t = _chars_text(pdf, sorted(full))
            if t.count("[") > t.count("]") or t.count("(") > t.count(")"):
                n = max(full) + 1
                while n < len(pdf) and pdf.chars[n].isspace():
                    n += 1
                if n < len(pdf) and pdf.chars[n] in ")]":
                    full.add(n)
            ca["full_chars"] = sorted(full)
            ca["full_text"] = _chars_text(pdf, ca["full_chars"])
            ca["rids"] = [r for k in range(a, j + 1) for r in xs[k].rids]
            for k in range(a, j + 1):
                recs[(u.index, k)].update(status="ok", range_merged=True)
            a = j + 1
    citations[:] = [c for c in citations if id(c) not in drop]


def _place_full(pdf, n2p, un, u2x, al, text: str, fs: int, fe: int, core: list[int], th: Thresholds):
    """PDF characters of a citation's full extent; falls back to the core when it can't be placed
    or doesn't contain the core."""
    found = _place_xref(pdf, n2p, un, u2x, al, fs, fe, text[fs:fe], th)
    if found is None or not set(core) <= set(found[0]) | {c for c in core if pdf.chars[c].isspace()}:
        return core, _chars_text(pdf, core)
    return found[0], found[1]


SOFT_HYPHENS = "\x02\ufffe\xad"


def _chars_text(pdf, chars: list[int]) -> str:
    out, prev = [], None
    for c in chars:
        if prev is not None and c != prev + 1:
            out.append(" ")
        out.append(pdf.chars[c])
        prev = c
    text = re.sub(f"[{SOFT_HYPHENS}]\\s*", "", "".join(out))
    return re.sub(r"\s+", " ", text).strip()


# ====================================================================== references


WEAK_SEED = 0.6  # below this share of exact-seed coverage a reference's alignment is weak


def _align_ref(M: Matcher, n2p, r: jats.Reference) -> _RefState:
    st = _RefState(r)
    rn, _ = normalize(r.text)
    if not rn:
        return st
    al = M.align(rn, reach=3000, ragged=False)
    if r.align_text and al.seed_score < WEAK_SEED:
        # an element-citation that matches the page poorly (filled from DOI metadata):
        # try it the way references are printed (see jats._element_align_text)
        rn2, _ = normalize(r.align_text)
        al2 = M.align(rn2, reach=3000, ragged=False) if rn2 else None
        if al2 is not None and al2.seed_score > al.seed_score:
            rn, al = rn2, al2
    st.coverage = al.score
    sp = al.span
    if sp is None:
        return st
    # keep the densest cluster: drop mapped chars far from the median (stray seeds)
    js = sorted(j for j in al.mapping if j >= 0)
    med = js[len(js) // 2]
    lim = max(3 * len(rn), 400)
    js = [j for j in js if abs(j - med) <= lim]
    st.mapping_pdf = sorted({n2p[j] for j in js})
    s0, s1 = js[0], js[-1] + 1
    st.nspan = (s0, s1)
    st.seed = al.seed_score
    st.norm = rn
    return st


def _in_order(states: list[_RefState]) -> set[int]:
    """Indices of entries whose PDF positions follow XML order (longest increasing run)."""
    import bisect
    idx = [k for k, st in enumerate(states) if st.nspan and st.seed >= 0.5]
    tails: list[int] = []
    tail_k: list[int] = []
    prev: dict[int, int] = {}
    for k in idx:
        x = states[k].nspan[0]
        p = bisect.bisect_left(tails, x)
        if p == len(tails):
            tails.append(x)
            tail_k.append(k)
        else:
            tails[p] = x
            tail_k[p] = k
        prev[k] = tail_k[p - 1] if p > 0 else -1
    out, k = set(), (tail_k[-1] if tail_k else -1)
    while k >= 0:
        out.add(k)
        k = prev[k]
    return out


def _realign_by_order(M: Matcher, n2p, states: list[_RefState]) -> bool:
    """Reference lists print entries in XML order. An entry that is out of order, in
    conflict with a neighbour, or unplaced is aligned again inside the gap between its
    in-order neighbours (e.g. an edited volume whose text recurs inside every chapter
    entry that cites it)."""
    order = _in_order(states)
    if len(order) < 0.5 * len(states):
        return False  # the list is not in XML order; nothing to lean on
    changed = False
    ordered = sorted(order)
    for k, st in enumerate(states):
        if k in order and not st.conflict:
            continue
        before = [j for j in ordered if j < k]
        after = [j for j in ordered if j > k]
        lo = states[before[-1]].nspan[1] if before else 0
        hi = states[after[0]].nspan[0] if after else len(M.s)
        if hi - lo < max(10, len(st.norm or "") // 2) or not st.norm:
            continue
        al = M.align(st.norm, lo, hi, reach=3000, ragged=False)
        if al.span is None or al.seed_score < 0.5 or al.seed_score < 0.9 * st.seed:
            continue
        js = sorted(j for j in al.mapping if j >= 0)
        st.mapping_pdf = sorted({n2p[j] for j in js})
        st.nspan, st.seed, st.coverage, st.conflict = (js[0], js[-1] + 1), al.seed_score, al.score, False
        st.realigned = True
        changed = True
    return changed


def _uniqueness(M: Matcher, states: list[_RefState]) -> None:
    """Each reference must align to exactly one place.

    * no two entries may claim the same stretch of the PDF;
    * outside the reference section(s) there must be no comparably good match
      (seed coverage only: Levenshtein filling matches by chance).
    Sibling entries sharing boilerplate (publisher, city, a corporate author) are not
    competing locations, so the search for a second location skips the section itself."""
    spans = sorted(st.nspan for st in states if st.nspan and st.seed >= 0.5)
    zone: list[list[int]] = []
    for a, b in spans:
        if zone and a - zone[-1][1] <= 2000:
            zone[-1][1] = max(zone[-1][1], b)
        else:
            zone.append([a, b])
    outside, prev = [], 0
    for a, b in zone:
        if a > prev:
            outside.append((prev, a))
        prev = b
    if prev < len(M.s):
        outside.append((prev, len(M.s)))
    order = sorted(range(len(states)), key=lambda k: states[k].nspan or (1 << 60, 0))
    for st in states:
        if not st.nspan:
            continue
        alt = 0.0
        for a, b in outside:
            if b - a >= len(st.norm) // 2:
                # compact: a competing location must hold the entry together, not pieces
                # of it scattered over a page
                alt = max(alt, M.align(st.norm, a, b, reach=len(st.norm) + 100, ragged=False).seed_score)
        st.alt = alt
    for st in states:
        st.conflict = False
    for x, y in zip(order, order[1:]):
        a, b = states[x], states[y]
        if not a.nspan or not b.nspan:
            continue
        ov = min(a.nspan[1], b.nspan[1]) - max(a.nspan[0], b.nspan[0])
        if ov > 0.5 * min(a.nspan[1] - a.nspan[0], b.nspan[1] - b.nspan[0]):
            a.conflict = b.conflict = True
    in_order = _in_order(states)
    for k, st in enumerate(states):
        st.order_consistent = k in in_order


def _assign_lines(pdf, lines: dict[int, Line], states: list[_RefState]) -> dict[int, int]:
    """Each line of the reference section belongs to the entry with most aligned chars on it.

    Entries start on a new line in every style we target, so line ownership gives
    clean boundaries even when an alignment's ragged end spills into a neighbour."""
    counts: dict[int, dict[int, int]] = {}
    for k, st in enumerate(states):
        for c in st.mapping_pdf:
            d = counts.setdefault(pdf.line[c], {})
            d[k] = d.get(k, 0) + 1
    owner = {}
    for lid, d in counts.items():
        k, n = max(d.items(), key=lambda kv: (kv[1], -kv[0]))
        ln = lines.get(lid)
        size = len([1 for c in range(ln.start, ln.end) if pdf.chars[c].isalnum()]) if ln else 0
        if n >= 3 or (size and n >= 0.3 * size):
            owner[lid] = k
    # keep each entry's main run of lines (drop far-away stray lines, e.g. a title quoted in the text)
    by_ref: dict[int, list[int]] = {}
    for lid, k in owner.items():
        by_ref.setdefault(k, []).append(lid)
    for k, lids in by_ref.items():
        lids.sort()
        runs, cur = [], [lids[0]]
        for a, b in zip(lids, lids[1:]):
            if b - a > 6:
                runs.append(cur)
                cur = []
            cur.append(b)
        runs.append(cur)
        if len(runs) > 1:
            best = max(runs, key=lambda r: sum(counts[l].get(k, 0) for l in r))
            for r in runs:
                if r is not best:
                    for l in r:
                        del owner[l]
    return owner


def _claim_author_lines(pdf, lines: dict[int, Line], owner: dict[int, int], states: list[_RefState]) -> None:
    """When the XML abbreviates what the page spells out (given names, long author
    lists), an entry's first line(s) may carry too few aligned chars to be owned. Claim
    up to two unowned lines directly above the entry if they hold its first author."""
    firsts: dict[int, int] = {}
    for lid, k in owner.items():
        firsts[k] = min(firsts.get(k, lid), lid)
    for k, st in enumerate(states):
        fa = norm(st.ref.fields.get("first_author", ""))
        if not fa or k not in firsts:
            continue
        own = sorted(l for l, o in owner.items() if o == k and l in lines)
        if fa in norm("".join(pdf.text(lines[l].start, lines[l].end) for l in own)):
            continue
        cand, lid = [], firsts[k] - 1
        include = set(own)
        while lid >= firsts[k] - 4 and len(cand) < 2:
            ln = lines.get(lid)
            if ln is not None:
                if lid in owner or not _adjacent(lines, include, ln):
                    break
                cand.append(lid)
                include.add(lid)
                # a long group author ("ASCEND Study Collaborative Group") may wrap: its start is enough
                if fa in norm(pdf.text(ln.start, ln.end)) or (len(fa) > 12 and fa[:12] in norm(pdf.text(ln.start, ln.end))):
                    for c in cand:
                        owner[c] = k
                    break
            lid -= 1


CYRILLIC = re.compile(r"[\u0400-\u04FF]")
LABEL_START = re.compile(r"\s*[\[(]?\s*\d{1,3}\s*[\]).:]\s")  # not "2018. — Т. 15"


def _claim_original_script(pdf, lines: dict[int, Line], owner: dict[int, int], states: list[_RefState]) -> None:
    """Russian journals print an entry in the original script, then its English version in
    brackets: ``1. Дедов И.И., … // Сахарный диабет. — 2021. [Dedov II, … (In Russ.)] doi…``.
    When the XML holds only the bracketed version, the entry's own lines start partway
    down. Claim the unowned Cyrillic lines directly above it, but only when they lead up
    to a line that starts with a label (so a stray line is never taken)."""
    firsts: dict[int, int] = {}
    for lid, k in owner.items():
        firsts[k] = min(firsts.get(k, lid), lid)
    for k, f in firsts.items():
        if f not in lines or LABEL_START.match(pdf.text(lines[f].start, lines[f].end)):
            continue
        include = {l for l, o in owner.items() if o == k}
        lid, claimed, labelled = f - 1, [], False
        while lid >= f - 10:
            up = lines.get(lid)
            if up is None:
                lid -= 1
                continue
            text = pdf.text(up.start, up.end)
            if lid in owner or not CYRILLIC.search(text) or not _adjacent(lines, include, up):
                break
            claimed.append(lid)
            include.add(lid)
            if LABEL_START.match(text):
                labelled = True
                break
            lid -= 1
        if labelled:
            for l in claimed:
                owner[l] = k


def _extend_ref(pdf, lines: dict[int, Line], owner: dict[int, int], k: int, st: _RefState) -> None:
    own_lines = sorted(l for l, o in owner.items() if o == k and l in lines)
    if not own_lines:
        st.chars = []
        return
    include = set(own_lines)
    # interior lines (e.g. a URL the XML lacks) and continuation lines below the entry
    for lid in range(own_lines[0], own_lines[-1] + 1):
        ln = lines.get(lid)
        if ln is not None and lid not in owner and _adjacent(lines, include, ln):
            include.add(lid)
    def open_brackets() -> bool:
        text = "".join(pdf.text(lines[l].start, lines[l].end) for l in include)
        return text.count("[") > text.count("]")

    # up to 4 lines; more while a bracketed English version (Russian journals) is still open
    lid, n = own_lines[-1] + 1, 0
    cyrillic = any(CYRILLIC.search(pdf.text(lines[l].start, lines[l].end)) for l in own_lines)
    while n < 4 or (cyrillic and n < 12 and open_brackets()):
        bound = own_lines[-1] + 8 if n < 4 else lid + 8
        while lid not in lines and lid < bound:
            lid += 1
        ln = lines.get(lid)
        if ln is None or lid in owner or not _adjacent(lines, include, ln, below_only=True):
            break
        if n >= 4 and LABEL_START.match(pdf.text(ln.start, ln.end)):
            break
        include.add(lid)
        lid += 1
        n += 1
    chars = [c for lid in sorted(include) for c in range(lines[lid].start, lines[lid].end) if visible(pdf, c)]
    st.chars = chars
    st.start, st.end = (chars[0], chars[-1] + 1) if chars else (-1, -1)


def _adjacent(lines: dict[int, Line], include: set[int], ln: Line, below_only: bool = False) -> bool:
    for lid in include:
        o = lines.get(lid)
        if o is None or o.page != ln.page:
            continue
        h = max(min(o.h, ln.h), 1.0)
        gap_below = ln.box[1] - o.box[3]
        gap_above = o.box[1] - ln.box[3]
        overlap = min(o.box[2], ln.box[2]) - max(o.box[0], ln.box[0])
        if overlap <= 0:
            continue
        if -0.5 * h <= gap_below <= 0.9 * h:
            return True
        if not below_only and -0.5 * h <= gap_above <= 0.9 * h:
            return True
    return False


def _check_ref(pdf, st: _RefState, th: Thresholds, numeric: bool) -> None:
    if not st.chars:
        st.checks = {"located": False}
        return
    region = norm("".join(pdf.chars[c] for c in st.chars))
    f = st.ref.fields
    checks: dict = {}
    parts = []
    if f.get("title"):
        t = norm(f["title"])
        if t:
            s = fuzz.partial_ratio(t, region) / 100 if len(t) <= len(region) else fuzz.ratio(t, region) / 100
            checks["title"] = round(s, 3)
            parts.append(s)
    if f.get("first_author"):
        a = norm(f["first_author"])
        if a:
            checks["first_author"] = a in region
            parts.append(1.0 if checks["first_author"] else 0.0)
    if f.get("year"):
        y = norm(f["year"])
        y4 = re.search(r"\d{4}", y)
        ok = bool(y) and (y in region or (y4 is not None and y4.group(0) in region))
        checks["year"] = ok
        parts.append(1.0 if ok else 0.0)
        # some XML fills element-citations from DOI metadata, whose year is the online or
        # digitisation date (a 1973 BMJ letter as 2009). Title and first author settle the
        # placement; the year is then unverified and is dropped from the gold fields
        if not ok and checks.get("title", 0) >= th.ref_score and checks.get("first_author", True):
            parts.pop()
            checks["year_dropped"] = st.year_dropped = True
    if not parts:
        parts.append(st.coverage)
        checks["fallback_coverage"] = round(st.coverage, 3)
    st.score = sum(parts) / len(parts)
    # ambiguous only if a second location matches nearly as well as the chosen one and
    # the list order does not settle it (an echo of the entry in the body text or a
    # footnote is not a competing entry when this one sits where XML order puts it)
    unique = not st.conflict and (st.alt < 0.8 * st.seed or st.order_consistent)
    checks["coverage"] = round(st.coverage, 3)
    checks["seed"] = round(st.seed, 3)
    checks["alt"] = round(st.alt, 3)
    checks["unique"] = unique
    checks["in_order"] = st.order_consistent
    if st.conflict:
        checks["conflict"] = True
    if st.realigned:
        checks["realigned_by_order"] = True
    st.checks = checks
    st.ok = st.score >= th.ref_score and unique
    # printed label at the start of the entry (numeric styles)
    first_line = pdf.line[st.chars[0]]
    # NFKC: Chinese and Japanese typesetting prints "［１］"
    head = unicodedata.normalize("NFKC", "".join(pdf.chars[c] for c in st.chars if pdf.line[c] == first_line)[:12])
    m = re.match(r"\s*[\[(]?\s*(\d{1,4})\s*[\]).:]?", head)
    st.label_found = m.group(1) if m else None


# ====================================================================== headings


def _align_headings(jp, pdf, N, n2p, M: Matcher, lines, unit_align) -> list[dict]:
    """Place headings. Body headings are bounded by the aligned paragraphs around them;
    back-matter headings (whose order and very presence in JATS often differ from the
    printed page) are only kept when they stand alone on their line."""
    out = []
    spans = {}
    for idx, (_un, _u2x, al) in unit_align.items():
        sp = al.span
        if sp and al.score >= 0.5 and jp.units[idx].direct_in_sec:
            spans[idx] = sp
    for h in jp.headings:
        if h.context == "abstract":
            continue
        rec = {"heading": h, "status": "not-found"}
        tn = norm(h.title)
        ln_ = norm(f"{h.label} {h.title}") if h.label else None
        if not tn:
            out.append(rec)
            continue
        nxt = next((spans[i][0] for i in range(h.next_unit, len(jp.units)) if i in spans), None)
        prv = next((spans[i][1] for i in range(h.next_unit - 1, -1, -1) if i in spans), None)
        cands = set()
        for s in filter(None, [ln_, tn]):
            for j in M.find_all(s):
                cands.add((j, j + len(s)))
        if not cands and len(tn) >= 16:
            al = M.align(tn)
            if al.score >= 0.85 and al.span:
                cands.add(al.span)
        if not cands:
            out.append(rec)
            continue

        def dominance(c):
            ps, pe = n2p[c[0]], n2p[c[1] - 1] + 1
            lids = {pdf.line[i] for i in range(ps, pe)}
            total = sum(len(norm(pdf.text(lines[l].start, lines[l].end))) for l in lids if l in lines)
            return (c[1] - c[0]) / total if total else 0.0

        def inside(c):
            return (prv is None or c[0] >= prv - 5) and (nxt is None or c[1] <= nxt + 5)

        def starts_line(c):
            # a heading starts its line, after at most a label ("2.1", "IV.")
            ps = n2p[c[0]]
            ln = lines.get(pdf.line[ps])
            if ln is None:
                return True
            prefix = pdf.text(ln.start, ps)
            return bool(re.fullmatch(r"[\W\d_]*|[\W\d_]*[IVXivx]{1,4}[.)][\W\d_]*", prefix))

        def key(c):
            dist = abs(nxt - c[1]) if nxt is not None else c[0]
            # ties (the heading with or without its label "2.1") go to the label: c[0] earlier
            return (not starts_line(c), not inside(c), dominance(c) < 0.6, dist, c[0])

        best = min(cands, key=key)
        dom = dominance(best)
        if (h.context != "body" or h.optional) and dom < 0.6:
            out.append(rec)
            continue
        if not starts_line(best):
            # e.g. Nature Communications prints no "Introduction" heading: the word is found
            # only inside running text
            rec["status"] = "not-printed"
            out.append(rec)
            continue
        ps, pe = n2p[best[0]], n2p[best[1] - 1] + 1
        rec.update(status="ok", ps=ps, pe=pe, dominance=round(dom, 2), n_candidates=len(cands),
                   n_pos=best[0], bounded=inside(best))
        out.append(rec)
    return out


# ====================================================================== quality


def _lis_len(xs: list[int]) -> int:
    import bisect
    tails: list[int] = []
    for x in xs:
        p = bisect.bisect_left(tails, x)
        if p == len(tails):
            tails.append(x)
        else:
            tails[p] = x
    return len(tails)


def _bad_glyph(pdf, i: int) -> bool:
    c = pdf.chars[i]
    return bool(pdf.map_error[i]) or c == "\ufffd" or 0xE000 <= ord(c) <= 0xF8FF


def _quality(paper_id, jp, pdf, n2p, states, cit_report, head_states, numeric, unit_align, th,
             mention_report=(), ambiguous_mentions=0) -> dict:
    n_refs = len(states)
    refs_ok = sum(s.ok for s in states)
    n_x = sum(r["status"] not in ("unprinted", "duplicate") for r in cit_report)
    # untagged mentions in translated abstracts mirror the tagged original: they are added
    # (as inferred citations) but don't count against the paper's tagging
    n_m = sum(r["status"] != "duplicate" and not jp.units[r["unit"]].optional for r in mention_report)
    x_ok = sum(r["status"] == "ok" for r in cit_report)
    body_heads = [h for h in head_states if h["heading"].context == "body" and not h["heading"].optional]
    found_heads = [h for h in body_heads if h["status"] == "ok"]
    heads_found = len(found_heads) / len(body_heads) if body_heads else 1.0
    in_order = _lis_len([h["n_pos"] for h in found_heads]) / len(found_heads) if found_heads else 1.0

    labels = None
    if numeric:
        good = 0
        for k, s in enumerate(states):
            want = re.sub(r"\D", "", s.ref.label or "") or str(k + 1)
            if s.label_found == want:
                good += 1
        labels = good / n_refs if n_refs else 0.0

    # Unicode check (§5.3), measured two ways:
    #  * page: any bad glyph on a page that holds gold data (the plan's wording);
    #  * gold-text: only characters the gold data is read from — reference entries,
    #    headings, and the covered text of paragraphs that contain citations (aligned
    #    characters plus short gaps between them). A table or figure that interrupts a
    #    paragraph, or a "≥" in a table cell without citations, is not part of it.
    gold_text: set[int] = set()
    for s in states:
        gold_text.update(s.chars)
    for h in head_states:
        if h["status"] == "ok":
            gold_text.update(range(h["ps"], h["pe"]))
    for idx, (_, _, al) in unit_align.items():
        if not jp.units[idx].xrefs:
            continue
        mapped = sorted({n2p[j] for j in al.mapping if j >= 0})
        for a, b in zip(mapped, mapped[1:]):
            gold_text.update(range(a, b + 1) if b - a <= 6 else (a, b))
    pages = {pdf.page[i] for i in gold_text}
    page_bad = sum(1 for i in range(len(pdf)) if pdf.page[i] in pages and _bad_glyph(pdf, i))
    map_errors = sum(1 for i in gold_text if pdf.map_error[i])
    bad_glyphs = sum(1 for i in gold_text if _bad_glyph(pdf, i) and not pdf.map_error[i])
    # text the gold is read from that lies off the page (a text layer that overflows the
    # CropBox): a reader can't see it, so gold placed there would be wrong
    def _off(i):
        x0, y0, x1, y1 = pdf.box[i]
        w, h = pdf.pages[pdf.page[i]]
        return x0 < -2 or y0 < -2 or x1 > w + 2 or y1 > h + 2
    offpage = sum(1 for i in gold_text if _off(i))
    unit_scores = [al.score for (_, _, al) in unit_align.values()]
    metrics = {
        "refs": n_refs,
        "refs_aligned": round(refs_ok / n_refs, 4) if n_refs else 0.0,
        "xrefs": n_x,
        "xrefs_found": round(x_ok / n_x, 4) if n_x else 0.0,
        "empty_xrefs": jp.empty_xrefs,
        "dangling_xrefs": jp.dangling_xrefs,
        "numeric": numeric,
        "labels_ok": None if labels is None else round(labels, 4),
        "headings": len(head_states),
        "headings_found": round(heads_found, 4),
        "headings_in_order": round(in_order, 4),
        "unicode_map_errors": map_errors,
        "bad_glyphs": bad_glyphs,
        "bad_glyphs_on_pages": page_bad,
        "offpage_chars": offpage,
        "units_aligned": len(unit_scores),
        "unit_score_median": round(statistics.median(unit_scores), 4) if unit_scores else None,
        "link_annotations": pdf.n_link_annots,
        "internal_links": pdf.n_internal_links,
        "untagged_mentions": n_m,
        "untagged_share": round(n_m / (n_x + n_m), 4) if n_x + n_m else 0.0,
        "ambiguous_mentions": ambiguous_mentions,
        "corrected_targets": sum(1 for c in cit_report if c.get("corrected_rids")),
    }
    checks = {
        "refs_aligned": metrics["refs_aligned"] >= th.refs_aligned,
        "xrefs_found": metrics["xrefs_found"] >= th.xrefs_found,
        "labels_ok": labels is None or labels >= th.labels_ok,
        "headings_found": heads_found >= th.headings_found,
        "headings_in_order": in_order >= th.headings_in_order,
        "untagged": metrics["untagged_share"] <= th.untagged_max,
        "unicode": (page_bad == 0) if th.unicode_scope == "page" else (map_errors == 0 and bad_glyphs == 0),
        "on_page": offpage == 0,
    }
    return {
        "id": paper_id,
        "passed": all(checks.values()),
        "checks": checks,
        "metrics": metrics,
        "thresholds": th.__dict__,
        "references": [
            {"xml_id": s.ref.id, "label": s.ref.label, "ok": s.ok, "score": round(s.score, 3),
             "label_found": s.label_found, "checks": s.checks, "xml_text": s.ref.text[:400]}
            for s in states
        ],
        "citations": cit_report,
        "untagged": list(mention_report),
        "headings": [
            {"title": h["heading"].title, "level": h["heading"].level, "status": h["status"],
             "optional": h["heading"].optional,
             **({"dominance": h["dominance"], "n_candidates": h["n_candidates"]} if h["status"] == "ok" else {})}
            for h in head_states
        ],
    }


# ====================================================================== assembly


def _style(pdf, ps: int, pe: int, numeric_marker: bool) -> str:
    if not numeric_marker:
        return "author-year"
    # inside an unclosed bracket group, e.g. the "7" in "[1, 3, 7, 9]"
    for i in range(ps, max(-1, ps - 40), -1):
        c = pdf.chars[i]
        if c in "[［":
            return "numeric-bracket"
        if c in "]］" or (c.isalpha() and i < ps):
            break
    # raised above the baseline of the surrounding text on the same line
    line = pdf.line[ps]
    digits = [i for i in range(ps, pe) if visible(pdf, i) and pdf.chars[i].isdigit()]
    ctx = [i for i in range(max(0, ps - 60), min(len(pdf), pe + 60))
           if (i < ps or i >= pe) and pdf.line[i] == line and visible(pdf, i) and pdf.chars[i].isalpha()]
    if digits and len(ctx) >= 3:
        ch = statistics.median(pdf.box[i][3] - pdf.box[i][1] for i in ctx)
        cb = statistics.median(pdf.box[i][3] for i in ctx)
        xb = statistics.median(pdf.box[i][3] for i in digits)
        if xb < cb - 0.2 * ch:
            return "superscript"
    return "numeric"


YEAR_KEY = re.compile(r"(?<!\d)(1[5-9]\d\d|20\d\d)[a-z]?(?![\da-z])|n\.\s?d\.", re.I)


def _key(pdf, c: dict) -> dict:
    """The part of a citation a prediction must cover (decided 2026-11-29): the number of a
    numeric marker (the core), the year (with its a/b suffix) of an author-year one. Publishers
    tag "2014" in one paper and "Drew and Couper-Kuhlen's (2014)" in another; keying on the year
    makes a year-only prediction count the same way in both. Falls back to the core when the
    citation has no year ("n.d." counts as one; a title-only citation has none)."""
    core = {"text": c["text"], "regions": char_regions(pdf, c["chars"], merge=False)}
    if c["numeric"]:
        return core
    chars = c["full_chars"]
    text = "".join(pdf.chars[i] for i in chars)
    hits = [[chars[k] for k in range(m.start(), m.end())] for m in YEAR_KEY.finditer(text)]
    if not hits:
        return core
    in_core = [h for h in hits if set(h) & set(c["chars"])]
    pick = in_core or hits[:1]
    idx = sorted({i for h in pick for i in h})
    return {"text": _chars_text(pdf, idx), "regions": char_regions(pdf, idx, merge=False)}


def _crossref_gold(items: list[dict], targets: dict[str, dict]) -> tuple[list[dict], list[dict]]:
    tid = {}
    out_t = []
    for xml_id, t in targets.items():
        if t["status"] != "ok":
            continue
        tid[xml_id] = f"t{len(out_t) + 1}"
        rec = {"id": tid[xml_id], "xml_id": xml_id, "kind": t["kind"], "label": t["label"], "regions": t["regions"]}
        if t.get("caption"):
            rec["caption"] = t["caption"]
        if t.get("zone"):
            rec["zone"] = t["zone"]
        out_t.append(rec)
    out_x = []
    for n, c in enumerate(items, 1):
        rec = {"id": f"x{n}", **{k: v for k, v in c.items() if not k.startswith("_")}}
        rec["targets"] = [tid[t] for t in c["targets"]]
        if c.get("targets_unplaced"):
            rec["targets_unplaced"] = c["targets_unplaced"]  # XML ids: they have no gold target
        out_x.append(rec)
    return out_x, out_t


def _assemble(paper_id, jp, pdf, states, citations, head_states, numeric, report, entry, keys,
              xr=([], {})) -> dict:
    ref_id = {s.ref.id: f"r{k + 1}" for k, s in enumerate(states)}
    blocks = []
    for rl in jp.ref_lists:
        if not any(s.ref.ref_list == rl.index for s in states):
            continue  # a ref-list that only wraps others (Primary / Secondary sources) holds no entries itself
        members = [s for s in states if s.ref.ref_list == rl.index and s.ok]
        per_page: dict[int, list[float]] = {}
        for s in members:
            for reg in char_regions(pdf, s.chars):
                b = per_page.get(reg["page"])
                per_page[reg["page"]] = reg["box"] if b is None else [min(b[0], reg["box"][0]), min(b[1], reg["box"][1]),
                                                                      max(b[2], reg["box"][2]), max(b[3], reg["box"][3])]
        blocks.append({"id": f"b{rl.index + 1}", "heading": rl.title,
                       "regions": [{"page": p, "box": b} for p, b in sorted(per_page.items())]})

    references = []
    for _k, s in enumerate(states):
        if not s.ok:
            continue
        rec = {"id": ref_id[s.ref.id], "xml_id": s.ref.id, "block": f"b{s.ref.ref_list + 1}"}
        if s.ref.label:
            rec["label"] = s.ref.label
        rec["fields"] = {k2: v for k2, v in s.ref.fields.items() if k2 in ("first_author", "year", "title")
                         and not (k2 == "year" and s.year_dropped)}
        keep = set(s.chars)
        rec["text"] = re.sub(r"\s+", " ", "".join(pdf.chars[c] for c in range(s.start, s.end)
                                                   if c in keep or pdf.chars[c].isspace())).strip()
        rec["regions"] = char_regions(pdf, s.chars)
        references.append(rec)
    ok_refs = {s.ref.id for s in states if s.ok}

    cits = []
    for n, c in enumerate(citations, 1):
        ps, pe = c["chars"][0], c["chars"][-1] + 1
        rids = [r for r in c["rids"] if r in ref_id]
        cits.append({
            "id": f"c{n}",
            "text": c["full_text"],
            "core": {"text": c["text"], "regions": char_regions(pdf, c["chars"], merge=False)},
            "key": _key(pdf, c),
            "style": _style(pdf, ps, pe, c["numeric"]),
            "regions": char_regions(pdf, c["full_chars"], merge=False),
            "targets": [ref_id[r] for r in rids],
            "targets_unplaced": [ref_id[r] for r in rids if r not in ok_refs] or None,
            "tier": cites.tier(c["full_xml"], [keys[r] for r in rids], c["numeric"], c["group_xml"]),
            "source": c["source"],
            **({"targets_source": c["targets_source"]} if c.get("targets_source") else {}),
            "context": c["unit"].context,
        })
    for c in cits:
        if c["targets_unplaced"] is None:
            del c["targets_unplaced"]

    outline = []
    for h in head_states:
        if h["status"] != "ok":
            continue
        hd: jats.Heading = h["heading"]
        regs = char_regions(pdf, range(h["ps"], h["pe"]))
        if not regs:
            continue
        outline.append({"title": hd.title, "level": hd.level, "page": regs[0]["page"],
                        "y": regs[0]["box"][1], "regions": regs, "context": hd.context, "optional": hd.optional})

    m = report["metrics"]
    passed = report["passed"]
    crossrefs, xr_targets = _crossref_gold(*xr)
    if not m.get("crossrefs"):
        xr_cov = "complete"  # nothing to point at: any prediction is a false positive
    elif not crossrefs:
        xr_cov = "none"
    elif m["crossrefs_found"] == 1.0:
        # every marker is placed; one whose target is not printed (an eLife figure supplement) or
        # could not be placed is don't-care, so predictions can still be judged everywhere
        xr_cov = "complete"
    else:
        xr_cov = "partial"
    styles = [c["style"] for c in cits]
    gold = {
        "schema": SCHEMA,
        "id": paper_id,
        "pages": [{"w": round(w, 2), "h": round(h, 2)} for w, h in pdf.pages],
        "coverage": {
            "references": "complete" if report["checks"]["refs_aligned"] and m["refs_aligned"] == 1.0 else "partial",
            "citations": "complete" if report["checks"]["xrefs_found"] and m["xrefs_found"] == 1.0 else "partial",
            "outline": "complete" if report["checks"]["headings_found"] and m["headings_found"] == 1.0 else "partial",
            "crossrefs": xr_cov,
            "metadata": "complete",
        },
        "provenance": {
            "source": "jats",
            "builder": f"cite-drill {__version__}",
            "passed_quality_filter": passed,
            "alignment": {
                "refs": m["refs_aligned"], "xrefs": m["xrefs_found"], "labels": m["labels_ok"],
                "headings": m["headings_found"], "headings_in_order": m["headings_in_order"],
            },
        },
        "metadata": {"title": jp.title, "authors": jp.authors, "doi": jp.doi, "arxiv": None, "lang": jp.lang,
                     "journal": jp.journal},
        "tags": {
            "style": max(set(styles), key=styles.count) if styles else None,
            "link_annotations": m["link_annotations"] > 0,
            "internal_links": m["internal_links"] > 0,
            "bookmarks": m["bookmarks"],
            "groups": (entry or {}).get("tags", []),
        },
        "blocks": blocks,
        "references": references,
        "citations": cits,
        "outline": outline,
        "crossrefs": crossrefs,
        "targets": xr_targets,
    }
    return gold
