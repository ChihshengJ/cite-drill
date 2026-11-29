from pathlib import Path

from cite_drill.sources import jats

XML = """<article xml:lang="en"><front><article-meta><title-group><article-title>T</article-title></title-group>
</article-meta></front><body><sec><title>Intro</title>
<p>As shown [<xref ref-type="bibr" rid="r1">1</xref>–<xref ref-type="bibr" rid="r3">3</xref>] and
<xref ref-type="bibr" rid="r2 r3">2,3</xref>.</p></sec></body>
<back><ref-list><title>References</title>
<ref id="r1"><label>1</label><element-citation><person-group><name><surname>Smith</surname></name></person-group>
<article-title>Alpha</article-title><year>2020</year><pub-id pub-id-type="pmid">123</pub-id>
<pub-id pub-id-type="doi" assigning-authority="pmc">10.1/x</pub-id></element-citation></ref>
<ref id="r2"><label>2</label><mixed-citation>Jones K. Beta. 2019.</mixed-citation></ref>
<ref id="r3"><label>3</label><mixed-citation>Lee A. Gamma. 2018.</mixed-citation></ref>
</ref-list></back></article>"""


def test_ranges_merge_and_unprinted_ids_dropped(tmp_path: Path):
    f = tmp_path / "a.xml"
    f.write_text(XML)
    p = jats.parse(f)
    xs = [x for u in p.units for x in u.xrefs]
    assert [x.rids for x in xs] == [["r1", "r2", "r3"], ["r2", "r3"]]
    assert xs[0].merged == 2
    r1 = p.references[0]
    assert r1.fields == {"first_author": "Smith", "title": "Alpha", "year": "2020"}
    assert "123" not in r1.text and "10.1/x" not in r1.text
    assert [h.title for h in p.headings] == ["Intro", "References"]
