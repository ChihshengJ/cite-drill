"""JATS → gold data without positions.

Produces the answer key that ``align`` then places on the page:

* ``references``: each ``<ref>`` with a printable text (``mixed-citation`` preferred,
  ``element-citation`` otherwise) and the offsets of its key fields (first author,
  year, title) inside that text;
* ``units``: every text block (``p``, ``td``, ``th``) in reading order with the
  offsets of the bibliography ``<xref>``s it contains; numeric ranges written as
  ``<xref>3</xref>–<xref>5</xref>`` become one citation with every target in between;
* ``headings``: ``sec/title`` (with nesting level) plus titled back-matter sections;
* ``targets``: what cross-references point at (figures, tables, numbered equations,
  sections, appendices), with each unit's cross-reference ``<xref>``s kept apart from its
  citations.

Nothing here looks at the PDF.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

XLINK = "{http://www.w3.org/1999/xlink}"
XML_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

UNIT_TAGS = {"p", "td", "th"}
# Subtrees whose text never reaches the printed page (or is printed elsewhere).
SKIP_TAGS = {
    "ref-list", "sub-article", "response", "tex-math", "annotation", "alt-text",
    "long-desc", "object-id", "inline-graphic", "graphic", "media", "supplementary-material",
    "processing-meta", "custom-meta-group",
}
# Inside a unit, these start their own unit(s) instead of contributing text.
NESTED_BLOCK_TAGS = UNIT_TAGS | {"sec", "fig", "table-wrap", "list", "disp-quote", "boxed-text", "def-list", "table"}
UNPRINTED_PUB_IDS = {"pmid", "pmcid", "pmc", "publisher-id", "medline", "pii", "arxiv-hidden"}
DASHES = {"-", "–", "—", "‒", "−"}
# <xref ref-type> values that are cross-references (T6) rather than citations
CROSSREF_KINDS = {"fig", "table", "disp-formula", "sec", "app"}

# Back matter (acknowledgements, funding, contributions, data statements, supplements…).
# Their headings are optional in the outline gold (decided 2026-11-29): JATS often omits
# them, names them differently from the printed page or nests them differently.
BACK_SEC_TYPES = {"acknowledgment", "acknowledgments", "acknowledgement", "acknowledgements", "funding",
                  "funding-information", "author-contributions", "data-availability", "ethics-statement",
                  "COI-statement", "supplementary-material", "additional-information", "abbreviations",
                  "conflict", "conflicts-of-interest", "competing-interests", "declarations", "notes",
                  "author-notes", "display-objects", "transparent-reporting"}
BACK_TITLE = re.compile(
    r"^\W*(acknowledge?ments?|agradecimentos?|agradecimientos?|danksagung|remerciements|funding|financ|"
    r"f[oô]rderung|author'?s?’?\s+contributions?|contribui[cç][aã]o|contribuci[oó]n|colaborador|"
    r"conflicts?\s+of\s+interests?|competing\s+interests?|conflitos?\s+de\s+interesses?|conflictos?\s+de\s+inter|"
    r"declarations?|ethics|data\s+(and\s+code\s+)?availability|availability\s+of|disponibilidade|"
    r"supplementary|supporting\s+information|additional\s+(information|files)|informa[cç](ões|iones)\s+adicionales?|"
    r"publisher[’']?s\s+note|abbreviations|nota\s+do\s+editor|reporting\s+summary)",
    re.IGNORECASE)


def local(tag) -> str:
    if not isinstance(tag, str):
        return ""
    return tag.rsplit("}", 1)[-1]


def clean_ws(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


@dataclass
class Span:
    start: int
    end: int


@dataclass
class Reference:
    id: str
    index: int
    label: str | None
    text: str
    kind: str  # "mixed" | "element" | "other"
    fields: dict[str, str]  # first_author, year, title (when the XML tags them)
    ref_list: int
    # element-citation only: the fields in the order and form references are usually
    # printed (see _element_align_text); the aligner uses it in place of ``text``
    align_text: str | None = None


@dataclass
class XrefRun:
    start: int
    end: int
    rids: list[str]
    xml_text: str
    merged: int = 1  # number of <xref> elements combined into this citation
    kind: str = "bibr"  # the ref-type; cross-references carry theirs (CROSSREF_KINDS)


@dataclass
class Unit:
    index: int
    tag: str
    text: str
    xrefs: list[XrefRun]
    context: str  # "abstract" | "body" | "back" | "float"
    sec_path: tuple[int, ...]  # heading indices of enclosing secs
    direct_in_sec: bool  # a <p> directly under a <sec> (used for heading order)
    # translated abstracts (<trans-abstract>, a translation <sub-article>'s abstract): the PDF
    # may or may not print them, so their citations count only when they are found
    optional: bool = False
    crossrefs: list[XrefRun] = field(default_factory=list)  # T6 <xref>s, in text order


@dataclass
class Heading:
    index: int
    title: str
    label: str | None
    level: int
    context: str
    next_unit: int  # index of the first unit after the heading
    optional: bool = False  # back matter: optional in the outline gold


@dataclass
class Target:
    """What a cross-reference points at."""

    id: str
    kind: str  # "fig" | "table" | "disp-formula" | "sec" | "app" (the xref ref-type)
    label: str | None  # "Figure 2", "(3)", "Appendix A"
    caption: str = ""  # fig / table: label, caption title and caption paragraphs
    heading: int | None = None  # sec / app: its heading
    unit: int | None = None  # disp-formula inside a paragraph: that unit, and its offsets there
    span: tuple[int, int] | None = None
    next_unit: int = 0  # the first unit after the target starts


@dataclass
class RefList:
    index: int
    title: str | None
    ref_ids: list[str] = field(default_factory=list)


@dataclass
class JatsPaper:
    lang: str | None
    title: str
    authors: list[str]
    doi: str | None
    journal: str
    references: list[Reference]
    ref_lists: list[RefList]
    units: list[Unit]
    headings: list[Heading]
    empty_xrefs: int  # bibr xrefs with no text (cannot be placed)
    dangling_xrefs: int  # bibr xrefs pointing at no <ref>
    targets: dict[str, Target] = field(default_factory=dict)  # by XML id

    def ref_by_id(self) -> dict[str, Reference]:
        return {r.id: r for r in self.references}


# ---------------------------------------------------------------- references


class _TextBuilder:
    def __init__(self) -> None:
        self.parts: list[str] = []
        self.n = 0

    def add(self, s: str | None) -> None:
        if s:
            self.parts.append(s)
            self.n += len(s)

    def text(self) -> str:
        return "".join(self.parts)


def _ref_text(cit, sep: str) -> tuple[str, dict[str, Span]]:
    """Text of a citation element plus offsets of title / year / first-author."""
    b = _TextBuilder()
    spans: dict[str, Span] = {}

    def walk(el, depth=0):
        tag = local(el.tag)
        if tag in SKIP_TAGS or (tag == "pub-id" and (el.get("pub-id-type") in UNPRINTED_PUB_IDS
                                                     or el.get("assigning-authority") == "pmc")):
            return  # PMC appends identifiers that were never printed
        start = b.n
        b.add(el.text)
        for ch in el:
            walk(ch, depth + 1)
            if sep:
                b.add(sep)
            b.add(ch.tail)
        end = b.n
        key = None
        if tag in ("article-title", "chapter-title", "data-title"):
            key = "title"
        elif tag == "source":
            key = "source"
        elif tag == "year":
            key = "year"
        elif tag in ("surname", "collab") and "first_author" not in spans:
            key = "first_author"
        elif tag == "string-name" and "first_author" not in spans and not el.findall(".//{*}surname"):
            key = "first_author"
        if key and key not in spans and end > start:
            spans[key] = Span(start, end)

    walk(cit)
    text = b.text()
    if "title" not in spans and "source" in spans:
        spans["title"] = spans["source"]
    spans.pop("source", None)
    return text, spans


def _parse_refs(root) -> tuple[list[Reference], list[RefList]]:
    refs: list[Reference] = []
    lists: list[RefList] = []
    article = root
    for rl in article.iter("{*}ref-list", "ref-list"):
        if any(local(a.tag) == "sub-article" for a in rl.iterancestors()):
            continue
        # a ref-list nested in another ref-list is its own block
        title_el = rl.find("{*}title") if rl.find("{*}title") is not None else rl.find("title")
        lst = RefList(index=len(lists), title=clean_ws("".join(title_el.itertext())) if title_el is not None else None)
        lists.append(lst)
        for ref in rl:
            if local(ref.tag) != "ref":
                continue
            rid = ref.get("id") or f"ref{len(refs) + 1}"
            label_el = next((c for c in ref if local(c.tag) == "label"), None)
            label = clean_ws("".join(label_el.itertext())) if label_el is not None else None
            mixed = [c for c in ref.iter() if local(c.tag) == "mixed-citation"]
            elem = [c for c in ref.iter() if local(c.tag) in ("element-citation", "nlm-citation")]
            # printed text: mixed-citation when present (it keeps the punctuation and order)
            if mixed:
                cit, kind, sep = mixed[0], "mixed", ""
            elif elem:
                cit, kind, sep = elem[0], "element", " "
            else:
                cit, kind, sep = ref, "other", " "
            raw, spans = _ref_text(cit, sep)
            text, spans = _collapse(raw, spans)
            fields = {k: text[sp.start:sp.end].strip() for k, sp in spans.items()}
            # SciELO pairs an untagged mixed-citation with a tagged element-citation
            if elem and cit is not elem[0]:
                eraw, espans = _ref_text(elem[0], " ")
                etext, espans = _collapse(eraw, espans)
                for k, sp in espans.items():
                    fields.setdefault(k, etext[sp.start:sp.end].strip())
            fields = {k: v for k, v in fields.items() if v}
            align_text = _element_align_text(cit) if kind == "element" else None
            refs.append(Reference(rid, len(refs), label, text, kind, fields, lst.index, align_text))
            lst.ref_ids.append(rid)
    return refs, lists


# printed order of an element-citation's fields; anything not listed follows the title group
_PRINT_ORDER = ("person-group", "name", "string-name", "collab", "etal", "article-title", "chapter-title",
                "data-title", "source", "edition", "publisher-loc", "publisher-name", "year", "volume",
                "issue", "fpage", "lpage", "elocation-id", "page-range", "size", "pub-id", "ext-link",
                "uri", "comment")
_UNPRINTED_FIELDS = {"month", "day", "season", "date-in-citation", "suffix", "prefix", "role"}


def _element_align_text(cit) -> str:
    """An element-citation is a record of fields, not the printed reference: some publishers
    (PMC's Russian journals) fill it from DOI metadata, with full given names, a month and
    the fields in schema order. Rebuild it the way a reference is printed: surname and
    initials, title, source, year, volume, issue, pages, identifiers; no month or day.
    Only alignment uses this; the gold keeps the XML text and fields."""
    def person(el) -> str:
        sur = next((c for c in el if local(c.tag) == "surname"), None)
        giv = next((c for c in el if local(c.tag) == "given-names"), None)
        if sur is None:
            return clean_ws("".join(el.itertext()))
        s = clean_ws("".join(sur.itertext()))
        g = clean_ws("".join(giv.itertext())) if giv is not None else ""
        # "Hayden B." → "H B", "Ia" (a transliterated Я) stays "Ia"
        initials = " ".join(w if len(w) <= 2 and w[:1].isupper() and w[1:].islower() else w[0]
                            for w in re.split(r"[\s.\-]+", g) if w)
        return f"{s} {initials}".strip()

    def text_of(el) -> str:
        tag = local(el.tag)
        if tag in ("name", "name-alternatives"):
            return person(el if tag == "name" else next(iter(el)))
        if tag == "person-group":
            return " ".join(text_of(c) for c in _first_persons([c for c in el if isinstance(c.tag, str)]))
        if tag == "pub-id" and (el.get("pub-id-type") in UNPRINTED_PUB_IDS or el.get("assigning-authority") == "pmc"):
            return ""
        if tag in SKIP_TAGS or tag in _UNPRINTED_FIELDS:
            return ""
        return clean_ws("".join(el.itertext()))

    def _first_persons(kids):
        # a long author list is printed as its first few names and "et al." (Vancouver, GOST);
        # the rest only weakens and scatters the alignment
        persons = [c for c in kids if local(c.tag) in ("name", "string-name", "name-alternatives", "collab")]
        if len(persons) <= 6:
            return kids
        drop = set(map(id, persons[3:]))
        return [c for c in kids if id(c) not in drop]

    rank = {t: i for i, t in enumerate(_PRINT_ORDER)}
    title_rank = rank["source"]
    kids = _first_persons([c for c in cit if isinstance(c.tag, str)])
    kids.sort(key=lambda c: rank.get(local(c.tag), title_rank + 0.5))  # stable: keeps the XML order within a field
    return clean_ws(" ".join(filter(None, (text_of(c) for c in kids))))


def _collapse(raw: str, spans: dict[str, Span]) -> tuple[str, dict[str, Span]]:
    out: list[str] = []
    pos = [0] * (len(raw) + 1)
    prev_space = True
    for i, ch in enumerate(raw):
        pos[i] = len(out)
        if ch.isspace():
            if not prev_space:
                out.append(" ")
            prev_space = True
        else:
            out.append(ch)
            prev_space = False
    pos[len(raw)] = len(out)
    text = "".join(out)
    return text, {k: Span(pos[s.start], pos[s.end]) for k, s in spans.items()}


# ---------------------------------------------------------------- body walk


class _Walker:
    def __init__(self, ref_order: dict[str, int], ref_ids: list[str]) -> None:
        self.ref_order = ref_order
        self.ref_ids = ref_ids
        self.units: list[Unit] = []
        self.headings: list[Heading] = []
        self.sec_stack: list[int] = []
        self.empty_xrefs = 0
        self.dangling_xrefs = 0
        self.optional = False  # units being walked are optional (see Unit.optional)
        self.targets: dict[str, Target] = {}

    # -- headings
    def heading(self, el, context: str, level: int, tag: str = "sec") -> bool:
        title_el = next((c for c in el if local(c.tag) == "title"), None)
        if title_el is None:
            return False
        title = clean_ws("".join(_printed_text(title_el, skip_xrefs=True)))
        if not title:
            return False
        label_el = next((c for c in el if local(c.tag) == "label"), None)
        label = clean_ws("".join(label_el.itertext())) if label_el is not None else None
        parent_optional = bool(self.sec_stack) and self.headings[self.sec_stack[-1]].optional
        optional = tag != "ref-list" and (
            context == "back" or tag in ("ack", "fn-group", "notes") or parent_optional
            or (el.get("sec-type") or "") in BACK_SEC_TYPES or bool(BACK_TITLE.match(title)))
        self.headings.append(Heading(len(self.headings), title, label or None, level, context, len(self.units),
                                     optional))
        if tag in ("sec", "app"):  # untagged mentions ("see Section 3") need sections without an id too
            if not label:  # numbered in the title itself: "3.1.2 Familiarity pretest", "Appendix A: Stimuli"
                m = re.match(r"^(\d{1,2}(?:\.\d{1,2})*|[A-Z](?:\.\d{1,2})*|[IVX]{1,4})\.?\s+\S", title) \
                    or re.match(r"^((?i:appendix|anhang|ap[eé]ndice|anexo)\s+[A-Z\d]{1,2})(?![\w])", title)
                label = m.group(1) if m else None
            tid = el.get("id") or f"_h{len(self.headings) - 1}"
            self.targets[tid] = Target(tid, tag, label or None, heading=len(self.headings) - 1,
                                       next_unit=len(self.units))
        return True

    def float_target(self, el) -> None:
        """A fig / table-wrap / disp-formula outside a paragraph."""
        tag, tid = local(el.tag), el.get("id")
        if not tid or tid in self.targets:
            return
        label_el = next((c for c in el if local(c.tag) == "label"), None)
        label = clean_ws("".join(_printed_text(label_el))) if label_el is not None else None
        caption = ""
        cap = next((c for c in el if local(c.tag) == "caption"), None)
        if cap is not None:
            caption = clean_ws(" ".join(clean_ws("".join(_printed_text(c))) for c in cap
                                        if local(c.tag) in ("title", "p")))
        kind = {"fig": "fig", "table-wrap": "table", "disp-formula": "disp-formula"}[tag]
        if kind != "disp-formula":
            caption = clean_ws(f"{label or ''} {caption}")
            if not label:  # Ubiquity journals put the label inside the caption: "<bold>Figure 1:</bold> …"
                m = re.match(r"^\W*([^\W\d_]{2,}\.?\s*[A-Z]?\d+(?:\.\d+)*[a-z]?)(?![\w])", caption)
                label = m.group(1) if m else None
        self.targets[tid] = Target(tid, kind, label or None, caption, next_unit=len(self.units))

    # -- containers
    def container(self, el, context: str, level: int = 0) -> None:
        tag = local(el.tag)
        if tag == "ref-list":
            self.heading(el, context, max(level, 1), tag)
            return
        if tag in SKIP_TAGS:
            return
        if tag in UNIT_TAGS:
            self.unit(el, context)
            return
        if tag in ("fig", "table-wrap", "disp-formula"):
            self.float_target(el)
            if tag == "disp-formula":
                return
        pushed = False
        if tag in ("sec", "ack", "app", "glossary", "notes") or (tag == "fn-group" and context == "back"):
            lvl = level + 1 if tag == "sec" else 1
            if self.heading(el, context, lvl, tag):
                self.sec_stack.append(self.headings[-1].index)
                pushed = True
            level = lvl
        sub_context = "float" if tag in ("fig", "table-wrap", "boxed-text", "fn", "floats-group") and context != "abstract" else context
        for ch in el:
            if local(ch.tag) in ("title", "label") and tag in ("sec", "ack", "app", "glossary", "notes", "fn-group"):
                continue
            self.container(ch, sub_context, level)
        if pushed:
            self.sec_stack.pop()

    # -- units
    def unit(self, el, context: str) -> None:
        parent = el.getparent()
        direct = local(el.tag) == "p" and parent is not None and local(parent.tag) == "sec"
        b = _TextBuilder()
        xrefs: list[XrefRun] = []
        crossrefs: list[XrefRun] = []
        idx = len(self.units)
        self.units.append(None)  # type: ignore[arg-type]  # reserve slot for document order
        nested: list = []

        def walk(e) -> None:
            for ch in e:
                tag = local(ch.tag)
                if tag in SKIP_TAGS:
                    b.add(ch.tail)
                    continue
                if tag in NESTED_BLOCK_TAGS:
                    b.add(" ")
                    nested.append(ch)
                    b.add(ch.tail)
                    continue
                if tag == "xref" and ch.get("ref-type") == "bibr":
                    txt = "".join(_printed_text(ch))
                    rids = [r for r in (ch.get("rid") or "").split() if r]
                    if not txt.strip():
                        self.empty_xrefs += 1
                    elif not any(r in self.ref_order for r in rids):
                        self.dangling_xrefs += 1
                    else:
                        start = b.n
                        b.add(txt)
                        xrefs.append(XrefRun(start, b.n, [r for r in rids if r in self.ref_order], txt))
                    b.add(ch.tail)
                    continue
                if tag == "xref" and ch.get("ref-type") in CROSSREF_KINDS:
                    txt = "".join(_printed_text(ch))
                    rids = [r for r in (ch.get("rid") or "").split() if r]
                    start = b.n
                    b.add(txt)
                    if txt.strip() and rids:
                        crossrefs.append(XrefRun(start, b.n, rids, txt, kind=ch.get("ref-type")))
                    b.add(ch.tail)
                    continue
                start = b.n
                b.add(ch.text)
                walk(ch)
                if tag == "disp-formula" and ch.get("id") and ch.get("id") not in self.targets:
                    self.float_target(ch)
                    t = self.targets[ch.get("id")]
                    t.unit, t.span, t.next_unit = idx, (start, b.n), idx + 1
                b.add(ch.tail)

        b.add(el.text)
        walk(el)
        text = b.text()
        self.units[idx] = Unit(idx, local(el.tag), text, self._merge_ranges(text, xrefs), context,
                               tuple(self.sec_stack), direct, self.optional, crossrefs)
        for n in nested:
            self.container(n, "float" if local(n.tag) in ("fig", "table-wrap", "boxed-text", "table") else context)

    def _merge_ranges(self, text: str, xrefs: list[XrefRun]) -> list[XrefRun]:
        out: list[XrefRun] = []
        for x in xrefs:
            if out:
                prev = out[-1]
                between = text[prev.end:x.start].strip()
                if between in DASHES and _numeric(prev.xml_text) and _numeric(x.xml_text):
                    a, z = self.ref_order.get(prev.rids[-1]), self.ref_order.get(x.rids[0])
                    if a is not None and z is not None and a < z:
                        targets = prev.rids + [r for r in self.ref_ids[a + 1:z + 1] if r not in prev.rids]
                    else:
                        targets = prev.rids + [r for r in x.rids if r not in prev.rids]
                    out[-1] = XrefRun(prev.start, x.end, targets, text[prev.start:x.end], prev.merged + 1)
                    continue
            out.append(x)
        return out


def _numeric(s: str) -> bool:
    return bool(re.fullmatch(r"\s*[\[(]?\d+[a-z]?[\])]?\s*", s))


def _printed_text(el, skip_xrefs: bool = False):
    """itertext() minus subtrees that are not printed (and, optionally, note/xref markers)."""
    if local(el.tag) in SKIP_TAGS:
        return
    if el.text:
        yield el.text
    for ch in el:
        if local(ch.tag) not in SKIP_TAGS and not (skip_xrefs and local(ch.tag) == "xref"):
            yield from _printed_text(ch, skip_xrefs)
        if ch.tail:
            yield ch.tail


# ---------------------------------------------------------------- entry point


def parse(path: Path) -> JatsPaper:
    parser = etree.XMLParser(resolve_entities=False, no_network=True, recover=True, huge_tree=True)
    tree = etree.parse(str(path), parser)
    root = tree.getroot()
    if local(root.tag) != "article":
        art = next((e for e in root.iter() if local(e.tag) == "article"), None)
        if art is None:
            raise ValueError(f"{path}: no <article> element")
        root = art

    refs, lists = _parse_refs(root)
    ref_order = {r.id: r.index for r in refs}
    w = _Walker(ref_order, [r.id for r in refs])

    front = next((c for c in root if local(c.tag) == "front"), None)
    body = next((c for c in root if local(c.tag) == "body"), None)
    back = next((c for c in root if local(c.tag) == "back"), None)
    floats = next((c for c in root if local(c.tag) == "floats-group"), None)

    if front is not None:
        for ab in front.iter("{*}abstract", "abstract", "{*}trans-abstract", "trans-abstract"):
            if any(local(a.tag) == "sub-article" for a in ab.iterancestors()):
                continue
            if ab.get("abstract-type") in ("graphical", "teaser", "web-summary"):
                continue
            w.optional = local(ab.tag) == "trans-abstract"
            w.container(ab, "abstract")
            w.optional = False
    # abstracts of translations (SciELO prints them on the first pages; the translated body is a
    # separate PDF)
    for sub in root.iter("{*}sub-article", "sub-article"):
        if sub.get("article-type") != "translation":
            continue
        for ab in sub.iter("{*}abstract", "abstract", "{*}trans-abstract", "trans-abstract"):
            if ab.get("abstract-type") in ("graphical", "teaser", "web-summary"):
                continue
            w.optional = True
            w.container(ab, "abstract")
            w.optional = False
    if body is not None:
        w.container(body, "body")
    if back is not None:
        w.container(back, "back")
    if floats is not None:
        w.container(floats, "float")

    meta = root.find(".//{*}article-meta")
    if meta is None:
        meta = root.find(".//article-meta")
    title, authors, doi = "", [], None
    if meta is not None:
        t = meta.find(".//{*}article-title")
        if t is None:
            t = meta.find(".//article-title")
        title = clean_ws("".join(_printed_text(t))) if t is not None else ""
        for c in meta.iter("{*}contrib", "contrib"):
            if c.get("contrib-type", "author") != "author":
                continue
            sn = c.find(".//{*}surname")
            if sn is None:
                sn = c.find(".//surname")
            gn = c.find(".//{*}given-names")
            if gn is None:
                gn = c.find(".//given-names")
            if sn is not None:
                authors.append(clean_ws(" ".join(x for x in ["".join(gn.itertext()) if gn is not None else "", "".join(sn.itertext())] if x)))
            else:
                collab = c.find(".//{*}collab")
                if collab is not None:
                    authors.append(clean_ws("".join(collab.itertext())))
        for aid in meta.iter("{*}article-id", "article-id"):
            if aid.get("pub-id-type") == "doi":
                doi = clean_ws(aid.text or "")
                break
    jt = root.find(".//{*}journal-title")
    if jt is None:
        jt = root.find(".//journal-title")
    return JatsPaper(
        lang=root.get(XML_LANG),
        title=title,
        authors=authors,
        doi=doi,
        journal=clean_ws("".join(jt.itertext())) if jt is not None else "",
        references=refs,
        ref_lists=lists,
        units=w.units,
        headings=w.headings,
        empty_xrefs=w.empty_xrefs,
        dangling_xrefs=w.dangling_xrefs,
        targets=w.targets,
    )
