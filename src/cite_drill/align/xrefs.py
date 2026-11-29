"""Cross-references (T6): the ``<xref>``s that point at figures, tables, numbered equations,
sections and appendices, and the places on the page they point at.

Decided 2026-11-29: T6 covers ``fig``, ``table``, ``disp-formula``, ``sec`` and ``app``
(footnotes and supplementary material are out). A jump counts when it lands in the
target's **zone**:

* a figure or table: the whole float, i.e. its caption plus the graphics and stray text
  (axis labels, table cells) beside it, up to the nearest body text, heading, other caption
  or running header. The float sits above its caption when it has content there, below
  otherwise, and beside it as a last resort;
* a numbered equation: the lines between the text before and after the formula that hold
  its printed label;
* a section or appendix: its heading.

Each cross-reference keeps a ``key`` (the number: the "2" of "Figure 2b") and a full extent
(the label word, the number and panel letters), as citations do. Mentions the publisher
did not tag ("see Figure 3") are added as ``inferred`` when their number names a printed
target of that kind; mentions of supplementary items ("Figure S2") or of items the paper
does not have are don't-care.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from ..sources import jats
from .normalize import norm, normalize
from .pdfchars import _transform
from .regions import char_regions, union, visible

# words that name a cross-reference target, by kind (English, German, Romance, Russian, CJK)
WORDS = {
    "fig": r"fig(?:ure)?s?|abb(?:ildung)?(?:en)?|figuras?|gr[aá]ficos?|рис(?:унок|унке|унка|унки)?|图|圖",
    "table": r"tab(?:le|les|elle|ellen|la|las|ela|elas|leaux?)?|quadros?|cuadros?|табл(?:ица|ице|ицы)?|表",
    "disp-formula": r"eqs?|[eé]quations?|gl(?:eichung)?|ecuaci[oó]n|equa[cç][aã]o|формул[аыe]|式",
    "sec": r"sec(?:tion)?s?|§§?|abschnitt|kapitel|secci[oó]n|se[cç][aã]o|раздел|chapters?",
    "app": r"appendi(?:x|ces)|anhang|ap[eé]ndices?|anexos?|приложени[еия]",
}
_ALL_WORDS = "|".join(f"(?:{w})" for w in WORDS.values())
LABEL_BEFORE = re.compile(rf"(?<!\w)(?:{_ALL_WORDS})\.?\s*[(\[]?\s*$", re.I)
SUPP_BEFORE = re.compile(r"(supplementa\w*|suppl\.?|extended\s+data|online|additional|zus[aä]tzlich\w*)\s*$", re.I)
NUM = r"[A-Z]?\d+(?:\.\d+)*[a-z]?|[A-Z](?![\w])"
# the word, then a dot or a space ("Fig. 2", "Fig 2", "Figure (2)"); the number is case-sensitive
# so that "sections" is not "section s"
MENTION = re.compile(rf"(?<!\w)(?P<word>(?i:{_ALL_WORDS}))(?:\.\s*|\s+)[(\[]?\s*(?P<num>S\d+[a-z]?|{NUM})")
CAPTION_LABEL = re.compile(rf"^\W*(?P<label>(?i:{_ALL_WORDS})\.?\s*(?:{NUM}))(?![\w])")
KEY = re.compile(r"S?\d+(?:\.\d+)*[a-z]?|(?<![\w])[A-Z]\d*(?:\.\d+)*(?![\w])")
PANEL_AFTER = re.compile(r"^[a-zA-Z](?:\s*[–—-]\s*[a-zA-Z])?(?![\w])")
# leaf objects; form XObjects are looked into (MDPI wraps a whole page's content in one form)
GRAPHIC_TYPES = {raw.FPDF_PAGEOBJ_IMAGE, raw.FPDF_PAGEOBJ_PATH, raw.FPDF_PAGEOBJ_SHADING}
CHAIN_GAP = 40.0  # pt between pieces of one float
MAX_WINDOW = 4000  # chars between the text before and after a formula


def _kind_of(word: str) -> str | None:
    for kind, w in WORDS.items():
        if re.fullmatch(w, word, re.I):
            return kind
    return None


def label_number(label: str | None) -> str | None:
    """The identifying part of a printed label: "Figure 2" → "2", "(3)" → "3", "Appendix A" → "A"."""
    if not label:
        return None
    ms = KEY.findall(label)
    return ms[-1].upper() if ms else None


# ====================================================================== page graphics


def page_graphics(pdf_path) -> dict[int, list[tuple[float, float, float, float]]]:
    """Boxes of the image, path and shading objects on each page, including those inside form
    XObjects (top-left origin)."""
    out: dict[int, list] = defaultdict(list)
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        for pno in range(len(doc)):
            page = doc[pno]
            crop = page.get_cropbox()
            tf = _transform(page.get_rotation() % 360, crop)
            w, h = crop[2] - crop[0], crop[3] - crop[1]
            chain: list = []  # the enclosing forms' matrices, outermost first
            for obj in page.get_objects(max_depth=4):
                del chain[obj.level:]
                if obj.type == raw.FPDF_PAGEOBJ_FORM:
                    chain.append(obj.get_matrix())
                    continue
                if obj.type not in GRAPHIC_TYPES:
                    continue
                try:
                    l, b, r, t = obj.get_bounds()
                except Exception:
                    continue
                for m in reversed(chain):  # a form's contents report bounds in the form's own space
                    l, b, r, t = m.on_rect(l, b, r, t)
                x0, y0 = tf(l, t)
                x1, y1 = tf(r, b)
                box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                # page-sized backgrounds and invisible slivers say nothing about where a float is
                bw, bh = box[2] - box[0], box[3] - box[1]
                if bw * bh > 0.9 * w * h or (bw < 0.5 and bh < 0.5):
                    continue
                out[pno].append(box)
            page.close()
    finally:
        doc.close()
    return out


# ====================================================================== the builder


class CrossrefBuilder:
    def __init__(self, jp: jats.JatsPaper, pdf, pdf_path, n2p, M, lines, unit_align, head_states, ref_chars, th):
        self.jp, self.pdf, self.n2p, self.M, self.lines = jp, pdf, n2p, M, lines
        self.unit_align, self.head_states, self.th = unit_align, head_states, th
        self.graphics = page_graphics(pdf_path)
        self.report: dict = {"crossrefs": [], "targets": []}
        self.caption_lines: dict[str, set[int]] = {}
        self.barrier = self._barrier_lines(ref_chars)
        self.lines_by_page: dict[int, list] = defaultdict(list)
        for ln in lines.values():
            self.lines_by_page[ln.page].append(ln)

    # ------------------------------------------------------------ text that is not part of a float
    def _barrier_lines(self, ref_chars) -> set[int]:
        pdf, lines = self.pdf, self.lines
        hits: Counter = Counter()
        for idx, (_un, _u2x, al) in self.unit_align.items():
            if self.jp.units[idx].context == "float" or al.score < 0.5:
                continue
            for j in al.mapping:
                if j >= 0:
                    hits[pdf.line[self.n2p[j]]] += 1
        # most of the line, not a few chars a paragraph's gap filling strayed onto (axis labels,
        # flowchart boxes between two halves of a paragraph)
        out = {lid for lid, n in hits.items() if lid in lines
               and n >= max(3, 0.5 * sum(visible(pdf, i) for i in range(lines[lid].start, lines[lid].end)))}
        for h in self.head_states:
            if h["status"] == "ok":
                out.update(pdf.line[i] for i in range(h["ps"], h["pe"]))
        out.update(pdf.line[i] for i in ref_chars)
        # running headers and footers: the same text (digits aside) on three pages or more
        seen: dict[str, set[int]] = defaultdict(set)
        for ln in lines.values():
            key = re.sub(r"\d+", "#", norm(pdf.text(ln.start, ln.end)))
            if key:
                seen[key].add(ln.page)
        for ln in lines.values():
            h = pdf.pages[ln.page][1]
            if 0.1 * h < ln.box[1] and ln.box[3] < 0.9 * h:
                continue  # only the page margins hold running headers (table rows repeat too)
            t = pdf.text(ln.start, ln.end).strip()
            key = re.sub(r"\d+", "#", norm(t))
            if re.fullmatch(r"\W*\d{1,4}\W*", t) or (key and len(seen[key]) >= 3):
                out.add(ln.id)
        return out

    # ------------------------------------------------------------ targets
    def place_targets(self) -> dict[str, dict]:
        out: dict[str, dict] = {}
        by_heading = {h["heading"].index: h for h in self.head_states}
        floats = [t for t in self.jp.targets.values() if t.kind in ("fig", "table")]
        captions = {t.id: self._caption(t) for t in floats}
        order: dict[str, int] = defaultdict(int)
        for t in floats:
            order[t.kind] += 1
            if captions[t.id] is None and not t.caption:
                # Springer's XML may carry neither label nor caption: find the printed label
                captions[t.id] = self._caption_by_label(t, label_number(t.label) or str(order[t.kind]))
        for tid, cap in captions.items():
            if cap is not None:
                self.caption_lines[tid] = cap[1]
        for t in self.jp.targets.values():
            rec = {"xml_id": t.id, "kind": t.kind, "label": t.label, "status": "not-found"}
            if t.kind in ("sec", "app"):
                h = by_heading.get(t.heading)
                if h is not None and h["status"] == "ok":
                    regs = char_regions(self.pdf, range(h["ps"], h["pe"]))
                    if regs:
                        rec.update(status="ok", regions=regs)
            elif t.kind in ("fig", "table"):
                cap = captions[t.id]
                if cap is not None:
                    chars, own_lines = cap
                    zone, how = self._float_zone(t, chars, own_lines)
                    rec.update(status="ok", regions=zone, zone=how,
                               caption=char_regions(self.pdf, chars))
            elif t.kind == "disp-formula":
                zone = self._formula_zone(t)
                if zone:
                    rec.update(status="ok", regions=zone)
            out[t.id] = rec
            self.report["targets"].append({k: v for k, v in rec.items() if k not in ("regions", "caption")})
        return out

    def _caption(self, t: jats.Target):
        """PDF chars of a caption, and its lines on the page it starts on. The printed caption must
        start with the label's number."""
        if not t.caption:
            return None
        cn, _ = normalize(t.caption[:600])
        if len(cn) < 6:
            return None
        al = self.M.align(cn)
        # one compact run: a caption the PDF doesn't print (an eLife figure supplement) can still
        # "align" from words scattered over several pages
        if al.score < 0.7 or al.span is None or al.seed_score < 0.5 or al.span[1] - al.span[0] > 2 * len(cn) + 200:
            return None
        mapped = sorted({self.n2p[j] for j in al.mapping if j >= 0})
        mapped = [i for i in mapped if visible(self.pdf, i) and self._on_page(i)]
        if not mapped:
            return None
        first_line = self.pdf.line[mapped[0]]
        num = label_number(t.label)
        if num:
            ln = self.lines.get(first_line)
            head = unicodedata.normalize("NFKC", self.pdf.text(ln.start, ln.end)) if ln else ""
            # "Figure 2", "Fig. 2", "图2" (a CJK word character may touch the number; "图 １" is NFKC "图 1")
            if not re.search(rf"(?<![\dA-Za-z]){re.escape(num)}(?!\d)", head, re.I):
                return None
        page = self.pdf.page[mapped[0]]
        own = {self.pdf.line[i] for i in mapped if self.pdf.page[i] == page}
        return mapped, own

    def _on_page(self, i: int) -> bool:
        x0, y0, x1, y1 = self.pdf.box[i]
        w, h = self.pdf.pages[self.pdf.page[i]]
        return x0 >= -2 and y0 >= -2 and x1 <= w + 2 and y1 <= h + 2

    def _caption_by_label(self, t: jats.Target, num: str):
        """The one line outside the body text that starts with the kind's word and this number
        ("Abb. 2", "Tab. 1")."""
        rx = re.compile(rf"^\W*(?i:{WORDS[t.kind]})\.?\s*{re.escape(num)}(?![\d.]\d)")
        hits = [ln for ln in self.lines.values() if ln.id not in self.barrier
                and rx.match(self.pdf.text(ln.start, ln.end))]
        if len(hits) != 1:
            return None
        ln = hits[0]
        return [i for i in range(ln.start, ln.end) if visible(self.pdf, i)], {ln.id}

    def _float_zone(self, t: jats.Target, chars: list[int], own_lines: set[int]):
        pdf = self.pdf
        page = pdf.page[chars[0]]
        cap = None
        for lid in own_lines:
            ln = self.lines.get(lid)
            if ln is not None:
                cap = ln.box if cap is None else union(cap, ln.box)
        if cap is None:
            return char_regions(pdf, chars), "caption"
        cx0, cy0, cx1, cy1 = cap
        other_caps = {lid for k, v in self.caption_lines.items() if k != t.id for lid in v}
        barriers, stuff = [], []
        for ln in self.lines_by_page[page]:
            if ln.id in own_lines:
                continue
            b = ln.box
            if b[2] < cx0 - 2 or b[0] > cx1 + 2:
                continue  # another column
            (barriers if ln.id in self.barrier or ln.id in other_caps else stuff).append(b)
        stuff += [g for g in self.graphics.get(page, []) if not (g[2] < cx0 - 2 or g[0] > cx1 + 2)]
        above_lim = max((b[3] for b in barriers if b[3] <= cy0 + 1), default=0.0)
        below_lim = min((b[1] for b in barriers if b[1] >= cy1 - 1), default=pdf.pages[page][1])

        def chain(items, start, direction):
            """Pieces that reach the caption without a gap over CHAIN_GAP, nearest first."""
            items = sorted(items, key=lambda b: -b[3] if direction < 0 else b[1])
            edge, got = start, []
            for b in items:
                gap = edge - b[3] if direction < 0 else b[1] - edge
                if gap > CHAIN_GAP:
                    break
                got.append(b)
                edge = min(edge, b[1]) if direction < 0 else max(edge, b[3])
            return got

        # graphics may poke into a barrier's loose box (CJK lines are tall) or run under the caption
        # (an image whose box includes the caption's space): clip them to both
        above = chain([(b[0], max(b[1], above_lim), b[2], min(b[3], cy0)) for b in stuff
                       if b[1] < cy0 - 2 and b[3] > above_lim + 2], cy0, -1)
        below = chain([(b[0], max(b[1], cy1), b[2], min(b[3], below_lim)) for b in stuff
                       if b[3] > cy1 + 2 and b[1] < below_lim - 2], cy1, +1)
        area = lambda bs: sum((b[2] - b[0]) * (b[3] - b[1]) for b in bs)  # noqa: E731
        prefer_above = t.kind == "fig"
        if above and (prefer_above or not below or area(above) > 3 * area(below)):
            parts, how = above, "above"
        elif below:
            parts, how = below, "below"
        else:
            # a caption set beside its float: graphics on the caption's rows, in another column
            side = [g for g in self.graphics.get(page, []) if g[1] < cy1 and g[3] > cy0 and (g[2] < cx0 or g[0] > cx1)]
            parts, how = side, "beside" if side else "caption"
        box = cap
        for b in parts:
            box = union(box, b)
        w, h = pdf.pages[page]
        box = (max(box[0], 0.0), max(box[1], 0.0), min(box[2], w), min(box[3], h))
        return [{"page": page, "box": [round(v, 2) for v in box]}], how

    def _formula_zone(self, t: jats.Target):
        """The lines that hold a numbered equation: between the text before and after it, on the
        page and column where its printed label is."""
        num = label_number(t.label)
        if not num:
            return None
        before = after = None
        if t.unit is not None and t.unit in self.unit_align:
            un, u2x, al = self.unit_align[t.unit]
            s, e = t.span
            pre = [al.mapping[k] for k in range(len(un)) if u2x[k] < s and al.mapping[k] >= 0]
            post = [al.mapping[k] for k in range(len(un)) if u2x[k] >= e and al.mapping[k] >= 0]
            before = self.n2p[pre[-1]] if pre else None
            after = self.n2p[post[0]] if post else None
        if before is None:
            prev = [i for i in self.unit_align if i < t.next_unit and self.jp.units[i].context != "float"
                    and i != t.unit and self.unit_align[i][2].span]
            if prev:
                before = self.n2p[self.unit_align[max(prev)][2].span[1] - 1]
        if after is None:
            nxt = [i for i in self.unit_align if i >= t.next_unit and self.jp.units[i].context != "float"
                   and i != t.unit and self.unit_align[i][2].span]
            if nxt:
                after = self.n2p[self.unit_align[min(nxt)][2].span[0]]
        if before is None or after is None or not 0 < after - before <= MAX_WINDOW:
            return None
        window = unicodedata.normalize("NFKC", self.pdf.text(before + 1, after))
        if len(window) != after - before - 1:
            window = self.pdf.text(before + 1, after)  # keep offsets when NFKC changes the length
        # PLOS's math font maps its brackets to "ð" and "Þ": "ð1Þ"
        hits = [m for m in re.finditer(rf"[(ð]\s*{re.escape(num)}\s*[)Þ]", window)]
        if not hits:
            return None
        li = self.pdf.line[before + 1 + hits[0].start()]
        lab = self.lines.get(li)
        if lab is None:
            return None
        lo, hi = self.pdf.line[before], self.pdf.line[after]
        cands = sorted((ln for ln in self.lines_by_page[lab.page] if lo < ln.id < hi), key=lambda ln: ln.box[1])
        # the run of window lines around the label line, without a gap of more than two lines
        k = next(i for i, ln in enumerate(cands) if ln.id == li)
        top = bot = k
        lh = max(lab.h, 6.0)
        while top > 0 and cands[top].box[1] - cands[top - 1].box[3] <= 2 * lh:
            top -= 1
        while bot < len(cands) - 1 and cands[bot + 1].box[1] - cands[bot].box[3] <= 2 * lh:
            bot += 1
        box = lab.box
        for ln in cands[top:bot + 1]:
            if ln.id in self.barrier:
                continue
            box = union(box, ln.box)
        return [{"page": lab.page, "box": [round(v, 2) for v in box]}]

    # ------------------------------------------------------------ cross-references
    def place_crossrefs(self, targets: dict[str, dict]) -> list[dict]:
        from .build import _chars_text, _place_xref

        pdf, th = self.pdf, self.th
        out: list[dict] = []
        placed: set[int] = set()
        by_num: dict[tuple[str, str], list[str]] = defaultdict(list)  # (kind, number) -> printed target ids
        for t in self.jp.targets.values():
            n = label_number(t.label)
            if n and targets[t.id]["status"] == "ok":
                by_num[(t.kind, n)].append(t.id)

        def place_span(un, u2x, al, s, e, text):
            return _place_xref(pdf, self.n2p, un, u2x, al, s, e, text, th)

        for u in self.jp.units:
            if u.index not in self.unit_align:
                for x in u.crossrefs:
                    self.report["crossrefs"].append({"unit": u.index, "xml_text": x.xml_text, "kind": x.kind,
                                                     "status": "unit-unaligned"})
                continue
            un, u2x, al = self.unit_align[u.index]
            spans: list[tuple[int, int]] = []
            for x in u.crossrefs:
                rec = {"unit": u.index, "xml_text": x.xml_text, "kind": x.kind, "rids": x.rids}
                core = place_span(un, u2x, al, x.start, x.end, x.xml_text)
                if core is None or placed & set(core[0]):
                    rec["status"] = "not-found" if core is None else "duplicate"
                    self.report["crossrefs"].append(rec)
                    continue
                fs, fe = self._full_span(u.text, x.start, x.end)
                spans.append((fs, fe))
                item = self._item(u, x.kind, x.rids, x.start, x.end, fs, fe, core, place_span, un, u2x, al,
                                  targets, "xml", _chars_text)
                placed.update(core[0])
                rec.update(status="ok", pdf_text=item["text"])
                self.report["crossrefs"].append(rec)
                out.append(item)
            # untagged mentions
            for m in MENTION.finditer(u.text):
                if u.context == "float" and m.start() <= 3:
                    continue  # a caption's own label ("Figure 2:")
                if any(m.start() < e and s < m.end() for s, e in spans) or any(
                        m.start() < x.end and x.start < m.end() for x in u.xrefs):
                    continue
                kind = _kind_of(m.group("word"))
                num = m.group("num").upper()
                if kind is None:
                    continue
                supp = num.startswith("S") and num[1:2].isdigit() or bool(SUPP_BEFORE.search(u.text[:m.start()]))
                tids = [] if supp else by_num.get((kind, re.sub(r"(?<=\d)[A-Z]$", "", num)), [])
                ks, ke = m.start("num"), m.end("num")
                core = place_span(un, u2x, al, ks, ke, u.text[ks:ke])
                if core is None or placed & set(core[0]):
                    continue
                fs, fe = self._full_span(u.text, m.start(), ke)
                item = self._item(u, kind, [], ks, ke, fs, fe, core, place_span, un, u2x, al, targets,
                                  "inferred", _chars_text, tids=tids)
                if not tids:
                    item["optional"] = True
                placed.update(core[0])
                out.append(item)
        out.sort(key=lambda c: (c["_unit"], c["_pos"]))
        return out

    @staticmethod
    def _full_span(text: str, s: int, e: int) -> tuple[int, int]:
        """Back over a label word ("Fig. " before a bare "2"), forward over panel letters and a
        closing bracket the label word opened."""
        if not re.search(r"[^\W\d_]{2,}", text[s:e]):
            m = LABEL_BEFORE.search(text[max(0, s - 40):s])
            if m:
                s = max(0, s - 40) + m.start()
        pm = PANEL_AFTER.match(text[e:e + 6]) if re.search(r"\d$", text[s:e]) else None
        if pm:
            e += pm.end()
        if text[s:e].count("(") > text[s:e].count(")") and text[e:e + 1] == ")":
            e += 1
        return s, e

    def _item(self, u, kind, rids, ks, ke, fs, fe, core, place_span, un, u2x, al, targets, source, chars_text,
              tids=None):
        pdf = self.pdf
        full = place_span(un, u2x, al, fs, fe, u.text[fs:fe])
        full_chars = full[0] if full is not None and set(core[0]) <= set(full[0]) else core[0]
        # the key: the number inside the core ("2" of "Figure 2")
        key_chars = core[0]
        core_text = "".join(pdf.chars[i] for i in core[0])
        km = list(KEY.finditer(core_text))
        if km and core_text.strip() != km[-1].group(0):
            k = km[-1]
            key_chars = core[0][k.start():k.end()]
        if tids is None:
            tids = [r for r in rids if r in targets]
        printed = [r for r in tids if targets[r]["status"] == "ok"]
        item = {
            "kind": kind, "text": chars_text(pdf, full_chars),
            "key": {"text": chars_text(pdf, key_chars), "regions": char_regions(pdf, key_chars, merge=False)},
            "regions": char_regions(pdf, full_chars, merge=False),
            "targets": printed, "source": source, "context": u.context,
            "_unit": u.index, "_pos": ks,
        }
        if not printed:
            item["optional"] = True  # the target is not printed, could not be placed, or does not exist
        if len(printed) < len(tids):
            item["targets_unplaced"] = [r for r in tids if r not in printed]
        return item


def summary(crossrefs: list[dict], targets: dict[str, dict], report: dict) -> dict:
    req = [c for c in crossrefs if not c.get("optional") and c["source"] == "xml"]
    n_xml = sum(1 for r in report["crossrefs"] if r["status"] != "duplicate")
    used = {t for c in crossrefs for t in c["targets"] + c.get("targets_unplaced", [])}
    used_printable = [t for t in used if targets.get(t, {}).get("kind") != "app"]
    return {
        "crossrefs": n_xml,
        "crossrefs_found": round(len([c for c in crossrefs if c["source"] == "xml"]) / n_xml, 4) if n_xml else None,
        "crossrefs_required": len(req),
        "crossrefs_inferred": sum(1 for c in crossrefs if c["source"] == "inferred" and not c.get("optional")),
        "crossref_targets": len(used_printable),
        "crossref_targets_found": (round(sum(targets[t]["status"] == "ok" for t in used_printable)
                                         / len(used_printable), 4) if used_printable else None),
        "float_zones": dict(Counter(v.get("zone") for v in targets.values() if v.get("zone"))),
    }
