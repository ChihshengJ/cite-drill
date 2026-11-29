# cite-drill

A benchmark for finding and linking citations in scholarly PDFs, with an emphasis on unusual
layouts, multi-block reference sections, humanities citation styles and multilingual papers. It
scores reference segmentation, reference parsing, in-text citation detection, citation →
reference linking (by identity and by where the jump lands on the page), outline extraction,
cross-references, and title and author detection.

Gold data is built without human annotation: publisher JATS/TEI is aligned to the PDF, and only
papers that pass consistency checks are kept.

Status: **P0 (go / no-go for the alignment approach): passed, 10/10 papers.** After human review,
`scielo-ref-…` was rejected (about 11% of its citations are untagged in the XML) and replaced by
`scielo-edur-…`. No scorers or adapters yet.

## Usage

```sh
uv sync
uv run cite-drill fetch                 # JATS + PDF into ~/.cache/cite-drill (CITE_DRILL_CACHE overrides)
uv run cite-drill align --write-gold    # align, run the quality filter, write gold/<id>.json for papers that pass
uv run cite-drill review                # http://127.0.0.1:8765/: gold over the pages, plus annotation
uv run pytest
```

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
| `scielo-edur-…` (pt, no links) | ABNT `(CAVALCANTE, 2012)` | 27 | 134 / 2 / 0, +18 i, +3 h, 19 corrected targets | 13 |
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
  covers the core and stays within the full extent plus some slack.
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
  match, a correction is made only when that author has a single entry. Counts: 19 of 115 xrefs in
  `scielo-edur-…` (each checked against its reference list) and 1 in `olh-28294`.
- **Translated abstracts.** `<trans-abstract>`s and the abstracts of `translation` sub-articles are
  parsed too (SciELO prints them on the first pages). Their citations count only if the abstract
  aligns as a whole. Untagged mentions in them are added, but don't count toward the 5% limit,
  because they mirror the tagged original.
- **Back-matter headings are optional.** Acknowledgements, funding, contributions, data and
  ethics statements, and supplementary material are often missing from JATS, named differently,
  or nested differently from the printed page. A prediction that matches one is neither rewarded
  nor penalised. A body heading has to start its line, so a JATS `Introduction` that Nat Commun
  doesn't print is reported as `not-printed` rather than placed on a word in running text.

### Known limitations

- Superscript detection relies on baselines and misses markers in rotated text (one case, in a
  rotated Nat Commun table caption, is tagged `numeric`).
- Back-matter headings enter the outline only when they stand alone on a line. They are optional
  and not part of the heading checks.
- Only name+year mentions can be detected as untagged. A bare year the publisher didn't tag (for
  example `Venuti's … (1995)`) needs a human annotation.
