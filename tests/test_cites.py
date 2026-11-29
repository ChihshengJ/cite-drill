"""Full extents, tiers and untagged mentions (cases from the P0 review, 2026-11-29)."""

from pathlib import Path

from cite_drill.align import cites
from cite_drill.sources import jats

HEAD = '<article xml:lang="de"><front><article-meta><title-group><article-title>T</article-title></title-group></article-meta></front>'
REFS = """<back><ref-list><title>Literatur</title>
<ref id="CR18"><mixed-citation><string-name><surname>Geels</surname>, <given-names>Frank W.</given-names></string-name>. <year>2004</year>. <article-title>From sectoral systems</article-title>.</mixed-citation></ref>
<ref id="CR19"><mixed-citation><string-name><surname>Geels</surname>, <given-names>Frank W.</given-names></string-name>, und <string-name><surname>Schot</surname>, <given-names>Johan</given-names></string-name>. <year>2007</year>. <article-title>Typology of sociotechnical transition pathways</article-title>.</mixed-citation></ref>
<ref id="B10"><mixed-citation>ALONSO, Dora. Gente de mar. La Habana: Gente Nueva, 1977a.</mixed-citation></ref>
<ref id="B11"><mixed-citation>ALONSO, Dora. Una. La Habana: Arte y Literatura, 1977b.</mixed-citation></ref>
<ref id="B51"><mixed-citation>HERNÁNDEZ HORMILLA, Helen. Mujeres en crisis. La Habana: Acuario, 2011.</mixed-citation></ref>
<ref id="B63"><mixed-citation>MONTERO, Susana. De la conquista de la escritura. Lectora, n. 5-6, 1999-2000.</mixed-citation></ref>
<ref id="B30"><mixed-citation>TAO-CHENG, J. H. Ultrastructural localization. 2009.</mixed-citation></ref>
</ref-list></back></article>"""


def _paper(tmp_path: Path, body: str) -> jats.JatsPaper:
    f = tmp_path / "a.xml"
    f.write_text(HEAD + "<body><sec><title>Einleitung</title>" + body + "</sec></body>" + REFS)
    return jats.parse(f)


def _full(jp, k=0):
    u = next(u for u in jp.units if u.xrefs)
    keys = {r.id: cites.ref_key(r) for r in jp.references}
    x = u.xrefs[k]
    ks = [keys[r] for r in x.rids]
    s, e = cites.full_span(u, k, ks)
    return u.text[s:e], cites.tier(u.text[s:e], ks, False, u.text[cites.group_start(u.text, s):s])


def test_year_only_xref_extends_over_authors(tmp_path):
    jp = _paper(tmp_path, '<p>So zeigen Geels und Schot <xref ref-type="bibr" rid="CR19">2007</xref>, dass.</p>')
    assert _full(jp) == ("Geels und Schot 2007", "explicit")


def test_range_suffix_and_locator(tmp_path):
    jp = _paper(tmp_path, '<p>reconhece <xref ref-type="bibr" rid="B63">Montero (1999</xref>-2000, p. 12), e '
                          '(<xref ref-type="bibr" rid="B10">ALONSO, 1977</xref>a).</p>')
    assert _full(jp, 0)[0] == "Montero (1999-2000, p. 12)"
    assert _full(jp, 1)[0] == "(ALONSO, 1977a)"


def test_bare_year_is_contextual_but_grouped_year_is_explicit(tmp_path):
    jp = _paper(tmp_path, '<p>Geels argues this (<xref ref-type="bibr" rid="CR18">2004</xref>). '
                          'See (<xref ref-type="bibr" rid="CR18">Geels 2004</xref>, '
                          '<xref ref-type="bibr" rid="CR19">2007</xref>).</p>')
    assert _full(jp, 0) == ("(2004)", "contextual")
    assert _full(jp, 2)[1] == "explicit"


def test_hyphenated_surname_is_explicit(tmp_path):
    jp = _paper(tmp_path, '<p>as found (<xref ref-type="bibr" rid="B30">Tao-Cheng et al., 2009</xref>).</p>')
    assert _full(jp)[1] == "explicit"


def test_untagged_mentions(tmp_path):
    jp = _paper(tmp_path, '<p>vgl. auch Geels 2007, S. 406, und Hernández Hormilla (2011, p. 68); '
                          'tagged <xref ref-type="bibr" rid="CR18">Geels 2004</xref>; ambiguous Alonso (1977); '
                          'not a citation: met Holman in 2025.</p>')
    u = jp.units[0]
    keys = [cites.ref_key(r) for r in jp.references]
    ms, amb = cites.untagged_mentions(u, keys)
    assert [(u.text[m.start:m.end], m.ref) for m in ms] == [("Geels 2007", "CR19"), ("Hernández Hormilla (2011", "B51")]
    assert amb == 1  # Alonso 1977: a or b


def test_back_matter_headings_are_optional(tmp_path):
    f = tmp_path / "b.xml"
    f.write_text(HEAD + '<body><sec><title>Results</title><p>x</p></sec>'
                 '<sec sec-type="data-availability"><title>Data Availability Statement</title><p>y</p></sec></body>'
                 '<back><ack><title>Acknowledgements</title><p>z</p></ack>'
                 '<sec><title>Funding Information</title><p>w</p></sec></back></article>')
    jp = jats.parse(f)
    assert {h.title: h.optional for h in jp.headings} == {
        "Results": False, "Data Availability Statement": True, "Acknowledgements": True, "Funding Information": True}


def test_marker_naming_another_entry_is_detected(tmp_path):
    jp = _paper(tmp_path, '<p>segundo <xref ref-type="bibr" rid="B10">Hernández Hormilla (2011</xref>).</p>')
    text, t = _full(jp)
    assert t == "contextual"  # the marker does not name its (wrong) target...
    keys = [cites.ref_key(r) for r in jp.references]
    by_id = {k.id: k for k in keys}
    assert cites.better_ref(text, by_id["B10"], keys) == "B51"  # ...it names exactly one other entry


def test_marker_naming_more_authors_of_another_entry(tmp_path):
    # the publisher linked "Brito e Zavam (2017)" to a Brito 2017 entry; the printed citation
    # is "Cavalcante, Brito e Zavam (2017)"
    refs = [jats.Reference("B3", 0, None, "BRITO, Mariza; FALCÃO, Maria. Apelo. 2017.", "mixed", {}, 0),
            jats.Reference("B5", 1, None, "CAVALCANTE, Mônica. Por uma análise. 2019.", "mixed", {}, 0),
            jats.Reference("B7", 2, None, "CAVALCANTE, Mônica; BRITO, Mariza; ZAVAM, Aurea. Intertextualidade. 2017.",
                           "mixed", {}, 0)]
    keys = {r.id: cites.ref_key(r) for r in refs}
    text = "segundo Cavalcante, Brito e Zavam (2017)."
    s = cites.extend_back(text, text.index("Brito"), 0, [keys["B3"]], frozenset().union(*(k.names for k in keys.values())))
    assert text[s:] .startswith("Cavalcante, Brito")
    assert cites.better_ref("Cavalcante, Brito e Zavam (2017)", keys["B3"], list(keys.values())) == "B7"
    assert cites.better_ref("Cavalcante, Brito e Zavam (2017)", keys["B5"], list(keys.values())) == "B7"
    assert cites.better_ref("Cavalcante, Brito e Zavam (2017)", keys["B7"], list(keys.values())) is None
    assert cites.better_ref("Cavalcante (2019)", keys["B5"], list(keys.values())) is None


def test_name_before_a_parenthetical_marker_is_not_absorbed():
    r = jats.Reference("B23", 0, None, "Holman, B and Moon, H P 2025 We Are the Dinosaur", "mixed", {}, 0)
    k = cites.ref_key(r)
    text = "with Hannah Moon (Holman & Author, 2025)"
    s = cites.extend_back(text, text.index("Holman"), 0, [k], frozenset(k.names))
    assert text[s:].startswith("(Holman")


def test_coauthor_is_not_a_first_author():
    refs = [jats.Reference("B41", 0, None, "Hausendorf H. Mondada L. (2017). Becoming the next client.", "mixed",
                           {"first_author": "Hausendorf", "year": "2017"}, 0),
            jats.Reference("B80", 1, None, "Mondada L. (2017). Freine et braque.", "mixed",
                           {"first_author": "Mondada", "year": "2017"}, 0)]
    keys = [cites.ref_key(r) for r in refs]
    assert cites.better_ref("(Hausendorf and Mondada, 2017)", keys[0], keys) is None


def test_two_author_marker_prefers_the_two_author_entry():
    refs = [jats.Reference(i, n, None, t, "mixed", {}, 0) for n, (i, t) in enumerate([
        ("B24", "SOUZA-SANTOS, José; BRITO, Mariza; CAVALCANTE, Mônica. Plágio. 2019."),
        ("B25", "SOUZA-SANTOS, José; CAVALCANTE, Mônica. O plágio. 2019."),
        ("B26", "SOUZA-SANTOS, José; NOBRE, Kennedy. Intertextualidades. 2019.")])]
    keys = [cites.ref_key(r) for r in refs]
    assert cites.better_ref("Souza-Santos e Cavalcante (2019)", keys[2], keys) == "B25"
