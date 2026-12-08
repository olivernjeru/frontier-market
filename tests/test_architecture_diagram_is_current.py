"""``ARCHITECTURE.drawio`` must agree with the code.

Why this exists
---------------
The ``.drawio`` diagrams must stay current with the code, and a picture is
what people read first. Layout and emphasis are editorial, but four things on
the pages are checkable, so they are tested rather than proof-read:

* the pages are the seven expected, and each names the package version it
  describes, so a version bump fails here until the pages have been checked;
* no two boxes on a page partly overlap (they are disjoint, or one holds the
  other), so a page stays readable when it is edited;
* the two layout checks above (the version on each page, no partial overlap)
  hold for the guide's diagrams too, ``frontier_market/docs/FME_EXPLAINED.drawio``,
  whose facts ``frontier_market/tests/test_fme_explained_is_current.py`` checks;
* the Package architecture page's module and archetype counts are the
  capabilities manifest's, the source the technical reference is generated from;
* that page's "imports:" line in each subpackage box is the subpackage's import
  graph as parsed from the source, and every import points down the page except
  the arrows drawn dashed.

The reachability matrix that an earlier page drew is the table in
``simulation/README.md``, checked by ``simulation/tests/test_reachability.py``.

Algorithm
---------
One XML parse. A box is a vertex cell with a geometry; the overlap check is
pairwise within a page (a few dozen boxes, so quadratic is cheap). A label is
HTML, read with its entities decoded and its tags dropped. The import graph
comes from ``ast``: every import in a subpackage's modules, outside its
``tests/``, resolved to the subpackage it names. The counts come from
``docs/frontier_market.capabilities.json``, read rather than recomputed, so this
module and ``build_reference.py`` cannot drift in their definition of a live
module.
"""

from __future__ import annotations

import ast
import collections
import html
import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DRAWIO = ROOT / "ARCHITECTURE.drawio"
PACKAGE = ROOT / "frontier_market"
#: Every shipped diagram file: the layout checks run on each.
SHIPPED_DIAGRAMS = (DRAWIO, PACKAGE / "docs" / "FME_EXPLAINED.drawio")
MANIFEST = PACKAGE / "docs" / "frontier_market.capabilities.json"

PAGES = (
    "1. Package architecture",
    "2. From seed to outputs",
    "3. One trading day",
    "4. A trade's journey",
    "5. Settlement and buy-in",
    "6. Securities lending",
    "7. Era timeline",
)


def _pages(path=DRAWIO):
    return list(ET.parse(path).getroot().iter("diagram"))


def _page(name):
    for page in _pages():
        if page.get("name") == name:
            return page
    raise AssertionError(f"no page {name!r} in ARCHITECTURE.drawio")


def _text(cell):
    """A cell's label as plain text: entities decoded, tags dropped."""
    return re.sub(r"<[^>]+>", " ", html.unescape(cell.get("value") or ""))


def _boxes(page):
    """{cell id: (x, y, width, height)} for every vertex on the page."""
    out = {}
    for cell in page.iter("mxCell"):
        geometry = cell.find("mxGeometry")
        if cell.get("vertex") == "1" and geometry is not None:
            out[cell.get("id")] = tuple(
                float(geometry.get(k, 0)) for k in ("x", "y", "width", "height")
            )
    return out


@pytest.mark.unit
def test_the_pages_are_the_seven_expected():
    """A drawio file edited by hand is one typo from being unopenable."""
    assert tuple(p.get("name") for p in _pages()) == PAGES


@pytest.mark.unit
@pytest.mark.parametrize("path", SHIPPED_DIAGRAMS, ids=lambda p: p.name)
def test_each_page_names_the_version(path):
    """A reader of one exported page can tell which code it describes."""
    from frontier_market import __version__

    missing = [
        p.get("name") for p in _pages(path)
        if not any(f"version {__version__}" in _text(c) for c in p.iter("mxCell"))
    ]
    assert not missing, f"pages that do not name version {__version__}: {missing}"


def _holds(outer, inner):
    ox, oy, ow, oh = outer
    ix, iy, iw, ih = inner
    return ox <= ix and oy <= iy and ix + iw <= ox + ow and iy + ih <= oy + oh


@pytest.mark.unit
@pytest.mark.parametrize("path", SHIPPED_DIAGRAMS, ids=lambda p: p.name)
def test_no_two_boxes_on_a_page_partly_overlap(path):
    """Boxes are disjoint, or one holds the other: no box hides part of another."""
    bad = []
    for page in _pages(path):
        items = sorted(_boxes(page).items())
        for i, (a, ga) in enumerate(items):
            for b, gb in items[i + 1:]:
                width = min(ga[0] + ga[2], gb[0] + gb[2]) - max(ga[0], gb[0])
                height = min(ga[1] + ga[3], gb[1] + gb[3]) - max(ga[1], gb[1])
                if width > 0 and height > 0 and not (_holds(ga, gb) or _holds(gb, ga)):
                    bad.append(f"{page.get('name')}: {a} and {b}")
    assert not bad, "boxes that partly overlap:\n  " + "\n  ".join(bad)


# ---------------------------------------------------------------------------
# Page 1: Package architecture
# ---------------------------------------------------------------------------

#: ``subpackage/ (N)`` as written in the boxes.
_SUBPACKAGE_COUNT = re.compile(r"([a-z_]+)/\s*\((\d+)\)")
#: ``the simulator (N modules)`` in the container header.
_TOTAL_COUNT = re.compile(r"simulator \((\d+) modules\)")
#: ``N archetypes``.
_ARCHETYPE_COUNT = re.compile(r"(\d+) archetypes")
#: ``imports: a, b, c`` in a subpackage box ("none" for no imports).
_IMPORTS = re.compile(r"imports:\s*([a-z_, ]+)")


def _page_one_values():
    """{'(total)': n, '(archetypes)': n, subpackage: n} as the diagram claims."""
    claims = {}
    for cell in _page(PAGES[0]).iter("mxCell"):
        text = _text(cell)
        total = _TOTAL_COUNT.search(text)
        if total:
            claims["(total)"] = int(total.group(1))
        arche = _ARCHETYPE_COUNT.search(text)
        if arche:
            claims["(archetypes)"] = int(arche.group(1))
        for name, n in _SUBPACKAGE_COUNT.findall(text):
            claims[name] = int(n)
    return claims


def _manifest_truth():
    """{'(total)': n, '(archetypes)': n, subpackage: n} as the code stands."""
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    live = [m for m in manifest["modules"].values() if m.get("kind") == "live"]
    per = collections.Counter()
    for module in live:
        path = module["path"]
        if "/" in path:
            per[path.split("/", 1)[0]] += 1
    truth = dict(per)
    truth["(total)"] = len(live)
    truth["(archetypes)"] = len(manifest["archetypes"])
    return truth


@pytest.mark.unit
def test_the_architecture_page_counts_match_the_code():
    """Every number on page 1 must be the number the manifest reports.

    Only keys the diagram claims are compared: the page is a picture, not an
    inventory, and it may omit a subpackage. It may not state a wrong number
    for one it shows.
    """
    claims, truth = _page_one_values(), _manifest_truth()
    assert claims, "no counts parsed from page 1; this test would be vacuous"

    wrong = {
        key: (shown, truth[key])
        for key, shown in claims.items()
        if key in truth and shown != truth[key]
    }
    unknown = sorted(k for k in claims if k not in truth)

    assert not wrong, (
        "ARCHITECTURE.drawio page 1 disagrees with the code.\n"
        + "\n".join(
            f"  {k:<16} diagram says {shown}, manifest says {actual}"
            for k, (shown, actual) in sorted(wrong.items())
        )
        + "\n\nUpdate the diagram in the same change that moved the count. "
        "If the manifest itself is stale, regenerate it first: "
        "PYTHONPATH=.. .venv/bin/python frontier_market/docs/build_reference.py"
    )
    assert not unknown, (
        f"page 1 names subpackages the manifest does not know: {unknown}. "
        "Either the diagram invented one, or it was renamed in the code and "
        "not in the picture."
    )


def _subpackages():
    return {
        p.name for p in PACKAGE.iterdir()
        if (p / "__init__.py").exists()
        and not p.name.startswith(("_", "."))
        and p.name not in ("tests", "docs")
    }


def _import_graph():
    """{subpackage: the other subpackages its modules import}."""
    subs = _subpackages()
    graph = {s: set() for s in subs}
    for sub in subs:
        for path in (PACKAGE / sub).rglob("*.py"):
            rel = path.relative_to(PACKAGE).parts
            if "tests" in rel:
                continue
            package = list(rel[:-1])
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                names = []
                if isinstance(node, ast.ImportFrom) and node.level:
                    base = package[: len(package) - (node.level - 1)]
                    names = [(base + (node.module or "").split("."))[0]]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                elif isinstance(node, ast.Import):
                    names = [a.name for a in node.names]
                for name in names:
                    if "frontier_market." in name:
                        name = name.split("frontier_market.", 1)[1].split(".")[0]
                    if name in subs and name != sub:
                        graph[sub].add(name)
    return graph


def _architecture_boxes():
    """{subpackage: (cell id, claimed imports or None, geometry)} on page 1.

    A box may name two subpackages ("engine/ (3) + config/ (1)"): its imports
    line belongs to the first, and the second is claimed to import nothing.
    """
    page = _page(PAGES[0])
    boxes = _boxes(page)
    out = {}
    for cell in page.iter("mxCell"):
        text = _text(cell)
        match = _IMPORTS.search(text)
        if not match:
            continue
        claimed = {s.strip() for s in match.group(1).split(",")} - {"", "none"}
        first, *others = [name for name, _ in _SUBPACKAGE_COUNT.findall(text)]
        out[first] = (cell.get("id"), claimed, boxes[cell.get("id")])
        for other in others:
            out[other] = (cell.get("id"), set(), boxes[cell.get("id")])
    return out


@pytest.mark.unit
def test_the_architecture_page_imports_match_the_code():
    """Each box's "imports:" line is that subpackage's import graph."""
    graph, boxes = _import_graph(), _architecture_boxes()
    assert set(boxes) == set(graph), (
        f"page 1 shows {sorted(boxes)}; the package has {sorted(graph)}"
    )
    wrong = {
        sub: (sorted(claimed), sorted(graph[sub]))
        for sub, (_, claimed, _) in boxes.items() if claimed != graph[sub]
    }
    assert not wrong, (
        "page 1's imports lines disagree with the source "
        "(subpackage: (diagram, code)):\n  "
        + "\n  ".join(f"{k}: {v}" for k, v in sorted(wrong.items()))
    )


@pytest.mark.unit
def test_every_import_points_down_the_page_except_the_dashed_arrows():
    """An import to a box that is not lower on the page is drawn as a dashed arrow,
    and every dashed arrow is such an import."""
    page = _page(PAGES[0])
    boxes = _architecture_boxes()
    owner = {cell_id: sub for sub, (cell_id, claimed, _) in boxes.items() if claimed}
    dashed = {
        (c.get("source"), c.get("target")) for c in page.iter("mxCell")
        if c.get("edge") == "1" and "dashed=1" in (c.get("style") or "")
    }
    upward = set()
    for sub, targets in _import_graph().items():
        source_id, _, (_, source_y, _, _) = boxes[sub]
        for target in targets:
            target_id, _, (_, target_y, _, _) = boxes[target]
            if target_y <= source_y:
                upward.add((source_id, target_id))
    assert upward == dashed, (
        "imports that do not point down the page must be the dashed arrows: "
        f"upward imports {sorted(upward)}, dashed arrows {sorted(dashed)} "
        f"(cell ids; boxes by subpackage: {owner})"
    )
