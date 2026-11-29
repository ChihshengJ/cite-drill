"""Where things live: the repository, the download cache, and run outputs."""

from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / "manifest" / "papers.jsonl"
GOLD_DIR = REPO / "gold"
SCHEMA_DIR = REPO / "schema"
RUNS_DIR = REPO / "runs"
ANN_DIR = REPO / "annotations"  # human annotations from `cite-drill review` (committed)


def cache_dir() -> Path:
    """Download cache. Override with CITE_DRILL_CACHE."""
    env = os.environ.get("CITE_DRILL_CACHE")
    return Path(env) if env else Path.home() / ".cache" / "cite-drill"


def paper_cache(paper_id: str) -> Path:
    return cache_dir() / "papers" / paper_id
