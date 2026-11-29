"""Score a prediction file against a gold file (PLAN §7, with the decisions taken in P0).

``score_paper`` returns raw counts per task, so papers can be summed (micro averages) and
grouped; ``summarise`` turns counts into precision / recall / F1 and accuracies.

T1 references   one-to-one: a prediction starts on the gold entry's first line and ends on its
                last line (or text similarity for text-only predictions);
                merged = a prediction covering half of two or more gold entries, split = a gold
                entry holding half of two or more predictions.
T2 fields       first_author / year / title of matched entries, under GROBID's four rules.
T3 citations    a prediction matches a gold citation when it covers at least half of its key
                (the number, or the year of an author-year citation) and at most 30% of it
                lies outside the full extent
                (extended over the gap to neighbouring matched citations on the same line, plus
                3 pt). One prediction may cover several gold citations ("[1, 3]"). Only
                ``explicit`` citations are required; contextual and unlinked ones are don't-care.
                ``extent``: the mean share of the full citation that matched predictions cover.
T4 linking      identity (predicted reference ids mapped through T1; candidate sets score
                1/|candidates|) and landing (the jump point resolves to a target entry), per tier.
T5 outline      same page and title similarity >= 0.8; optional (back-matter) headings are
                don't-care; level accuracy and landing (|dy| <= 20 pt) on matched headings.
T6 crossrefs    detection as in T3 (cover half of the number, stay within the full extent);
                kind accuracy; landing: the jump point falls in a target's zone (the whole
                float, the equation's lines, the heading), from 20 pt above it to 3 pt below;
                x is not checked.
                Optional cross-references (unprinted or supplementary targets) are don't-care.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections import defaultdict

from rapidfuzz.distance import Levenshtein

from .geometry import area, contains_point, expand, inter, line_hull, width, x_cover

T1_LINE = 4.0  # pt. The right line's top/bottom is within 2.3 pt (p99, hover, 32 papers); the next line is 8.5+ away
T3_CORE = 0.5  # share of the gold core a prediction must cover
T3_OUTSIDE = 0.3  # share of the prediction allowed outside the full extent
T3_SLACK = 3.0
T5_SIM = 0.8
T5_DY = 20.0
T6_ABOVE = 20.0  # a destination may sit this far above the top of the zone
T6_BELOW = 3.0
T6_KINDS = ("fig", "table", "disp-formula", "sec", "app")


# ====================================================================== text rules (T2)


def _soft(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "").casefold()
    return re.sub(r"[\W_]+", "", s)


def text_rules(gold: str, pred: str | None) -> dict[str, bool]:
    """GROBID's four field-matching rules."""
    if not pred:
        return {"strict": False, "soft": False, "levenshtein": False, "ratcliff": False}
    g, p = gold.strip(), pred.strip()
    gs, ps = _soft(g), _soft(p)
    return {
        "strict": g == p,
        "soft": gs == ps,
        "levenshtein": Levenshtein.normalized_similarity(gs, ps) >= 0.8,
        "ratcliff": difflib.SequenceMatcher(None, gs, ps).ratio() >= 0.95,
    }


# ====================================================================== T1


def _on_line(a: dict, b: dict, edge: int) -> float | None:
    """How far apart two boxes' tops (edge 1) or bottoms (edge 3) are, if they sit on the same
    text line: same page, overlapping across (so the same column), within T1_LINE down."""
    if a["page"] != b["page"]:
        return None
    ab, bb = a["box"], b["box"]
    if min(ab[2], bb[2]) <= max(ab[0], bb[0]):
        return None
    d = abs(ab[edge] - bb[edge])
    return d if d <= T1_LINE else None


def same_span(g: list[dict], p: list[dict]) -> float | None:
    """Whether a prediction starts on the gold entry's first line and ends on its last one
    (regions in reading order); returns the summed offset, smaller is closer."""
    if not g or not p:
        return None
    start, end = _on_line(g[0], p[0], 1), _on_line(g[-1], p[-1], 3)
    return None if start is None or end is None else start + end


def match_references(gold_refs: list[dict], pred_refs: list[dict]) -> tuple[dict[str, str], dict]:
    """Return (pred id -> gold id, counts)."""
    pairs = []
    for gi, g in enumerate(gold_refs):
        for pi, p in enumerate(pred_refs):
            if p.get("regions"):
                d = same_span(g["regions"], p["regions"])
                if d is not None:
                    pairs.append((-d, gi, pi))
            elif p.get("text"):
                s = Levenshtein.normalized_similarity(_soft(g["text"]), _soft(p["text"]))
                if s >= 0.8:
                    pairs.append((s, gi, pi))
    used_g, used_p, mapping = set(), set(), {}
    for _s, gi, pi in sorted(pairs, reverse=True):  # greedy, closest first
        if gi in used_g or pi in used_p:
            continue
        used_g.add(gi)
        used_p.add(pi)
        mapping[pred_refs[pi]["id"]] = gold_refs[gi]["id"]
    by_geometry = len(mapping)
    # right entry, wrong start or end line: same text (>= 0.9) and overlapping the gold entry
    late = []
    for gi, g in enumerate(gold_refs):
        if gi in used_g:
            continue
        for pi, p in enumerate(pred_refs):
            if pi in used_p or not p.get("regions") or not p.get("text") or inter(g["regions"], p["regions"]) <= 0:
                continue
            s = Levenshtein.normalized_similarity(_soft(g["text"]), _soft(p["text"]))
            if s >= 0.9:
                late.append((s, gi, pi))
    for _s, gi, pi in sorted(late, reverse=True):
        if gi in used_g or pi in used_p:
            continue
        used_g.add(gi)
        used_p.add(pi)
        mapping[pred_refs[pi]["id"]] = gold_refs[gi]["id"]
    merged = sum(1 for p in pred_refs if p.get("regions") and
                 sum(1 for g in gold_refs if inter(g["regions"], p["regions"]) >= 0.5 * area(g["regions"])) >= 2)
    split = sum(1 for g in gold_refs if
                sum(1 for p in pred_refs if p.get("regions") and
                    inter(g["regions"], p["regions"]) >= 0.5 * area(p["regions"])) >= 2)
    return mapping, {"gold": len(gold_refs), "pred": len(pred_refs), "tp": len(mapping),
                     "tp_geometry": by_geometry, "merged": merged, "split": split}


def score_fields(gold_refs, pred_refs, mapping) -> dict:
    by_g = {g["id"]: g for g in gold_refs}
    # only the fields the extractor produces at all (PLAN §6.2: omitted means not attempted)
    produced = {f for p in pred_refs for f, v in (p.get("fields") or {}).items() if v}
    out: dict = defaultdict(lambda: defaultdict(int))
    for p in pred_refs:
        g = by_g.get(mapping.get(p.get("id")))
        if g is None:
            continue
        for f in ("first_author", "year", "title"):
            if f not in produced:
                continue
            gv = (g.get("fields") or {}).get(f)
            if not gv:
                continue
            out[f]["n"] += 1
            for rule, ok in text_rules(gv, (p.get("fields") or {}).get(f)).items():
                out[f][rule] += ok
    return {f: dict(v) for f, v in out.items()}


# ====================================================================== T3 / T4


def _landing_ref(gold_refs, landing) -> str | None:
    """The gold entry a jump to ``landing`` shows. A destination usually sits on, or a little
    above, the top of its entry's first line, so the entry starting at or just below the point
    wins (up to 15 pt below, or 3 pt above); otherwise the entry under the point."""
    page, x, y = landing.get("page"), landing.get("x"), landing.get("y")
    if page is None or y is None:
        return None
    starts, under = [], []
    for g in gold_refs:
        regs = [r for r in g["regions"] if r["page"] == page
                and (x is None or r["box"][0] - 15 <= x <= r["box"][2] + 15)]
        if not regs:
            continue
        top = min(r["box"][1] for r in regs)
        if -3 <= top - y <= 15:
            starts.append((top - y, g["id"]))
        if any(r["box"][1] <= y <= r["box"][3] for r in regs):
            under.append(g["id"])
    if starts:
        return min(starts)[1]
    return under[0] if under else None


def _match_markers(gcs: list[dict], pcs: list[dict], required: set[str], names_target) -> tuple[dict, dict, list]:
    """Match predicted markers to gold ones (T3, T6). Returns ``taken`` (gold index -> prediction
    index), ``pred_of`` (prediction index -> gold indices it covers) and a status per prediction
    ("tp", "dontcare", "fp"). ``names_target(p)``: among duplicates on one spot, prefer it."""

    # which gold markers each prediction covers (measured along the text line)
    def key(g):
        return (g.get("key") or g["core"])["regions"]

    def cover(p, g) -> float:
        w = width(key(g))
        return x_cover(p["regions"], key(g)) / w if w else 0.0

    covers: list[list[int]] = []
    for p in pcs:
        covers.append([k for k, g in enumerate(gcs) if cover(p, g) >= T3_CORE])

    def outside(p, zone_regions) -> float:
        w = width(p["regions"])
        return (w - x_cover(expand(zone_regions, T3_SLACK, T3_SLACK), p["regions"])) / w if w else 1.0

    def valid(p, ks) -> bool:
        return outside(p, line_hull([r for k in ks for r in gcs[k]["regions"]])) <= T3_OUTSIDE

    taken: dict[int, int] = {}  # gold index -> prediction index
    status = []
    # groups first; among duplicates on the same spot, the one that names targets
    order = sorted(range(len(pcs)), key=lambda i: (-len(covers[i]), not names_target(pcs[i])))
    pred_of: dict[int, list[int]] = {}
    for i in order:
        ks = [k for k in covers[i] if k not in taken]
        if ks and valid(pcs[i], ks):
            for k in ks:
                taken[k] = i
            pred_of[i] = ks
    # several predictions may share one gold citation: PLOS links "1" and "4" of "[1–4]" separately
    free = [i for i in range(len(pcs)) if i not in pred_of]
    for k, g in enumerate(gcs):
        if k in taken:
            continue
        zone = line_hull(g["regions"])
        parts = [i for i in free if cover(pcs[i], g) > 0 and outside(pcs[i], zone) <= T3_OUTSIDE]
        if parts and x_cover([r for i in parts for r in pcs[i]["regions"]], key(g)) >= T3_CORE * width(key(g)):
            taken[k] = parts[0]
            for i in parts:
                pred_of[i] = [k]
                free.remove(i)
    for i, p in enumerate(pcs):
        ks = pred_of.get(i, [])
        if any(gcs[k]["id"] in required for k in ks):
            status.append("tp")
        elif ks:
            status.append("dontcare")
        elif any(x_cover(p["regions"], g["regions"]) > 0 for g in gcs if g["id"] not in required):
            status.append("dontcare")  # on a contextual citation without covering its core
        else:
            status.append("fp")
    return taken, pred_of, status


def _extent(gcs, pcs, taken, pred_of, required) -> float:
    total = 0.0
    for k in taken:
        if gcs[k]["id"] in required:
            regs = [r for j, ks in pred_of.items() if k in ks for r in pcs[j]["regions"]]
            w = width(gcs[k]["regions"])
            total += min(1.0, x_cover(regs, gcs[k]["regions"]) / w) if w else 1.0
    return total


def score_citations(gold: dict, pred: dict, ref_map: dict[str, str] | None) -> dict:
    gcs = gold["citations"]
    pcs = [p for p in pred.get("citations", []) if p.get("regions")]
    required = {g["id"] for g in gcs if g["tier"] == "explicit"}
    taken, pred_of, status = _match_markers(gcs, pcs, required,
                                            lambda p: bool(p.get("targets") or p.get("candidates")))
    det = {"gold": len(required), "tp_gold": sum(1 for k in taken if gcs[k]["id"] in required),
           "pred": sum(s != "dontcare" for s in status), "tp_pred": status.count("tp"),
           "extent": _extent(gcs, pcs, taken, pred_of, required)}

    # ---- T4
    link: dict = {t: defaultdict(float) for t in ("explicit", "contextual", "unlinked")}
    wrong_links: list[dict] = []
    gold_refs = gold["references"]
    for k, g in enumerate(gcs):
        t = g["tier"]
        L = link[t]
        L["n"] += 1
        i = taken.get(k)
        if i is None:
            continue
        p = pcs[i]
        L["matched"] += 1
        group = pred_of[i]
        if t == "unlinked":
            L["abstained"] += not (p.get("targets") or p.get("candidates"))
            continue
        want = set(g["targets"])
        if ref_map is not None and (p.get("targets") or p.get("candidates")):
            L["identity_n"] += 1
            if p.get("candidates"):
                cands = [ref_map.get(c["ref"]) for c in p["candidates"]]
                if want <= set(cands):
                    L["identity"] += 1 / len(cands)
            else:
                got = {ref_map.get(r) for r in p["targets"]}
                allowed = set().union(*(set(gcs[j]["targets"]) for j in group))
                ok = got == want if len(group) == 1 else want <= got <= allowed
                L["identity"] += ok
                if not ok:
                    wrong_links.append({"gold": g["id"], "pred": p.get("id"), "want": sorted(want),
                                        "got": sorted(x or "?" for x in got),
                                        "unmatched_refs": [r for r in p["targets"] if r not in ref_map]})
        elif ref_map is not None:
            L["identity_n"] += 1  # matched but no targets given: wrong
            wrong_links.append({"gold": g["id"], "pred": p.get("id"), "want": sorted(want), "got": []})
        if p.get("landing"):
            L["landing_n"] += 1
            r = _landing_ref(gold_refs, p["landing"])
            allowed = want if len(group) == 1 else set().union(*(set(gcs[j]["targets"]) for j in group))
            L["landing"] += r in allowed
    errors = {"fp": [p.get("id") for p, st in zip(pcs, status) if st == "fp"],
              "fn": [g["id"] for k, g in enumerate(gcs) if g["id"] in required and k not in taken],
              "identity": wrong_links}
    return {"detection": det, "linking": {t: dict(v) for t, v in link.items()}, "errors": errors}


# ====================================================================== T6


def score_crossrefs(gold: dict, pred: dict) -> dict:
    gcs = gold.get("crossrefs", [])
    pcs = [p for p in pred.get("crossrefs", []) if p.get("regions")]
    required = {g["id"] for g in gcs if not g.get("optional")}
    taken, pred_of, status = _match_markers(gcs, pcs, required, lambda p: bool(p.get("landing")))
    zones = {t["id"]: t["regions"] for t in gold.get("targets", [])}
    det = {"gold": len(required), "tp_gold": sum(1 for k in taken if gcs[k]["id"] in required),
           "pred": sum(s != "dontcare" for s in status), "tp_pred": status.count("tp"),
           "extent": _extent(gcs, pcs, taken, pred_of, required)}
    by_kind: dict = {k: defaultdict(float) for k in T6_KINDS}
    wrong = []
    for k, g in enumerate(gcs):
        if g["id"] not in required:
            continue
        K = by_kind[g["kind"]]
        K["n"] += 1
        i = taken.get(k)
        if i is None:
            continue
        p = pcs[i]
        K["matched"] += 1
        K["kind"] += p.get("kind") == g["kind"]
        lp = p.get("landing")
        if lp and lp.get("page") is not None and lp.get("y") is not None:
            K["landing_n"] += 1
            allowed = {t for j in pred_of[i] for t in gcs[j]["targets"]}
            # x is not checked: a jump scrolls to a height, and destinations give the column's left
            # edge while an equation label or an indented heading starts further right
            ok = any(contains_point(zones.get(t), lp["page"], None, lp["y"],
                                    dy_above=T6_ABOVE, dy_below=T6_BELOW) for t in allowed)
            K["landing"] += ok
            if not ok:
                wrong.append({"gold": g["id"], "pred": p.get("id"), "want": sorted(allowed), "landing": lp})
    errors = {"fp": [p.get("id") for p, st in zip(pcs, status) if st == "fp"],
              "fn": [g["id"] for k, g in enumerate(gcs) if g["id"] in required and k not in taken],
              "landing": wrong}
    return {"detection": det, "by_kind": {k: dict(v) for k, v in by_kind.items() if v}, "errors": errors}


# ====================================================================== T5


def _title(s: str) -> str:
    s = re.sub(r"^\s*([\dIVXivx]+[.)]?)+\s+", "", s or "")  # "2.1 ", "IV. "
    return _soft(s)


def score_outline(gold: dict, pred: dict) -> dict:
    gold_h = gold.get("outline", [])
    pred_h = pred.get("outline", [])
    pairs = []
    for gi, g in enumerate(gold_h):
        for pi, p in enumerate(pred_h):
            if p.get("page") is not None and p["page"] != g["page"]:
                continue
            s = Levenshtein.normalized_similarity(_title(g["title"]), _title(p.get("title", "")))
            if s >= T5_SIM:
                pairs.append((s, gi, pi))
    used_g, used_p, match = set(), set(), {}
    for _s, gi, pi in sorted(pairs, reverse=True):
        if gi in used_g or pi in used_p:
            continue
        used_g.add(gi)
        used_p.add(pi)
        match[pi] = gi
    req = [k for k, g in enumerate(gold_h) if not g.get("optional")]
    tp = [gi for gi in match.values() if not gold_h[gi].get("optional")]
    fp = sum(1 for pi in range(len(pred_h)) if pi not in match)
    level = sum(1 for pi, gi in match.items() if not gold_h[gi].get("optional")
                and pred_h[pi].get("level") == gold_h[gi]["level"])
    landing_n = sum(1 for pi, gi in match.items() if not gold_h[gi].get("optional") and pred_h[pi].get("y") is not None)
    landing = sum(1 for pi, gi in match.items() if not gold_h[gi].get("optional")
                  and pred_h[pi].get("y") is not None and abs(pred_h[pi]["y"] - gold_h[gi]["y"]) <= T5_DY)
    return {"gold": len(req), "tp_gold": len(tp), "pred": len(tp) + fp, "tp_pred": len(tp),
            "level": level, "landing_n": landing_n, "landing": landing}


# ====================================================================== paper / summary


def _recall_only(counts: dict) -> None:
    """Partial gold (some items could not be placed): a prediction of a missing item would count
    as a false positive, so only recall is kept (PLAN §3, gold coverage flags)."""
    for k in ("pred", "tp_pred"):
        if k in counts:
            counts[k] = 0
    counts["partial"] = 1


def score_paper(gold: dict, pred: dict) -> dict:
    out: dict = {"id": gold["id"]}
    cov = gold.get("coverage", {})
    ref_map = None
    if "references" in pred:
        ref_map, out["t1"] = match_references(gold["references"], pred["references"])
        if any(p.get("fields") for p in pred["references"]):
            out["t2"] = score_fields(gold["references"], pred["references"], ref_map)
    if "citations" in pred:
        c = score_citations(gold, pred, ref_map)
        out["t3"], out["t4"] = c["detection"], c["linking"]
        out["errors"] = c["errors"]
    if "outline" in pred:
        out["t5"] = score_outline(gold, pred)
    if "crossrefs" in pred and cov.get("crossrefs", "none") != "none":
        x = score_crossrefs(gold, pred)
        out["t6"] = {**x["detection"], "by_kind": x["by_kind"]}
        out.setdefault("errors", {})["t6"] = x["errors"]
    if cov.get("references") != "complete" and "t1" in out:
        out["t1"]["pred"] = out["t1"]["tp"]  # unmatched predictions may be entries gold lacks
        out["t1"]["partial"] = 1
    if cov.get("citations") != "complete" and "t3" in out:
        _recall_only(out["t3"])
    if cov.get("outline") != "complete" and "t5" in out:
        _recall_only(out["t5"])
    if cov.get("crossrefs") != "complete" and "t6" in out:
        _recall_only(out["t6"])
    return out


def _add(a: dict, b: dict) -> None:
    for k, v in b.items():
        if isinstance(v, dict):
            _add(a.setdefault(k, {}), v)
        elif isinstance(v, (int, float)) and not isinstance(v, bool):
            a[k] = a.get(k, 0) + v


def _prf(tp_g, n_g, tp_p, n_p) -> dict:
    r = tp_g / n_g if n_g else None
    p = tp_p / n_p if n_p else None
    if p is not None and r is not None:
        f = 2 * p * r / (p + r) if p + r else 0.0
    else:
        f = 0.0 if r == 0 else None  # nothing predicted: recall 0, F1 0
    return {"precision": _r(p), "recall": _r(r), "f1": _r(f)}


def _r(x):
    return None if x is None else round(x, 4)


def _ratio(a, b):
    return _r(a / b) if b else None


def summarise(counts: dict) -> dict:
    """Counts (one paper's, or summed) -> metrics."""
    out: dict = {}
    if "t1" in counts:
        c = counts["t1"]
        out["t1"] = {**_prf(c["tp"], c["gold"], c["tp"], c["pred"]),
                     "by_geometry": _ratio(c.get("tp_geometry", c["tp"]), c["tp"]),  # of matches, how many by start and end line
                     "merged": c["merged"], "split": c["split"], "gold": c["gold"]}
    if "t2" in counts:
        out["t2"] = {f: {rule: _ratio(v.get(rule, 0), v["n"]) for rule in ("strict", "soft", "levenshtein", "ratcliff")}
                     | {"n": v["n"]} for f, v in counts["t2"].items()}
    if "t3" in counts:
        c = counts["t3"]
        out["t3"] = {**_prf(c["tp_gold"], c["gold"], c["tp_pred"], c["pred"]),
                     "extent": _ratio(c.get("extent", 0), c["tp_gold"]), "gold": c["gold"]}
    if "t4" in counts:
        t4 = {}
        for tier, c in counts["t4"].items():
            if not c.get("n"):
                continue
            row = {"n": int(c["n"]), "detected": _ratio(c.get("matched", 0), c["n"])}
            if tier == "unlinked":
                row["abstained"] = _ratio(c.get("abstained", 0), c.get("matched", 0))
            else:
                if c.get("identity_n"):
                    row["identity"] = _ratio(c.get("identity", 0), c["identity_n"])  # of matched citations
                    row["identity_e2e"] = _ratio(c.get("identity", 0), c["n"])  # of all gold citations
                if c.get("landing_n"):
                    row["landing"] = _ratio(c.get("landing", 0), c["landing_n"])
                    row["landing_e2e"] = _ratio(c.get("landing", 0), c["n"])
            t4[tier] = row
        out["t4"] = t4
    if "t5" in counts:
        c = counts["t5"]
        out["t5"] = {**_prf(c["tp_gold"], c["gold"], c["tp_pred"], c["pred"]), "level": _ratio(c["level"], c["tp_gold"]),
                     "landing": _ratio(c["landing"], c["landing_n"]), "gold": c["gold"]}
    if "t6" in counts:
        c = counts["t6"]
        kinds = c.get("by_kind", {})
        tot = defaultdict(float)
        for v in kinds.values():
            for k2, n in v.items():
                tot[k2] += n
        row = {**_prf(c["tp_gold"], c["gold"], c["tp_pred"], c["pred"]),
               "extent": _ratio(c.get("extent", 0), c["tp_gold"]), "gold": c["gold"],
               "kind": _ratio(tot["kind"], tot["matched"]),
               "landing": _ratio(tot["landing"], tot["landing_n"]), "landing_e2e": _ratio(tot["landing"], tot["n"])}
        row["by_kind"] = {k2: {"n": int(v.get("n", 0)), "detected": _ratio(v.get("matched", 0), v.get("n", 0)),
                               "landing_e2e": _ratio(v.get("landing", 0), v.get("n", 0))}
                          for k2, v in kinds.items() if v.get("n")}
        out["t6"] = row
    return out


def aggregate(papers: list[dict], groups: dict[str, list[str]]) -> dict:
    """``groups`` maps a group name ("all", "tag:easy", "lang:pt", "style:superscript") to paper ids."""
    by_id = {p["id"]: p for p in papers}
    out = {}
    for name, ids in groups.items():
        total: dict = {}
        n = 0
        for i in ids:
            if i in by_id:
                _add(total, {k: v for k, v in by_id[i].items() if k not in ("id", "errors")})
                n += 1
        if n:
            out[name] = {"papers": n, **summarise(total)}
    return out
