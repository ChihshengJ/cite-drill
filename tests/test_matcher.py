from cite_drill.align.matcher import Matcher
from cite_drill.align.normalize import norm, normalize


def test_normalize_folds_hyphenation_ligatures_and_diacritics():
    pdf = "Stat￾ins ﬁnd Ordóñez ［１］ orien-\r\ntações"
    s, idx = normalize(pdf)
    assert s == "statinsfindordonez1orientacoes"
    assert pdf[idx[s.index("ordonez")]] == "O"


def test_split_paragraph_followed_across_insertion():
    para = norm("The beneficial impact of statins in CIN prevention has been largely demonstrated. "
                "Statins have been suggested to enhance endothelial function and reduce oxidative stress.")
    half = len(para) // 2
    noise = norm("Figure 3 caption: completely unrelated words about mitochondria and dendrites " * 5)
    stream = norm("Some earlier text in the introduction section. ") + para[:half] + noise + para[half:] + norm(" Trailing.")
    al = Matcher(stream).align(para)
    assert al.score == 1.0
    assert al.mapping[half - 1] < stream.index(noise) < al.mapping[half]


def test_echo_near_anchor_does_not_capture_the_start():
    # a short echo of the paragraph's opening (e.g. a figure title) sits right before
    # the paragraph's second half; the real first half is further back
    para = norm("The control of H19 transcription appears to be complex and the role of androgens in "
                "controlling H19 has previously been reported and we corroborated that.")
    cut = 60
    stream = (para[:cut] + norm("unrelated figure text " * 60) + norm("The control of H19 transcription")
              + norm("more figure text ") + para[cut:])
    al = Matcher(stream).align(para)
    assert al.mapping[0] == 0
    assert al.score > 0.95


def test_shared_suffix_does_not_win_over_distinctive_title():
    shared = norm("In: YÁÑEZ, Mirta; BOBES, Marilyn (Comps.). Estatuas de sal. La Habana: Unión, 2008.")
    a = norm("BEHAR, Ruth. Cuando el amor se ausenta. ") + shared
    b = norm("BOUDET, Rosa Ileana. Potosí 11. Dirección equivocada. ") + shared
    stream = b + a
    al = Matcher(stream).align(a, ragged=False)
    start = min(j for j in al.mapping if j >= 0)
    assert start == len(b)


def test_cyrillic_transliterates_like_russian_reference_lists():
    # Russian XML gives references in transliteration; the PDF prints them in Cyrillic
    cyr = "Давыдович М.Г., Павлов В.Н., и др. Гиперпаратиреоз: диагностика // Ожирение и метаболизм"
    lat = "DavydovichM.G., PavlovV.N., i dr. Giperparatireoz: diagnostika // Ozhirenie i metabolizm"
    assert norm(cyr) == norm(lat)
    s, idx = normalize("Щука")
    assert s == "shchuka" and idx[:4] == [0, 0, 0, 0]
