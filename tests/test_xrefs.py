"""Cross-references (T6): what the JATS side records, and the text rules of align/xrefs.py."""

from pathlib import Path

from cite_drill.align.xrefs import MENTION, CrossrefBuilder, label_number
from cite_drill.sources import jats

XML = """<article xml:lang="en"><front><article-meta><title-group><article-title>T</article-title></title-group>
</article-meta></front><body>
<sec id="s1"><title>2.1 Methods</title>
<p>See <xref ref-type="fig" rid="f1">Figure 1</xref> and <xref ref-type="table" rid="t1">1</xref>, solved by
<disp-formula id="e1"><label>(3)</label><mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML"><mml:mi>x</mml:mi>
</mml:math></disp-formula> as in <xref ref-type="disp-formula" rid="e1">Eq. 3</xref>.</p>
<fig id="f1"><label>Figure 1</label><caption><title>A map.</title><p>Of places.</p></caption></fig>
<table-wrap id="t1"><caption><p><bold>Table 1:</bold> Counts.</p></caption></table-wrap>
</sec>
<sec><title>Results</title><p>As in <xref ref-type="sec" rid="s1">Section 2.1</xref>.</p></sec>
</body></article>"""


def test_crossrefs_and_targets(tmp_path: Path):
    f = tmp_path / "a.xml"
    f.write_text(XML)
    p = jats.parse(f)
    xs = [(x.kind, x.xml_text, x.rids) for u in p.units for x in u.crossrefs]
    assert xs == [("fig", "Figure 1", ["f1"]), ("table", "1", ["t1"]), ("disp-formula", "Eq. 3", ["e1"]),
                  ("sec", "Section 2.1", ["s1"])]
    t = p.targets
    assert t["f1"].caption == "Figure 1 A map. Of places."
    assert t["t1"].label == "Table 1"  # the label inside the caption (Ubiquity journals)
    assert t["s1"].label == "2.1" and t["s1"].heading == 0  # numbered in the title
    assert t["_h1"].kind == "sec"  # sections without an id are targets too, for untagged mentions
    e1 = t["e1"]
    u = p.units[e1.unit]
    assert u.text[e1.span[0]:e1.span[1]].startswith("(3)")
    # the unit text is what it was before cross-references were recorded
    assert "See Figure 1 and 1, solved by" in u.text


def test_label_numbers():
    assert label_number("Figure 2") == "2"
    assert label_number("(3)") == "3"
    assert label_number("Appendix A") == "A"
    assert label_number("图1") == "1"
    assert label_number("Table S2") == "S2"
    assert label_number(None) is None


def test_mentions():
    found = [(m.group("word"), m.group("num")) for m in MENTION.finditer(
        "see Fig. 2b and Table 1; Abb. 4 shows; in Section 3.2; two sections a and b; Figure S1")]
    assert found == [("Fig", "2b"), ("Table", "1"), ("Abb", "4"), ("Section", "3.2"), ("Figure", "S1")]


def test_full_span_takes_the_label_word_and_panel():
    text = "as shown in Fig. 2b), and"
    s = text.index("2")
    fs, fe = CrossrefBuilder._full_span(text, s, s + 1)
    assert text[fs:fe] == "Fig. 2b"
    text = "Eq. (4) gives"
    s = text.index("4")
    fs, fe = CrossrefBuilder._full_span(text, s, s + 1)
    assert text[fs:fe] == "Eq. (4)"
