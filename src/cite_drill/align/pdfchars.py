"""Characters and their boxes from a PDF, via pypdfium2 (the engine hover uses).

Coordinates follow the gold schema: 0-based page index, PDF points, origin at the
top left of the page's CropBox as displayed (``/Rotate`` applied), boxes as
``[x0, y0, x1, y1]`` with y growing downwards.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

Box = tuple[float, float, float, float]


@dataclass
class PdfText:
    chars: list[str] = field(default_factory=list)  # one entry per pdfium char index (global)
    page: list[int] = field(default_factory=list)
    box: list[Box] = field(default_factory=list)
    generated: bytearray = field(default_factory=bytearray)  # spaces/newlines pdfium inserted
    map_error: bytearray = field(default_factory=bytearray)  # glyph with no Unicode mapping
    line: list[int] = field(default_factory=list)  # visual line id per char
    pages: list[tuple[float, float]] = field(default_factory=list)  # (w, h) as displayed
    page_start: list[int] = field(default_factory=list)
    n_link_annots: int = 0
    n_internal_links: int = 0  # links that jump within the document (not URLs or DOIs)

    def __len__(self) -> int:
        return len(self.chars)

    def text(self, start: int, end: int) -> str:
        return "".join(self.chars[start:end])


def _transform(rot: int, crop: tuple[float, float, float, float]):
    cl, cb, cr, ct = crop
    if rot == 90:
        return lambda x, y: (y - cb, x - cl)
    if rot == 180:
        return lambda x, y: (cr - x, y - cb)
    if rot == 270:
        return lambda x, y: (ct - y, cr - x)
    return lambda x, y: (x - cl, ct - y)


def load(path: Path) -> PdfText:
    doc = pdfium.PdfDocument(str(path))
    out = PdfText()
    rect = raw.FS_RECTF()
    line_id = -1
    try:
        for pno in range(len(doc)):
            page = doc[pno]
            rot = page.get_rotation() % 360
            crop = page.get_cropbox()
            cw, ch = crop[2] - crop[0], crop[3] - crop[1]
            out.pages.append((ch, cw) if rot in (90, 270) else (cw, ch))
            out.page_start.append(len(out.chars))
            n_all, n_internal = _count_links(doc, page)
            out.n_link_annots += n_all
            out.n_internal_links += n_internal
            tf = _transform(rot, crop)
            tp = page.get_textpage()
            n = tp.count_chars()
            line_id += 1
            prev: Box | None = None
            for i in range(n):
                cp = raw.FPDFText_GetUnicode(tp.raw, i)
                c = chr(cp) if cp else "�"
                gen = raw.FPDFText_IsGenerated(tp.raw, i) == 1
                err = raw.FPDFText_HasUnicodeMapError(tp.raw, i) == 1
                if raw.FPDFText_GetLooseCharBox(tp.raw, i, rect):
                    x0, y0 = tf(rect.left, rect.top)
                    x1, y1 = tf(rect.right, rect.bottom)
                    b: Box = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
                else:
                    b = (0.0, 0.0, 0.0, 0.0)
                if c in "\r\n":
                    if c == "\n":
                        line_id += 1
                    prev = None
                elif not c.isspace() and b[2] > b[0]:
                    if prev is not None and _breaks_line(prev, b):
                        line_id += 1
                    prev = b
                out.chars.append(c)
                out.page.append(pno)
                out.box.append(b)
                out.generated.append(gen)
                out.map_error.append(err)
                out.line.append(line_id)
            tp.close()
            page.close()
    finally:
        doc.close()
    return out


def _breaks_line(prev: Box, cur: Box) -> bool:
    """pdfium sometimes joins visually separate lines (e.g. side-by-side columns)."""
    h = max(prev[3] - prev[1], cur[3] - cur[1], 1.0)
    py, cy = (prev[1] + prev[3]) / 2, (cur[1] + cur[3]) / 2
    if abs(cy - py) > 0.7 * h:
        return True
    if cur[0] < prev[0] - 2 * h:  # jumped back to the left on the same baseline
        return True
    if cur[0] - prev[2] > 4 * h:  # wide horizontal gap: next column
        return True
    return False


def _count_links(doc, page) -> tuple[int, int]:
    """(link annotations, of which internal): an internal link has a destination in this
    document or a GoTo action; URI links (web addresses, DOIs) are not internal."""
    n = internal = 0
    for i in range(raw.FPDFPage_GetAnnotCount(page.raw)):
        a = raw.FPDFPage_GetAnnot(page.raw, i)
        if a:
            if raw.FPDFAnnot_GetSubtype(a) == raw.FPDF_ANNOT_LINK:
                n += 1
                link = raw.FPDFAnnot_GetLink(a)
                if link:
                    action = raw.FPDFLink_GetAction(link)
                    if raw.FPDFLink_GetDest(doc.raw, link) or (
                            action and raw.FPDFAction_GetType(action) == raw.PDFACTION_GOTO):
                        internal += 1
            raw.FPDFPage_CloseAnnot(a)
    return n, internal
