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


DOI_METADATA = """<article xml:lang="ru"><front><article-meta><title-group><article-title>T</article-title></title-group>
</article-meta></front><body><p>x</p></body><back><ref-list>
<ref id="c1"><element-citation publication-type="journal">
<name><surname>Tsou</surname><given-names>Christina</given-names></name>
<name><surname>Bosworth</surname><given-names>Hayden B.</given-names></name>
<name><surname>Rozhinskaia</surname><given-names>L Ia</given-names></name>
<name><surname>D</surname><given-names>D</given-names></name><name><surname>E</surname><given-names>E</given-names></name>
<name><surname>F</surname><given-names>F</given-names></name><name><surname>G</surname><given-names>G</given-names></name>
<article-title>Effectiveness of Telehealth</article-title><source>J Med Internet Res</source>
<year>2021</year><month>09</month><fpage>e30632</fpage><volume>23</volume><issue>11</issue>
<pub-id pub-id-type="doi">10.2196/30632</pub-id><pub-id pub-id-type="pmid">34842537</pub-id>
</element-citation></ref></ref-list></back></article>"""


def test_element_citation_align_text_reads_like_print(tmp_path: Path):
    f = tmp_path / "a.xml"
    f.write_text(DOI_METADATA)
    r = jats.parse(f).references[0]
    # initials, the first three of a long author list, no month, printed field order, no PMID
    assert r.align_text == ("Tsou C Bosworth H B Rozhinskaia L Ia Effectiveness of Telehealth J Med Internet Res "
                            "2021 23 11 e30632 10.2196/30632")
    assert "Christina" in r.text  # the gold keeps the XML text
