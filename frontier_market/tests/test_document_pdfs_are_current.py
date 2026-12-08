"""The PDFs of the sources, design and plain-language documents match their Markdown.

Why this exists
---------------
``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, ``docs/MARKET_DESIGN.md`` and
``docs/FME_EXPLAINED.md`` ship with a PDF of each, built by
``docs/build_reference.py --docs-pdf``. The Markdown is the one source, and a PDF
left from before an edit would disagree with it while still looking finished.

Checked: each PDF exists, and its Subject field holds the package version and the
hash of the Markdown and images it should be built from, the same text its title
page prints (``build_reference.title_stamp``). The reference's PDF has the same
check in ``tests/test_technical_reference_is_current.py``.

Not checked: the layout, which only a reader can judge.

Algorithm
---------
``build_reference.document_hash``: a SHA-256 over the Markdown's bytes, then each
embedded image's bytes in order of appearance, cut to 12 hex digits.
``build_reference.pdf_subject`` reads the Subject with the standard library: it
inflates each compressed stream of the PDF (zlib) and finds the field with a
regular expression. Linear in the size of the files; no PDF tool is needed.
"""

from __future__ import annotations

import pytest

from . import test_technical_reference_is_current as ref_checks


@pytest.fixture(scope="module")
def builder():
    return ref_checks.load_builder()


@pytest.mark.parametrize("name", ["INSTITUTIONAL_DESIGN_SOURCES.md", "MARKET_DESIGN.md",
                                  "FME_EXPLAINED.md"])
def test_the_pdf_is_built_from_this_markdown(builder, name):
    assert name in builder.DOC_PDFS
    md = ref_checks.DOCS_DIR / name
    pdf = md.with_suffix(".pdf")
    assert pdf.exists(), f"missing built PDF: {pdf.name}; build it with --docs-pdf"
    assert builder.pdf_subject(pdf) == builder.title_stamp(md), (
        f"{pdf.name} was not built from the current {name} and its figures: "
        "rebuild it with build_reference.py --docs-pdf")


@pytest.mark.parametrize("name", ["FRONTIER_MARKET_TECHNICAL_REFERENCE.md",
                                  "INSTITUTIONAL_DESIGN_SOURCES.md", "MARKET_DESIGN.md",
                                  "FME_EXPLAINED.md"])
def test_each_build_sets_the_pdfs_file_identifier_from_its_content(builder, name):
    """Two builds of one commit give the same bytes.

    Left to pandoc, the identifier of a PDF with images hashes the random folder
    its images are copied to, so two builds would differ in it.
    """
    md = ref_checks.DOCS_DIR / name
    cmd = builder.pandoc_command(md, md.with_suffix(".pdf"))
    assert f"pdf-trailer-id={builder.trailer_id(md)}" in cmd
    one = builder.trailer_id(md)[1:33]
    assert len(one) == 32 and int(one, 16) >= 0


def test_every_document_built_to_pdf_is_tested(builder):
    """A document added to the build is added to the test above."""
    assert set(builder.DOC_PDFS) == {
        "INSTITUTIONAL_DESIGN_SOURCES.md", "MARKET_DESIGN.md", "FME_EXPLAINED.md"}
