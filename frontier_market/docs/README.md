# `frontier_market/docs`

The documentation of `frontier_market`: a plain-language guide, the technical
reference with its machine-readable companion, the design and sources documents
with their figures, a PDF of each of the four documents, and the tooling that
builds them.

| File | What it is |
| :---------------------------------------- | :-------------------------------------------------------------- |
| `FME_EXPLAINED.md` | "FME, explained": a short guide for readers who do not write code, with three diagrams. Hand-written; its dates and numbers are checked against the code by `tests/test_fme_explained_is_current.py`. |
| `FME_EXPLAINED.pdf` | The guide as a PDF, built from the `.md` (below). |
| `FME_EXPLAINED.drawio` | The guide's three diagrams, one per page: FME through time, the life of a trade, a simulation run. Exported to `figures/` with draw.io (below). |
| `FRONTIER_MARKET_TECHNICAL_REFERENCE.md` | The document. Hand-authored prose around generated regions. |
| `FRONTIER_MARKET_TECHNICAL_REFERENCE.pdf` | Built from the `.md` by pandoc + tectonic. Over 100 pages, A4. Its title page and Subject carry the version and the `.md`'s hash (below). |
| `MARKET_DESIGN.md` | The market's design: each rule's source, alternative, trade-off and consequence, in four parts (market design, mechanism design, microstructure, game theory and optimization). Hand-written; checked by `tests/test_market_design_is_current.py`. Three tables are generated (sections 4, 6 and 27). |
| `MARKET_DESIGN.pdf` | The design document as a PDF, built from the `.md` (below). |
| `INSTITUTIONAL_DESIGN_SOURCES.md` | Every institutional parameter FME enforces, with its source or the label stylized. Hand-written; two tables are generated (sections 1.2 and 5). |
| `INSTITUTIONAL_DESIGN_SOURCES.pdf` | The sources document as a PDF, built from the `.md` (below). |
| `figures/` | PNG files: the design and sources documents' charts, drawn by `build_figures.py`, and the guide's diagrams, exported from `FME_EXPLAINED.drawio`. |
| `frontier_market.capabilities.json` | Generated machine-readable manifest of the whole package. |
| `build_reference.py` | Extractor, section generator and the four PDF builds. |
| `build_figures.py` | Draws the charts into `figures/`, writes the table of each chart's numbers into its document, and records the page and digest of each exported diagram (`DIAGRAMS`); checked by `tests/test_figures_are_current.py`. |
| `reference.latex` | Pandoc `--include-in-header` fragment: the PDFs' styling. Its running head names the reference unless a build defines `\fmrunninghead` first, as the other three do. |
| `code-breaks.lua` | Pandoc filter: lets long paths wrap without inserting a hyphen. |
| `citation-anchors.lua` | Pandoc filter: sets each References anchor on its entry's first line, so a click on a citation cannot land a page early; it reads the design and sources documents' HTML anchors as the same anchors. |
| `.markdownlint.jsonc` | Lint settings for this folder: the reference's part headings, table line breaks, bold era captions and citation anchors are by design. |

`docs/` has **no `__init__.py`**. `pyproject.toml` finds packages by looking for
one, so adding it would ship the documentation tooling inside the wheel;
`test_docs_is_not_an_importable_package` asserts this. That holds only with
`namespaces = false` in `[tool.setuptools.packages.find]`: the default, `true`,
makes any folder holding a `.py` file a namespace package, which would put
`build_reference.py` and `build_figures.py` in the wheel.

## Rebuilding

From the folder that contains `frontier_market/`, with the package's dependencies
installed:

```bash
# Regenerate the generated regions and the JSON manifest.
python frontier_market/docs/build_reference.py

# ...and rebuild the reference's PDF, and the PDFs of the sources, design and
# plain-language documents.
python frontier_market/docs/build_reference.py --pdf --docs-pdf

# Check without writing. Exit code 1 means the artifacts are stale.
python frontier_market/docs/build_reference.py --check

# Draw the figures and write their tables (about a minute; needs matplotlib).
python frontier_market/docs/build_figures.py

# Check the tables without writing. Exit code 1 means a table, or a diagram, is stale.
python frontier_market/docs/build_figures.py --check

# Export page N (1 to 3) of the guide's diagrams; the file names are in DIAGRAMS.
drawio -x -f png -p N -s 1.5 -o frontier_market/docs/figures/NAME.png \
    frontier_market/docs/FME_EXPLAINED.drawio
```

The guide's diagrams are edited in draw.io and exported one page at a time with the
command above (draw.io 30.0.4 verified; on a Linux desktop, `--ozone-platform=x11
--no-sandbox` before `-x` makes the export run without a window). Look at each export.
`build_figures.py` cannot draw them, so `DIAGRAMS` records each file's page and the
SHA-256 of that page's `<diagram>` element at its export: after editing a page, export it
again and record the digest that `diagram_digest(page)` returns, or
`tests/test_figures_are_current.py` fails and prints it. Keep the file uncompressed
(draw.io's File, Properties, Compressed unchecked): the tests read its labels and
geometry as XML. draw.io's exports carry the image only (no text chunk).

`build_figures.py` computes each chart's numbers once and uses them for both the chart
and its table. `--check` draws nothing: a PNG's bytes move with matplotlib's version, so
the tests check the tables, that the documents' figure links, the figures drawn and the
files in `figures/` agree, and that each PNG carries its image only (no text chunk, so
no software name or date).

**Each PDF names what it was built from.** Under the title, and in the PDF's Subject
field, the build writes `Version X · SHA-256 <12 hex digits>`: the package version and
the first 12 hex digits of a SHA-256 over the document's Markdown bytes followed by
each image it embeds, in order (`document_hash`, `title_stamp`). The tests compute the
same value and read the Subject back with the standard library (`pdf_subject`: the
document information sits in a zlib-compressed object stream), so a PDF not rebuilt
after an edit fails `tests/test_technical_reference_is_current.py` (the reference) or
`tests/test_document_pdfs_are_current.py` (the other three). The reference's Markdown
holds the source fingerprint and the module counts, so any change to the code moves
its hash too: rebuild with `--pdf` before running the suite. Twelve hex digits tell
versions of a document apart; they are not a security measure.

**A release build gives the same bytes every time.** With `SOURCE_DATE_EPOCH` set (the
release builder sets it), each PDF's dates are fixed, and its file identifier, the
PDF's trailer `/ID`, comes from the same digest as the stamp (`trailer_id`). Left to
pandoc, the identifier of a PDF with images is hashed from the LaTeX, which names the
random folder pandoc copies the images to, so two builds of one commit would differ in
it.

The sources, design and plain-language documents have no front matter. Their first
heading becomes the PDF's title (`--shift-heading-level-by=-1`), the title block sits
at the top of the first page (`notitlepage`), the author is the reference's, and the
sources and design documents list their sections and subsections in a table of
contents. Their headings keep the report class that `reference.latex` styles; the
build sets each one's running head to its title and the current section
(`_document_header`).

The `wrote ... (N bytes)` lines report each file's size on disk, as `wc -c` does, not a
count of characters: the Markdown has multi-byte characters.

A clean `--pdf` build still prints eleven unique tectonic warnings: an invalid UTF-8
byte in `lineno.sty`, a duplicate `@page.1` anchor, the absolute paths of the eight
font files, and tectonic's closing note that the TeX engine issued warnings. They come
from the toolchain, not the content. Treat any new warning as a real change. The
three other PDFs print the same notes, and one more per embedded figure: tectonic
names the absolute path of pandoc's temporary copy of each image.

Pandoc 3.9 also prints `[warning] Deprecated: --highlight-style. Use
--syntax-highlighting instead.`, from the flag that `build_reference.py` passes. It is
harmless with pandoc 3.9, but the `--pdf` build will fail once a pandoc release removes
the old flag; the fix is the one the warning names.

**No `PYTHONPATH` is needed.** `build_reference.py` puts the
folder that holds this tree first on `sys.path` itself. That is not proof, because
an installed copy can register a meta-path finder that still wins, so the script
then verifies that the package imports from this tree and refuses to build
against any other copy — see `_assert_correct_tree`.

## The generated-region contract

Everything mechanical in the document — the counts, era matrix, archetype
tables, public API index, enum index, entry-point parameter tables, frozen
baselines, configuration inventory, and the three module compendia — is written
by `build_reference.py` between markers:

```markdown
<!-- BEGIN GENERATED: era-matrix -->
...generated, overwritten on every build...
<!-- END GENERATED: era-matrix -->
```

**Edit prose outside the markers only.** Anything typed inside a marked region
is overwritten by the next build, and
`test_generated_regions_are_current` fails in the meantime.

Adding a generated section means adding an entry to `GENERATORS` in
`build_reference.py` *and* a matching marker pair in the Markdown. The build
refuses to run if a generator has no region, because a generator that writes
nowhere leaves the document silently stale.

## Why the content is extracted rather than written

Hand-written counts rot quietly, because prose has no build step: a document can
report 5 eras when there are 10, or describe modules that live in another folder.
So the numbers here are extracted, and
`frontier_market/tests/test_technical_reference_is_current.py` fails when they
stop matching the code.

## The currency guard

```bash
PYTHONPATH=.. .venv/bin/python -m pytest \
    frontier_market/tests/test_technical_reference_is_current.py -q
```

It checks the source fingerprint, the front-matter counts and both front-matter
versions (the document's and the package's, each the package version), byte-equality of the
manifest and of every generated region, that the PDF was built from the current
Markdown (its Subject carries the Markdown's hash), that every cited path exists, that every
`file.py::Symbol` citation names a symbol that file actually defines, that
the compendia account for every module on disk, and that every author-date
citation links to its entry under References in the form below, with every entry
cited.

It does **not** check prose. Whether a paragraph explains a cited
model correctly is editorial, and asserting it mechanically would be theater.

`tests/test_market_design_is_current.py` does the same for `MARKET_DESIGN.md`: its
cited paths and symbols exist, its citations follow the form below, and every
"reference §N", "sources §N" and "Section N" it points to exists. It also checks the
citations of `INSTITUTIONAL_DESIGN_SOURCES.md` in the same form; that document's
official texts are cited as their source cites them, with no link. A measured figure
there names the run that produced it, so a change of default that moves it shows up
when that run is repeated, not in this test.

## Citations

Published works are cited author-date in APA 7 form, and each citation is a link
to its entry under References, so a click in the PDF opens the entry:

| Authors | Narrative | Parenthetical |
| :--- | :--- | :--- |
| One | `[Nash (1950)](#ref-nash1950)` | `([Nash, 1950](#ref-nash1950))` |
| Two | `[Ho and Stoll (1981)](#ref-ho1981)` | `([Ho & Stoll, 1981](#ref-ho1981))` |
| Three or more | `[Duffie et al. (2005)](#ref-duffie2005)` | `([Duffie et al., 2005](#ref-duffie2005))` |

A locator goes after the year: `Bouchaud et al. (2018, Chapter 12)`. Each entry
under Academic works starts with its anchor, `[]{#ref-nash1950}`, named `ref-`
plus the first author's surname in lowercase ASCII plus the year, and gives the
DOI where the work has one. Pandoc writes the link as `\hyperref` and the anchor
as a `\label`. `MARKET_DESIGN.md` and `INSTITUTIONAL_DESIGN_SOURCES.md`, read on
GitHub as well as built, anchor their entries with `<a name="ref-nash1950"></a>`
instead, the form GitHub renders as a link target; `citation-anchors.lua` turns it
into the same `\label`, and the same test checks both forms. A group author is
named in full and ends with a period (`World Bank. (2002).`; anchor
`ref-worldbank2002`). Two works of one author in one year take a letter
(`Ngugi (2003a)`, `ref-ngugi2003a`), a work with no date is `n.d.`
(`ref-worldbanknd`), and an entry's month and day follow the year
(`(2022, January 11)`) while its citations give the year alone. A new entry follows the same form; the currency guard fails on a
citation that is unlinked, mislinked or misnamed, and on an entry nothing cites.
It cannot check that a work says what it is cited for: check a new entry against
the work itself (authors, year, title, venue, pages, and the cited content)
before it ships.

## Toolchain

`pandoc` (3.9 verified) and `tectonic` build the PDFs. Neither is a package
dependency: the simulator does not need them, and a checkout without them can
still regenerate the Markdown and the JSON. The suite does need a current PDF of
each document, because each PDF test compares the hash its build recorded with
the Markdown as it is. A change to the code changes the reference's Markdown (its
fingerprint and counts), so after one the suite passes only once the reference's
PDF is rebuilt, which needs both tools.

**The PDF build also needs three fonts.** The body is 12 pt Liberation Serif
(`fonts-liberation`, 2.1.5 verified), which has the metrics of Times New Roman and
an open license; code is DejaVu Sans Mono (see the glyph-coverage note below for
why); math is TeX Gyre Termes Math, which tectonic fetches from its TeX bundle.
Check the first two with `fc-list | grep -i -e "Liberation Serif" -e "DejaVu Sans Mono"`;
without them the `--pdf` build fails at the font setup. A PDF that must match
another build byte for byte needs the same font versions. Substituting another
mono face is fine provided it carries the Unicode box-drawing block **and** the
overfull count is re-measured — the scale in `reference.latex` is tuned to a
specific font's advance width.

## Notes worth keeping

- **The reference's prose is hand-authored and not machine-checked.** The
  currency guard verifies counts and that cited paths resolve; it cannot
  verify that a citation says what the prose claims. Verify a source before
  relying on it in a publication.
- **XeTeX drops characters the font has no glyph for, silently — it warns and
  typesets nothing.** A missing glyph would blank every ASCII diagram in the
  built PDF while the Markdown looks perfect. `reference.latex` sets the mono
  family to DejaVu Sans Mono (full box-drawing coverage) at `Scale=0.85`, and
  maps `σ`, `↔`, `≥` to their math equivalents via `newunicodechar`. The scale is
  load-bearing — see the comment in `reference.latex`. Two standing checks, both
  of which must read 0:
  `... build_reference.py --pdf 2>&1 | grep -c "could not represent"` and
  `... build_reference.py --pdf 2>&1 | grep -c Overfull`. The build's own output does
  not show every TeX warning; for a full count, write the same pandoc command
  (`pandoc_command`) to a `.tex` with `-s`, run `tectonic --keep-logs` on it, and count
  `Overfull` and `Missing character` in the `.log`. All four PDFs read 0 on both.
- **A dollar sign before a number is written `\$` in these documents.** The build
  reads `$...$` as math (the reference's formulas need it), and so does GitHub. Two
  amounts such as `US$10,000 ... US$15,000` on one line otherwise set everything
  between them as one formula, far past the margin.
- **The §38 traceability matrix uses ASCII `P`/`S`.** Symbol glyphs such as
  `●`/`○` hit the failure above and render every cell of the matrix blank.
- **`docs/` is excluded from the module counts and from the source fingerprint.**
  It is documentation machinery, not simulator code. Counting it would make the
  totals move whenever the build tooling changed, and would make editing the
  generator invalidate the provenance handle of the code it describes.
- **Hyphenation is disabled inside `\texttt`, and that is load-bearing.**
  Enabling it removes overfull lines but makes TeX insert a real hyphen at the
  break, so `intraday_bar_interval_seconds` sets as
  `intraday_bar_interval_-seconds`. In a reference whose identifiers get copied,
  that is a correctness bug. `code-breaks.lua` supplies zero-width break
  opportunities instead: after `/`, `_` and `[`, before a dotted name part, and
  between a lower-case letter and a capital (long CamelCase class names). Removing
  the filter brings back overfull lines with clipped content.
- **Tables keep 8 pt text and 9 pt code under the 12 pt body.** Their column
  widths were tuned at those sizes; `reference.latex` sets `\scriptsize` and its
  own `\codesize` inside tables.
- **The era matrix prints floats to four significant digits.** A rate such as
  39/1503 printed in full is a 20-character token that no column can hold; the
  JSON manifest keeps the full value.
- **Pandoc only gives a pipe table wrapping `p{}` columns when the table is
  wider than `--columns` (72).** Narrower tables get `l`/`r` columns, which never
  wrap, so a long cell overflows the page. `_table()` encodes proportional
  widths in the separator row and keeps it over that threshold. This is why the
  separators look padded.
- **A few hand-authored separators are tuned by hand and must stay that way.**
  The §2.2 capability table opens with a column of long typewriter paths that a
  content-width heuristic under-weights; its dash counts are set by hand. If you
  add rows to it, rebuild and check
  the overfull count is still zero:
  `... build_reference.py --pdf 2>&1 | grep -c Overfull`.
- **Never emit an empty code span.** Two backticks with nothing between them
  open a code span in pandoc's Markdown, and it runs on through the following
  lines as one unbreakable block. The package root's dotted name is empty, so
  `_module_entry()` writes "the package root" instead of a module name; with an
  empty span its entry would overflow the page.
- **The document numbers its own sections; `--number-sections` is off.** The
  Markdown headings carry the numbers the prose cross-references cite. Letting
  LaTeX number as well would produce `1.3.3  3.3 Standalone guarantee`.
- **Adding a test module changes `modules_test` and `loc_test`,** including when
  the module added is the currency guard itself. The live-module fingerprint is
  unaffected, which is the intended separation.
