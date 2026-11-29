"""hover (the PDF reader extension) through its `scripts/extract.ts` (bun + PDFium wasm).

The hover checkout is taken from ``HOVER_DIR`` (default ``~/hover``). The adapter version
is extract.ts's own version plus hover's commit, so a result maps to a hover state.
"""

from __future__ import annotations

import json
import os
import subprocess
from functools import lru_cache
from pathlib import Path

NAME = "hover"


def hover_dir() -> Path:
    return Path(os.environ.get("HOVER_DIR", Path.home() / "hover")).expanduser()


@lru_cache(maxsize=1)
def _commit() -> str:
    try:
        out = subprocess.run(["git", "-C", str(hover_dir()), "describe", "--always", "--dirty"],
                             capture_output=True, text=True, check=True)
        return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def predict(pdf_path: Path, paper_id: str) -> dict:
    proc = subprocess.run(["bun", "scripts/extract.ts", str(pdf_path), "--id", paper_id],
                          cwd=hover_dir(), capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise RuntimeError(f"extract.ts failed: {proc.stderr.strip()[-500:]}")
    pred = json.loads(proc.stdout)
    pred["adapter"]["version"] = f"{pred['adapter'].get('version', '?')}+{_commit()}"
    return pred
