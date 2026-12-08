"""``docs/MARKET_DESIGN.md`` must agree with the code and with the documents it cites.

Why this exists
---------------
The design document names rules, code locations and measured figures, and points into
the technical reference and the sources document by section number. Prose has no build
step, so this module is its check, in the manner of
``tests/test_technical_reference_is_current.py``, whose helpers it reuses.

Checked, because it is mechanical:

  1. every source path cited in backticks exists, and every ``file.py::Symbol`` names a
     symbol that file defines;
  2. every author-date citation links to its entry under References in APA form, every
     entry is cited, and none is plain text;
  3. every "reference §N" and "sources §N" names a section of that document, and every
     "Section N" one of this document's own, so a renumbering cannot leave a pointer
     stale.

The sources document, ``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, cites published works
the same way, so check 2 runs on it too. Its official texts are cited as their source
cites them, with no link, and the check passes over them.

Not checked: whether a design argument is right, or whether a measured figure is still
current. Each figure names the run that produced it, so it can be re-run.

Algorithm
---------
Regular-expression passes over the document, then set lookups against the section
numbers parsed from the three documents' headings; linear in the documents' size.
"""

from __future__ import annotations

import ast
import re

import pytest

from . import test_technical_reference_is_current as ref_checks

DESIGN_MD = ref_checks.DOCS_DIR / "MARKET_DESIGN.md"
SOURCES_MD = ref_checks.DOCS_DIR / "INSTITUTIONAL_DESIGN_SOURCES.md"

#: A numbered heading: "## 6. The daily ..." gives "6", "### 6.3 Resting ..." gives "6.3".
_HEADING_NUMBER = re.compile(r"^#{2,3} (\d+(?:\.\d+)?)\.?\s", re.M)

#: A pointer into another document, with the sections listed after it, across a line
#: break if the prose wraps: "reference §6.3", "reference §25, §26, §28",
#: "Sources §2.5 and §2.6".
_POINTER = re.compile(
    r"\b(reference|sources)\s+(§\d+(?:\.\d+)?(?:(?:,|\s+and)\s+§\d+(?:\.\d+)?)*)", re.I)

#: A pointer within this document: "Section 25".
_OWN_SECTION = re.compile(r"\bSection (\d+)\b")


@pytest.fixture(scope="module")
def design_text():
    return DESIGN_MD.read_text(encoding="utf-8")


def _sections(path):
    return set(_HEADING_NUMBER.findall(path.read_text(encoding="utf-8")))


def _defined(path):
    """Names a module defines: classes, functions (methods included) and assignments."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
    return names


def test_every_cited_path_and_symbol_exists(design_text):
    basenames = ref_checks._basename_index()
    missing, undefined = set(), []
    for cited, symbol in ref_checks._CITATION.findall(design_text):
        path = ref_checks._resolve(cited, basenames)
        if path is None:
            missing.add(cited)
        elif symbol and path.suffix == ".py" and symbol not in _defined(path):
            undefined.append(f"{cited}::{symbol}")
    assert not missing, f"MARKET_DESIGN.md cites paths that do not exist: {sorted(missing)}"
    assert not undefined, (
        f"MARKET_DESIGN.md cites symbols their files do not define: {undefined}")


def test_academic_citations_link_to_their_references(design_text):
    problems = ref_checks.citation_problems(design_text, "## References", "## References")
    assert not problems, "MARKET_DESIGN.md citations: " + "; ".join(problems)


def test_the_sources_documents_citations_link_to_their_references():
    sources_text = SOURCES_MD.read_text(encoding="utf-8")
    problems = ref_checks.citation_problems(sources_text, "## References", "## References")
    assert not problems, "INSTITUTIONAL_DESIGN_SOURCES.md citations: " + "; ".join(problems)


def test_every_section_pointer_resolves(design_text):
    known = {"reference": _sections(ref_checks.MD_PATH), "sources": _sections(SOURCES_MD)}
    own = set(re.findall(r"^### (\d+)\. ", design_text, re.M))
    stale = set()
    for doc, listed in _POINTER.findall(design_text):
        for number in re.findall(r"§(\d+(?:\.\d+)?)", listed):
            if number not in known[doc.lower()]:
                stale.add(f"{doc.lower()} §{number}")
    stale |= {f"Section {n}" for n in _OWN_SECTION.findall(design_text) if n not in own}
    assert not stale, (
        f"MARKET_DESIGN.md points at sections that do not exist: {sorted(stale)}")
