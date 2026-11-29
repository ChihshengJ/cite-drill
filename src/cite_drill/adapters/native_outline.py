"""Baseline: the PDF's own bookmarks as the outline, nothing else.

Shows how much of T5 a PDF solves for free. The runner normally scores T5 on a copy of the
PDF without bookmarks; this adapter is the exception (``READS_BOOKMARKS``), so it sees them.
"""

from __future__ import annotations

from pathlib import Path

from ..sources import bookmarks

NAME = "native_outline"
VERSION = "0.1"
READS_BOOKMARKS = True


def predict(pdf_path: Path, paper_id: str) -> dict:
    return {"schema": "cite-drill/prediction@0.2", "id": paper_id,
            "adapter": {"name": NAME, "version": VERSION},
            "outline": bookmarks.as_outline(bookmarks.read(pdf_path))}
