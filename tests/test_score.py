"""Scoring rules on small synthetic papers."""

from cite_drill.score import score_paper, summarise, text_rules


def R(page, x0, y0, x1, y1):
    return [{"page": page, "box": [x0, y0, x1, y1]}]


def gold():
    return {
        "id": "t", "coverage": {"references": "complete", "citations": "complete", "outline": "complete"},
        "references": [
            {"id": "r1", "fields": {"first_author": "Smith", "year": "2020", "title": "Alpha beta"},
             "text": "Smith J. Alpha beta. 2020.", "regions": R(5, 50, 100, 500, 120)},
            {"id": "r2", "fields": {"year": "2019"}, "text": "Jones K. Gamma. 2019.", "regions": R(5, 50, 125, 500, 145)},
            {"id": "r3", "fields": {}, "text": "Lee A. Delta. 2018.", "regions": R(5, 50, 150, 500, 170)},
        ],
        "citations": [
            # "Smith (2020)": publisher tagged only "2020"
            {"id": "c1", "text": "Smith (2020)", "core": {"text": "2020", "regions": R(0, 140, 100, 160, 110)},
             "regions": R(0, 100, 100, 165, 110), "targets": ["r1"], "tier": "explicit", "source": "xml", "style": "author-year"},
            # "[2, 3]": two xrefs
            {"id": "c2", "text": "[2", "core": {"text": "2", "regions": R(0, 201, 200, 205, 210)},
             "regions": R(0, 200, 200, 205, 210), "targets": ["r2"], "tier": "explicit", "source": "xml", "style": "numeric"},
            {"id": "c3", "text": "3]", "core": {"text": "3", "regions": R(0, 209, 200, 213, 210)},
             "regions": R(0, 209, 200, 214, 210), "targets": ["r3"], "tier": "explicit", "source": "xml", "style": "numeric"},
            # a bare year: don't-care for detection
            {"id": "c4", "text": "(2019)", "core": {"text": "2019", "regions": R(1, 100, 100, 120, 110)},
             "regions": R(1, 98, 100, 122, 110), "targets": ["r2"], "tier": "contextual", "source": "xml", "style": "author-year"},
        ],
        "outline": [
            {"title": "Introduction", "level": 1, "page": 0, "y": 50, "optional": False},
            {"title": "Methods", "level": 1, "page": 1, "y": 50, "optional": False},
            {"title": "Acknowledgements", "level": 1, "page": 4, "y": 50, "optional": True},
        ],
    }


def test_references_fields_and_text_fallback():
    pred = {"references": [
        {"id": "a", "regions": R(5, 50, 100, 500, 120), "fields": {"year": "2020", "title": "Alpha  Beta"}},
        # boxes 12 pt off (IoU < 0.5) but the right text: matched by the text fallback
        {"id": "b", "regions": R(5, 50, 137, 500, 157), "text": "Jones K. Gamma. 2019."},
        {"id": "c", "regions": R(5, 50, 300, 500, 320)},
    ]}
    s = score_paper(gold(), pred)
    assert s["t1"]["tp"] == 2 and s["t1"]["tp_geometry"] == 1 and s["t1"]["pred"] == 3
    t2 = summarise(s)["t2"]
    assert "first_author" not in t2  # not produced by this extractor → not scored
    assert t2["title"]["soft"] == 1.0 and t2["title"]["strict"] == 0.0
    assert t2["year"]["n"] == 2 and t2["year"]["strict"] == 0.5  # b gives no year


def test_references_match_on_start_and_end_line():
    # gold r2 is one block over two lines, 125-145; a prediction gives one tight box per line
    lines = R(5, 50, 126, 500, 133) + R(5, 60, 137, 300, 144)
    pred = {"references": [{"id": "a", "regions": lines}]}
    assert score_paper(gold(), pred)["t1"]["tp_geometry"] == 1
    # starts a line late (misses the first line), or runs a line into r3: not by position
    for regions in (R(5, 60, 137, 300, 144), lines + R(5, 50, 151, 500, 158)):
        assert score_paper(gold(), {"references": [{"id": "a", "regions": regions}]})["t1"]["tp"] == 0
    # same lines, other column
    assert score_paper(gold(), {"references": [{"id": "a", "regions": R(5, 520, 126, 560, 144)}]})["t1"]["tp"] == 0


def test_citation_extents_groups_and_tiers():
    pred = {"references": [{"id": "a", "regions": R(5, 50, 100, 500, 120)},
                           {"id": "b", "regions": R(5, 50, 125, 500, 145)},
                           {"id": "c", "regions": R(5, 50, 150, 500, 170)}],
            "citations": [
                {"id": "p1", "regions": R(0, 100, 100, 165, 110), "targets": ["a"],
                 "landing": {"page": 5, "x": 50, "y": 99}},  # the full extent
                {"id": "p2", "regions": R(0, 200, 200, 214, 210), "targets": ["b", "c"]},  # "[2, 3]" as one
                {"id": "p3", "regions": R(1, 100, 100, 120, 110), "targets": ["b"]},  # the contextual year
                {"id": "p4", "regions": R(2, 100, 100, 120, 110)},  # nothing there
            ]}
    s = score_paper(gold(), pred)
    assert s["t3"] == {"gold": 3, "tp_gold": 3, "pred": 3, "tp_pred": 2, "extent": 3.0}  # p3 don't-care, p4 FP
    assert s["errors"]["fp"] == ["p4"]
    t4 = s["t4"]["explicit"]
    assert t4["identity"] == 3 and t4["identity_n"] == 3
    assert t4["landing"] == 1 and t4["landing_n"] == 1
    assert s["t4"]["contextual"]["identity"] == 1


def test_too_wide_prediction_and_candidates():
    pred = {"references": [{"id": "a", "regions": R(5, 50, 100, 500, 120)},
                           {"id": "b", "regions": R(5, 50, 125, 500, 145)}],
            "citations": [
                {"id": "wide", "regions": R(0, 20, 100, 300, 110), "targets": ["a"]},  # a whole line
                {"id": "cand", "regions": R(1, 100, 100, 120, 110),
                 "candidates": [{"ref": "a"}, {"ref": "b"}]},
            ]}
    s = score_paper(gold(), pred)
    assert s["t3"]["tp_gold"] == 0 and s["errors"]["fp"] == ["wide"]
    assert s["t4"]["contextual"]["identity"] == 0.5  # gold r2 among 2 candidates


def test_outline_optional_and_partial_coverage():
    pred = {"outline": [{"title": "1. Introduction", "level": 1, "page": 0, "y": 55},
                        {"title": "Acknowledgements", "level": 2, "page": 4, "y": 50},
                        {"title": "Stray", "level": 1, "page": 3, "y": 10}]}
    s = score_paper(gold(), pred)
    assert s["t5"] == {"gold": 2, "tp_gold": 1, "pred": 2, "tp_pred": 1, "level": 1, "landing_n": 1, "landing": 1}
    g = gold()
    g["coverage"]["outline"] = "partial"
    m = summarise(score_paper(g, pred))["t5"]
    assert m["precision"] is None and m["recall"] == 0.5


def test_text_rules():
    assert text_rules("Smith", "smith") == {"strict": False, "soft": True, "levenshtein": True, "ratcliff": True}
    assert text_rules("A long title here", None)["levenshtein"] is False


def test_year_is_enough_whatever_the_publisher_tagged():
    """Frontiers tags "Drew and Couper-Kuhlen's (2014)" as a whole and links only the year: covering
    the year counts, and ``extent`` shows how much of the citation was covered (2026-11-29)."""
    g = gold()
    g["citations"] = [{"id": "c1", "text": "Drew (2014)", "core": {"text": "Drew (2014)", "regions": R(0, 100, 100, 160, 110)},
                       "key": {"text": "2014", "regions": R(0, 135, 100, 155, 110)},
                       "regions": R(0, 100, 100, 160, 110), "targets": ["r1"], "tier": "explicit", "source": "xml",
                       "style": "author-year"}]
    year_only = {"citations": [{"id": "p", "regions": R(0, 133, 100, 158, 110)}]}
    s = summarise(score_paper(g, year_only))["t3"]
    assert s["recall"] == 1.0 and s["precision"] == 1.0
    assert abs(s["extent"] - 25 / 60) < 0.01


def xgold():
    g = gold()
    g["coverage"]["crossrefs"] = "complete"
    g["targets"] = [
        {"id": "t1", "kind": "fig", "label": "Figure 2", "regions": R(3, 50, 100, 500, 400)},  # the whole float
        {"id": "t2", "kind": "sec", "label": "3", "regions": R(4, 50, 60, 300, 72)},
    ]
    g["crossrefs"] = [
        # "Figure 2b": the number is the key
        {"id": "x1", "kind": "fig", "text": "Figure 2b", "key": {"text": "2", "regions": R(0, 140, 300, 145, 310)},
         "regions": R(0, 100, 300, 150, 310), "targets": ["t1"], "source": "xml"},
        {"id": "x2", "kind": "sec", "text": "Section 3", "key": {"text": "3", "regions": R(1, 140, 300, 145, 310)},
         "regions": R(1, 100, 300, 145, 310), "targets": ["t2"], "source": "inferred"},
        # "Figure S1": supplementary, don't-care
        {"id": "x3", "kind": "fig", "text": "Figure S1", "key": {"text": "S1", "regions": R(2, 140, 300, 150, 310)},
         "regions": R(2, 100, 300, 150, 310), "targets": [], "source": "inferred", "optional": True},
    ]
    return g


def test_crossrefs_detection_kind_and_landing():
    pred = {"crossrefs": [
        # lands 10 pt above the float: counts
        {"id": "p1", "kind": "fig", "regions": R(0, 100, 300, 150, 310), "landing": {"page": 3, "x": None, "y": 90}},
        # right marker, wrong kind, lands on the wrong page
        {"id": "p2", "kind": "table", "regions": R(1, 138, 300, 146, 310), "landing": {"page": 2, "x": None, "y": 60}},
        {"id": "p3", "kind": "fig", "regions": R(2, 100, 300, 150, 310)},  # don't-care
        {"id": "p4", "kind": "fig", "regions": R(5, 100, 300, 150, 310)},  # false positive
    ]}
    s = summarise(score_paper(xgold(), pred))["t6"]
    assert (s["precision"], s["recall"]) == (round(2 / 3, 4), 1.0)
    assert s["kind"] == 0.5 and s["landing"] == 0.5 and s["landing_e2e"] == 0.5
    assert s["by_kind"]["fig"] == {"n": 1, "detected": 1.0, "landing_e2e": 1.0}
    g = xgold()
    g["coverage"]["crossrefs"] = "none"
    assert "t6" not in score_paper(g, pred)
