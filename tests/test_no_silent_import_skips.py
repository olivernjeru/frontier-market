"""No test turns a failed import into a skip.

A test that wraps its import in ``try: ... except ImportError: pytest.skip(...)``
reports skipped when its subject is missing or broken, and the suite still
passes. Imports in tests are direct, so such a failure fails. An optional
third-party dependency is the one legitimate case, and it uses
``pytest.importorskip``, which this check allows. ``conftest.py`` files are
checked too: a guarded fixture skips every test that uses it.
"""

from __future__ import annotations

import ast
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]   # the folder holding frontier_market/ and tests/


def _test_files():
    """Test modules and the conftest files whose fixtures they use."""
    for pattern in ("test_*.py", "conftest.py"):
        for p in sorted(_ROOT.rglob(pattern)):
            rel = p.relative_to(_ROOT)
            if rel.parts[0] in ("frontier_market", "tests") and "_archive" not in rel.parts:
                yield p


def _skips_on_import_error(tree: ast.AST):
    for node in ast.walk(tree):
        if not isinstance(node, ast.Try):
            continue
        for handler in node.handlers:
            names = ast.unparse(handler.type) if handler.type is not None else ""
            if "ImportError" not in names and "ModuleNotFoundError" not in names:
                continue
            for inner in ast.walk(handler):
                if (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute)
                        and inner.func.attr == "skip"):
                    yield handler.lineno


def test_no_test_skips_when_an_import_fails():
    found = [f"{p.relative_to(_ROOT)}:{line}"
             for p in _test_files()
             for line in _skips_on_import_error(ast.parse(p.read_text(encoding="utf-8")))]
    assert not found, ("these tests skip when an import fails; import directly instead "
                       "(or use pytest.importorskip for an optional dependency):\n  "
                       + "\n  ".join(found))


def test_the_check_sees_the_pattern():
    sample = ast.parse("try:\n    import x\nexcept ImportError:\n    pytest.skip('no x')\n")
    assert list(_skips_on_import_error(sample)) == [3]
