"""PDF character indices → line boxes → region boxes."""

from __future__ import annotations

from dataclasses import dataclass

from .pdfchars import Box, PdfText


@dataclass
class Line:
    id: int
    page: int
    box: Box
    start: int  # first char index
    end: int  # last char index + 1

    @property
    def h(self) -> float:
        return self.box[3] - self.box[1]


def visible(pdf: PdfText, i: int) -> bool:
    b = pdf.box[i]
    return not pdf.generated[i] and not pdf.chars[i].isspace() and b[2] > b[0]


def build_lines(pdf: PdfText) -> dict[int, Line]:
    lines: dict[int, Line] = {}
    for i in range(len(pdf)):
        if not visible(pdf, i):
            continue
        lid = pdf.line[i]
        b = pdf.box[i]
        ln = lines.get(lid)
        if ln is None:
            lines[lid] = Line(lid, pdf.page[i], b, i, i + 1)
        else:
            x0, y0, x1, y1 = ln.box
            ln.box = (min(x0, b[0]), min(y0, b[1]), max(x1, b[2]), max(y1, b[3]))
            ln.end = i + 1
    return lines


def union(a: Box, b: Box) -> Box:
    return (min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def char_regions(pdf: PdfText, indices, merge: bool = True) -> list[dict]:
    """Boxes covering the visible chars at ``indices``: one per line, then lines that
    stack vertically in the same column are merged."""
    per_line: dict[int, tuple[int, Box]] = {}
    order: list[int] = []
    for i in indices:
        if not visible(pdf, i):
            continue
        lid = pdf.line[i]
        if lid in per_line:
            p, b = per_line[lid]
            per_line[lid] = (p, union(b, pdf.box[i]))
        else:
            per_line[lid] = (pdf.page[i], pdf.box[i])
            order.append(lid)
    boxes = [per_line[lid] for lid in order]
    if merge:
        boxes = _merge_stacked(boxes)
    return [{"page": p, "box": [round(v, 2) for v in b]} for p, b in boxes]


def _merge_stacked(boxes: list[tuple[int, Box]]) -> list[tuple[int, Box]]:
    out: list[tuple[int, Box]] = []
    for p, b in boxes:
        if out:
            q, a = out[-1]
            h = min(a[3] - a[1], b[3] - b[1])
            # the previous region's last line is approximated by its bottom strip
            gap = b[1] - a[3]
            overlap = min(a[2], b[2]) - max(a[0], b[0])
            narrower = min(a[2] - a[0], b[2] - b[0])
            if q == p and -0.5 * h <= gap <= 0.9 * h and narrower > 0 and overlap >= 0.5 * narrower:
                out[-1] = (p, union(a, b))
                continue
        out.append((p, b))
    return out
