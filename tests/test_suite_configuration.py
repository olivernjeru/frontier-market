"""Guards on the test suite's own configuration.

Why this exists
---------------
``testpaths`` is declared twice -- in ``pytest.ini`` and in
``[tool.pytest.ini_options]`` of ``pyproject.toml`` -- and pytest silently
ignores entries that do not exist. Both properties combined make the
configuration fail *quietly* in two directions:

* A **stale** entry (a directory that was deleted) is ignored with no warning.
* A **missing** entry means a real test directory is never collected, so a
  green suite says nothing about the code those tests cover. This is the worse
  failure.

``pytest.ini`` takes precedence when both files are present, so a directory
missing there is uncollected however correct ``pyproject.toml`` is. These tests
assert the two declarations agree with each other *and* with the filesystem, so
neither failure mode can recur silently.
"""

from __future__ import annotations

import configparser
import tomllib
from pathlib import Path

import pytest

_PACKAGE_ROOT = Path(__file__).resolve().parent.parent
_PYTEST_INI = _PACKAGE_ROOT / "pytest.ini"
_PYPROJECT = _PACKAGE_ROOT / "pyproject.toml"


def _ini_testpaths() -> set[str]:
    parser = configparser.ConfigParser()
    parser.read(_PYTEST_INI)
    return set(parser["pytest"]["testpaths"].split())


def _pyproject_testpaths() -> set[str]:
    with open(_PYPROJECT, "rb") as fh:
        data = tomllib.load(fh)
    return set(data["tool"]["pytest"]["ini_options"]["testpaths"])


def _discovered_test_dirs() -> set[str]:
    """Every directory named ``tests`` that actually holds ``test_*.py``.

    Excludes ``.venv`` (third-party test suites), ``__pycache__`` and archive
    folders, whose tests exercise code that is not part of the package.
    """
    found: set[str] = set()
    for path in _PACKAGE_ROOT.rglob("tests"):
        if not path.is_dir():
            continue
        parts = set(path.parts)
        if parts & {".venv", "__pycache__", "_archive", "archive"}:
            continue
        if not any(path.glob("test_*.py")):
            continue
        found.add(path.relative_to(_PACKAGE_ROOT).as_posix())
    return found


@pytest.mark.unit
def test_pytest_ini_and_pyproject_declare_the_same_testpaths():
    """The two declarations must not drift apart.

    ``pytest.ini`` wins at runtime, so a divergence means ``pyproject.toml``
    documents a suite that is not the one being run.
    """
    ini, proj = _ini_testpaths(), _pyproject_testpaths()
    assert ini == proj, (
        "pytest.ini and pyproject.toml testpaths disagree.\n"
        f"  only in pytest.ini:     {sorted(ini - proj)}\n"
        f"  only in pyproject.toml: {sorted(proj - ini)}"
    )


@pytest.mark.unit
def test_no_configured_testpath_is_stale():
    """Every configured path must exist; pytest ignores missing ones silently."""
    missing = sorted(p for p in _ini_testpaths() if not (_PACKAGE_ROOT / p).is_dir())
    assert not missing, (
        "testpaths entries that do not exist on disk (pytest ignores these "
        f"without warning): {missing}"
    )


@pytest.mark.unit
def test_every_real_test_directory_is_collected():
    """Every directory holding ``test_*.py`` must be in ``testpaths``.

    A directory absent here is never collected, so its tests cannot fail and a
    green suite says nothing about the code they cover.
    """
    configured, discovered = _ini_testpaths(), _discovered_test_dirs()
    uncollected = sorted(discovered - configured)
    assert not uncollected, (
        "test directories exist but are NOT in testpaths, so their tests never "
        f"run: {uncollected}"
    )


@pytest.mark.unit
def test_every_test_directory_is_an_importable_package():
    """Each ``tests/`` dir needs ``__init__.py``, or it only works by luck.

    Without it a test directory can pass in the full suite -- another testpath
    containing ``__init__.py`` is collected first and puts the repo root on
    ``sys.path``, so absolute ``frontier_market...`` imports happen
    to resolve -- and fail with ``ModuleNotFoundError`` when targeted alone.

    A suite that passes only in one invocation order is a suite nobody can
    bisect. This asserts the property directly for every test directory.
    """
    missing = sorted(
        d for d in _discovered_test_dirs()
        if not (_PACKAGE_ROOT / d / "__init__.py").is_file()
    )
    assert not missing, (
        "test directories that are not importable packages, so they can only "
        f"be collected as part of a larger run: {missing}"
    )
