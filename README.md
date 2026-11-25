# cite-drill

A benchmark for finding and linking citations in scholarly PDFs, with an emphasis on unusual
layouts, multi-block reference sections, humanities citation styles and multilingual papers. It
scores reference segmentation, reference parsing, in-text citation detection, citation →
reference linking (by identity and by where the jump lands on the page), outline extraction,
cross-references, and title and author detection.

Gold data is built without human annotation: publisher JATS/TEI is aligned to the PDF, and only
papers that pass consistency checks are kept.

Status: planning; nothing is built yet.
