"""Every committed gold file must match the schema and be internally consistent."""

import json

import pytest

from cite_drill.paths import GOLD_DIR
from cite_drill.schema import errors

FILES = sorted(GOLD_DIR.glob("*.json")) if GOLD_DIR.exists() else []


@pytest.mark.parametrize("path", FILES, ids=[p.stem for p in FILES])
def test_gold_file(path):
    g = json.loads(path.read_text())
    assert errors(g, "gold") == []
    assert g["id"] == path.stem
    refs = {r["id"] for r in g["references"]}
    blocks = {b["id"] for b in g["blocks"]}
    n_pages = len(g["pages"])
    for r in g["references"]:
        assert r["block"] in blocks
    for c in g["citations"]:
        assert set(c["targets"]) - set(c.get("targets_unplaced", [])) <= refs
        assert (c["tier"] == "unlinked") == (not c["targets"])
        assert c["source"] == "human" or set(map(str, c["core"]["regions"])) <= set(map(str, c["regions"])) \
            or len(c["core"]["text"]) <= len(c["text"])
    for item in g["references"] + g["citations"] + g["outline"]:
        for reg in item.get("regions", []):
            x0, y0, x1, y1 = reg["box"]
            p = g["pages"][reg["page"]]
            assert 0 <= reg["page"] < n_pages
            assert x0 <= x1 and y0 <= y1
            assert -2 <= x0 and x1 <= p["w"] + 2 and -2 <= y0 and y1 <= p["h"] + 2


def test_mdpi_printed_range_is_one_citation():
    """MDPI's XML lists [11,12,13,14] where the PDF prints [11–14] (P1, 2026-11-29)."""
    path = GOLD_DIR / "pmc-PMC10815717.json"
    if not path.exists():
        pytest.skip("paper not in this gold set")
    g = json.loads(path.read_text())
    c = next(c for c in g["citations"] if c["core"]["text"] == "11–14")
    assert len(c["targets"]) == 4 and c["text"] == "[11–14]"
