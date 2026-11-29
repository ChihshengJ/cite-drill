"""Region arithmetic. A region list is ``[{"page": p, "box": [x0, y0, x1, y1]}, ...]`` in gold
coordinates (0-based pages, PDF points, top-left origin). Boxes of one item don't overlap each
other, so areas and intersections can be summed box by box."""

from __future__ import annotations


def box_area(b) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def box_inter(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def area(regions) -> float:
    return sum(box_area(r["box"]) for r in regions or [])


def inter(a, b) -> float:
    return sum(box_inter(ra["box"], rb["box"]) for ra in a or [] for rb in b or [] if ra["page"] == rb["page"])


def iou(a, b) -> float:
    i = inter(a, b)
    u = area(a) + area(b) - i
    return i / u if u > 0 else 0.0


def expand(regions, dx: float, dy: float) -> list[dict]:
    return [{"page": r["page"], "box": [r["box"][0] - dx, r["box"][1] - dy, r["box"][2] + dx, r["box"][3] + dy]}
            for r in regions or []]


def line_hull(regions) -> list[dict]:
    """One box per page and text line (boxes whose vertical extents overlap): the span from the
    first to the last box on that line. Used to allow the gap between adjacent citations, e.g.
    the ", " in "[1, 3]" when one prediction covers both."""
    out: list[dict] = []
    for r in sorted(regions or [], key=lambda r: (r["page"], r["box"][1])):
        b = r["box"]
        last = out[-1] if out else None
        if last and last["page"] == r["page"]:
            lb = last["box"]
            ov = min(lb[3], b[3]) - max(lb[1], b[1])
            if ov > 0.5 * min(lb[3] - lb[1], b[3] - b[1]):
                last["box"] = [min(lb[0], b[0]), min(lb[1], b[1]), max(lb[2], b[2]), max(lb[3], b[3])]
                continue
        out.append({"page": r["page"], "box": list(b)})
    return out


def contains_point(regions, page: int, x: float | None, y: float, dx: float = 15, dy_above: float = 15,
                   dy_below: float = 3) -> bool:
    """Whether a jump to (page, x, y) lands on these regions. A link destination usually sits on
    or slightly above the entry's first line; ``x`` may be unknown."""
    for r in regions or []:
        if r["page"] != page:
            continue
        x0, y0, x1, y1 = r["box"]
        if y0 - dy_above <= y <= y1 + dy_below and (x is None or x0 - dx <= x <= x1 + dx):
            return True
    return False


# ---- along a text line: robust to how tall a tool draws its boxes (PDFium's loose character
# boxes in gold are about twice as tall as tight glyph boxes)


def same_line(a, b) -> bool:
    ov = min(a[3], b[3]) - max(a[1], b[1])
    return ov > 0.3 * min(a[3] - a[1], b[3] - b[1])


def width(regions) -> float:
    return sum(max(0.0, r["box"][2] - r["box"][0]) for r in regions or [])


def x_cover(cover, target) -> float:
    """Horizontal length of ``target`` covered by boxes of ``cover`` on the same page and line."""
    total = 0.0
    for t in target or []:
        tb = t["box"]
        spans = sorted((max(tb[0], c["box"][0]), min(tb[2], c["box"][2])) for c in cover or []
                       if c["page"] == t["page"] and same_line(tb, c["box"]))
        end = tb[0]
        for s, e in spans:
            s = max(s, end)
            if e > s:
                total += e - s
                end = e
    return total
