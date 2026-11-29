"""Human annotations are matched back to gold by anchor and get a status."""

from cite_drill.patch import apply


def _reg(page, x0, y0, x1, y1):
    return [{"page": page, "box": [x0, y0, x1, y1]}]


def _gold():
    return {
        "provenance": {},
        "blocks": [{"id": "b1"}],
        "references": [
            {"id": "r1", "xml_id": "B1", "fields": {"first_author": "Ailes"}, "text": "Ailes, K 2020 The Performance",
             "regions": _reg(5, 50, 100, 500, 110)},
            {"id": "r2", "xml_id": "B2", "fields": {"first_author": "Venuti"}, "text": "Venuti, L 2008 Invisibility",
             "regions": _reg(5, 50, 120, 500, 130)},
        ],
        "citations": [
            {"id": "c1", "text": "(Ailes, 2020)", "core": {"text": "Ailes, 2020", "regions": _reg(0, 100, 100, 150, 110)},
             "style": "author-year", "regions": _reg(0, 98, 100, 152, 110), "targets": ["r1"], "tier": "explicit",
             "source": "xml", "context": "body"},
            {"id": "c2", "text": "(Venuti, 2008)", "core": {"text": "Venuti, 2008", "regions": _reg(1, 100, 100, 150, 110)},
             "style": "author-year", "regions": _reg(1, 98, 100, 152, 110), "targets": ["r2"], "tier": "explicit",
             "source": "xml", "context": "body"},
        ],
        "outline": [
            {"title": "Introduction", "level": 1, "page": 0, "y": 50, "regions": _reg(0, 50, 50, 150, 60),
             "context": "body", "optional": False},
            {"title": "Author contributions", "level": 1, "page": 4, "y": 50, "regions": _reg(4, 50, 50, 150, 60),
             "context": "back", "optional": True},
        ],
    }


def test_add_retarget_flag_statuses():
    anns = [
        # a year-only citation the XML missed: contextual, inserted in reading order
        {"id": "a1", "kind": "add", "type": "citation", "text": "(2020: 241)", "regions": _reg(0, 300, 200, 340, 210),
         "targets": [{"id": "r1", "xml_id": "B1"}]},
        # a citation with no reference entry
        {"id": "a2", "kind": "add", "type": "citation", "text": "1995", "regions": _reg(1, 300, 300, 320, 310),
         "targets": [], "note": "not in the references"},
        # already in gold
        {"id": "a3", "kind": "add", "type": "citation", "text": "Ailes, 2020", "regions": _reg(0, 100, 100, 150, 110),
         "targets": [{"id": "r1", "xml_id": "B1"}]},
        {"id": "a4", "kind": "retarget", "item": {"id": "c2", "regions": _reg(1, 98, 100, 152, 110)},
         "targets": [{"id": "r1", "xml_id": "B1"}]},
        {"id": "a5", "kind": "flag", "problem": "not-an-item",
         "item": {"type": "heading", "id": "h2", "text": "Author contributions", "regions": _reg(4, 50, 50, 150, 60)}},
        {"id": "a6", "kind": "flag", "problem": "wrong-place",
         "item": {"type": "heading", "id": "h1", "text": "Introduction", "regions": _reg(0, 50, 50, 150, 60)}},
        {"id": "a7", "kind": "add", "type": "heading", "text": "ACKNOWLEDGMENTS", "level": 1,
         "regions": _reg(4, 50, 300, 150, 310)},
    ]
    g, st = apply(_gold(), anns)
    s = {x["id"]: x["status"] for x in st}
    assert s == {"a1": "applied", "a2": "applied", "a3": "covered", "a4": "applied", "a5": "resolved",
                 "a6": "applied", "a7": "applied"}
    by_text = {c["text"]: c for c in g["citations"]}
    assert by_text["(2020: 241)"]["tier"] == "contextual" and by_text["(2020: 241)"]["source"] == "human"
    assert by_text["1995"]["tier"] == "unlinked" and by_text["1995"]["targets"] == []
    assert by_text["(Venuti, 2008)"]["targets"] == ["r1"]
    assert [c["id"] for c in g["citations"]] == ["c1", "c2", "c3", "c4"]
    assert [c["text"] for c in g["citations"]] == ["(Ailes, 2020)", "(2020: 241)", "(Venuti, 2008)", "1995"]
    assert [h["title"] for h in g["outline"]] == ["Author contributions", "ACKNOWLEDGMENTS"]
    assert g["outline"][1]["optional"] is True
    assert g["provenance"]["annotations"] == {"applied": 5, "covered": 1, "resolved": 1}
