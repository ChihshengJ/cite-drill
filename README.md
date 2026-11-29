# cite-drill

A benchmark for finding and linking citations in scholarly PDFs, with an emphasis on unusual
layouts, multi-block reference sections, humanities citation styles and multilingual papers. It
scores reference segmentation, reference parsing, in-text citation detection, citation →
reference linking (by identity and by where the jump lands on the page), outline extraction,
cross-references, and title and author detection.

Gold data is built without human annotation: publisher JATS/TEI is aligned to the PDF, and only
papers that pass consistency checks are kept.

Status: **P2 in progress.** There are 127 gold papers (90 `dev`, 37 `test`): 32 `easy`, 51 `ssh`,
31 `multilingual` (de, fr, es, pt, zh, ko), 21 `multiblock`, 18 `layout` and 9 `nolinks` (a paper
can carry several tags). Scorers for T1–T5, the `compare` report, and the `native_links` and
`hover` adapters are working, and the P1 baselines are in `results/`. P0 (go / no-go for the
alignment approach) passed 10/10.

## Usage

```sh
uv sync
uv run cite-drill fetch                 # JATS + PDF into ~/.cache/cite-drill (CITE_DRILL_CACHE overrides)
uv run cite-drill align --write-gold    # align, run the quality filter, write gold/<id>.json for papers that pass
uv run cite-drill review                # http://127.0.0.1:8765/: gold over the pages, plus annotation
uv run cite-drill run --adapter hover --tag easy      # predictions → runs/pred/<adapter>/
uv run cite-drill score --adapter hover --tag easy    # print the scores; --save writes results/<adapter>.json
uv run cite-drill compare results/hover.json new.json # change per group, and the papers that got worse
uv run pytest
```

The `hover` adapter runs `bun scripts/extract.ts` in a hover checkout (`HOVER_DIR`, default
`~/hover`). Its version is `extract.ts`'s version plus hover's commit. For now hover is scored on
`--tag easy` only, because its multilingual support is minimal.

Each paper is in the `dev` or `test` split (about 2:1, from `sha1(id)`, recorded in the
manifest; papers whose PDF licence isn't CC BY or CC0 always go to `dev`). `--split dev` or
`--split test` on `run` and `score` picks one, and scores are also reported per split. Tune on
`dev`; look at `test` only to report numbers.

PDFs are never committed. The manifest keeps each paper's URL and sha256, and `fetch` downloads
into the local cache.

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

## Scoring

`score/__init__.py` follows PLAN §7, with the decisions from P0:

| task | a prediction counts when | reported |
|---|---|---|
| T1 references | it starts on the entry's first line and ends on its last line (top and bottom within 4 pt, same column), one-to-one. Failing that, the same text (≥ 0.9) on an overlapping region | P / R / F1, `by_geometry` (share matched by start and end line), merged, split |
| T2 fields | GROBID's four rules, scored only for fields the extractor produces | strict, soft, Levenshtein ≥ 0.8, Ratcliff/Obershelp ≥ 0.95 |
| T3 citations | it covers half of the citation's *key*, and at most 30% of it lies outside the full citation (+3 pt, plus the gap to neighbouring citations it also covers). The key is the number of a numeric citation and the year (with `a`/`b`) of an author-year one | P / R / F1 over `explicit` citations; `extent`: the share of the full citation covered |
| T4 linking | identity: its targets, mapped through T1, equal the gold targets; `candidates` score 1/\|C\|. landing: the jump resolves to a target entry | per tier, of matched citations and end to end |
| T5 outline | same page, title similarity ≥ 0.8 (numbering stripped) | P / R / F1, level accuracy, landing (\|dy\| ≤ 20 pt) |

- **Coverage along the text line:** citation coverage is measured horizontally along the text
  line, not by area. Gold uses PDFium's loose character boxes, about twice as tall as the tight
  glyph boxes other tools report.
- **Multiple predictions per citation:** one prediction may cover several citations (`[1, 3]`),
  and several predictions together may cover one (PLOS links `1` and `4` of `[1–4]` separately).
- **Don't-care items:** `contextual` and `unlinked` citations, and optional (back-matter)
  headings, are don't-care. Matching them neither scores nor costs.
- **Partial gold:** where gold is partial (some XML items couldn't be placed), only recall counts.
- **Error lists:** every result file lists, per paper, the false positives, the misses and the
  wrong links.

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
4. `align/build.py` places the gold items and runs the §5.3 quality filter:
   - each citation's region comes from its own aligned characters. `align/cites.py` extends the
     publisher's `<xref>` (the *core*) to the *full* citation: the target's author names before
     it, and a year suffix, range or locator after it. It also assigns the tier and finds
     untagged name+year mentions;
   - each reference entry is the set of lines it owns, checked on first author, year and title;
   - reference-list order settles text that repeats across entries;
   - headings are searched between the paragraphs around them.

## P0 results

Citations are counted as explicit / contextual / unlinked. "+n" marks citations that are not tagged
in the XML: *inferred* ones (i) and ones you added (h).

| paper | style | refs | citations | headings (+optional) |
|---|---|---|---|---|
| `plos-pone.0270000` (PLOS ONE) | `[n]` | 41 | 51 / 0 / 0 | 12 (+2) |
| `pmc-PMC8692330` (Nat Commun) | superscript | 96 | 134 / 0 / 0, +1 i | 39 (+4) |
| `pmc-PMC8716107` (eLife) | author-year | 127 | 187 / 0 / 0 | 31 (+5) |
| `pmc-PMC9377526` (Front Psychol) | APA | 128 | 172 / 0 / 0 | 14 (+5) |
| `pmc-PMC9734790` (ÖZS, de) | author-year, year-only xrefs | 60 | 166 / 6 / 0, +3 i | 15 |
| `scielo-ha-…` (pt) | author-year, `2020a` | 34 | 45 / 4 / 0 | 6 |
| `scielo-csp-…` (es, no links) | superscript | 46 | 57 / 0 / 0 | 8 (+3) |
| `olh-28294` | author-year, `n.d.`, `2015: 9` | 46 | 43 / 18 / 1, +2 h, 1 corrected target | 6 (+3) |
| `olh-28610` | author-year, 19th-century sources | 21 | 30 / 30 / 0, +2 h | 6 (+1) |
| `scielo-edur-…` (pt, no links) | ABNT `(CAVALCANTE, 2012)` | 27 | 134 / 2 / 0, +18 i, +3 h, 21 corrected targets | 13 |
| ~~`scielo-ref-…`~~ (pt, no links) | ABNT | 103 | rejected: 17 untagged mentions (11.5%) | |

### Decisions taken in P0

- **Unicode check scope:** bad glyphs count only in the text the gold data is read from: reference
  entries, headings, and paragraphs that contain citations. A `≥` in a table or a label inside a
  figure does not reject a paper. The stricter per-page count is still reported, and
  `--unicode-scope page` makes it the rule.
- **Citation extent: both core and full (revised after human review).** `core` is the publisher's
  `<xref>`, which is often just the year. `full` is the citation as a reader sees it:
  `Geels und Schot 2007`, `Montero (1999-2000)`, `1977a`, `(GUERRA, 2008, p. 10)`, `[3]`. Numeric
  markers don't extend over a name before them (`Risman²⁰` stays `20`). A prediction matches if it
  covers the core and stays within the full extent plus some slack. *Revised in P1:* a
  prediction must cover the **year** of an author-year citation (gold `key`), not the core.
  Publishers tag `2014` in one paper and `Drew and Couper-Kuhlen's (2014)` in another, so keying
  on the core made a year-only prediction count in one and miss in the other. `extent` reports
  how much of the full citation was covered.
- **Citation tiers.** Parsers are context-free, so each citation records what its marker alone
  can identify:
  - `explicit`: it holds the target's number or its first author's surname, also counting the
    group the marker belongs to, so the `2004` in `(Geels 2002, 2004)` is explicit;
  - `contextual`: year or page only, as in `Ailes calls the … (2020: 266–71)`;
  - `unlinked`: there is no reference entry.

  Predictions may give `candidates` instead of `targets`, which is credited 1/|candidates| when
  the gold target is among them. Contextual citations don't count against detection, and linking
  is reported per tier. Scoring comes in P1.
- **Untagged mentions.** A first-author surname followed by that entry's year, outside any
  `<xref>`, is a mention the publisher didn't tag. It is added as `"source": "inferred"` when
  exactly one entry fits. A paper fails the new `untagged` check when these exceed 5% of its
  citations.
- **Wrong publisher targets.** The target is replaced and marked `"targets_source": "corrected"`
  when exactly one other entry beats it on (year, first author named, number of author names named).
  Examples: `Piègay-Gros (2010)` linked to a Cavalcante entry, and `Cavalcante, Brito e Zavam (2017)`
  linked to a Brito entry. To catch the second, the full extent also extends over capitalised names
  of *any* entry, but never past the bracket of a marker that starts with a name. Without a year
  match, a correction is made only when that author has a single entry. Counts: 21 of 115 xrefs in
  `scielo-edur-…` (each checked against its reference list) and 1 in `olh-28294`.
- **Printed ranges (P1).** MDPI's XML lists every number (`[12,13,14,15,16,17]`) where the PDF
  prints `[12–17]`. When a placed number is followed by a dash and a number in the PDF, the
  missing consecutive xrefs up to that number become one range citation with every target.
- **Translated abstracts.** `<trans-abstract>`s and the abstracts of `translation` sub-articles are
  parsed too (SciELO prints them on the first pages). Their citations count only if the abstract
  aligns as a whole. Untagged mentions in them are added, but don't count toward the 5% limit,
  because they mirror the tagged original.
- **Back-matter headings are optional.** Acknowledgements, funding, contributions, data and
  ethics statements, and supplementary material are often missing from JATS, named differently,
  or nested differently from the printed page. A prediction that matches one is neither rewarded
  nor penalised. A body heading has to start its line, so a JATS `Introduction` that Nat Commun
  doesn't print is reported as `not-printed` rather than placed on a word in running text.

## P1 baselines (`results/`)

On the 32 `easy` papers (2,310 explicit citations, 1,606 references, 538 required headings):

| adapter | T1 refs F1 | T3 cites P / R / F1 (extent) | T4 identity (e2e) | T4 landing (e2e) | T5 outline F1 |
|---|---|---|---|---|---|
| `native_links@0.1` | – | 0.972 / 0.969 / 0.971 (0.782) | – | 0.686 (0.665) | – |
| `hover@0.1+47cda7d` | 0.861 | 0.450 / 0.912 / 0.602 (0.843) | 0.879 (0.801) | 0.893 (0.814) | 0.768 |
| `hover@0.1+c060284` | 0.861 | 0.633 / 0.987 / 0.772 (0.845) | 0.883 (0.872) | 0.984 (0.972) | 0.768 |
| `hover@0.1+bb72493` | 0.859 | 0.633 / 0.987 / 0.772 (0.845) | 0.887 (0.876) | 0.984 (0.972) | 0.768 |

All rows are scored with the start-and-end-line T1 rule. Under the earlier rule (region IoU ≥ 0.5)
the first two read T1 0.895 and T4 identity 0.895 / 0.906.

`native_links` lands on the entry only 69% of the time, because PLOS, BMC and Nature
Communications link to the top of the reference *page* rather than the entry.

What the hover numbers say:
- **Duplicate imported links (fixed in c060284):** hover imports a link as a citation only
  when no detected citation overlaps it, and most detected citations never overlapped their own
  link, so the link was added again. Three causes, measured against PDFium's own boxes:
  - links on pages whose `/Rect` is written bottom-up (13 of the 32 papers) were moved up by
    their height twice, a leftover from the embedpdf engine;
  - superscript boxes sat one glyph height above their text (a text item's `y` read as its
    bottom edge when it is the top);
  - the overlap test asked for 5 pt each way, more than a single digit is wide.

  Now 90% of citation boxes are within 3 pt of their link on every edge. T3 precision went
  from 0.45 to 0.63 and T4 landing from 0.81 to 0.97, and no paper got worse.
- **Superscripts that aren't citations:** units (`m²`), affiliations and footnote marks are
  detected as superscript citations.
- **Reference boxes (fixed in bb72493):** each line box of a reference entry (`pageRanges`) sat
  one glyph height above its line, the same top-as-bottom mistake as the superscript boxes. Now they
  sit within 1.5 pt of gold, and 99% of matched entries match by their start and end line
  instead of 4%. T1 F1 barely moves, because the text fallback had been catching those entries.
- **Split references:** author-year T1 is 0.70 (numeric 0.95). hover starts a new entry partway
  through one, for example at the second line of a long author list, or at "59. https://doi…"
  after "249–" breaks a page range. 81 of the 1,606 gold entries are split across several predictions.
- **Lost range targets:** some ranges lose targets, for example `[64, 71]` → only entry 71, and
  `[8–10]` → only entry 9.

Rejected candidates are kept in `manifest/rejected.jsonl` with the checks they failed: 17 of 48,
mostly broken glyphs (minus signs extracted as `�`).

### Known limitations

- Superscript detection relies on baselines and misses markers in rotated text (one case, in a
  rotated Nat Commun table caption, is tagged `numeric`).
- Back-matter headings enter the outline only when they stand alone on a line. They are optional
  and not part of the heading checks.
- Only name+year mentions can be detected as untagged. A bare year the publisher didn't tag (for
  example `Venuti's … (1995)`) needs a human annotation.

## P2: the hard cases (in progress)

### How the papers were chosen

| Group | Source | How the tag is decided |
|---|---|---|
| `ssh` | PMC (Frontiers in Psychology and Sociology, Humanities & Social Sciences Communications, Synthese, Philosophical Studies, Erkenntnis, Eur J Philos Sci, Topoi, Rev Philos Psychol, Cognitive Science); Open Library of Humanities and Glossa (Janeway JATS galleys) | the journal's citation style |
| `layout` | PMC; papers from layout-heavy publishers are kept only when the gold shows the feature | measured: references in a different number of columns from the body, reference text under 0.7 of body size, landscape pages, a one-column front matter over a two-column body (checked by eye on samples) |
| `multiblock` | OLH articles with several `<ref-list>`s (Primary / Secondary sources, Abbreviated works, Sources of examples); Wiley journals with appendices after the references | several gold blocks, or text after the reference list |
| `multilingual` | PMC articles whose PDF is in German, French, Spanish, Portuguese, Chinese or Korean | the PDF's language |
| `nolinks` | any | the PDF has no link annotations |

A random draw from "layout-heavy" publishers is mostly ordinary: 4 of 22 such candidates showed a
layout feature, and a PDF-only scan of 140 more found 6. Reference lists interrupted by a figure
or table and sidebar references were not found at all.

Gold built for P2 also exposed and fixed three aligner gaps: text that lies off the page is now a
failed check (`on_page`), a `<ref-list>` that only wraps others is no longer an empty block, and
Chinese typesetting is handled (`[3⇓-5]` range members, full-width `［１］` labels and `－`).

Rejected in P2 (in `manifest/rejected.jsonl`, 25 more): mostly unmapped glyphs in maths- and
biology-heavy papers; plus three kinds of source that this pipeline can't build gold for yet:

- **Russian** (Problemy Endokrinologii): the PDF prints each reference in Cyrillic and transliterated,
  the XML has only the transliteration, so every entry matches twice.
- **NTM** (German history of science): the PDF's text layer is unmapped.
- **História, Ciências, Saúde – Manguinhos** (Portuguese history): the XML leaves 8–36% of the
  citations untagged.

### hover on the P2 papers (sanity check, nothing tuned)

hover@0.1+bb72493 on all 127 papers:

| group | papers | T1 | T3 F1 | T4 identity | T4 landing | T5 |
|---|---|---|---|---|---|---|
| all | 127 | 0.837 | 0.631 | 0.706 | 0.769 | 0.747 |
| `easy` | 32 | 0.859 | 0.772 | 0.876 | 0.972 | 0.768 |
| `layout` | 18 | 0.876 | 0.557 | 0.784 | 0.882 | 0.796 |
| `ssh` | 51 | 0.843 | 0.715 | 0.621 | 0.668 | 0.785 |
| `multiblock` | 21 | 0.763 | 0.380 | 0.535 | 0.528 | 0.681 |
| `multilingual` | 31 | 0.592 | 0.550 | 0.339 | 0.489 | 0.542 |
| `nolinks` | 9 | 0.480 | 0.406 | 0.247 | 0.192 | 0.085 |

What stands out:

- **Humanities citations with a page locator** (`(Wilde, 1991: 20)`, OLH): hover detects almost
  none of them, and detects the footnote numbers instead. T3 is under 0.05 on four OLH papers.
- **Appendices after the references**: the appendix is read as more references (Cognitive Science:
  310 entries for 114), and an appendix of word lists gives 1,286 false citations (Br J Psychol).
- **Chinese**: no reference list is found (T1 0 on all 5).
- **Reference list start missed**: in a Frontiers in Sociology paper only the last page of the
  list is found (9 of 55 entries); Springer DOIs that wrap split entries in two.
- **Author-year linking by year alone**: `Johnson (2004)` links to Baker 2004, and novel titles
  like `Angelo (1964)` are taken for citations.
