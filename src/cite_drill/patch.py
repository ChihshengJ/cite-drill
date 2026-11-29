"""Apply human annotations (annotations/<id>.json, from ``cite-drill review``) to generated gold.

The annotations are a layer on top of the gold and never edit it. Each one is matched back
to the gold by its anchor (regions, text, the targets' XML ids), not by item id, because ids
change when the aligner changes. Every annotation gets a status:

* ``applied``: the change was made (an item added, retargeted or removed);
* ``covered``: the aligner now produces the added item itself (e.g. an inferred citation);
* ``resolved``: the flagged problem is gone (the item is no longer produced, its extent
  changed, or it is now an optional heading);
* ``conflict``: an added citation overlaps a gold citation with different targets;
* ``open``: the flag still holds and needs a code fix or a decision;
* ``stale``: the anchor no longer matches anything (e.g. a target reference that is gone).
"""

from __future__ import annotations

import copy
import re
from collections import Counter

from .align import cites
from .sources.jats import BACK_TITLE


def _area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def overlap(a: list[dict], b: list[dict]) -> float:
    """Largest intersection between two region lists, relative to the smaller box."""
    best = 0.0
    for ra in a or []:
        for rb in b or []:
            if ra["page"] != rb["page"]:
                continue
            x, y = ra["box"], rb["box"]
            ix = [max(x[0], y[0]), max(x[1], y[1]), min(x[2], y[2]), min(x[3], y[3])]
            inter = _area(ix) if ix[2] > ix[0] and ix[3] > ix[1] else 0.0
            small = min(_area(x), _area(y)) or 1.0
            best = max(best, inter / small)
    return best


def _find(items: list[dict], regions: list[dict], min_overlap: float = 0.3) -> int | None:
    scored = [(overlap(regions, it.get("regions", [])), k) for k, it in enumerate(items)]
    scored = [s for s in scored if s[0] >= min_overlap]
    return max(scored)[1] if scored else None


def _pos(regions: list[dict]) -> tuple:
    r = regions[0]
    return (r["page"], round(r["box"][1]), r["box"][0])  # page, line, x


def _first_tokens(ref: dict) -> set[str]:
    fa = (ref.get("fields") or {}).get("first_author") or ""
    toks = {t for t in re.findall(r"\w+", cites.fold(fa)) if len(t) >= 2}
    if not toks:
        w = re.search(r"\w{2,}", cites.fold(ref.get("text", "")))
        toks = {w.group()} if w else set()
    return toks


def _tier(text: str, refs: list[dict]) -> str:
    if not refs:
        return "unlinked"
    m = re.fullmatch(r"\W*(\d+)([–-]\d+)?\W*", text)
    if m:
        # a numeric marker is explicit when it is the target's label or position, not a year
        nums = {re.sub(r"\D", "", r.get("label") or "") or r["id"][1:] for r in refs}
        if m.group(1) in nums:
            return "explicit"
    words = {cites.fold(w) for w in re.findall(r"\w+", text)}
    return "explicit" if all(_first_tokens(r) & words for r in refs) else "contextual"


def apply(gold: dict, annotations: list[dict]) -> tuple[dict, list[dict]]:
    """Return (patched gold, one status record per annotation)."""
    g = copy.deepcopy(gold)
    by_xml = {r.get("xml_id"): r for r in g["references"] if r.get("xml_id")}
    styles = Counter(c["style"] for c in g["citations"])
    default_style = styles.most_common(1)[0][0] if styles else "author-year"
    out = []

    def targets_of(anchors):
        ids, missing = [], []
        for t in anchors or []:
            r = by_xml.get(t.get("xml_id"))
            (ids if r else missing).append(r["id"] if r else t.get("xml_id"))
        return ids, missing

    for a in annotations:
        st = {"id": a.get("id"), "kind": a.get("kind")}
        kind = a.get("kind")
        if kind == "add" and a.get("type") == "citation":
            ids, missing = targets_of(a.get("targets"))
            k = _find(g["citations"], a["regions"])
            if missing:
                st.update(status="stale", why=f"target reference(s) not in gold: {missing}")
            elif k is not None:
                c = g["citations"][k]
                same = not ids or set(c["targets"]) == set(ids)
                st.update(status="covered" if same else "conflict", item=c["id"],
                          **({} if same else {"why": f"gold targets {c['targets']}, annotation {ids}"}))
            else:
                refs = [r for r in g["references"] if r["id"] in ids]
                g["citations"].append({
                    "id": "c0", "text": a.get("text") or "", "core": {"text": a.get("text") or "", "regions": a["regions"]},
                    "key": {"text": a.get("text") or "", "regions": a["regions"]},
                    "style": default_style, "regions": a["regions"], "targets": ids,
                    "tier": _tier(a.get("text") or "", refs), "source": "human", "context": "body"})
                st.update(status="applied")
        elif kind == "add" and a.get("type") == "heading":
            k = _find(g["outline"], a["regions"])
            if k is not None:
                st.update(status="covered", item=g["outline"][k]["title"])
            else:
                title = a.get("text") or ""
                optional = bool(BACK_TITLE.match(title))
                g["outline"].append({"title": title, "level": a.get("level", 1), "page": a["regions"][0]["page"],
                                     "y": a["regions"][0]["box"][1], "regions": a["regions"],
                                     "context": "back" if optional else "body", "optional": optional,
                                     "source": "human"})
                st.update(status="applied", optional=optional)
        elif kind == "add" and a.get("type") == "reference":
            k = _find(g["references"], a["regions"])
            if k is not None:
                st.update(status="covered", item=g["references"][k]["id"])
            else:
                n = len(g["references"]) + 1
                g["references"].append({"id": f"r{n}", "block": g["blocks"][0]["id"] if g["blocks"] else "b1",
                                        "fields": {}, "text": a.get("text") or "", "regions": a["regions"],
                                        "source": "human"})
                st.update(status="applied", item=f"r{n}")
        elif kind == "retarget":
            item = a.get("item") or {}
            k = _find(g["citations"], item.get("regions", []))
            ids, missing = targets_of(a.get("targets"))
            if k is None or missing:
                st.update(status="stale", why="citation not found" if k is None else f"targets not in gold: {missing}")
            else:
                c = g["citations"][k]
                c["targets"] = ids
                c["tier"] = _tier(c["text"], [r for r in g["references"] if r["id"] in ids])
                c["targets_source"] = "human"
                st.update(status="applied", item=c["id"])
        elif kind == "flag":
            item = a.get("item") or {}
            typ, problem = item.get("type"), a.get("problem")
            coll = {"citation": "citations", "heading": "outline", "reference": "references"}.get(typ)
            k = _find(g[coll], item.get("regions", []), 0.5) if coll else None
            cur = g[coll][k] if k is not None else None
            if cur is not None and typ == "heading" and cites.fold(cur["title"]) != cites.fold(item.get("text", "")):
                cur, k = None, None
            if cur is None:
                st.update(status="resolved", why="no longer in gold")
            elif typ == "heading" and cur.get("optional") and problem in ("not-an-item", "wrong-place"):
                st.update(status="resolved", why="now an optional (back-matter) heading")
            elif problem in ("not-an-item", "wrong-place"):
                del g[coll][k]
                st.update(status="applied", why="removed")
            elif problem == "wrong-extent":
                changed = cur.get("regions") != item.get("regions") or cur.get("text") != item.get("text")
                st.update(status="resolved" if changed else "open",
                          why=f"now {cur.get('text') or cur.get('title')!r}" if changed else "extent unchanged")
            else:
                st.update(status="open")
        else:
            st.update(status="stale", why="unknown annotation kind")
        if a.get("note"):
            st["note"] = a["note"]
        out.append(st)

    # keep reading order and renumber citations
    if any(c.get("source") == "human" for c in g["citations"]):
        xs = [c for c in g["citations"] if c.get("source") != "human"]
        for c in (c for c in g["citations"] if c.get("source") == "human"):
            at = next((i for i, o in enumerate(xs) if _pos(o["regions"]) > _pos(c["regions"])), len(xs))
            xs.insert(at, c)
        for n, c in enumerate(xs, 1):
            c["id"] = f"c{n}"
        g["citations"] = xs
    counts = Counter(s["status"] for s in out)
    if counts:
        g["provenance"]["annotations"] = dict(counts)
    return g, out
