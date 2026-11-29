from cite_drill.manifest import split_of


def test_split_is_stable_and_about_two_to_one():
    entries = [{"id": f"x-{i}", "licence": "CC-BY-4.0"} for i in range(3000)]
    splits = [split_of(e) for e in entries]
    assert splits == [split_of(e) for e in entries]
    assert 0.30 < splits.count("test") / len(splits) < 0.37


def test_split_keeps_recorded_value_and_sends_closed_licences_to_dev():
    assert split_of({"id": "a", "licence": "CC-BY-4.0", "split": "dev"}) == "dev"
    test_id = next(f"y-{i}" for i in range(100) if split_of({"id": f"y-{i}", "licence": "CC-BY-4.0"}) == "test")
    assert split_of({"id": test_id, "licence": "publisher"}) == "dev"
