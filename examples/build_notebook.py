"""Build the examples notebook from the three example scripts.

    python examples/build_notebook.py           # write frontier_market_examples.ipynb
    python examples/build_notebook.py --check   # exit 1 if the notebook is stale

The scripts are the one copy of the code. Each is written in the "percent" cell
format: a line ``# %% [markdown]`` starts a text cell, whose lines are comments
(the leading ``#`` and one space are removed), and a line ``# %%`` starts a code
cell. The notebook is an introduction, an install cell, then each script's cells
in order. It installs the package at the version in
``frontier_market/__init__.py`` and its Colab link opens that version's tag, so
both follow the version. It stores no outputs.

How it works: one pass over each script's lines splits it at the markers into
cells; the notebook is nbformat 4.5 JSON written with sorted keys and a
one-space indent, and each cell's id comes from its script and position, so a
build of the same scripts gives the same bytes. The version is read from the
package's source with ``ast``, so the builder imports nothing from the package
and runs before it is installed.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

HERE = Path(__file__).resolve().parent
NOTEBOOK = HERE / "frontier_market_examples.ipynb"
SCRIPTS = ("settlement_cycle.py", "short_selling.py", "fee_change.py")
PACKAGE_INIT = HERE.parent / "frontier_market" / "__init__.py"
REPOSITORY = "olivernjeru/frontier-market"

INTRO = """\
# frontier_market: three examples

[Open this notebook in Colab]({colab})

frontier_market simulates FME, a fictional frontier stock exchange, and the market
around it. Each example below changes one rule, runs the same simulated year again,
and compares what moved: a shorter settlement cycle, short selling with a lending
market, and a lower exchange fee.

The code comes from the three scripts in the repository's `examples/` folder, which
the test suite runs. The first cell installs frontier_market {version}."""

INSTALL = "%pip install --quiet frontier-market=={version}"

_MARKER = re.compile(r"^# %%(?P<markdown> \[markdown\])?\s*$")


def package_version(init: Path = PACKAGE_INIT) -> str:
    """The ``__version__`` string assigned in the package's ``__init__.py``."""
    for node in ast.parse(init.read_text(encoding="utf-8")).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and getattr(node.targets[0], "id", None) == "__version__"):
            return ast.literal_eval(node.value)
    raise ValueError(f"no __version__ in {init}")


def colab_url(version: str) -> str:
    """The Colab link that opens the notebook at the tag of ``version``."""
    return (f"https://colab.research.google.com/github/{REPOSITORY}/blob/"
            f"v{version}/examples/{NOTEBOOK.name}")


def split_cells(text: str, name: str) -> List[Tuple[str, str]]:
    """``(kind, source)`` for each cell of a percent-format script, in order.

    A script must start with a marker, and every cell must have content; a
    text cell's lines must all be comments. Anything else raises ``ValueError``
    so a script that the notebook would show wrongly stops the build.
    """
    cells: List[Tuple[str, List[str]]] = []
    for number, line in enumerate(text.splitlines(), 1):
        match = _MARKER.match(line)
        if match:
            cells.append(("markdown" if match["markdown"] else "code", []))
        elif line.startswith("# %%"):
            raise ValueError(f"{name}:{number}: a cell marker other than "
                             f"'# %%' or '# %% [markdown]'")
        elif not cells:
            raise ValueError(f"{name}:{number}: text before the first cell marker")
        elif cells[-1][0] == "markdown":
            if line != "#" and not line.startswith("# "):
                if line.strip():
                    raise ValueError(f"{name}:{number}: a text cell line is not a comment")
                cells[-1][1].append("")
            else:
                cells[-1][1].append(line[2:])
        else:
            cells[-1][1].append(line)
    out = []
    for kind, lines in cells:
        source = "\n".join(lines).strip("\n")
        if not source.strip():
            raise ValueError(f"{name}: an empty {kind} cell")
        out.append((kind, source))
    return out


def _cell(kind: str, source: str, cell_id: str) -> dict:
    lines = source.splitlines(keepends=True)
    cell = {"cell_type": kind, "id": cell_id, "metadata": {}, "source": lines}
    if kind == "code":
        cell.update(execution_count=None, outputs=[])
    return cell


def build(version: Optional[str] = None) -> str:
    """The notebook's text, built from the scripts."""
    version = version or package_version()
    cells = [_cell("markdown", INTRO.format(colab=colab_url(version), version=version),
                   "intro"),
             _cell("code", INSTALL.format(version=version), "install")]
    for script in SCRIPTS:
        stem = Path(script).stem.replace("_", "-")
        parts = split_cells((HERE / script).read_text(encoding="utf-8"), script)
        cells += [_cell(kind, source, f"{stem}-{n}")
                  for n, (kind, source) in enumerate(parts, 1)]
    notebook = {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python",
                           "name": "python3"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }
    return json.dumps(notebook, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Build the examples notebook.")
    parser.add_argument("--check", action="store_true",
                        help="write nothing; exit 1 if the notebook is stale")
    args = parser.parse_args(argv)
    text = build()
    current = NOTEBOOK.read_text(encoding="utf-8") if NOTEBOOK.is_file() else None
    if args.check:
        if current != text:
            print(f"{NOTEBOOK.name} is stale: run python examples/build_notebook.py")
            return 1
        print(f"{NOTEBOOK.name} is current")
        return 0
    NOTEBOOK.write_text(text, encoding="utf-8")
    print(f"wrote {NOTEBOOK.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
