"""`cite-drill …` command line."""

from __future__ import annotations

import argparse
from pathlib import Path
import json
import sys

from . import manifest
from .paths import ANN_DIR, GOLD_DIR, RUNS_DIR


def cmd_fetch(args) -> int:
    from .fetch import FetchError, fetch

    entries = manifest.load()
    chosen = manifest.select(entries, args.ids)
    failed = 0
    for e in chosen:
        try:
            files = fetch(e, force=args.force)
        except FetchError as err:
            print(f"FAIL {e['id']}: {err}", file=sys.stderr)
            failed += 1
            continue
        e["sha256"] = {k: (e.get("sha256") or {}).get(k) or v for k, v in files.sha256.items()}
        print(f"ok   {e['id']}  pdf {files.sha256['pdf'][:12]}  xml {files.sha256['xml'][:12]}")
    if args.record:
        manifest.save(entries)
    return 1 if failed else 0


def cmd_align(args) -> int:
    from .align.build import Thresholds, align_paper
    from .fetch import cached
    from .schema import check

    out_dir = RUNS_DIR / "align"
    out_dir.mkdir(parents=True, exist_ok=True)
    GOLD_DIR.mkdir(exist_ok=True)
    rows = []
    for e in manifest.select(manifest.load(), args.ids):
        files = cached(e)
        gold, report = align_paper(e["id"], files.xml, files.pdf, entry=e,
                                   th=Thresholds(unicode_scope=args.unicode_scope))
        gold["provenance"]["sha256"] = files.sha256
        ann_path = ANN_DIR / f"{e['id']}.json"
        if ann_path.exists():
            from .patch import apply
            gold, report["annotations"] = apply(gold, json.loads(ann_path.read_text())["annotations"])
        check(gold, "gold")
        (out_dir / f"{e['id']}.gold.json").write_text(json.dumps(gold, ensure_ascii=False, indent=1))
        (out_dir / f"{e['id']}.report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
        gold_path = GOLD_DIR / f"{e['id']}.json"
        if report["passed"] and args.write_gold:
            gold_path.write_text(json.dumps(gold, ensure_ascii=False, indent=1) + "\n")
        elif gold_path.exists() and args.write_gold:
            gold_path.unlink()
        rows.append(report)
        _print_row(report)
    _summary(rows)
    return 0


def _print_row(r: dict) -> None:
    m, c = r["metrics"], r["checks"]
    mark = lambda k: "" if c[k] else "✗"  # noqa: E731
    lab = "-" if m["labels_ok"] is None else f"{m['labels_ok']:.2f}"
    print(f"{'PASS' if r['passed'] else 'FAIL'} {r['id']:<36} refs {m['refs_aligned']:.3f}{mark('refs_aligned'):<2}"
          f"({m['refs']:>3})  xrefs {m['xrefs_found']:.3f}{mark('xrefs_found'):<2}({m['xrefs']:>3})  "
          f"labels {lab}{mark('labels_ok'):<2} heads {m['headings_found']:.2f}{mark('headings_found'):<1}/"
          f"{m['headings_in_order']:.2f}{mark('headings_in_order'):<2} untagged {m['untagged_share']:.3f}{mark('untagged'):<2}"
          f"unicode {m['unicode_map_errors'] + m['bad_glyphs']}{mark('unicode')}"
          + (f"  off-page {m['offpage_chars']}✗" if not c.get("on_page", True) else ""))
    if r.get("annotations"):
        counts: dict[str, int] = {}
        for a in r["annotations"]:
            counts[a["status"]] = counts.get(a["status"], 0) + 1
        print("     annotations: " + ", ".join(f"{v} {k}" for k, v in sorted(counts.items())))
        for a in r["annotations"]:
            if a["status"] in ("open", "conflict", "stale"):
                print(f"       {a['id']} {a['status']}: {a.get('why', '')}")


def _summary(rows: list[dict]) -> None:
    n = len(rows)
    print(f"\n{sum(r['passed'] for r in rows)}/{n} papers pass the quality filter")


def cmd_review(args) -> int:
    from .review import serve

    serve(args.port)
    return 0


def cmd_run(args) -> int:
    from .runner import run

    return run(args.adapter, args.ids, args.tag, args.split)


def cmd_score(args) -> int:
    from .runner import RESULTS_DIR, print_result, score

    out = Path(args.out) if args.out else (RESULTS_DIR / f"{args.adapter}.json" if args.save else None)
    print_result(score(args.adapter, args.ids, out, args.tag, args.split))
    if out:
        print(f"\nwrote {out}")
    return 0


def cmd_compare(args) -> int:
    from .runner import compare

    return compare(Path(args.a), Path(args.b))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="cite-drill")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch", help="download source XML and PDF into the cache")
    f.add_argument("ids", nargs="*")
    f.add_argument("--force", action="store_true", help="download again even if cached")
    f.add_argument("--record", action="store_true", help="write missing sha256 values into the manifest")
    f.set_defaults(fn=cmd_fetch)
    a = sub.add_parser("align", help="align JATS to the PDF and run the quality filter")
    a.add_argument("ids", nargs="*")
    a.add_argument("--write-gold", action="store_true", help="write gold/<id>.json for papers that pass")
    a.add_argument("--unicode-scope", choices=["page", "gold-text"], default="gold-text",
                   help="where unmapped glyphs count against a paper (default: only text the gold is read from)")
    a.set_defaults(fn=cmd_align)
    from .runner import ADAPTERS

    ru = sub.add_parser("run", help="run an extractor over the gold papers → runs/pred/<adapter>/")
    ru.add_argument("--adapter", required=True, choices=sorted(ADAPTERS))
    ru.add_argument("ids", nargs="*")
    ru.add_argument("--tag", help="only papers with this manifest tag (e.g. easy)")
    ru.add_argument("--split", choices=["dev", "test"], help="only this split (tune on dev, report on test)")
    ru.set_defaults(fn=cmd_run)
    sc = sub.add_parser("score", help="score runs/pred/<adapter>/ against gold")
    sc.add_argument("--adapter", required=True, choices=sorted(ADAPTERS))
    sc.add_argument("ids", nargs="*")
    sc.add_argument("--tag", help="only papers with this manifest tag (e.g. easy)")
    sc.add_argument("--split", choices=["dev", "test"], help="only this split (tune on dev, report on test)")
    sc.add_argument("--save", action="store_true", help="write results/<adapter>.json (the committed baseline)")
    sc.add_argument("--out", help="write the results to this path instead")
    sc.set_defaults(fn=cmd_score)
    co = sub.add_parser("compare", help="compare two results files (A = baseline, B = new)")
    co.add_argument("a")
    co.add_argument("b")
    co.set_defaults(fn=cmd_compare)
    r = sub.add_parser("review", help="local review app: gold over the pages, add / re-point / flag")
    r.add_argument("--port", type=int, default=8765)
    r.set_defaults(fn=cmd_review)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
