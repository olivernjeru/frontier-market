"""``docs/FRONTIER_MARKET_TECHNICAL_REFERENCE.md`` must agree with the code.

Why this exists
---------------
The technical reference claims to be accurate about this package. That claim is
only worth something if something checks it: hand-written documentation rots
quietly, because prose has no build step (a document can report 5 eras when there
are 10, name enum members that do not exist, or describe modules that live in
another folder). This module is the reference's build step. It follows the
pattern set by ``tests/test_architecture_diagram_is_current.py``, which exists
for the same reason and draws the same boundary.

What is checked, and what is not
--------------------------------
Checked, because it is mechanical:

  1. the tree fingerprint in the front matter matches a fresh computation;
  2. the front-matter counts match a fresh extraction;
  3. the JSON manifest is byte-identical to a fresh generation;
  4. the generated regions of the Markdown are byte-identical to a fresh
     splice -- i.e. nobody hand-edited inside a generated block;
  5. every source path the prose cites in backticks exists on disk;
  6. every ``file.py::Symbol`` citation names a symbol that file defines;
  7. every module on disk appears in the compendium, and the compendium names
     no module that is not on disk;
  8. every author-date citation links to its entry under References and names
     that entry's authors and year in APA form, and every entry is cited.

Not checked: the prose. Whether a paragraph explains Ho and Stoll (1981)
correctly is editorial, and asserting it mechanically would be theater. That is
the same line ``test_architecture_diagram_is_current.py`` draws between a
diagram's factual claims and its layout.

Algorithm
---------
The generator is imported by file path (``docs/`` is not a package -- it has no
``__init__.py``, so it is neither importable as
``frontier_market.docs`` nor shipped) and re-run in memory. Comparison is by
byte equality on canonical JSON and on the spliced Markdown, so the check has no
opinion of its own about what "current" means -- it asks the generator, which is
the same code that produced the artifacts. Citation checking is one pass of a
compiled regex over the prose (generated regions excluded, since those are
already covered by the byte comparison), then a set difference against the
manifest; O(n) in document size. The academic-citation check parses each
References entry into its anchor, surnames and year, derives the entry's APA
in-text forms from them, and compares every link against those forms: one pass
over the document, with a dictionary lookup per link.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import unicodedata
from pathlib import Path

import pytest

PKG_DIR = Path(__file__).resolve().parent.parent          # .../frontier_market
REPO_DIR = PKG_DIR.parent                                 # holds frontier_market/
DOCS_DIR = PKG_DIR / "docs"
MD_PATH = DOCS_DIR / "FRONTIER_MARKET_TECHNICAL_REFERENCE.md"
JSON_PATH = DOCS_DIR / "frontier_market.capabilities.json"
BUILDER_PATH = DOCS_DIR / "build_reference.py"


# ---------------------------------------------------------------------------
# Loading the generator
# ---------------------------------------------------------------------------


def load_builder():
    """Import ``docs/build_reference.py`` by path.

    It is not importable as a module of this package on purpose: ``docs/`` has
    no ``__init__.py``, which is what keeps setuptools from shipping the
    documentation tooling inside the wheel. Shared with
    ``tests/test_document_pdfs_are_current.py``.
    """
    if not BUILDER_PATH.exists():                       # pragma: no cover
        pytest.fail(f"missing generator: {BUILDER_PATH}")
    spec = importlib.util.spec_from_file_location("_fm_doc_builder", BUILDER_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["_fm_doc_builder"] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def builder():
    return load_builder()


@pytest.fixture(scope="module")
def manifest(builder):
    return builder.build_manifest()


@pytest.fixture(scope="module")
def md_text():
    return MD_PATH.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# 1-2. Front matter agrees with the code
# ---------------------------------------------------------------------------


def _front_matter(text: str) -> dict:
    """Flat key -> value scrape of the YAML front matter.

    Not a YAML parse: the front matter is nested, and all this
    needs is the leaf scalars under ``counts:``. A flat
    scrape cannot be confused by indentation it does not understand, and PyYAML
    is not imported for a job this small.
    """
    end = text.index("\n---", 4)
    out = {}
    for line in text[4:end].splitlines():
        m = re.match(r"^\s*([a-z_]+):\s*(\S.*?)\s*$", line)
        if m and not m.group(2).startswith("|"):
            out[m.group(1)] = m.group(2).strip().strip('"')
    return out


def test_front_matter_counts_match_the_code(manifest, md_text):
    fm = _front_matter(md_text)
    c = manifest["counts"]
    expected = {
        "modules_live": c["modules_live"],
        "modules_test": c["modules_test"],
        "loc_live": c["loc_live"],
        "loc_test": c["loc_test"],
        "eras": c["eras"],
        "archetypes": c["archetypes"],
        "behaviors": c["behaviors"],
        "roster_presets": c["roster_presets"],
        "public_api_names": c["public_api_names"],
        "subpackages": c["subpackages_documented"],
    }
    wrong = {
        key: (fm.get(key), value)
        for key, value in expected.items()
        if fm.get(key) != str(value)
    }
    assert not wrong, (
        "the document's front matter disagrees with the code — "
        f"{ {k: f'says {a}, code says {b}' for k, (a, b) in wrong.items()} }. "
        "Rebuild with docs/build_reference.py and update the front matter."
    )


def _front_matter_versions(text: str) -> list:
    """Every ``version:`` value in the front matter, in order (the document's
    and the package's); ``_front_matter`` keeps only the last."""
    end = text.index("\n---", 4)
    return re.findall(r'^\s*version:\s*"([^"]*)"\s*$', text[4:end], re.M)


def test_front_matter_version_matches_the_package(manifest, md_text):
    versions = _front_matter_versions(md_text)
    assert len(versions) == 2 and set(versions) == {manifest["package_version"]}, (
        f"front matter says versions {versions!r}; the package reports "
        f"{manifest['package_version']!r}"
    )


def test_the_builder_syncs_every_version_line(builder, manifest, md_text):
    """A new version reaches both version lines; a builder that rewrote only
    the first left the package's at the old version."""
    synced = builder.sync_front_matter(md_text, dict(manifest, package_version="9.9.9"))
    assert _front_matter_versions(synced) == ["9.9.9", "9.9.9"]


def test_document_control_fingerprint_matches_the_tree(manifest, md_text):
    """The provenance handle must identify the tree that is actually here.

    The fingerprint names the source tree a published result was produced
    against, whatever version control does or does not record. A stale one is
    worse than none: it asserts a provenance that is false.
    """
    fp = manifest["source_fingerprint"]
    assert f"`{fp[:32]}`" in md_text and f"`{fp[32:]}`" in md_text, (
        f"the document does not carry the current tree fingerprint {fp}. "
        "Rebuild with docs/build_reference.py."
    )


# ---------------------------------------------------------------------------
# 3-4. Generated artifacts are current
# ---------------------------------------------------------------------------


def test_manifest_is_byte_identical_to_a_fresh_generation(builder, manifest):
    assert JSON_PATH.exists(), f"missing manifest: {JSON_PATH}"
    assert JSON_PATH.read_text(encoding="utf-8") == builder.canonical_json(manifest), (
        "frontier_market.capabilities.json is stale. Regenerate with "
        "`PYTHONPATH=.. python frontier_market/docs/build_reference.py`."
    )


def test_generated_regions_are_current(builder, manifest, md_text):
    """No generated region may have drifted, or been hand-edited.

    Byte equality against a fresh splice covers both: the generator is
    deterministic, so any difference means either the code moved or somebody
    typed inside a marked block.
    """
    assert builder.splice(md_text, manifest) == md_text, (
        "a generated region of the technical reference is out of date, or was "
        "edited by hand. Regenerate with docs/build_reference.py; edit prose "
        "OUTSIDE the <!-- BEGIN GENERATED --> markers only."
    )


def test_every_generator_has_a_region(builder, md_text):
    missing = [
        key for key in builder.GENERATORS
        if builder.BEGIN.format(key) not in md_text
        or builder.END.format(key) not in md_text
    ]
    assert not missing, (
        f"generators with no region in the document: {missing}. A generator "
        "whose region is absent writes nothing and leaves the document "
        "silently stale."
    )


def test_prose_arities_match_the_entry_point_tables(manifest, md_text):
    """Parameter counts stated in prose must match the extracted signatures.

    A count typed into the prose ("``MarketSimulation`` takes 40 constructor
    parameters") can contradict the generated tables in §4.4 beside it, and
    byte-comparing the generated regions cannot catch a wrong number in the
    prose.
    """
    prose = _strip_generated(md_text)
    wrong = []
    for qualified, params in manifest["entry_points"].items():
        parts = qualified.split(".")
        n = len(params)
        # The bare name and the ``Class.method`` form (`SyntheticMarket.generate`),
        # which the bare name alone does not match.
        for symbol in {parts[-1], ".".join(parts[-2:])}:
            for stated in re.findall(rf"`{re.escape(symbol)}`[^.\n]{{0,60}}?"
                                     r"(\d+)\s+parameters", prose):
                if int(stated) != n:
                    wrong.append(f"{qualified}: prose says {stated}, code has {n}")
    assert not wrong, (
        "parameter counts stated in prose disagree with the signatures: "
        f"{wrong}"
    )


# ---------------------------------------------------------------------------
# 5-6. Citations resolve
# ---------------------------------------------------------------------------

#: File extensions that make a backticked span a source reference rather than
#: an identifier.
_SOURCE_SUFFIXES = ("py", "md", "yaml", "yml", "json", "toml", "ini",
                    "drawio", "lua", "latex", "pdf")

#: A backticked span that looks like a source reference. Requiring it to end in
#: a known extension or a `/` is what keeps expressions such as
#: `max_spread_pct/2` -- a formula, not a path -- out of the citation set.
_CITATION = re.compile(
    r"`([A-Za-z_][\w./-]*?(?:\.(?:" + "|".join(_SOURCE_SUFFIXES) + r")|/))"
    r"(?:::([A-Za-z_]\w*))?`"
)

#: Cited paths that intentionally do not resolve on disk, each with its reason.
_ALLOWED_MISSING = {
    # A user-supplied extension point (participants/behaviors/DOCUMENTATION.md,
    # reachable via build_behavior); this package does not ship one.
    "config/strategies.yaml",
}


def _strip_generated(text: str) -> str:
    """Remove generated regions; they are covered by byte comparison already."""
    return re.sub(
        r"<!-- BEGIN GENERATED: [^>]+ -->.*?<!-- END GENERATED: [^>]+ -->",
        "", text, flags=re.S)


def _basename_index():
    """basename -> resolved paths, for citations given without a directory.

    Tables in the module sections cite bare filenames under a heading that
    already establishes the directory (`core.py`, `matching.py` under
    `core/slb/`). That is normal technical writing, and rewriting it into full
    paths would make those tables unreadable. A bare name is accepted when it
    identifies exactly one file in the package; an ambiguous or unknown one is
    still a failure, so typos are still caught.
    """
    index = {}
    for path in PKG_DIR.rglob("*"):
        if path.is_file() and "__pycache__" not in path.parts:
            index.setdefault(path.name, []).append(path)
    return index


def _resolve(cited: str, basenames):
    """Resolve a cited path, or return None.

    Tried in order: relative to the package, to the repository, to the
    directory above the repository (which is how the parent package's
    ``__init__.py`` is cited), and finally as an unambiguous bare filename.
    """
    stripped = cited.rstrip("/")
    for base in (PKG_DIR, REPO_DIR, REPO_DIR.parent):
        if (base / stripped).exists():
            return base / stripped
    if "/" not in stripped:
        found = basenames.get(stripped, [])
        if len(found) == 1:
            return found[0]
    return None


def test_every_cited_path_exists(md_text):
    prose = _strip_generated(md_text)
    basenames = _basename_index()
    missing = sorted({
        cited for cited, _ in _CITATION.findall(prose)
        if cited.rstrip("/") not in _ALLOWED_MISSING
        and _resolve(cited, basenames) is None
    })
    assert not missing, (
        f"the document cites {len(missing)} path(s) that do not exist: "
        f"{missing}. A reference that points at a file nobody can open is "
        "exactly the failure this module exists to prevent."
    )


def test_bare_filename_citations_are_unambiguous(md_text):
    """A bare filename must identify exactly one file.

    `engine.py` exists five times over in this package. If the document ever
    cites one without a directory, the reader cannot tell which is meant --
    and neither can this test, which is the signal that the prose needs the
    path spelled out.
    """
    prose = _strip_generated(md_text)
    basenames = _basename_index()
    ambiguous = sorted({
        cited for cited, _ in _CITATION.findall(prose)
        if "/" not in cited
        and cited.rstrip("/") not in _ALLOWED_MISSING
        and not (PKG_DIR / cited).exists()
        and len(basenames.get(cited, [])) > 1
    })
    assert not ambiguous, (
        "these bare filenames are ambiguous and must be cited with their "
        f"directory: { {c: [str(p.relative_to(PKG_DIR)) for p in basenames[c]] for c in ambiguous} }"
    )


def test_every_cited_symbol_is_defined_by_the_file_it_is_cited_from(md_text):
    """`path/to/file.py::Symbol` must actually define ``Symbol``.

    Checked by AST rather than by substring, so a symbol that appears only in a
    comment or a docstring does not count as defined.
    """
    import ast

    prose = _strip_generated(md_text)
    basenames = _basename_index()
    wrong = []
    for cited, symbol in _CITATION.findall(prose):
        if not symbol or cited.rstrip("/") in _ALLOWED_MISSING:
            continue
        path = _resolve(cited, basenames)
        if path is None or path.is_dir() or path.suffix != ".py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        defined = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                defined.add(node.name)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
                defined.add(node.id)
        if symbol not in defined:
            wrong.append(f"{cited}::{symbol}")
    assert not wrong, (
        f"cited symbols not defined by the file they are cited from: {wrong}"
    )


# ---------------------------------------------------------------------------
# 7. The compendium accounts for every module
# ---------------------------------------------------------------------------


#: A compendium entry heading. Restricted to spans ending in `.py` so it cannot
#: also match the entry-point headings in §4.4, which are level-4 too but name
#: callables (`simulation.build_scenario`) rather than files.
_COMPENDIUM_HEADING = re.compile(r"^#### `([\w./_-]+\.py)`", re.M)


def _compendium_entries(md_text):
    return _COMPENDIUM_HEADING.findall(md_text)


def test_compendium_covers_every_live_and_test_module(manifest, md_text):
    """Appendices D and E must account for every shipped and test module."""
    on_disk = set(manifest["modules"])
    documented = set(_compendium_entries(md_text))

    undocumented = sorted(on_disk - documented)
    phantom = sorted(documented - set(manifest["modules"]))

    assert not undocumented, (
        f"{len(undocumented)} module(s) exist but appear in no compendium "
        f"entry: {undocumented[:10]}{'…' if len(undocumented) > 10 else ''}"
    )
    assert not phantom, (
        f"{len(phantom)} compendium entr(ies) name a module that is not on "
        f"disk: {phantom}"
    )



def test_compendium_entry_count_matches_the_counts_table(manifest, md_text):
    entries = _compendium_entries(md_text)
    c = manifest["counts"]
    expected = c["modules_live"] + c["modules_test"]
    assert len(entries) == len(set(entries)), "duplicate compendium entries"
    assert len(entries) == expected, (
        f"{len(entries)} compendium entries against {expected} live+test "
        f"modules on disk ({c['modules_live']} live + {c['modules_test']} test)"
    )


# ---------------------------------------------------------------------------
# 8. Academic citations link to their references
# ---------------------------------------------------------------------------

#: A reference entry: an anchor, then the authors in APA form and the year. The
#: anchor is a pandoc span in the reference, ``[]{#ref-nash1950}Nash, J. F.
#: (1950). ...``, and an HTML anchor in ``MARKET_DESIGN.md`` and the sources
#: document, which GitHub renders, ``<a name="ref-nash1950"></a>Nash, J. F. (1950).
#: ...``. The year may carry a letter (two works of one author in one year,
#: ``2003a``), be ``n.d.`` (a data set with no date), and be followed by the month
#: and day (``(2022, January 11)``); an in-text citation gives the year alone.
_REF_ENTRY = re.compile(
    r"(?:\[\]\{#|<a name=\")(ref-[a-z0-9]+)(?:\}|\"></a>)(.+?)\s"
    r"\((\d{4}[a-z]?|n\.d\.)(?:, [^()]+)?\)\.", re.S)

#: An in-text citation: a link to one of those anchors. Pandoc writes it as a
#: PDF link to the entry.
_REF_LINK = re.compile(r"\[([^\]]+)\]\(#(ref-[a-z0-9]+)\)")


def _academic_works(md_text, heading="## Academic works"):
    """anchor -> (surnames, year) for every entry under ``heading``."""
    start = md_text.index(f"\n{heading}\n")
    end = md_text.find("\n## ", start + 1)
    works = {}
    for block in md_text[start:end if end != -1 else None].split("\n\n"):
        m = _REF_ENTRY.match(block.strip())
        if m:
            authors = " ".join(m.group(2).split())
            # "Ho, T., & Stoll, H. R." -> ["Ho, T.", "Stoll, H. R."]; a group
            # author ends with a period: "World Bank." -> "World Bank".
            names = re.split(r"(?<=\.),\s+(?:&\s+)?", authors)
            works[m.group(1)] = ([n.split(",")[0].strip().rstrip(".") for n in names],
                                 m.group(3))
    return works


def _anchor_for(surname, year):
    """``ref-`` + the first author's surname in lowercase ASCII + the year
    (``n.d.`` written ``nd``)."""
    ascii_name = unicodedata.normalize("NFKD", surname).encode("ascii", "ignore").decode()
    return ("ref-" + re.sub(r"[^a-z]", "", ascii_name.lower())
            + re.sub(r"[^a-z0-9]", "", year))


def _apa_names(surnames):
    """APA 7 author part, narrative and parenthetical.

    One author: Nash. Two: Ho and Stoll (narrative), Ho & Stoll (parenthetical).
    Three or more: Duffie et al.
    """
    if len(surnames) == 1:
        return surnames[0], surnames[0]
    if len(surnames) == 2:
        return f"{surnames[0]} and {surnames[1]}", f"{surnames[0]} & {surnames[1]}"
    return f"{surnames[0]} et al.", f"{surnames[0]} et al."


def _is_apa_citation(text, surnames, year):
    """Narrative ``Nash (1950)`` or parenthetical ``Nash, 1950``, optionally
    with a locator after the year (``Bouchaud et al. (2018, Chapter 12)``)."""
    narrative, parenthetical = _apa_names(surnames)
    text = " ".join(text.split())
    year = re.escape(year)
    return bool(
        re.fullmatch(rf"{re.escape(narrative)} \({year}(?:, [^()]+)?\)", text)
        or re.fullmatch(rf"{re.escape(parenthetical)}, {year}(?:, [^()]+)?", text))


def test_academic_citations_link_to_their_references(md_text):
    """Clicking a citation must reach its reference, and every citation must say
    so in the same form.

    Checked: each link's target is an entry; each link's text is that entry's
    APA in-text form; each anchor is named after its entry; every entry is cited;
    and no entry is cited as plain text without a link.
    """
    problems = citation_problems(md_text, "# References", "## Academic works")
    assert not problems, "academic citations: " + "; ".join(problems)


def citation_problems(md_text, references_heading, works_heading):
    """Every problem with a document's author-date citations, as text.

    ``references_heading`` starts the references (the body is what comes before
    it); ``works_heading`` is the heading the entries sit under. Shared with
    ``tests/test_market_design_is_current.py``, which checks the design and
    sources documents.
    """
    works = _academic_works(md_text, works_heading)
    if not works:
        return [f"no entries found under {works_heading!r}"]
    body = md_text[: md_text.index(f"\n{references_heading}\n")]
    problems = [
        f"{anchor} should be named {_anchor_for(surnames[0], year)}"
        for anchor, (surnames, year) in works.items()
        if anchor != _anchor_for(surnames[0], year)
    ]
    cited = set()
    for text, anchor in _REF_LINK.findall(body):
        if anchor not in works:
            problems.append(f"[{text}] links to {anchor}, which no entry carries")
            continue
        cited.add(anchor)
        surnames, year = works[anchor]
        if not _is_apa_citation(text, surnames, year):
            narrative, parenthetical = _apa_names(surnames)
            problems.append(f"[{text}] should read '{narrative} ({year})' or "
                            f"'{parenthetical}, {year}'")
    problems += [f"{anchor} is never cited" for anchor in sorted(set(works) - cited)]
    unlinked = _REF_LINK.sub("", body)
    for surnames, year in works.values():
        # The gap may span a line break: prose wraps inside citations. A year
        # with a letter is found with or without it ("2003" for "2003a").
        dated = year[:4].isdigit()
        year_rx = rf"{year[:4]}[a-z]?\b" if dated else re.escape(year)
        if re.search(rf"\b{re.escape(surnames[0])}\b[^()]{{0,80}}?\(?{year_rx}", unlinked):
            problems.append(f"{surnames[0]} ({year}) is cited without a link")
    return problems


# ---------------------------------------------------------------------------
# Housekeeping
# ---------------------------------------------------------------------------


def test_docs_is_not_an_importable_package():
    """``docs/`` must stay out of the wheel.

    ``pyproject.toml`` finds packages by looking for ``__init__.py``. Adding one
    here would ship the documentation tooling — and the PDF — inside the
    distribution.
    """
    assert not (DOCS_DIR / "__init__.py").exists(), (
        "frontier_market/docs/__init__.py would make the documentation "
        "tooling an importable, SHIPPED subpackage. Remove it."
    )


def test_the_pdf_is_built_from_this_markdown(builder):
    """The PDF must be built from the Markdown as it is now.

    The build writes the package version and a hash of the Markdown to the PDF's
    Subject (``build_reference.title_stamp``); a PDF built before the Markdown's
    last change carries another hash. Rebuild with ``build_reference.py --pdf``.
    """
    pdf = DOCS_DIR / "FRONTIER_MARKET_TECHNICAL_REFERENCE.pdf"
    assert pdf.exists(), f"missing built PDF: {pdf}"
    assert pdf.read_bytes()[:5] == b"%PDF-", "not a PDF"
    assert builder.pdf_subject(pdf) == builder.title_stamp(MD_PATH), (
        f"{pdf.name} was not built from the current {MD_PATH.name}: rebuild it "
        "with build_reference.py --pdf")


def test_the_builder_check_mode_reports_current(builder, capsys):
    """``build_reference.py --check`` writes nothing and exits 0 on a current tree."""
    assert builder.main(["--check"]) == 0
    assert capsys.readouterr().out.strip() == "current"
