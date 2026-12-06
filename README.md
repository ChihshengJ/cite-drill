# cite-drill

A benchmark for finding and linking citations in scholarly PDFs, with an emphasis on unusual
layouts, multi-block reference sections, humanities citation styles and multilingual papers. It
scores reference segmentation, reference parsing, in-text citation detection, citation →
reference linking (by identity and by where the jump lands on the page), outline extraction,
cross-references, and title and author detection.

Gold data is built without human annotation: publisher JATS is aligned to the PDF, and only
papers that pass consistency checks are kept. A person spot-checks the result in a review app and
can correct it; nobody labels from scratch.

Any extractor can be scored through an adapter. The repo ships adapters for
[hover](https://github.com/ChihshengJ/hover), for the PDF's own link annotations
(`native_links`) and for its bookmarks (`native_outline`).

## Dataset

137 papers with gold data, 98 in `dev` and 39 in `test`. Together they hold 7,339 references,
11,661 in-text citations, 2,196 required headings and 2,095 required cross-references on 2,373
pages. The cross-references point at 447 figures, 257 tables, 63 numbered equations, 14
appendices and 2,279 sections. 72 of the PDFs have bookmarks.

Papers are tagged by the failure mode they test, not by field, and a paper can carry several tags:

| group | papers (dev / test) | what it tests |
|---|---|---|
| `easy` | 32 (23 / 9) | ordinary life-science papers with numeric or simple author-year citations; catches regressions |
| `ssh` | 51 (35 / 16) | humanities and social-science styles: APA, `(Author Year: page)`, `2020a/b`, entries with no year, archival and classical sources |
| `multilingual` | 41 (32 / 9) | papers in German, Russian, French, Spanish, Portuguese, Chinese and Korean, with their own headings, "et al." forms and full-width brackets; Russian reference lists print each entry in Cyrillic and again in English or transliteration |
| `multiblock` | 21 (14 / 7) | more than one reference list (Primary / Secondary sources, Abbreviated works), or appendices after the references |
| `layout` | 18 (14 / 4) | references set in a different number of columns from the body, reference text under 0.7 of body size, landscape pages, one-column front matter over a two-column body |
| `nolinks` | 54 (40 / 14) | no citation in the PDF links to its reference, so an extractor gets no help from the PDF's own links. Measured as: the PDF has no internal links (links that jump within the document); web and DOI links may be present |

Tags come from the paper itself. `layout` and `multiblock` are measured on the gold data, so a
paper from a "layout-heavy" publisher whose pages turn out ordinary is not tagged `layout`.

| | |
|---|---|
| languages | en 96, de 10, ru 10, fr 6, zh 5, es 4, pt 4, ko 2 |
| citation styles | author-year 72, numeric `[n]` 51, superscript 11, other numeric 3 |
| sources | PubMed Central open access 109, Open Library of Humanities 19, Glossa 5, SciELO 3, PLOS 1 |
| licences | CC BY 4.0 (134), CC BY 3.0 (3) |

The journals range from eLife, PLOS and Nature Communications to Frontiers in Psychology and
Sociology, Synthese, Cognitive Science, Humanities & Social Sciences Communications,
Bundesgesundheitsblatt, Problemy Endokrinologii, Cadernos de Saúde Pública and the Chinese Journal of
Lung Cancer.

**Splits.** Each paper is in `dev` or `test`, about 2:1 by `sha1(id)`, so adding papers never moves
existing ones. The split is recorded in the manifest. A paper whose PDF licence isn't CC BY or CC0
always goes to `dev`. Tune on `dev`, and look at `test` only to report numbers.

**Files.**
- `manifest/papers.jsonl`: each paper's source, XML and PDF URLs, sha256, licence, language,
  tags and split.
- `gold/<id>.json`: the gold data (`schema/gold.schema.json`).
- `annotations/<id>.json`: human corrections, applied on top of the generated gold.
- `manifest/rejected.jsonl`: candidates that failed the quality filter, with the checks they
  failed and why.
- `results/`: committed baseline scores.

PDFs are never committed. `fetch` downloads them by URL into a local cache and checks their sha256.

## Usage

```sh
uv sync
uv run cite-drill fetch                 # JATS + PDF into ~/.cache/cite-drill (CITE_DRILL_CACHE overrides)
uv run cite-drill align --write-gold    # align, run the quality filter, write gold/<id>.json for papers that pass
uv run cite-drill review                # http://127.0.0.1:8765/: gold over the pages, plus annotation
uv run cite-drill run --adapter hover                 # predictions → runs/pred/<adapter>/
uv run cite-drill score --adapter hover               # print the scores; --save writes results/<adapter>.json
uv run cite-drill compare results/hover.json new.json # change per group, and the papers that got worse
uv run pytest
```

`run` and `score` take paper ids, `--tag <group>` and `--split dev|test`. Scores are reported for
all papers and per group, split, language and citation style.

The `hover` adapter runs `bun scripts/extract.ts` in a hover checkout (`HOVER_DIR`, default
`~/hover`). Its version is `extract.ts`'s version plus hover's commit.

To score another extractor, add an adapter in `src/cite_drill/adapters/` that writes predictions
in the form of `schema/prediction.schema.json`. An adapter only fills the tasks its extractor
attempts, and is scored only on those.

### Reviewing and annotating

`cite-drill review` shows the gold data over the rendered pages:
- Click a citation to see the reference(s) it links to, or a reference to see every citation of it.
- Step through citations with `j` / `k`.

Corrections are saved to `annotations/<id>.json` (committed). They sit on top of the generated
gold and never edit it:

- **Add missing**: press `c` / `r` / `h` (or use the toolbar) and drag a box over the citation,
  reference or heading. The box snaps to the characters inside it. If the item wraps onto another
  line, <kbd>Shift</kbd>+drag over the rest to add a second box. For a citation, then click the
  reference(s) it points to.
- **Change targets**: select a citation, choose *Change targets…*, then click the right
  reference(s).
- **Flag as wrong**: select any box and choose the problem (wrong place, wrong extent, wrong target,
  not an item), with an optional note.

Each annotation stores its anchor (text, regions, the XML ids of the targets) and the gold build
and PDF it was made against. `cite-drill align` matches each one back to the new gold by anchor
(not by item id), applies it, and gives it a status, which is shown in the app and printed by
`align`:

| status | meaning |
|---|---|
| `applied` | the item was added, retargeted or removed |
| `covered` | the aligner now produces the added item itself |
| `resolved` | the flagged problem is gone |
| `open`, `conflict`, `stale` | needs a code fix or a decision |

Items you add are stored with `"source": "human"`.

## Tasks and metrics

| task | a prediction counts when | reported |
|---|---|---|
| T1 references | it starts on the entry's first line and ends on its last line (top and bottom within 4 pt, same column), one-to-one. Failing that, the same text (≥ 0.9) on an overlapping region | P / R / F1, `by_geometry` (share matched by start and end line), merged, split |
| T2 fields | first author, year and title, by GROBID's four rules, scored only for fields the extractor produces | strict, soft, Levenshtein ≥ 0.8, Ratcliff/Obershelp ≥ 0.95 |
| T3 citations | it covers half of the citation's *key*, and at most 30% of it lies outside the full citation (+3 pt, plus the gap to neighbouring citations it also covers) | P / R / F1 over `explicit` citations; `extent`: the share of the full citation covered |
| T4 linking | identity: its targets, mapped through T1, equal the gold targets; `candidates` score 1/\|C\|. landing: the jump resolves to a target entry | per tier, of matched citations and end to end |
| T5 outline | same page, title similarity ≥ 0.8 (numbering stripped), on the PDF without its bookmarks | P / R / F1, level accuracy, landing (\|dy\| ≤ 20 pt) |
| T6 cross-references | detection as in T3, keyed on the number (`2` of `Figure 2b`). landing: the jump falls in the target's zone, from 20 pt above it to 3 pt below (x is not checked) | P / R / F1, kind accuracy, landing of matched cross-references and end to end, per kind |
| T7 title and authors | exact and fuzzy title; author-list F1 | not scored yet |

- **Coverage along the text line:** citation coverage is measured horizontally along the text
  line, not by area. Gold uses PDFium's loose character boxes, about twice as tall as the tight
  glyph boxes other tools report.
- **Multiple predictions per citation:** one prediction may cover several citations (`[1, 3]`),
  and several predictions together may cover one (PLOS links `1` and `4` of `[1–4]` separately).
- **Don't-care items:** `contextual` and `unlinked` citations, optional (back-matter)
  headings, and cross-references to targets the PDF doesn't print (supplementary figures, eLife
  figure supplements, online appendices) are don't-care. Matching them neither scores nor costs.
- **Outline without bookmarks:** T5 tests heading detection, so the runner gives the adapter a
  copy of the PDF with its bookmarks removed and takes the outline from that run; every other
  task uses the original PDF. The `native_outline` adapter reads the bookmarks themselves, to show
  how much of T5 they give for free.
- **Partial gold:** where gold is partial (some XML items couldn't be placed), only recall counts.
- **Error lists:** every result file lists, per paper, the false positives, the misses and the
  wrong links.

### What the gold data means

- **Citation extent: core, full and key.**
  - `core` is the publisher's `<xref>`, which is often just the year.
  - `full` is the citation as a reader sees it: `Geels und Schot 2007`, `Montero (1999-2000)`,
    `1977a`, `(GUERRA, 2008, p. 10)`, `[3]`. Numeric markers don't extend over a name before them
    (`Risman²⁰` stays `20`).
  - `key` is what a prediction must cover: the number of a numeric citation, or the year (with
    `a`/`b`) of an author-year one. Keying on the year rather than the core keeps the score
    independent of how the publisher tagged: one publisher tags `2014`, another
    `Drew and Couper-Kuhlen's (2014)`.
- **Citation tiers.** Each citation records what its marker alone can identify:
  - `explicit`: it holds the target's number or its first author's surname, also counting the
    group the marker belongs to, so the `2004` in `(Geels 2002, 2004)` is explicit;
  - `contextual`: year or page only, as in `Ailes calls the … (2020: 266–71)`;
  - `unlinked`: there is no reference entry.

  Predictions may give `candidates` instead of `targets`, which is credited 1/|candidates| when
  the gold target is among them.
- **Untagged mentions.** A first-author surname followed by that entry's year, outside any
  `<xref>`, is a mention the publisher didn't tag. It is added as `"source": "inferred"` when
  exactly one entry fits.
- **Wrong publisher targets.** The target is replaced and marked `"targets_source": "corrected"`
  when exactly one other entry beats it on (year, first author named, number of author names
  named), as in `Piègay-Gros (2010)` linked to a Cavalcante entry. Without a year match, a
  correction is made only when that author has a single entry.
- **Printed ranges.** Where the XML lists every number (`[12,13,14,15,16,17]`) but the PDF prints
  `[12–17]`, or Chinese typesetting prints `[3⇓-5]`, the numbers become one range citation with
  every target.
- **Translated abstracts.** Abstracts in a second language (SciELO prints them on the first pages)
  are included. Their citations count only if the abstract aligns as a whole.
- **Cross-reference targets and zones.** T6 covers `<xref>`s to figures, tables, numbered
  equations, sections and appendices; footnotes and supplementary material are out. Each target
  has a *zone*, the place a jump to it must land:
  - a figure or table: the whole float, meaning its caption plus the graphics and stray text
    (axis labels, table cells) next to it, up to the nearest body text, heading, other caption or
    running header. The float is taken above its caption if it has content there, else below,
    else beside;
  - a numbered equation: the lines between the text before and after it that hold its printed
    label;
  - a section or appendix: its heading.

  A cross-reference's `key` is its number, and its full extent adds the label word before a bare
  number (`Fig. ` + `2`) and panel letters after it. Mentions the publisher didn't tag
  (`see Section 3.2`) are added as `inferred` when their number names a printed target of that
  kind; mentions of supplementary items (`Figure S2`) or of items the paper doesn't have are
  don't-care.
- **Back-matter headings are optional.** Acknowledgements, funding, contributions, data and
  ethics statements, and supplementary material are often missing from JATS, named differently,
  or nested differently from the printed page. A prediction that matches one is neither rewarded
  nor penalised. A body heading has to start its line, so a JATS heading the PDF doesn't print is
  left out rather than placed on a word in running text.

## How gold data is built

1. `sources/jats.py` reads the answer key from JATS: references (`mixed-citation` text, key
   fields from `element-citation`), every text block with the offsets of its bibliography
   `<xref>`s, and section headings. Numeric ranges (`<xref>3</xref>–<xref>5</xref>`) become one
   citation with every target in between. Identifiers PMC adds but never printed are dropped.
2. `align/pdfchars.py` takes characters and boxes from pypdfium2 (the engine hover uses).
   Coordinates are 0-based pages and PDF points, with the origin at the top left of the CropBox.
3. `align/matcher.py` aligns each block and reference to the PDF's character stream. Both sides are
   reduced to case-folded alphanumerics, which makes hyphenation, ligatures, soft hyphens,
   diacritics and spacing irrelevant. The aligner then seeds on exact k-mers, anchors on the most
   *distinctive* run, and aligns the remainders recursively, so text broken by a page, a caption or
   a footnote block is followed.
4. `align/build.py` places the gold items:
   - each citation's region comes from its own aligned characters. `align/cites.py` extends the
     publisher's `<xref>` (the *core*) to the *full* citation: the target's author names before
     it, and a year suffix, range or locator after it. It also assigns the tier and finds
     untagged name+year mentions;
   - each reference entry is the set of lines it owns, checked on first author, year and title.
     When the XML year isn't printed in the entry but title and first author match, the entry is
     kept and the year is left out of its gold fields (some XML takes the year from DOI metadata,
     for example a 1973 letter dated 2009);
   - an `element-citation` that matches the page poorly is aligned again in printed form (surname
     and initials, the first three of a long author list, no month);
   - Cyrillic is transliterated on both sides, so a transliterated XML reference matches its
     Cyrillic print. An entry printed in Cyrillic and then in brackets in English
     (`1. Дедов И.И. … [Dedov II, … (In Russ.)]`) is placed from its label to its end;
   - reference-list order settles text that repeats across entries;
   - headings are searched between the paragraphs around them;
   - `align/xrefs.py` places cross-references the way citations are placed, finds each float's
     caption (its label must start the printed caption; where the XML has no caption, a line
     outside the body text starting with the label, such as `Abb. 2`), and grows the zone from
     the page's image, path and shading objects (inside form XObjects too) and the text lines
     that belong to no paragraph.
5. The quality filter keeps a paper only if all of these hold:

   | check | rule |
   |---|---|
   | `refs_aligned` | at least 95% of references align with a key-field score ≥ 0.9 |
   | `xrefs_found` | at least 90% of bibliography `<xref>`s are found, and their text looks like the marker |
   | `labels_ok` | numeric styles: at least 95% of entries show their printed label |
   | `headings_found`, `headings_in_order` | at least 90% of headings are found, and 95% are in reading order |
   | `untagged` | untagged name+year mentions are at most 5% of the citations |
   | `unicode` | no glyph without a Unicode mapping in the text the gold is read from (references, headings, paragraphs with citations); `--unicode-scope page` extends this to any glyph on those pages |
   | `on_page` | no gold text lies outside the page |

   The scores are stored with the gold (`provenance.alignment`), and failures go to
   `manifest/rejected.jsonl`.

## Known limitations

- `layout` doesn't yet include reference lists interrupted by a figure or table, or sidebar
  references: none turned up among the candidates.
- Russian comes from a single journal (Problemy Endokrinologii): it is nearly the only Russian
  journal in PMC with reference lists in its XML.
- Some sources can't be built yet:
  - some PDFs have an unmapped text layer;
  - some journals leave many citations untagged in the XML.
- Superscript detection relies on baselines and misses markers in rotated text (one case, in a
  rotated Nat Commun table caption, is tagged `numeric`).
- Back-matter headings enter the outline only when they stand alone on a line. They are optional
  and not part of the heading checks.
- Only name+year mentions can be detected as untagged. A bare year the publisher didn't tag (for
  example `Venuti's … (1995)`) needs a human annotation.
- Footnote citation styles (Chicago notes, Ibid., op. cit.) are not covered.
- Cross-reference zones cover the page where the float starts: a table whose caption ends one
  page and whose body fills the next has a zone on the first page only. 6 papers have partial
  cross-reference gold (some markers could not be placed).
- An equation's zone is sometimes only the line holding its label, when the formula's own lines
  can't be told apart from the paragraph around it.
- Untagged cross-reference mentions are found for English, German, Spanish, Portuguese, French
  (`Fig.`, `Tab.`), Russian and Chinese label words only.
