"""Standalone / single-import-tree guard for frontier_market.

frontier_market is a self-contained simulated environment: its source must import
nothing outside itself. This test parses every source module's imports (via
``ast``) and fails if any reaches anything else under the parent package (a
sibling package, in a development tree), or reaches this package under a second
absolute name (which would create a second class tree, where ``isinstance``
fails across the two copies). Allowed: relative imports, absolute imports under
the package's own name, and stdlib / third-party packages.

The package's own absolute name follows the folder layout. In a
development tree ``frontier_market/`` sits inside a parent package, so the name
is ``<parent>.frontier_market`` and a bare ``frontier_market`` import is a
second tree. In a public release ``frontier_market`` is the top-level package,
so the bare name is its own and there is no parent.

Shared infrastructure that frontier_market needs is vendored under
``frontier_market/infrastructure/`` (see its README). If this test fails, do not
re-add an external import — vendor what you need or use a relative import.
"""

from __future__ import annotations

import ast
import importlib
from pathlib import Path

import pytest

# Package root: .../frontier_market
FM_ROOT = Path(__file__).resolve().parent.parent

# The parent package, if the layout has one, and the package's own absolute name.
_PARENT = FM_ROOT.parent.name if (FM_ROOT.parent / "__init__.py").is_file() else None
_OWN = f"{_PARENT}.{FM_ROOT.name}" if _PARENT else FM_ROOT.name

def _is_forbidden(module: str | None) -> bool:
    """True if an absolute import target is outside standalone frontier_market."""
    if not module:
        return False
    if module == _OWN or module.startswith(_OWN + "."):
        return False
    top = module.split(".")[0]
    # This package reached under a second absolute name -- what would create a
    # duplicate class tree.
    if top == FM_ROOT.name:
        return True
    # Anything else under the parent package lies outside frontier_market: a
    # sibling package, or the parent itself.
    if _PARENT and top == _PARENT:
        return True
    return False


def _source_files() -> list[Path]:
    return [
        p for p in FM_ROOT.rglob("*.py")
        if "/tests/" not in str(p) and "__pycache__" not in str(p)
    ]


def test_frontier_market_source_has_no_external_imports():
    violations: list[str] = []
    for py in _source_files():
        tree = ast.parse(py.read_text(), filename=str(py))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if _is_forbidden(alias.name):
                        violations.append(f"{py.relative_to(FM_ROOT)}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                # level > 0 == relative import (intra-package) -> always allowed.
                if node.level == 0 and _is_forbidden(node.module):
                    violations.append(
                        f"{py.relative_to(FM_ROOT)}: from {node.module} import ..."
                    )
    assert not violations, (
        "frontier_market source must be standalone (no external / second-name "
        "imports). Vendor under frontier_market/infrastructure/ or use a relative "
        "import. Offenders:\n  " + "\n  ".join(sorted(violations))
    )


def test_the_own_name_follows_the_layout():
    """The name the guard allows is the name this package is imported under."""
    module = importlib.import_module(_OWN)
    assert Path(module.__file__).resolve() == FM_ROOT / "__init__.py"


def test_guard_detects_a_forbidden_import():
    """Self-check: the detector flags the import styles it is meant to catch."""
    if _PARENT:
        assert _is_forbidden(f"{_PARENT}.sibling.module")        # a sibling package
        assert _is_forbidden(_PARENT)                             # the parent itself
        assert _is_forbidden(f"{FM_ROOT.name}.simulation.loop")  # a second name
    # Allowed forms:
    assert not _is_forbidden(f"{_OWN}.simulation.loop")
    assert not _is_forbidden("numpy")
    assert not _is_forbidden(None)  # relative import (ImportFrom.module is None)


def test_vendored_infrastructure_present():
    infra = FM_ROOT / "infrastructure"
    for mod in ("event_store.py", "settlement_risk.py"):
        assert (infra / mod).exists(), f"missing vendored {mod}"
