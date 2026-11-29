"""Baseline: the PDF's own internal link annotations, nothing else.

Every internal link whose anchor text looks like a citation marker (a number or range, or
something holding a year) becomes a predicted citation with a ``landing`` (where the link
jumps). Links on "Fig. 2", "Table 1", "Eq. (3)", "Section 4" or "Appendix A" (in the anchor
or just before it) become cross-references instead. There is no reference list, so T1, T2,
T5 and T4-identity are not scored; T3, T4-landing and T6 show how much of a hyperref paper
is solved for free.
"""

from __future__ import annotations

import ctypes
import re
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from ..align.pdfchars import _transform
from ..align.xrefs import WORDS

NAME = "native_links"
VERSION = "0.2"
KIND_WORD = [(k, re.compile(rf"(?<!\w)(?:{w})(?!\w)", re.I)) for k, w in WORDS.items()]


def _crossref_kind(text: str, before: str) -> str | None:
    """The kind named in the anchor text, else in the words just before it."""
    for s in (text, before[-25:]):
        hits = [(m.start(), k) for k, rx in KIND_WORD for m in rx.finditer(s)]
        if hits:
            return max(hits)[1] if s is before[-25:] else min(hits)[1]
    return None

CITE_LIKE = re.compile(r"^\W*\d{1,4}(\s*[–—-]\s*\d{1,4})?\W*$|(1[5-9]\d\d|20\d\d)[a-z]?|n\.\s?d\.")
# the words just before a linked number: "Fig. 1", "Supplementary Table 2", "Eq. (3)"
NOT_CITE_BEFORE = re.compile(r"(fig|figs|figure|figures|table|tables|tab|eq|eqs|equation|section|sec|note|notes|"
                             r"data|movie|appendix|box|step|panel)s?\.?\s*[(\[]?\s*([a-z]\s*)?[,–-]?\s*$", re.I)
NOT_CITE = re.compile(r"^\W*(fig|figure|table|tab|eq|equation|section|sec|supp|appendix|box|chapter)\b", re.I)


def _dest_location(doc, dest, transforms):
    pno = raw.FPDFDest_GetDestPageIndex(doc.raw, dest)
    if pno < 0 or pno >= len(transforms):
        return None
    has_x, has_y, has_z = raw.FPDF_BOOL(), raw.FPDF_BOOL(), raw.FPDF_BOOL()
    x, y, z = raw.FS_FLOAT(), raw.FS_FLOAT(), raw.FS_FLOAT()
    ok = raw.FPDFDest_GetLocationInPage(dest, ctypes.byref(has_x), ctypes.byref(has_y), ctypes.byref(has_z),
                                        ctypes.byref(x), ctypes.byref(y), ctypes.byref(z))
    tf, h = transforms[pno]
    if not ok or not has_y.value:
        return {"page": pno, "x": None, "y": 0.0}
    px, py = tf(x.value if has_x.value else 0.0, y.value)
    return {"page": pno, "x": round(px, 2) if has_x.value else None, "y": round(py, 2)}


def predict(pdf_path: Path, paper_id: str) -> dict:
    doc = pdfium.PdfDocument(str(pdf_path))
    citations, crossrefs = [], []
    try:
        transforms = []
        for pno in range(len(doc)):
            page = doc[pno]
            crop = page.get_cropbox()
            transforms.append((_transform(page.get_rotation() % 360, crop), crop[3] - crop[1]))
            page.close()
        rect = raw.FS_RECTF()
        for pno in range(len(doc)):
            page = doc[pno]
            tp = page.get_textpage()
            tf = transforms[pno][0]
            pos = ctypes.c_int(0)
            link = raw.FPDF_LINK()
            prev_key = None
            while raw.FPDFLink_Enumerate(page.raw, ctypes.byref(pos), ctypes.byref(link)):
                dest = raw.FPDFLink_GetDest(doc.raw, link)
                if not dest:
                    action = raw.FPDFLink_GetAction(link)
                    if not action or raw.FPDFAction_GetType(action) != raw.PDFACTION_GOTO:
                        prev_key = None
                        continue
                    dest = raw.FPDFAction_GetDest(doc.raw, action)
                if not dest or not raw.FPDFLink_GetAnnotRect(link, ctypes.byref(rect)):
                    prev_key = None
                    continue
                landing = _dest_location(doc, dest, transforms)
                if landing is None:
                    prev_key = None
                    continue
                text = tp.get_text_bounded(rect.left, rect.bottom, rect.right, rect.top).strip()
                x0, y0 = tf(rect.left, rect.top)
                x1, y1 = tf(rect.right, rect.bottom)
                box = [round(min(x0, x1), 2), round(min(y0, y1), 2), round(max(x0, x1), 2), round(max(y0, y1), 2)]
                before = tp.get_text_bounded(rect.left - 60, rect.bottom, rect.left, rect.top)
                if text and (NOT_CITE.match(text) or NOT_CITE_BEFORE.search(before)):
                    kind = _crossref_kind(text, before)
                    if kind:
                        crossrefs.append({"id": f"x{len(crossrefs) + 1}", "text": text, "kind": kind,
                                          "regions": [{"page": pno, "box": box}], "landing": landing})
                    prev_key = None
                    continue
                if landing["page"] < pno:  # back-links (e.g. from the reference list)
                    prev_key = None
                    continue
                key = (landing["page"], landing["x"], landing["y"])
                last = citations[-1] if citations else None
                open_marker = last is not None and (
                    last["text"].count("(") > last["text"].count(")") or last["text"].count("[") > last["text"].count("]")
                    or last["text"].rstrip().endswith(("-", "–", ",")))
                if key == prev_key and open_marker and last["regions"][-1]["box"][3] <= box[1] + 2:
                    # one marker broken over two lines comes as two links to the same place
                    citations[-1]["regions"].append({"page": pno, "box": box})
                    citations[-1]["text"] += " " + text
                    continue
                prev_key = key
                if not text or not CITE_LIKE.search(text):
                    prev_key = None
                    continue
                citations.append({"id": f"c{len(citations) + 1}", "text": text,
                                  "regions": [{"page": pno, "box": box}], "landing": landing})
            tp.close()
            page.close()
    finally:
        doc.close()
    return {"schema": "cite-drill/prediction@0.2", "id": paper_id,
            "adapter": {"name": NAME, "version": VERSION}, "citations": citations, "crossrefs": crossrefs}
