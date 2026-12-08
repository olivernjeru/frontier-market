"""The documentation's figures and their tables are current.

``docs/build_figures.py`` draws four charts into ``docs/figures/`` and writes a
table of each chart's numbers, and the design document's liquidity table, into
generated regions of the sources and design documents. The guide
``FME_EXPLAINED.md`` shows three diagrams that draw.io exports into the same
folder from the pages of ``FME_EXPLAINED.drawio``; the builder's ``DIAGRAMS``
records each one's page and the digest of that page at its export.

This module recomputes every table from the package and compares it with its
region; checks that the figures the documents link, the figures the builder
draws or records and the files in ``docs/figures/`` are the same set; checks
that no diagram's page changed since its export; and checks that each PNG
carries image chunks only, since a text chunk would carry a software name or a
date. It does not compare image bytes: they move with matplotlib's and
draw.io's versions, and the release is tested on three Pythons.

The validation report's seed-0 worlds come from ``synthetic/tests/shared_worlds.py``,
which the stylized-fact tests read too: the intraday one takes about 40 s.
"""

from __future__ import annotations

import importlib.util
import re
import struct
import sys
from pathlib import Path

import pytest

DOCS_DIR = Path(__file__).resolve().parents[1] / "docs"
BUILDER_PATH = DOCS_DIR / "build_figures.py"
FIGURES_DIR = DOCS_DIR / "figures"
DOCUMENTS = ("INSTITUTIONAL_DESIGN_SOURCES.md", "MARKET_DESIGN.md", "FME_EXPLAINED.md")
#: The chunks a figure may carry: the image, its palette and its pixel size.
IMAGE_CHUNKS = {"IHDR", "PLTE", "tRNS", "pHYs", "IDAT", "IEND"}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@pytest.fixture(scope="module")
def builder():
    """Import ``docs/build_figures.py`` by path (``docs/`` is not a package)."""
    spec = importlib.util.spec_from_file_location("_fm_figure_builder", BUILDER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_fm_figure_builder"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="session")
def report_worlds_seed0():
    """The validation report's seed-0 worlds, ``(daily, intraday)``, shared."""
    from frontier_market.synthetic.tests.shared_worlds import report_worlds

    return report_worlds(0)


def png_chunks(path: Path) -> list:
    """The chunk types of a PNG file, in order."""
    data = path.read_bytes()
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError(f"{path.name} is not a PNG file")
    chunks, i = [], len(PNG_SIGNATURE)
    while i < len(data):
        (length,) = struct.unpack(">I", data[i:i + 4])
        chunks.append(data[i + 4:i + 8].decode("latin-1"))
        i += 12 + length
    return chunks


@pytest.mark.slow
def test_every_table_matches_the_package(builder, report_worlds_seed0):
    texts = builder.tables(builder.inputs(worlds=report_worlds_seed0))
    stale = []
    for name, (document, _) in builder.REGIONS.items():
        if builder.region(document.read_text(encoding="utf-8"), name) != texts[name].strip():
            stale.append(f"{name} ({document.name})")
    assert not stale, (
        "stale tables: " + ", ".join(stale)
        + ". Regenerate with `python frontier_market/docs/build_figures.py`.")


def test_every_figure_is_drawn_linked_and_present(builder):
    linked = set()
    for name in DOCUMENTS:
        text = (DOCS_DIR / name).read_text(encoding="utf-8")
        linked |= set(re.findall(r"\]\(figures/([^)\s]+\.png)\)", text))
    on_disk = {p.name for p in FIGURES_DIR.iterdir() if p.is_file()}
    drawn, exported = set(builder.FIGURES), set(builder.DIAGRAMS)
    assert not drawn & exported, f"both drawn and exported: {sorted(drawn & exported)}"
    assert linked == drawn | exported == on_disk, (
        f"linked {sorted(linked)}, drawn {sorted(drawn)}, exported {sorted(exported)}, "
        f"on disk {sorted(on_disk)}")


def test_each_diagram_is_the_export_of_its_current_page(builder):
    """An edited page fails here until it is exported again and its digest recorded."""
    stale = builder.stale_diagrams()
    assert not stale, (
        "pages changed since their export: " + ", ".join(stale) + ". Export each again "
        "(docs/README.md, Rebuilding), look at it, and record its digest in DIAGRAMS: "
        + ", ".join(f"{page!r}: {builder.diagram_digest(page)}"
                    for page, _ in builder.DIAGRAMS.values()))


def test_no_figure_carries_a_text_chunk():
    figures = sorted(FIGURES_DIR.glob("*.png"))
    assert figures, "docs/figures/ has no PNG"
    extra = {p.name: sorted(set(png_chunks(p)) - IMAGE_CHUNKS) for p in figures}
    assert not any(extra.values()), f"chunks other than the image's: {extra}"
