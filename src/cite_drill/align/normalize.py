"""Normalisation shared by both sides of the alignment.

Both the XML text and the PDF character stream are reduced to a stream of
case-folded alphanumerics with diacritics removed (NFKD, combining marks dropped),
keeping for every output character the index of the source character it came from.
Dropping whitespace and punctuation makes line-end hyphenation, soft hyphens
(pdfium reports them as U+FFFE), ligatures, full-width forms, spacing differences
and punctuation changes between the XML and the typeset page irrelevant.

Cyrillic is transliterated to Latin (the scheme Russian journals use for their
transliterated reference lists: х→kh, ц→ts, ж→zh, я→ya, ю→yu, ы→y, й→i, ь and ъ
dropped). Russian XML often gives a reference only in transliteration while the PDF
prints it in Cyrillic; on Cyrillic text on both sides the mapping changes nothing.
"""

from __future__ import annotations

import unicodedata
from functools import lru_cache


# after NFKD and case folding: й → и, ё → е, ї → і
TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ж": "zh", "з": "z", "и": "i",
    "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t",
    "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y",
    "ь": "", "э": "e", "ю": "yu", "я": "ya", "і": "i", "є": "ie", "ґ": "g", "ў": "u", "ј": "j",
}


@lru_cache(maxsize=None)
def fold(ch: str) -> str:
    out = []
    for c in unicodedata.normalize("NFKD", ch):
        if unicodedata.combining(c):
            continue
        for d in c.casefold():
            if d in TRANSLIT:
                out.append(TRANSLIT[d])
            elif d.isalnum():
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
