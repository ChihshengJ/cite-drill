"""Citation extents, tiers and untagged mentions, worked out on the JATS text.

Publishers often tag only part of an author-year citation, for example only the year in
"Geels und Schot <xref>2007</xref>" or "<xref>Montero (1999</xref>-2000)". Gold therefore
keeps two extents (decided 2026-11-29):

* ``core``: the publisher's ``<xref>``;
* ``full``: the citation as a reader sees it. It is the core extended backwards over the
  target's author names (and an opening bracket) and forwards over a year suffix or range
  (``1977a``, ``1999-2000``) and, when a bracket is open, a locator up to the closing bracket.

Each citation also gets a tier, because a context-free parser can only be expected to link
what the marker itself identifies:

* ``explicit``: the full extent holds the target's number or a surname of its first author;
* ``contextual``: year or page only (``(2020: 241)``, ``ibid.``), so the reader has to
  infer the target from the surrounding text;
* ``unlinked``: there is no reference entry to link to.

All offsets here are offsets into ``Unit.text``.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from ..sources import jats

# connectors that may sit between author names: "Geels und Schot", "Smith et al.", "Silva e Souza"
CONNECTORS = {"and", "und", "e", "y", "et", "al", "&", "de", "da", "do", "dos", "das", "del", "van", "von",
              "der", "den", "la", "le", "di", "du", "ter", "o", "u"}
BACK_GAP = 80  # how far back author names are looked for
LOCATOR_GAP = 40  # how far forward a closing bracket is looked for
OPEN, CLOSE = "([［", ")]］"
YEAR_RE = re.compile(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)")
TOKEN_RE = re.compile(r"\w+|[^\w\s]")


def fold(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c)).casefold()


@dataclass
class RefKey:
    """What a citation of one reference can look like."""

    id: str
    first: set[str]  # folded surname tokens of the first author
    names: set[str]  # folded name tokens of every author (the author part of the entry)
    year: str | None
    suffix: str  # "a" in "1977a", else ""


def ref_key(r: jats.Reference) -> RefKey:
    text = r.text
    first_author = r.fields.get("first_author") or ""
    year = r.fields.get("year")
    ym = re.search(r"(?<!\d)" + re.escape(year) + r"(?!\d)", text) if year else YEAR_RE.search(text)
    if ym and not year:
        year = ym.group(1)
    year = (YEAR_RE.search(year).group(1) if year and YEAR_RE.search(year) else None)
    suffix = ""
    if year:
        sm = re.search(r"(?<!\d)" + year + r"([a-z])(?![a-z])", text)
        suffix = sm.group(1) if sm else ""
    # the author part ends where the title or the year starts, whichever comes first
    cut = len(text)
    title = r.fields.get("title")
    if title and (t := fold(text).find(fold(title)[:30])) > 0:
        cut = t
    if ym:
        cut = min(cut, ym.start())
    # PMC prints element-citations with initials glued on: "Couper-KuhlenE.SeltingM."
    unglue = lambda w: re.sub(r"(?<=[^\W\d_A-Z])[A-Z]{1,3}$", "", w)  # noqa: E731
    names = {fold(unglue(p)) for w in re.findall(r"[^\W\d_][\w’'-]*", text[:cut]) if w[0].isupper()
             for p in re.findall(r"\w+", w) if len(unglue(p)) >= 2}
    first = {p for p in re.findall(r"\w+", fold(first_author)) if len(p) >= 2}
    if not first:
        # untagged entry: its first word (a surname, an organisation, or a title for anonymous works)
        w = re.search(r"\w{2,}", fold(text))
        first = {w.group()} if w else set()
    return RefKey(r.id, first, names | first, year, suffix)


def _tokens(s: str, base: int = 0):
    return [(m.start() + base, m.end() + base, m.group()) for m in TOKEN_RE.finditer(s)]


def extend_back(text: str, start: int, limit: int, keys: list[RefKey], other_names: set[str] = frozenset()) -> int:
    """Start of the full extent: walk back over the targets' author names and connectors.

    ``other_names`` are author names of any entry; they count only when capitalised in the
    text. They let "Cavalcante, <xref>Brito e Zavam (2017)</xref>" extend over "Cavalcante"
    when the publisher pointed the xref at a Brito entry, so the wrong target shows."""
    names = set().union(*(k.names for k in keys)) if keys else set()
    lo = max(limit, start - BACK_GAP)
    toks = _tokens(text[lo:start], lo)
    new = start
    # a marker that already starts with a name ("(Holman & Fisco, 2025") is parenthetical: a
    # name before its bracket is running text ("Moon (Holman & …"), not part of it
    named_core = text[start:start + 1].isalpha()
    crossed = False
    for s, _e, tok in reversed(toks):
        f = fold(tok)
        if tok in OPEN:
            crossed = True
        if (f in names or (f in other_names and tok[:1].isupper())) and not (crossed and named_core):
            new = s
        elif crossed and named_core and f.isalpha():
            break
        elif f in CONNECTORS or tok in {",", ".", "’", "'", "-", "‐", "(", "[", "［"} or (f == "s" and new != start):
            continue
        else:
            break
    # an opening bracket directly before the extent: "(Geels 2004)", "[3]"
    j = new - 1
    while j >= limit and text[j].isspace():
        j -= 1
    if j >= limit and text[j] in OPEN and j >= new - 2:
        new = j
    return new


def extend_forward(text: str, start: int, end: int, limit: int) -> int:
    """End of the full extent: a year suffix or range, then a locator up to an open bracket's close."""
    e = end
    core = text[start:end]
    if core and core[-1].isdigit():
        m = re.match(r"[a-z](?![a-z])", text[e:])
        if m:
            e += 1
        m = re.match(r"\s?[-–‐]\s?\d{2,4}(?!\d)", text[e:limit])
        if m:
            e += m.end()
            m = re.match(r"[a-z](?![a-z])", text[e:])
            if m:
                e += 1
    seg = text[start:e]
    depth = sum(seg.count(c) for c in OPEN) - sum(seg.count(c) for c in CLOSE)
    if depth > 0:
        for j in range(e, min(limit, e + LOCATOR_GAP)):
            c = text[j]
            if c in ";" or c in OPEN:
                break
            if c in CLOSE:
                e = j + 1
                break
    return e


def full_span(u: jats.Unit, k: int, keys: list[RefKey], numeric: bool = False,
              other_names: set[str] = frozenset()) -> tuple[int, int]:
    """Full extent of the unit's k-th xref, bounded by its neighbours. A numeric marker is the
    number itself (plus its brackets): "Risman²⁰" does not extend over "Risman"."""
    x = u.xrefs[k]
    lo = u.xrefs[k - 1].end if k > 0 else 0
    hi = u.xrefs[k + 1].start if k + 1 < len(u.xrefs) else len(u.text)
    s = extend_back(u.text, x.start, lo, [] if numeric else keys, frozenset() if numeric else other_names)
    e = extend_forward(u.text, s, x.end, hi)
    return s, e


def group_start(text: str, start: int, limit: int = 0) -> int:
    """Start of the citation group a marker belongs to: "(Geels 2002, 2004; …)" makes the
    "2004" part of "Geels 2002, 2004". Returns ``start`` when the marker is not in an open
    bracket (or the group is too far away)."""
    lo = max(limit, start - 100)
    for j in range(start - 1, lo - 1, -1):
        c = text[j]
        if c in CLOSE:
            return start
        if c == ";":
            return j + 1
        if c in OPEN:
            return j
    return start


def tier(full_text: str, keys: list[RefKey], numeric: bool, group_text: str = "") -> str:
    """``group_text`` is the citation group before the marker (see ``group_start``): a year
    in "(Geels 2002, 2004)" is still explicit."""
    if not keys:
        return "unlinked"
    if numeric:
        return "explicit"
    words = {fold(w) for w in re.findall(r"\w+", group_text + " " + full_text)}
    return "explicit" if all(k.first & words for k in keys) else "contextual"


def name_score(text: str, k: RefKey, all_names: frozenset[str] = frozenset()) -> tuple[int, int, int, int]:
    """How well a marker names an entry: (first author named, year matches, author names named,
    minus names of the entry the marker leaves out). The last term picks "Souza-Santos e
    Cavalcante (2019)" over a three-author Souza-Santos, Brito e Cavalcante 2019 entry; it is
    ignored for "et al." markers, which leave names out on purpose.

    The first author counts only when no other entry's name comes before it in the marker:
    "Hausendorf and Mondada, 2017" does not name a Mondada-only entry first."""
    toks = re.findall(r"\w+", text)
    words = {fold(w) for w in toks}
    first_ok = 0
    for w in toks:
        f = fold(w)
        if f in k.first:
            first_ok = 1
            break
        if w[:1].isupper() and f in all_names and f not in k.names:
            break
    caps = {fold(w) for w in re.findall(r"\w+", text) if w[:1].isupper()}
    year_ok = 0
    if k.year:
        m = re.search(r"(?<!\d)" + k.year + r"([a-z])?(?![a-z\d])", text)
        year_ok = int(bool(m) and (not m.group(1) or not k.suffix or m.group(1) == k.suffix))
    named = len(k.names & caps)
    missing = 0 if re.search(r"\bet\s+al\b", text) else len(k.names) - named
    return first_ok, year_ok, named, -missing


def better_ref(text: str, target: RefKey | None, keys: list[RefKey]) -> str | None:
    """The entry a marker names better than its publisher target, when exactly one does.

    Catches xrefs pointing at the wrong entry: "Piègay-Gros (2010)" linked to a Cavalcante
    entry, or "Cavalcante, Brito e Zavam (2017)" linked to a Brito entry. The candidate must
    name the first author and beat the target on ``name_score``."""
    all_names = frozenset().union(*(k.names for k in keys)) if keys else frozenset()
    have = name_score(text, target, all_names) if target else (0, 0, 0, 0)
    scored = [(name_score(text, k, all_names), k.id) for k in keys if target is None or k.id != target.id]
    scored = [(s, i) for s, i in scored if s[0] and s > have]
    if not scored:
        return None
    top = max(s for s, _ in scored)
    best = [i for s, i in scored if s == top]
    if len(best) != 1:
        return None
    if not top[1] and sum(1 for k in keys if name_score(text, k, all_names)[0]) > 1:
        return None  # no year match: only when that author has a single entry
    return best[0]


@dataclass
class Mention:
    start: int
    end: int
    ref: str  # xml id


def untagged_mentions(u: jats.Unit, keys: list[RefKey]) -> tuple[list[Mention], int]:
    """Name + year mentions of a known reference that no <xref> covers.

    A mention is a first-author surname followed, across only other author names of the
    same entry, connectors and punctuation, by the entry's year (and suffix). It counts
    only when exactly one reference fits. Returns (mentions, ambiguous)."""
    text = u.text
    covered = [(x.start, x.end) for x in u.xrefs]
    toks = _tokens(text)
    by_name: dict[str, list[RefKey]] = {}
    for k in keys:
        if k.year:
            for n in k.first:
                if len(n) >= 3:
                    by_name.setdefault(n, []).append(k)
    found: dict[tuple[int, int], set[str]] = {}
    for i, (s, _e, tok) in enumerate(toks):
        cands = by_name.get(fold(tok))
        if not cands:
            continue
        for k in cands:
            j = i + 1
            while j < len(toks) and toks[j][0] - s <= 60:
                ts, te, t = toks[j]
                f = fold(t)
                if t == k.year or (t.startswith(k.year) and t[len(k.year):].isalpha() and len(t) == len(k.year) + 1):
                    suf = t[len(k.year):]
                    if suf and k.suffix and suf != k.suffix:
                        break
                    found.setdefault((s, te), set()).add(k.id)
                    break
                if f in k.names or f in CONNECTORS or t in {",", ".", "(", "’", "'", "-"}:
                    j += 1
                    continue
                break
    out, ambiguous = [], 0
    for (s, e), ids in sorted(found.items()):
        if any(s < ce and cs < e for cs, ce in covered):
            continue
        if any(s < m.end and m.start < e for m in out):
            continue
        if len(ids) != 1:
            ambiguous += 1
            continue
        out.append(Mention(s, e, next(iter(ids))))
    return out, ambiguous
