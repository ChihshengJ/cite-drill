"""`cite-drill run`, `score` and `compare`.

    run      adapter → runs/pred/<adapter>/<id>.json (validated against prediction.schema.json)
    score    predictions + gold → results/<adapter>.json (per paper and per group)
    compare  two results files → change per group, and the papers that got worse, worst first
"""

from __future__ import annotations

import hashlib
import importlib
import json
import sys
from pathlib import Path

from . import __version__, manifest
from .fetch import cached
from .paths import GOLD_DIR, REPO, RUNS_DIR
from .schema import check
from .sources import bookmarks
from .score import aggregate, score_paper, summarise

ADAPTERS = {"native_links": "cite_drill.adapters.native_links", "native_outline": "cite_drill.adapters.native_outline",
            "hover": "cite_drill.adapters.hover"}
RESULTS_DIR = REPO / "results"
# the numbers a regression is judged on: (task, path into the summary)
HEADLINE = [
    ("T1 refs F1", ("t1", "f1")),
    ("T3 cites F1", ("t3", "f1")),
    ("T4 identity", ("t4", "explicit", "identity_e2e")),
    ("T4 landing", ("t4", "explicit", "landing_e2e")),
    ("T5 outline F1", ("t5", "f1")),
    ("T6 xrefs F1", ("t6", "f1")),
    ("T6 landing", ("t6", "landing_e2e")),
]


def pred_dir(adapter: str) -> Path:
    return RUNS_DIR / "pred" / adapter


def gold_ids(ids: list[str] | None, tag: str | None = None, split: str | None = None) -> list[str]:
    have = {p.stem for p in GOLD_DIR.glob("*.json")}
    entries = manifest.select(manifest.load(), ids)
    return [e["id"] for e in entries if e["id"] in have and (tag is None or tag in e.get("tags", []))
            and (split is None or manifest.split_of(e) == split)]


def _split_name(tag: str | None, split: str | None) -> str:
    return "/".join([split or "all"] + ([f"tag:{tag}"] if tag else []))


def _without_bookmarks(pdf: Path) -> Path:
    """The cached copy of ``pdf`` with its bookmarks removed (made on first use)."""
    bare = pdf.with_name(pdf.stem + ".nobookmarks.pdf")
    if not bare.exists() or bare.stat().st_mtime < pdf.stat().st_mtime:
        bookmarks.strip(pdf, bare)
    return bare


def _predict(mod, pdf: Path, pid: str) -> dict:
    """The adapter's prediction. T5 tests heading detection, so unless the adapter is the
    bookmark baseline, its outline comes from a second run on the PDF without bookmarks
    (decided 2026-11-29); every other task uses the original PDF."""
    pred = mod.predict(pdf, pid)
    if "outline" in pred and not getattr(mod, "READS_BOOKMARKS", False):
        if bookmarks.has_bookmarks(pdf):
            pred["outline"] = mod.predict(_without_bookmarks(pdf), pid).get("outline", [])
        pred["adapter"].setdefault("config", {})["outline_pdf"] = "bookmarks removed"
    return pred


def run(adapter: str, ids: list[str] | None, tag: str | None = None, split: str | None = None) -> int:
    mod = importlib.import_module(ADAPTERS[adapter])
    out = pred_dir(adapter)
    out.mkdir(parents=True, exist_ok=True)
    by_id = {e["id"]: e for e in manifest.load()}
    failed = 0
    for pid in gold_ids(ids, tag, split):
        try:
            pred = _predict(mod, cached(by_id[pid]).pdf, pid)
            check(pred, "prediction")
        except Exception as e:  # one broken paper must not stop the run
            print(f"FAIL {pid}: {type(e).__name__}: {str(e)[:300]}", file=sys.stderr)
            failed += 1
            continue
        (out / f"{pid}.json").write_text(json.dumps(pred, ensure_ascii=False, indent=1))
        n = {k: len(pred[k]) for k in ("references", "citations", "outline", "crossrefs") if k in pred}
        print(f"ok   {pid}  " + "  ".join(f"{k} {v}" for k, v in n.items()))
    return 1 if failed else 0


def _gold_digest(ids: list[str]) -> str:
    h = hashlib.sha256()
    for pid in sorted(ids):
        h.update((GOLD_DIR / f"{pid}.json").read_bytes())
    return h.hexdigest()[:16]


def _groups(ids: list[str], golds: dict[str, dict]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {"all": list(ids)}
    by_id = {e["id"]: e for e in manifest.load()}
    for pid in ids:
        e, g = by_id[pid], golds[pid]
        keys = ([f"split:{manifest.split_of(e)}"] + [f"tag:{t}" for t in e.get("tags", [])]
                + [f"lang:{e.get('lang')}"])
        if g["tags"].get("style"):
            keys.append(f"style:{g['tags']['style']}")
        for k in keys:
            groups.setdefault(k, []).append(pid)
    return groups


def score(adapter: str, ids: list[str] | None, out: Path | None, tag: str | None = None,
          split: str | None = None) -> dict:
    papers, golds, missing = [], {}, []
    for pid in gold_ids(ids, tag, split):
        pp = pred_dir(adapter) / f"{pid}.json"
        if not pp.exists():
            missing.append(pid)
            continue
        golds[pid] = json.loads((GOLD_DIR / f"{pid}.json").read_text())
        pred = json.loads(pp.read_text())
        papers.append({**score_paper(golds[pid], pred), "adapter_version": pred["adapter"].get("version")})
    if missing:
        print(f"no prediction for {len(missing)} paper(s): {', '.join(missing)}", file=sys.stderr)
    ids_scored = [p["id"] for p in papers]
    versions = sorted({p.pop("adapter_version") or "?" for p in papers})
    result = {
        "dataset": f"cite-drill@{__version__}",
        "gold_digest": _gold_digest(ids_scored),
        "split": _split_name(tag, split),
        "adapter": {"name": adapter, "version": ", ".join(versions)},
        "groups": aggregate(papers, _groups(ids_scored, golds)),
        "papers": [{"id": p["id"], "summary": summarise({k: v for k, v in p.items() if k not in ("id", "errors")}),
                    "counts": {k: v for k, v in p.items() if k not in ("id", "errors")},
                    "errors": p.get("errors", {})} for p in papers],
    }
    if out:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    return result


def _get(d, path):
    for k in path:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def _fmt(v) -> str:
    return "   –  " if v is None else f"{v:6.3f}"


def print_result(result: dict) -> None:
    print(f"{result['adapter']['name']}@{result['adapter']['version']} on {result['dataset']} "
          f"(gold {result['gold_digest']}) / {result['split']}")
    cols = [h for h, path in HEADLINE if _get(result["groups"]["all"], path) is not None]
    paths = dict(HEADLINE)
    print(f"{'group':<28}{'papers':>7}  " + "  ".join(f"{c:>13}" for c in cols))
    for name, g in result["groups"].items():
        print(f"{name:<28}{g['papers']:>7}  " + "  ".join(f"{_fmt(_get(g, paths[c])):>13}" for c in cols))


def compare(a_path: Path, b_path: Path, limit: int = 15) -> int:
    a, b = json.loads(a_path.read_text()), json.loads(b_path.read_text())
    print(f"A: {a['adapter']['name']}@{a['adapter']['version']}  B: {b['adapter']['name']}@{b['adapter']['version']}")
    if a["gold_digest"] != b["gold_digest"]:
        print("warning: the two results were scored on different gold data")
    cols = [h for h, path in HEADLINE
            if _get(a["groups"].get("all", {}), path) is not None or _get(b["groups"].get("all", {}), path) is not None]
    paths = dict(HEADLINE)
    print(f"{'group':<28}" + "".join(f"{c:>22}" for c in cols))
    for name in sorted(set(a["groups"]) | set(b["groups"]), key=lambda n: (n != "all", n)):
        ga, gb = a["groups"].get(name, {}), b["groups"].get(name, {})
        cells = []
        for c in cols:
            va, vb = _get(ga, paths[c]), _get(gb, paths[c])
            d = "" if va is None or vb is None else f" ({vb - va:+.3f})"
            cells.append(f"{_fmt(vb).strip():>8}{d:>10}")
        print(f"{name:<28}" + "".join(f"{x:>22}" for x in cells))
    pa = {p["id"]: p["summary"] for p in a["papers"]}
    worse = []
    for p in b["papers"]:
        if p["id"] not in pa:
            continue
        deltas = {c: (_get(p["summary"], paths[c]) or 0) - (_get(pa[p["id"]], paths[c]) or 0) for c in cols}
        drop = sum(min(0.0, d) for d in deltas.values())
        if drop < -1e-9:
            worse.append((drop, p["id"], deltas))
    if worse:
        print(f"\npapers that got worse ({len(worse)}), worst first:")
        for _drop, pid, deltas in sorted(worse)[:limit]:
            print(f"  {pid:<40} " + "  ".join(f"{c} {d:+.3f}" for c, d in deltas.items() if d < 0))
    else:
        print("\nno paper got worse")
    return 0
