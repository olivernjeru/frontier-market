"""Every docstring example in the package runs and prints what it says.

The examples are standard doctests: each ``>>>`` statement runs with the
module's own globals, and any output written under it is compared, with
``...`` matching anything and whitespace normalized. A failure here means a
docstring documents code that no longer works the way it says.

Modules are found by walking the package: tests, the documentation tooling and
private folders (a name starting with ``_``) are skipped.
"""

from __future__ import annotations

import doctest
import importlib
from pathlib import Path

import pytest

import frontier_market as fm

PKG_DIR = Path(fm.__file__).parent
SKIP_FOLDERS = {"tests", "docs"}
FLAGS = doctest.ELLIPSIS | doctest.NORMALIZE_WHITESPACE


def _modules_with_examples() -> list[str]:
    names = []
    for path in sorted(PKG_DIR.rglob("*.py")):
        folders = path.relative_to(PKG_DIR).parts[:-1]
        if SKIP_FOLDERS & set(folders) or any(f.startswith("_") for f in folders):
            continue
        if ">>> " not in path.read_text(encoding="utf-8"):
            continue
        parts = list(path.relative_to(PKG_DIR).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts = parts[:-1]
        names.append(".".join([fm.__name__, *parts]))
    return names


MODULES = _modules_with_examples()


def test_the_walk_finds_the_examples():
    assert MODULES, "no module with docstring examples was found: the walk is broken"


@pytest.mark.parametrize("name", MODULES)
def test_docstring_examples_run_as_documented(name):
    module = importlib.import_module(name)
    runner = doctest.DocTestRunner(optionflags=FLAGS, verbose=False)
    report: list[str] = []
    finder = doctest.DocTestFinder(exclude_empty=True)
    for test in finder.find(module, name, globs=dict(vars(module))):
        runner.run(test, out=report.append)
    assert runner.failures == 0, "".join(report)
    assert runner.tries > 0, f"{name} contains '>>> ' but no doctest example ran"
