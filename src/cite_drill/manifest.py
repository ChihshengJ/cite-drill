"""manifest/papers.jsonl: one JSON object per paper."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .paths import MANIFEST

Entry = dict[str, Any]


def load(path: Path = MANIFEST) -> list[Entry]:
    entries = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as e:
            raise ValueError(f"{path}:{n}: {e}") from e
    ids = [e["id"] for e in entries]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate ids in manifest: {sorted(dupes)}")
    return entries


def save(entries: list[Entry], path: Path = MANIFEST) -> None:
    text = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries)
    path.write_text(text, encoding="utf-8")


def select(entries: list[Entry], ids: list[str] | None) -> list[Entry]:
    if not ids:
        return entries
    by_id = {e["id"]: e for e in entries}
    missing = [i for i in ids if i not in by_id]
    if missing:
        raise KeyError(f"not in manifest: {missing}")
    return [by_id[i] for i in ids]
