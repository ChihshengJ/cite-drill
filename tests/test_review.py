import json

import pytest

from cite_drill import review
from cite_drill.paths import RUNS_DIR

PID = "plos-pone.0270000"
pytestmark = pytest.mark.skipif(not (RUNS_DIR / "align" / f"{PID}.gold.json").exists(), reason="run cite-drill align first")


@pytest.fixture
def ann_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(review, "ANN_DIR", tmp_path)
    return tmp_path


def _gold():
    return json.loads((RUNS_DIR / "align" / f"{PID}.gold.json").read_text())


def test_snap_returns_text_under_a_gold_citation():
    c = _gold()["citations"][0]
    reg = c["regions"][0]
    x0, y0, x1, y1 = reg["box"]
    out = review.snap(PID, reg["page"], [x0 - 0.5, y0 - 0.5, x1 + 0.5, y1 + 0.5], "citation")
    assert c["text"].strip("[]") in out["text"]
    assert out["regions"]


def test_annotations_roundtrip(ann_dir):
    g = _gold()
    c, r = g["citations"][0], g["references"][-1]
    a1 = review.add_annotation(PID, {"kind": "retarget", "id": c["id"], "targets": [r["id"]], "note": "x"})
    assert a1["id"] == "a1" and a1["item"]["text"] == c["text"] and a1["targets"][0]["xml_id"] == r["xml_id"]
    a2 = review.add_annotation(PID, {"kind": "flag", "type": "reference", "id": r["id"], "problem": "wrong-extent"})
    a3 = review.add_annotation(PID, {"kind": "add", "type": "heading", "level": 2, "text": "T",
                                     "regions": [{"page": 0, "box": [1, 2, 3, 4]}]})
    assert [a2["id"], a3["id"]] == ["a2", "a3"]
    review.delete_annotation(PID, "a2")
    saved = json.loads((ann_dir / f"{PID}.json").read_text())
    assert [a["id"] for a in saved["annotations"]] == ["a1", "a3"]
    assert saved["annotations"][0]["against"]["pdf_sha256"]


@pytest.mark.parametrize("body", [
    {"kind": "add", "type": "citation", "text": "1", "regions": [{"page": 0, "box": [0, 0, 1, 1]}]},  # no target, no note
    {"kind": "flag", "type": "citation", "id": "c99999", "problem": "other"},
    {"kind": "flag", "type": "citation", "id": "c1", "problem": "nonsense"},
    {"kind": "edit"},
])
def test_bad_annotations_rejected(ann_dir, body):
    with pytest.raises(review.BadRequest):
        review.add_annotation(PID, body)
