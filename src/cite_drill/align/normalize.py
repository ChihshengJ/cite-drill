"""Normalisation shared by both sides of the alignment.

Both the XML text and the PDF character stream are reduced to a stream of
case-folded alphanumerics with diacritics removed (NFKD, combining marks dropped),
keeping for every output character the index of the source character it came from.
Dropping whitespace and punctuation makes line-end hyphenation, soft hyphens
(pdfium reports them as U+FFFE), ligatures, full-width forms, spacing differences
and punctuation changes between the XML and the typeset page irrelevant.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache


@lru_cache(maxsize=None)
def fold(ch: str) -> str:
    out = []
    for c in unicodedata.normalize("NFKD", ch):
        if unicodedata.combining(c):
            continue
        for d in c.casefold():
            if d.isalnum():
                out.append(d)
    return "".join(out)


def normalize(chars) -> tuple[str, list[int]]:
    """Fold an iterable of characters; returns (normalised string, source index per char)."""
    out: list[str] = []
    idx: list[int] = []
    for i, ch in enumerate(chars):
        f = fold(ch)
        if f:
            out.append(f)
            idx.extend([i] * len(f))
    return "".join(out), idx


def norm(s: str) -> str:
    return "".join(fold(c) for c in s)
