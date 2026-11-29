"""The PDF's own outline (bookmarks): read it, or write a copy of the PDF without it.

Bookmarks are not outline gold (decided 2026-11-29): against the JATS headings they find
84% of them, their levels are usually shifted by an article-title root, 40% point at a
page without a position, and Word exports carry "_Hlk…" entries that point nowhere. They
serve as the ``native_outline`` baseline, and T5 is scored on a copy of the PDF with the
bookmarks removed, so that an extractor that reads them (hover does) is tested on its own
heading detection.
"""

from __future__ import annotations

import ctypes
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

from ..align.pdfchars import _transform


def _dest_location(doc, dest, transforms) -> tuple[int, float | None] | None:
    """(page, y) of a destination; y is None when the destination gives no position."""
    pno = raw.FPDFDest_GetDestPageIndex(doc.raw, dest)
    if pno < 0 or pno >= len(transforms):
        return None
    has_x, has_y, has_z = raw.FPDF_BOOL(), raw.FPDF_BOOL(), raw.FPDF_BOOL()
    x, y, z = raw.FS_FLOAT(), raw.FS_FLOAT(), raw.FS_FLOAT()
    ok = raw.FPDFDest_GetLocationInPage(dest, ctypes.byref(has_x), ctypes.byref(has_y), ctypes.byref(has_z),
                                        ctypes.byref(x), ctypes.byref(y), ctypes.byref(z))
    if not ok or not has_y.value:
        return pno, None
    tf, _h = transforms[pno]
    return pno, round(tf(x.value if has_x.value else 0.0, y.value)[1], 2)


def read(pdf_path: Path) -> list[dict]:
    """Every bookmark in tree order: ``{"title", "level", "page", "y"}``. ``level`` is 1-based
    nesting depth; ``page`` is None when the bookmark points nowhere, ``y`` (top-left
    origin, PDF points) is None when its destination gives no position."""
    doc = pdfium.PdfDocument(str(pdf_path))
    try:
        transforms = []
        for i in range(len(doc)):
            p = doc[i]
            c = p.get_cropbox()
            transforms.append((_transform(p.get_rotation() % 360, c), c[3] - c[1]))
            p.close()
        out = []
        for bm in doc.get_toc(max_depth=12):
            dest = raw.FPDFBookmark_GetDest(doc.raw, bm.raw)
            if not dest:
                action = raw.FPDFBookmark_GetAction(bm.raw)
                if action and raw.FPDFAction_GetType(action) == raw.PDFACTION_GOTO:
                    dest = raw.FPDFAction_GetDest(doc.raw, action)
            loc = _dest_location(doc, dest, transforms) if dest else None
            out.append({"title": (bm.get_title() or "").strip(), "level": bm.level + 1,
                        "page": loc[0] if loc else None, "y": loc[1] if loc else None})
        return out
    finally:
        doc.close()


def has_bookmarks(pdf_path: Path) -> bool:
    """At least one bookmark that points at a page."""
    return any(b["page"] is not None for b in read(pdf_path))


def as_outline(items: list[dict]) -> list[dict]:
    """Bookmarks as a predicted outline: entries that point nowhere are dropped, and a single
    top-level entry (the article title) is removed with its children moved up a level, as PDF
    readers do."""
    items = [b for b in items if b["page"] is not None and b["title"]]
    tops = [b for b in items if b["level"] == 1]
    if len(tops) == 1 and len(items) > 1 and items[0] is tops[0]:
        items = [{**b, "level": b["level"] - 1} for b in items[1:]]
    return [{k: v for k, v in b.items() if v is not None} for b in items]


def strip(pdf_path: Path, out_path: Path) -> Path:
    """Write a copy of the PDF without its outline (and without the viewer preference that opens
    the outline pane). Everything else, link annotations and named destinations included, is
    kept as it is."""
    import pikepdf

    with pikepdf.open(pdf_path) as pdf:
        root = pdf.Root
        if "/Outlines" in root:
            del root["/Outlines"]
        if root.get("/PageMode") == pikepdf.Name.UseOutlines:
            del root["/PageMode"]
        out_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = out_path.with_suffix(".tmp")
        pdf.save(tmp)
    tmp.replace(out_path)
    return out_path
