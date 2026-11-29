# cite-drill

A benchmark for finding and linking citations in scholarly PDFs, with an emphasis on unusual
layouts, multi-block reference sections, humanities citation styles and multilingual papers. It
scores reference segmentation, reference parsing, in-text citation detection, citation →
reference linking (by identity and by where the jump lands on the page), outline extraction,
cross-references, and title and author detection.

Gold data is built without human annotation: publisher JATS/TEI is aligned to the PDF, and only
papers that pass consistency checks are kept.

Status: **P0 (go / no-go for the alignment approach): passed, 10/10 papers.** No scorers or
adapters yet.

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
  reference or heading. The box snaps to the characters inside it. For a citation, then click the
  reference(s) it points to.
- **Change targets**: select a citation, choose *Change targets…*, then click the right
  reference(s).
- **Flag as wrong**: select any box and choose the problem (wrong place, wrong extent, wrong target,
  not an item), with an optional note.

Each annotation stores its anchor (text, regions, the XML ids of the targets) and the gold build
and PDF it was made against, so it can be matched back after the aligner changes.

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
   - each citation's region comes from its own aligned characters;
   - each reference entry is the set of lines it owns, checked on first author, year and title;
   - reference-list order settles text that repeats across entries;
   - headings are searched between the paragraphs around them.

## P0 results

| paper | style | refs | citations | headings |
|---|---|---|---|---|
| `plos-pone.0270000` (PLOS ONE) | `[n]` | 41 / 41 | 51 / 51 | 13 |
| `pmc-PMC8692330` (Nat Commun) | superscript | 96 / 96 | 133 / 133 | 46 |
| `pmc-PMC8716107` (eLife) | author-year | 127 / 127 | 187 / 187 | 36 |
| `pmc-PMC9377526` (Front Psychol) | APA | 128 / 128 | 172 / 172 | 20 |
| `pmc-PMC9734790` (ÖZS, de) | author-year, year-only xrefs | 60 / 60 | 169 / 169 | 15 |
| `scielo-ha-…` (pt) | author-year, `2020a` | 34 / 34 | 49 / 49 | 6 |
| `scielo-csp-…` (es, no links) | superscript | 46 / 46 | 57 / 57 | 9 |
| `scielo-ref-…` (pt, no links) | ABNT `(ORLANDI, 2015)` | 103 / 103 | 131 / 131 | 8 |
| `olh-28294` | author-year, `n.d.`, `2015: 9` | 46 / 46 | 60 / 60 | 9 |
| `olh-28610` | author-year, 19th-century sources | 21 / 21 | 58 / 58 | 7 |

### Decisions taken in P0

- **Unicode check scope:** bad glyphs count only in the text the gold data is read from: reference
  entries, headings, and paragraphs that contain citations. A `≥` in a table or a label inside a
  figure does not reject a paper. The stricter per-page count is still reported, and
  `--unicode-scope page` makes it the rule.
- **Citation extent = the publisher's `<xref>` extent.** Examples: `1`, not `[1]`; `3–5` for a
  merged range; only `2021` in `Ewing (2021)` when only the year is tagged. The P1 matcher has to
  allow for this (for example, count a match when a prediction covers most of the gold box).

### Known limitations

- Superscript detection relies on baselines and misses markers in rotated text (one case, in a
  rotated Nat Commun table caption, is tagged `numeric`).
- Back-matter headings (acknowledgements, funding…) differ in order and presence between JATS and
  the printed page. They enter the outline only when they stand alone on a line, and are not part
  of the heading checks.
