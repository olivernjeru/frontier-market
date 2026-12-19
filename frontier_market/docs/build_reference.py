#!/usr/bin/env python3
"""Build the frontier_market technical reference from the code itself.

Why this exists
---------------
The document this script feeds claims to be accurate about ``frontier_market``.
That claim is only worth something if the numbers in it are *extracted*, not
transcribed: hand-written counts drift as the code changes (a document can
report 5 eras when there are 10, or name enum members that do not exist), and a
document assembled by summarizing such sources inherits every error.

So the mechanical content of the reference -- counts, public API, enum members,
constructor defaults, the era matrix, the module compendium -- is produced here,
from the code, and written into the Markdown between explicit generated-region
markers. Prose outside those markers is hand-authored and never touched.
``frontier_market/tests/test_technical_reference_is_current.py`` re-runs this
extraction and fails if the committed artifacts no longer match the tree.

Which tree
----------
If more than one checkout exists and one of them is installed, an import can
resolve to the other one. ``_assert_correct_tree()`` puts the folder that holds
this tree first on ``sys.path`` and then verifies, at run time, that the
package really imports from the tree this file lives in, because silently
extracting from the wrong tree would produce a document that is confidently
wrong. The package's import name follows the folder layout (``PKG_NAME``), so
the same script works in a development tree and in a public release.

Algorithms and data structures
------------------------------
* **AST walk, never regex over source.** Every module fact comes from
  ``ast.parse`` + a single ``ast.NodeVisitor`` pass collecting top-level
  ``ClassDef`` / ``FunctionDef`` / ``Import`` / ``ImportFrom``. A regex over
  source can report a module as having callers it does not have (a name in a
  comment or string). O(n) in source bytes.
* **Reverse importer index built by inversion, not re-scanning.** One forward
  pass produces ``module -> imports``; that mapping is inverted once into
  ``module -> importers``. O(V+E) total, against O(V^2) for the naive
  "grep each module's name across the tree" approach, and it cannot report a
  string match inside a comment as an import.
* **Relative-import resolution by level arithmetic.** ``ImportFrom.level`` is
  the number of leading dots; the target package is the importer's dotted
  package truncated by ``level-1`` segments. Done explicitly because
  ``frontier_market`` uses relative imports almost exclusively, and treating
  them as absolute would make the importer index empty while looking fine.
* **Source fingerprint = SHA-256 over sorted ``(relpath, sha256(bytes))``**, over
  the package's source and configuration files, computed by
  ``simulation.provenance`` (the same value every run records). Sorting before
  folding makes it filesystem-order independent; hashing paths as well as
  contents makes a rename visible. It identifies the code itself, independent of
  any version-control history.
* **Canonical JSON** -- ``sort_keys=True``, fixed separators, ``ensure_ascii``
  off -- so the manifest is byte-stable across runs and diffs cleanly. The
  currency test compares bytes, which only works if generation is
  deterministic.
* **Content hash on every PDF** -- ``document_hash`` is a SHA-256 over the
  Markdown's bytes, then each embedded image's bytes in order, cut to 12 hex
  digits. The build prints it under each PDF's title and writes it to the
  PDF's Subject; the tests read the Subject back (``pdf_subject``: the
  document information sits in a zlib-compressed object stream) and compare it
  with a fresh hash, so a PDF that no longer matches its Markdown fails them.

Usage (from the folder that contains ``frontier_market/``)
--------------------------------------------------------
    python frontier_market/docs/build_reference.py
    python frontier_market/docs/build_reference.py --pdf --docs-pdf
"""

from __future__ import annotations

import argparse
import ast
import dataclasses
import hashlib
import importlib
import inspect
import json
import re
import subprocess
import sys
import zlib
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

DOCS_DIR = Path(__file__).resolve().parent
PKG_DIR = DOCS_DIR.parent                      # .../frontier_market
REPO_DIR = PKG_DIR.parent                      # the folder that holds frontier_market/

# The import name follows the folder layout. In a development tree
# frontier_market/ sits inside a parent package, so the name is
# "<parent>.frontier_market" and the import root is the parent's parent. In a
# public release frontier_market is the top-level package.
if (REPO_DIR / "__init__.py").is_file():
    PKG_NAME = f"{REPO_DIR.name}.{PKG_DIR.name}"
    ROOT_DIR = REPO_DIR.parent                 # the directory to put on sys.path
else:
    PKG_NAME = PKG_DIR.name
    ROOT_DIR = REPO_DIR

MD_PATH = DOCS_DIR / "FRONTIER_MARKET_TECHNICAL_REFERENCE.md"
JSON_PATH = DOCS_DIR / "frontier_market.capabilities.json"
PDF_PATH = DOCS_DIR / "FRONTIER_MARKET_TECHNICAL_REFERENCE.pdf"
TEMPLATE_PATH = DOCS_DIR / "reference.latex"
LUA_FILTER_PATH = DOCS_DIR / "code-breaks.lua"
CITATION_FILTER_PATH = DOCS_DIR / "citation-anchors.lua"
#: The documents built to PDF beside the reference (``--docs-pdf``), each next to
#: its Markdown, and whether its PDF opens with a table of contents. The guide,
#: a few pages long, has none.
DOC_PDFS: Dict[str, bool] = {
    "INSTITUTIONAL_DESIGN_SOURCES.md": True,
    "MARKET_DESIGN.md": True,
    "FME_EXPLAINED.md": False,
}

ARCHIVE_NAME = "_archive"


# --------------------------------------------------------------------------
# Tree identity
# --------------------------------------------------------------------------


def _assert_correct_tree() -> None:
    """Fail loudly if the package resolves to a different checkout.

    ``ROOT_DIR`` is put first on ``sys.path`` (when it is not already there), so
    no ``PYTHONPATH`` is needed. That alone is not proof: an installed copy
    registers a *meta-path finder*, which can still win, so the result is
    verified rather than assumed.

    The check is on ``frontier_market`` itself, a regular package that always
    has ``__file__``. Checking the parent package instead would be fragile: a
    parent without ``__init__.py`` is a namespace package whose ``__file__`` is
    ``None``, so such a guard would raise ``TypeError`` in the one situation it
    exists to diagnose.
    """
    if str(ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(ROOT_DIR))
    module = importlib.import_module(PKG_NAME)
    resolved = Path(module.__file__).resolve().parent
    if resolved != PKG_DIR:
        raise SystemExit(
            f"REFUSING TO BUILD: `{PKG_NAME}` imports from\n"
            f"    {resolved}\n"
            f"but this script lives in\n    {PKG_DIR}\n"
            "Another copy is installed or earlier on sys.path; remove it, or run "
            "from a clean environment."
        )


def source_fingerprint() -> str:
    """The source fingerprint of the documented tree.

    The same function every run records in its provenance
    (``simulation.provenance``), applied to this tree, so a result can be matched
    to the reference that describes its code.
    """
    prov = _fm("simulation.provenance")
    return prov.files_fingerprint(PKG_DIR, prov.source_files(PKG_DIR))


# --------------------------------------------------------------------------
# Module discovery + classification
# --------------------------------------------------------------------------


def _classify(rel: Path) -> str:
    parts = rel.parts
    if "tests" in parts or rel.name.startswith("test_") or rel.name == "conftest.py":
        return "test"
    return "live"


def discover_modules() -> List[Path]:
    """Every ``.py`` under the package, except this tooling and retired code.

    ``docs/`` is excluded. This script is documentation
    machinery, not part of the simulator's capability surface, and counting
    it would make the module totals move whenever the build tooling changed.
    It is also excluded from the source fingerprint for the same reason: editing
    the generator must not invalidate the provenance handle of the code it
    describes. ``docs/`` has no ``__init__.py``, so it is not an importable
    package either.
    """
    out = []
    for p in sorted(PKG_DIR.rglob("*.py")):
        if "__pycache__" in p.parts or ".pytest_cache" in p.parts:
            continue
        if p.relative_to(PKG_DIR).parts[0] in ("docs", ARCHIVE_NAME):
            continue
        out.append(p)
    return out


# --------------------------------------------------------------------------
# AST extraction
# --------------------------------------------------------------------------


class _ModuleVisitor(ast.NodeVisitor):
    """Collect top-level definitions and every import edge in one pass."""

    def __init__(self) -> None:
        self.classes: List[str] = []
        self.functions: List[str] = []
        self.imports: List[Tuple[Optional[int], Optional[str], List[str]]] = []

    # Only top-level defs are part of a module's public shape; nested defs are
    # implementation detail. So visit_Module walks body directly rather than
    # letting generic_visit recurse into function bodies for definitions.
    def visit_Module(self, node: ast.Module) -> None:
        for child in node.body:
            if isinstance(child, ast.ClassDef):
                self.classes.append(child.name)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.functions.append(child.name)
        # Imports can be nested (guarded/TYPE_CHECKING/local), and those are
        # real dependency edges, so the import walk does recurse.
        self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        self.imports.append((0, None, [a.name for a in node.names]))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        self.imports.append((node.level or 0, node.module, [a.name for a in node.names]))


def _dotted(rel: Path) -> str:
    """`core/regulatory/era_profile.py` -> `core.regulatory.era_profile`."""
    parts = list(rel.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_relative(importer_dotted: str, is_pkg_init: bool, level: int,
                      module: Optional[str]) -> Optional[str]:
    """Resolve a relative ImportFrom to a dotted name inside frontier_market.

    ``level`` is the leading-dot count. For a plain module ``a.b.c``, level 1
    means "the package ``a.b``"; for a package ``__init__`` whose dotted name is
    already ``a.b``, level 1 means ``a.b`` itself. Getting this wrong empties
    the importer index while still producing a plausible-looking document.
    """
    if level == 0:
        return None
    base = importer_dotted.split(".") if importer_dotted else []
    if not is_pkg_init:
        base = base[:-1]                       # drop the module name
    trim = level - 1
    if trim:
        base = base[:-trim] if trim <= len(base) else []
    target = ".".join(base + ([module] if module else []))
    return target or None


_RULE_CHARS = set("=-~^\"'`#*_")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s")


def _summary(docstring: Optional[str], limit: int = 340) -> str:
    """A title plus its first descriptive sentence, normalized to one line.

    Most modules here use the reST convention of a short title followed by an
    underline rule, so the first line alone reads as a bare label ("FME Era
    Profile Registry") and carries no information. When the title is followed
    by a rule, the first sentence of the next paragraph is appended, which is
    where the actual description lives. Sentence splitting is naive on
    purpose -- one regex on terminal punctuation followed by whitespace -- and
    the result is length-capped, because this feeds a compendium table where a
    runaway paragraph is worse than a truncated one.
    """
    if not docstring:
        return ""
    lines = [ln.rstrip() for ln in docstring.strip().splitlines()]
    body = [ln for ln in lines if ln.strip()]
    if not body:
        return ""

    title = body[0].strip()
    underlined = (
        len(lines) > 1
        and lines[1].strip() != ""
        and set(lines[1].strip()) <= _RULE_CHARS
    )

    if not underlined:
        text = title
    else:
        rest = []
        for ln in lines[2:]:
            if ln.strip():
                rest.append(ln.strip())
            elif rest:
                break
        gloss = _SENTENCE_END.split(" ".join(rest), 1)[0] if rest else ""
        # Some docstrings open the body with a bullet list; the leading marker
        # reads as a stray dash once the title and gloss are joined by an
        # em dash.
        gloss = re.sub(r"^[-*+]\s+", "", gloss)
        text = f"{title.rstrip('.')} — {gloss}" if gloss else title

    text = re.sub(r"\s+", " ", text).strip()

    # reST -> Markdown. Roles are stripped before the double-backtick collapse:
    # 21 module docstrings use them, and `:class:`~pkg.mod.Cls`` left to the
    # generic rule renders as a stray dash followed by a dotted path. The
    # leading `~` means "show the last component only", which is what a reader
    # of this document wants anyway.
    text = re.sub(r":(?:class|func|meth|mod|attr|data|exc|ref|obj):`~?([^`]+)`",
                  lambda m: f"`{m.group(1).rsplit('.', 1)[-1]}`", text)
    text = re.sub(r"``([^`]+)``", r"`\1`", text)
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return text.rstrip(".")


def extract_modules(paths: List[Path]) -> Dict[str, Dict[str, Any]]:
    mods: Dict[str, Dict[str, Any]] = {}
    for p in paths:
        rel = p.relative_to(PKG_DIR)
        src = p.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(rel))
        v = _ModuleVisitor()
        v.visit(tree)
        dotted = _dotted(rel)
        mods[str(rel).replace("\\", "/")] = {
            "path": str(rel).replace("\\", "/"),
            "dotted": dotted,
            "kind": _classify(rel),
            "loc": src.count("\n") + (0 if src.endswith("\n") or not src else 1),
            "summary": _summary(ast.get_docstring(tree)),
            "classes": v.classes,
            "functions": [f for f in v.functions if not f.startswith("_")],
            "private_functions": [f for f in v.functions if f.startswith("_")],
            "_raw_imports": v.imports,
            "_is_pkg_init": rel.name == "__init__.py",
        }
    return mods


def build_import_graph(mods: Dict[str, Dict[str, Any]]) -> None:
    """Populate ``imports`` / ``imported_by`` in place (single inversion)."""
    by_dotted = {m["dotted"]: path for path, m in mods.items()}
    forward: Dict[str, set] = defaultdict(set)

    for path, m in mods.items():
        for level, module, names in m["_raw_imports"]:
            targets: List[str] = []
            if level:
                base = _resolve_relative(m["dotted"], m["_is_pkg_init"], level, module)
                if base:
                    targets.append(base)
                    # `from .foo import Bar` may name a submodule, not an object.
                    targets.extend(f"{base}.{n}" for n in names)
            elif module and module.startswith(PKG_NAME):
                stripped = module[len(PKG_NAME) + 1:]
                targets.append(stripped)
                targets.extend(f"{stripped}.{n}" for n in names)
            for t in targets:
                if t in by_dotted and by_dotted[t] != path:
                    forward[path].add(by_dotted[t])

    reverse: Dict[str, set] = defaultdict(set)
    for src, dsts in forward.items():
        for d in dsts:
            reverse[d].add(src)

    for path, m in mods.items():
        m["imports"] = sorted(forward.get(path, ()))
        m["imported_by"] = sorted(reverse.get(path, ()))
        del m["_raw_imports"]
        del m["_is_pkg_init"]


# --------------------------------------------------------------------------
# Live introspection
# --------------------------------------------------------------------------

SUBPACKAGES = [
    "core", "core.orderbook", "core.regulatory", "core.boards", "core.settlement",
    "core.slb", "core.indices", "core.corporate_actions", "core.agents",
    "core.compliance", "core.data", "core.market_making",
    "engine", "frictions", "participants", "participants.substrate",
    "participants.behaviors", "participants.kits", "risk", "risk.monitors",
    "infrastructure", "simulation", "synthetic",
    "synthetic.intraday", "config", "viz",
]


def _fm(name: str = ""):
    mod = PKG_NAME + (f".{name}" if name else "")
    return importlib.import_module(mod)


def extract_public_api() -> Dict[str, List[str]]:
    api: Dict[str, List[str]] = {}
    for sub in SUBPACKAGES:
        names = getattr(_fm(sub), "__all__", None)
        api[sub] = list(names) if names else []
    return api


def _jsonable(value: Any) -> Any:
    """Render a default/field value as something stable and JSON-safe."""
    if value is inspect.Parameter.empty:
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, date):
        return value.isoformat()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if hasattr(value, "name") and hasattr(value, "value"):    # Enum member
        return f"{type(value).__name__}.{value.name}"
    return repr(value)


def extract_signature(fn) -> List[Dict[str, Any]]:
    out = []
    for name, p in inspect.signature(fn).parameters.items():
        if name in ("self", "cls"):
            continue
        if p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        ann = p.annotation
        out.append({
            "name": name,
            "annotation": (ann if isinstance(ann, str)
                           else getattr(ann, "__name__", None) or str(ann))
                          if ann is not inspect.Parameter.empty else None,
            "default": _jsonable(p.default),
            "required": p.default is inspect.Parameter.empty,
        })
    return out


def extract_eras() -> List[Dict[str, Any]]:
    from frontier_market.core.regulatory.era_profile import ERA_PROFILES
    out = []
    for p in ERA_PROFILES:
        rec = {f.name: _jsonable(getattr(p, f.name)) for f in dataclasses.fields(p)}
        out.append(rec)
    return out


def extract_archetypes() -> List[Dict[str, Any]]:
    reg = _fm("participants").get_participant_registry()
    out = []
    for name in reg.list_archetypes():
        a = reg.archetype(name)
        rec = {}
        for k, v in vars(a).items():
            rec[k] = _jsonable(v)
        out.append(rec)
    return out


def extract_behaviors() -> List[str]:
    from frontier_market.participants.behaviors.registry import list_behaviors
    return list(list_behaviors())


def extract_roster_presets() -> List[str]:
    return list(_fm("participants").get_participant_registry().list_rosters())


ENUMS_OF_INTEREST = [
    ("core.regulatory.era_profile", "MatchingMode"),
    ("core.regulatory.timeline", "Timeline"),
    ("core.regulatory.trading_sessions", "TradingSession"),
    ("core.regulatory.trading_sessions", "OrderValidity"),
    ("core.orderbook.order", "OrderSide"),
    ("core.orderbook.order", "OrderType"),
    ("core.orderbook.order", "OrderStatus"),
    ("core.boards.manager", "BoardType"),
    ("risk.config", "RiskMode"),
    ("risk.config", "EnforcementPolicy"),
    ("risk.signals", "Severity"),
    ("risk.actions", "MitigationKind"),
    ("infrastructure.event_store", "EventType"),
]


def extract_enums() -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for mod_name, enum_name in ENUMS_OF_INTEREST:
        try:
            enum_cls = getattr(_fm(mod_name), enum_name)
            members = [m.name for m in enum_cls]
        except Exception as exc:                      # loud, never silent
            out[f"{mod_name}.{enum_name}"] = {"error": f"{type(exc).__name__}: {exc}"}
            continue
        out[f"{mod_name}.{enum_name}"] = {
            "module": mod_name,
            "name": enum_name,
            "members": members,
            "count": len(members),
        }
    return out


def extract_entry_points() -> Dict[str, Any]:
    from frontier_market.simulation.loop import MarketSimulation
    from frontier_market.simulation.scenario import build_scenario
    from frontier_market.core.exchange_session import build_exchange_session
    from frontier_market.synthetic.world import SyntheticMarket
    return {
        "simulation.MarketSimulation": extract_signature(MarketSimulation.__init__),
        "simulation.build_scenario": extract_signature(build_scenario),
        "core.build_exchange_session": extract_signature(build_exchange_session),
        "synthetic.SyntheticMarket.generate": extract_signature(SyntheticMarket.generate),
    }


def extract_frozen_baselines() -> Dict[str, str]:
    from frontier_market.simulation.tests.test_run_fingerprint import (
        FROZEN_DEFAULTS,
    )
    return dict(FROZEN_DEFAULTS)


def extract_config_inventory() -> List[Dict[str, Any]]:
    out = []
    for p in sorted(PKG_DIR.rglob("*.yaml")) + sorted(PKG_DIR.rglob("*.yml")) + \
            sorted(PKG_DIR.rglob("*.json")):
        if "__pycache__" in p.parts or ".pytest_cache" in p.parts:
            continue
        rel = str(p.relative_to(PKG_DIR)).replace("\\", "/")
        if rel.startswith("docs/") or ARCHIVE_NAME in p.parts:
            continue
        out.append({
            "path": rel,
            "bytes": p.stat().st_size,
            "kind": p.suffix.lstrip("."),
        })
    return out


# --------------------------------------------------------------------------
# Manifest
# --------------------------------------------------------------------------


def build_manifest() -> Dict[str, Any]:
    _assert_correct_tree()

    paths = discover_modules()
    mods = extract_modules(paths)
    build_import_graph(mods)

    live = {k: v for k, v in mods.items() if v["kind"] == "live"}
    tests = {k: v for k, v in mods.items() if v["kind"] == "test"}

    api = extract_public_api()
    eras = extract_eras()
    archetypes = extract_archetypes()
    behaviors = extract_behaviors()

    manifest = {
        "schema_version": 1,
        "package": PKG_NAME,
        "package_version": _fm().__version__,
        "generated_by": "frontier_market/docs/build_reference.py",
        "source_fingerprint": source_fingerprint(),
        "counts": {
            "modules_live": len(live),
            "modules_live_excluding_dunder_init": len(
                [m for m in live.values() if not m["path"].endswith("__init__.py")]),
            "modules_test": len(tests),
            "modules_total": len(mods),
            "loc_live": sum(m["loc"] for m in live.values()),
            "loc_test": sum(m["loc"] for m in tests.values()),
            "eras": len(eras),
            "archetypes": len(archetypes),
            "behaviors": len(behaviors),
            "roster_presets": len(extract_roster_presets()),
            "public_api_names": sum(len(v) for v in api.values()),
            "subpackages_documented": len(SUBPACKAGES),
        },
        "eras": eras,
        "archetypes": archetypes,
        "behaviors": behaviors,
        "roster_presets": extract_roster_presets(),
        "public_api": api,
        "enums": extract_enums(),
        "entry_points": extract_entry_points(),
        "frozen_baselines": extract_frozen_baselines(),
        "config_inventory": extract_config_inventory(),
        "modules": {k: mods[k] for k in sorted(mods)},
    }
    return manifest


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False,
                      separators=(",", ": ")) + "\n"


# --------------------------------------------------------------------------
# Markdown generated regions
# --------------------------------------------------------------------------

BEGIN = "<!-- BEGIN GENERATED: {} -->"
END = "<!-- END GENERATED: {} -->"


# --------------------------------------------------------------------------
# Table emission
# --------------------------------------------------------------------------
#
# Why this helper exists (and why plain pipe tables were not enough).
#
# Pandoc only assigns *wrapping* ``p{...}`` columns to a pipe table when the
# table is wider than ``--columns`` (default 72); otherwise it emits ``l`` / ``r``
# columns, which never wrap. Cells here are full of ``\texttt`` identifiers --
# ``participants/kits/buyback_issuer/tests/test_x.py``,
# ``Optional[Sequence[CorporateAction]]`` -- and TeX cannot hyphenate those,
# because hyphenation stops at the first non-letter. The result was 255 overfull
# boxes with content running past the right margin and being visually clipped.
#
# The supported fix is to encode relative column widths in the separator row and
# make the row long enough to trip the width inference. ``_table`` does exactly
# that: dash counts are proportional to the requested weights and always sum
# past the threshold.

_TABLE_MIN_RULE_WIDTH = 90          # comfortably above pandoc's --columns=72


def _table(headers: List[str], rows: List[List[str]],
           weights: Optional[List[float]] = None,
           aligns: Optional[str] = None) -> List[str]:
    """Emit a pipe table whose separator encodes proportional column widths.

    ``weights`` are relative column widths (defaulting to equal). ``aligns`` is
    one character per column: ``l``, ``r`` or ``c``.
    """
    n = len(headers)
    weights = weights or [1.0] * n
    aligns = aligns or "l" * n
    if len(weights) != n or len(aligns) != n:
        raise ValueError("headers, weights and aligns must agree in length")

    # A column must be at least as wide as its own header, plus room for cell
    # padding -- otherwise the header itself overflows, which is how a column
    # of one-character cells with a four-character heading ends up too narrow.
    total = sum(weights)
    dashes = [max(len(h) + 3, round(_TABLE_MIN_RULE_WIDTH * w / total))
              for h, w in zip(headers, weights)]

    sep = []
    for d, a in zip(dashes, aligns):
        if a == "r":
            sep.append("-" * (d - 1) + ":")
        elif a == "c":
            sep.append(":" + "-" * (d - 2) + ":")
        else:
            sep.append(":" + "-" * (d - 1))

    out = ["| " + " | ".join(headers) + " |", "| " + " | ".join(sep) + " |"]
    out += ["| " + " | ".join(r) + " |" for r in rows]
    return out


def _anchor(path: str) -> str:
    return "mod-" + re.sub(r"[^a-z0-9]+", "-", path.lower()).strip("-")


def _esc(text: str) -> str:
    """Escape pipe characters so a summary cannot break a Markdown table."""
    return text.replace("|", "\\|")


def _fmt_default(v: Any) -> str:
    if v is None:
        return "`None`"
    if isinstance(v, str):
        return f"`{v!r}`"
    if isinstance(v, bool):
        return f"`{v}`"
    return f"`{v}`"


def gen_era_matrix(man: Dict[str, Any]) -> str:
    """The full EraProfile matrix, transposed and split into readable blocks.

    Transposed (field per row, era per column) because there are far more
    fields than eras, and split into blocks of five eras because eleven
    columns of dense values overflows an A4 page whatever the type size. The
    split is presentational only -- every field of every era appears exactly
    once.
    """
    eras = man["eras"]
    fields = [f for f in eras[0] if f not in ("description", "label")]
    block = 5
    lines = [
        f"Every field of all {len(eras)} `EraProfile` records, transposed so "
        "one row is one field and one column is one era. Source: "
        "`core/regulatory/era_profile.py`. Split into blocks of "
        f"{block} eras for legibility; no field is omitted.",
        "",
    ]
    for start in range(0, len(eras), block):
        chunk = eras[start:start + block]
        lines.append(f"**Eras {start + 1}–{start + len(chunk)} "
                     f"({chunk[0]['era_id']} … {chunk[-1]['era_id']})**")
        lines.append("")
        rows = []
        for f in fields:
            cells = []
            for e in chunk:
                v = e[f]
                if isinstance(v, list):
                    v = "(" + ", ".join(str(x) for x in v) + ")"
                elif isinstance(v, str) and v.startswith("MatchingMode."):
                    # Render the member value, not "MatchingMode.CONTINUOUS_LOB":
                    # the type prefix is redundant in a row already labeled
                    # `matching_mode`, and the long form is a single unbreakable
                    # token that overflows the column.
                    v = v.split(".", 1)[1].lower()
                elif isinstance(v, float):
                    # Four significant digits: a rate such as 39/1503 printed
                    # in full is a 20-character token no column can hold. The
                    # JSON manifest keeps the full value.
                    v = f"{v:.4g}"
                cells.append(f"`{v}`")
            rows.append([f"`{f}`"] + cells)
        lines += _table(["Field"] + [e["era_id"] for e in chunk], rows,
                        weights=[2.2] + [1.0] * len(chunk))
        lines.append("")

    lines += ["Era labels:", ""]
    lines += _table(["Era", "Label"],
                    [[f"`{e['era_id']}`", _esc(e["label"])] for e in eras],
                    weights=[1.0, 2.6])
    lines += ["", "Era descriptions:", ""]
    for e in eras:
        lines.append(f"- **`{e['era_id']}`** — {_esc(e['description'])}")
    return "\n".join(lines)


def gen_archetypes(man: Dict[str, Any]) -> str:
    arch = man["archetypes"]

    def pct(v):
        return f"{v * 100:.0f}%" if v is not None else "—"

    lines = [
        f"All {len(arch)} archetypes as registered by "
        "`participants/registry.py::ParticipantRegistry`. Capital figures are FMU.",
        "",
    ]
    lines += _table(
        ["Archetype", "Style", "Typical capital", "Brok.",
         "Rebal", "Hold", "Max", "Shrt", "Make"],
        [[f"`{a['name']}`", f"`{a['trading_style']}`",
          f"{a['capital_typical_fmu']:,.0f}", f"{a['brokerage_rate'] * 100:.2f}%",
          f"{a['rebalancing_frequency_days']:g}",
          f"{a['avg_holding_period_days']:g}", f"{a['max_stocks']}",
          "yes" if a["constraints"]["can_short_sell"] else "no",
          "yes" if a["constraints"]["can_market_make"] else "no"] for a in arch],
        weights=[2.6, 2.4, 1.9, 1.1, 1.0, 0.9, 0.8, 0.9, 0.9],
        aligns="llrrrrrcc",
    )
    lines += [
        "",
        "No archetype carries a minimum commission: the statutory schedule sets "
        "maximum rates and no minimum for secondary trades.",
        "",
        "*Brok.* = brokerage rate; "
        "*Rebal* = rebalancing frequency in days; *Hold* = average holding "
        "period in days; *Max* = maximum concurrent names; *Shrt* = may short "
        "sell; *Make* = may market make.",
    ]
    lines += ["", "Constraint sets and risk limits:", ""]
    lines += _table(
        ["Archetype", "Max position", "Max sector", "Tier-3 cap",
         "Approval threshold", "Neutral", "Daily loss"],
        [[f"`{a['name']}`", f"{a['constraints']['max_position_pct']:.2%}",
          f"{a['constraints']['max_sector_pct']:.2%}",
          pct(a["constraints"]["max_tier_exposure"].get("TIER_3")),
          (f"{a['constraints']['approval_threshold_fmu']:,.0f}"
           if a["constraints"]["approval_threshold_fmu"] else "—"),
          "yes" if a["constraints"]["market_neutral"] else "no",
          pct(a["risk_limits"]["max_daily_loss_pct"])] for a in arch],
        weights=[2.5, 1.3, 1.2, 1.1, 1.7, 0.9, 1.0],
        aligns="lrrrrcr",
    )
    return "\n".join(lines)


def gen_public_api(man: Dict[str, Any]) -> str:
    api = man["public_api"]
    total = man["counts"]["public_api_names"]
    lines = [
        f"These {total} names, exported via `__all__` across {len(api)} importable "
        "subpackages, are the supported interface. The rest of the package ships "
        "with them as implementation detail and may change in any release. Until "
        "version 1.0, the supported names may change too.",
        "",
    ]
    for sub in SUBPACKAGES:
        names = api.get(sub, [])
        lines.append(f"**`frontier_market.{sub}`** — {len(names)} exported")
        lines.append("")
        if names:
            lines.append("> " + ", ".join(f"`{n}`" for n in names))
        else:
            lines.append("> *(no `__all__`; nothing is exported as public API)*")
        lines.append("")
    return "\n".join(lines)


def gen_enums(man: Dict[str, Any]) -> str:
    rows = []
    for key in sorted(man["enums"]):
        e = man["enums"][key]
        if "error" in e:
            rows.append([f"`{key}`", "—", f"**EXTRACTION FAILED: {_esc(e['error'])}**"])
            continue
        rows.append([f"`{e['name']}` ({e['count']})", f"`{e['module']}`",
                     ", ".join(f"`{m}`" for m in e["members"])])
    # The Module column holds single unbreakable tokens up to
    # `core.regulatory.trading_sessions`; it needs enough width for the longest
    # of them or the cell overflows rather than wrapping.
    return "\n".join(_table(["Enum", "Module", "Members"], rows,
                            weights=[2.3, 2.6, 4.9]))


def gen_entry_points(man: Dict[str, Any]) -> str:
    lines = []
    for name, params in man["entry_points"].items():
        req = [p for p in params if p["required"]]
        lines += [
            f"#### `{name}` — {len(params)} parameters "
            f"({len(req)} required, {len(params)-len(req)} optional)",
            "",
        ]
        rows = []
        for p in params:
            # Annotations such as Optional[Mapping[str, Sequence[bool]]] are a
            # single unbreakable token in typewriter type. A space after each
            # comma gives the line breaker somewhere to work, and changes
            # nothing about what the annotation says.
            ann = str(p["annotation"] or "").replace(",", ", ").replace("  ", " ")
            rows.append([f"`{p['name']}`",
                         f"`{_esc(ann)}`" if ann else "—",
                         "**required**" if p["required"]
                         else _fmt_default(p["default"])])
        # The Parameter column must fit the longest identifier outright
        # (`intraday_bar_interval_seconds`, 29 characters): typewriter text is
        # not hyphenated here, so a name that does not fit would overflow
        # rather than break.
        lines += _table(["Parameter", "Type", "Default"], rows,
                        weights=[2.9, 3.3, 1.8])
        lines.append("")
    return "\n".join(lines)


def gen_frozen_baselines(man: Dict[str, Any]) -> str:
    fb = man["frozen_baselines"]
    lines = [
        f"The {len(fb)} committed run fingerprints, read from "
        "`simulation/tests/test_run_fingerprint.py::FROZEN_DEFAULTS`. A change "
        "that moves one of these values must update it and say why in the "
        "release notes.",
        "",
    ]
    # The 64-hex digest is one unbreakable token, so it gets a wide column and
    # is split across two lines of the cell rather than allowed to overflow.
    lines += _table(
        ["Baseline", "SHA-256 of the canonicalized run"],
        [[f"`{n}`", f"`{fb[n][:32]}`  `{fb[n][32:]}`"] for n in sorted(fb)],
        weights=[1.4, 3.0])
    return "\n".join(lines)


def gen_config_inventory(man: Dict[str, Any]) -> str:
    inv = man["config_inventory"]
    lines = _table(["File", "Kind", "Bytes"],
                   [[f"`{c['path']}`", c["kind"], f"{c['bytes']:,}"] for c in inv],
                   weights=[4.0, 1.0, 1.2], aligns="llr")
    return "\n".join(lines)


#: Above this many edges, a path run is summarized by directory instead of
#: listed. Full lists live in the JSON manifest either way. The threshold is
#: presentational: a wall of thirty unbreakable identifiers is both unreadable
#: and unsettable -- TeX cannot break inside a path after the first `/`, so a
#: long run overflows the measure and is clipped.
_EDGE_LIST_LIMIT = 8


def _render_edges(label: str, edges: List[str]) -> str:
    """Render an import/importer edge set, collapsing long ones by directory."""
    if len(edges) <= _EDGE_LIST_LIMIT:
        return f"**{label}** " + ", ".join(f"`{e}`" for e in edges) + "  "
    grouped: Dict[str, int] = defaultdict(int)
    for e in edges:
        d = str(Path(e).parent)
        grouped[d if d != "." else "(root)"] += 1
    summary = ", ".join(f"`{d}/` ({n})" for d, n in sorted(grouped.items()))
    return (f"**{label}** {len(edges)} modules — {summary}. "
            f"*(full list in the manifest)*  ")


def _module_entry(m: Dict[str, Any]) -> List[str]:
    path = m["path"]
    # H4 under the appendix's H2 -> H3 directory grouping. Heading levels must
    # not skip a rank: a jump confuses screen readers, breaks TOC nesting, and
    # is what markdownlint MD001 flags.
    lines = [f"#### `{path}` {{#{_anchor(path)}}}", ""]
    if m["summary"]:
        lines += [_esc(m["summary"]) + ".", ""]
    # The package root's dotted name is empty. An empty code span is two
    # backticks, which pandoc reads as an opening delimiter that swallows the
    # following lines into one unbreakable run, so the root gets plain words.
    name = f"module `{m['dotted']}`" if m["dotted"] else "the package root"
    lines.append(f"**{m['loc']} LOC** · {name}  ")
    if m["classes"]:
        lines.append("**Classes** " + ", ".join(f"`{c}`" for c in m["classes"]) + "  ")
    if m["functions"]:
        lines.append("**Functions** " + ", ".join(f"`{f}`" for f in m["functions"]) + "  ")
    if m["imports"]:
        lines.append(_render_edges("Imports", m["imports"]))
    if m["imported_by"]:
        lines.append(_render_edges("Imported by", m["imported_by"]))
    elif m["kind"] == "live" and not path.endswith("__init__.py"):
        lines.append("**Imported by** *(no intra-package importer — reached "
                     "externally, or an entry point)*  ")
    lines.append("")
    return lines


def _compendium(man: Dict[str, Any], kind: str, heading_for: str) -> str:
    mods = [m for m in man["modules"].values() if m["kind"] == kind]
    by_dir: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for m in mods:
        d = str(Path(m["path"]).parent)
        by_dir[d if d != "." else "(package root)"].append(m)

    lines = [
        f"{len(mods)} {heading_for} modules, "
        f"{sum(m['loc'] for m in mods):,} lines, grouped by directory. "
        "Every entry is generated by AST extraction; the import edges are "
        "resolved from the syntax tree, not matched textually.",
        "",
    ]
    for d in sorted(by_dir):
        group = sorted(by_dir[d], key=lambda m: m["path"])
        noun = "module" if len(group) == 1 else "modules"
        lines.append(f"### `{d}/` — {len(group)} {noun}, "
                     f"{sum(m['loc'] for m in group):,} LOC")
        lines.append("")
        for m in group:
            lines += _module_entry(m)
    return "\n".join(lines)


def gen_compendium_live(man): return _compendium(man, "live", "live")
def gen_compendium_tests(man): return _compendium(man, "test", "test")


def gen_counts_table(man: Dict[str, Any]) -> str:
    c = man["counts"]
    rows = [
        ("Live modules", f"{c['modules_live']}"),
        ("Live modules excluding `__init__.py`", f"{c['modules_live_excluding_dunder_init']}"),
        ("Test modules", f"{c['modules_test']}"),
        ("Total `.py` files", f"{c['modules_total']}"),
        ("Live lines of code", f"{c['loc_live']:,}"),
        ("Test lines of code", f"{c['loc_test']:,}"),
        ("Regulatory eras", f"{c['eras']}"),
        ("Participant archetypes", f"{c['archetypes']}"),
        ("Registered behaviors", f"{c['behaviors']}"),
        ("Roster presets", f"{c['roster_presets']}"),
        ("Exported public API names", f"{c['public_api_names']}"),
        ("Importable subpackages", f"{c['subpackages_documented']}"),
        ("Package version", f"`{man['package_version']}`"),
        ("Source fingerprint", f"`{man['source_fingerprint'][:16]}…`"),
    ]
    return "\n".join(_table(["Measure", "Value"], [[k, v] for k, v in rows],
                           weights=[3.4, 1.4], aligns="lr"))


def gen_document_control(man: Dict[str, Any]) -> str:
    """The provenance block at the head of the document.

    Generated so the document cannot assert a version, a fingerprint or a
    module count on its first page that its own body contradicts.
    """
    c = man["counts"]
    fp = man["source_fingerprint"]
    rows = [
        ("Package", f"`{man['package']}`"),
        ("Package version", f"`{man['package_version']}`"),
        ("Document version", "1.0"),
        ("Scope", "`frontier_market` and every directory beneath it"),
        ("Method", "mechanical extraction from source (§1.4)"),
        # Two halves with a space, so a narrow column can break between them.
        ("Source fingerprint", f"`{fp[:32]}` `{fp[32:]}`"),
        ("Live modules", f"{c['modules_live']} ({c['loc_live']:,} lines)"),
        ("Test modules", f"{c['modules_test']} ({c['loc_test']:,} lines)"),
        ("Regulatory eras", str(c["eras"])),
        ("Participant archetypes", str(c["archetypes"])),
        ("Registered behaviors", str(c["behaviors"])),
        ("Public API names", str(c["public_api_names"])),
        ("Generator", "`frontier_market/docs/build_reference.py`"),
        ("Manifest", "`frontier_market/docs/frontier_market.capabilities.json`"),
        ("Currency guard",
         "`frontier_market/tests/test_technical_reference_is_current.py`"),
    ]
    return "\n".join(_table(["Field", "Value"], [[k, v] for k, v in rows],
                            weights=[1.6, 4.2]))


def gen_frontmatter_counts(man: Dict[str, Any]) -> str:
    """The machine-readable block echoed inside the document body."""
    c = man["counts"]
    payload = {
        "package_version": man["package_version"],
        "source_fingerprint": man["source_fingerprint"],
        **{k: c[k] for k in sorted(c)},
    }
    return "```json\n" + canonical_json(payload).rstrip() + "\n```"


GENERATORS = {
    "document-control": gen_document_control,
    "counts": gen_counts_table,
    "frontmatter-counts": gen_frontmatter_counts,
    "era-matrix": gen_era_matrix,
    "archetypes": gen_archetypes,
    "public-api": gen_public_api,
    "enums": gen_enums,
    "entry-points": gen_entry_points,
    "frozen-baselines-note": gen_frozen_baselines,
    "config-inventory": gen_config_inventory,
    "compendium-live": gen_compendium_live,
    "compendium-tests": gen_compendium_tests,
}


#: Front-matter keys kept in step with the code. YAML cannot carry the HTML
#: comment markers the body uses -- pandoc would reject the metadata block --
#: so these are synced by key instead of by region.
_FRONT_MATTER_KEYS = {
    "modules_live": lambda m: m["counts"]["modules_live"],
    "modules_test": lambda m: m["counts"]["modules_test"],
    "loc_live": lambda m: m["counts"]["loc_live"],
    "loc_test": lambda m: m["counts"]["loc_test"],
    "eras": lambda m: m["counts"]["eras"],
    "archetypes": lambda m: m["counts"]["archetypes"],
    "behaviors": lambda m: m["counts"]["behaviors"],
    "roster_presets": lambda m: m["counts"]["roster_presets"],
    "public_api_names": lambda m: m["counts"]["public_api_names"],
    "subpackages": lambda m: m["counts"]["subpackages_documented"],
}


def sync_front_matter(md: str, man: Dict[str, Any]) -> str:
    """Rewrite the counted values in the YAML front matter from the manifest.

    Without this the front matter is the one hand-maintained copy of numbers
    that exist elsewhere in generated form -- and it drifts immediately, because
    adding a single test module changes ``modules_test`` and ``loc_test`` --
    including the very test that checks these values, so a hand-kept copy
    would fail on the guard's own edit.

    The front matter carries no test-suite figures: those come from running
    pytest, which this script must not do (the currency guard is itself part of
    that suite, so a generator that ran it would recurse).

    Every ``version:`` line takes the package version: the document's own
    (``document:``) and the package's (``package:``).
    """
    end = md.index("\n---", 4)
    head, rest = md[:end], md[end:]
    for key, get in _FRONT_MATTER_KEYS.items():
        head = re.sub(rf"^(\s*{key}:\s*).*$", rf"\g<1>{get(man)}",
                      head, count=1, flags=re.M)
    head = re.sub(r'^(\s*version:\s*)".*"$', rf'\g<1>"{man["package_version"]}"',
                  head, flags=re.M)
    return head + rest


def splice(md: str, man: Dict[str, Any]) -> str:
    """Replace each generated region in place; leave all other prose alone."""
    md = sync_front_matter(md, man)
    missing = []
    for key, fn in GENERATORS.items():
        begin, end = BEGIN.format(key), END.format(key)
        if begin not in md or end not in md:
            missing.append(key)
            continue
        pre, rest = md.split(begin, 1)
        _, post = rest.split(end, 1)
        md = f"{pre}{begin}\n\n{fn(man).rstrip()}\n\n{end}{post}"
    if missing:
        raise SystemExit(
            "REFUSING TO BUILD: the Markdown has no region for: "
            + ", ".join(sorted(missing))
            + "\nA generator whose region is missing writes nothing and would "
              "leave the document silently stale."
        )
    return md


# --------------------------------------------------------------------------
# PDF
# --------------------------------------------------------------------------


#: An image the Markdown embeds: ``![caption](figures/rules.png)``.
_IMAGE = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")


def document_hash(md_path: Path) -> str:
    """The first 12 hex digits of a SHA-256 over what a PDF is built from.

    The bytes hashed are the Markdown's, then each image it embeds, in order of
    appearance, so an edited figure changes the hash as an edited sentence does.
    The build prints the value on the PDF's title page and writes it to the
    PDF's Subject field; the tests recompute it with this function and compare,
    so a PDF built from an older Markdown or figure fails them. Twelve hex
    digits (48 bits) tell versions of one document apart; they are not a
    security measure.
    """
    return _content_digest(md_path)[:12]


def _content_digest(md_path: Path) -> str:
    """SHA-256, in hex, over the Markdown's bytes and then each embedded image's."""
    data = md_path.read_bytes()
    digest = hashlib.sha256(data)
    for rel in _IMAGE.findall(data.decode("utf-8")):
        digest.update((md_path.parent / rel).read_bytes())
    return digest.hexdigest()


def title_stamp(md_path: Path) -> str:
    """The line under a PDF's title, and its Subject: version and hash."""
    return f"Version {_fm().__version__} · SHA-256 {document_hash(md_path)}"


def trailer_id(md_path: Path) -> str:
    """The PDF's file identifier (its trailer /ID), from what the PDF is built from.

    Left to pandoc, with ``SOURCE_DATE_EPOCH`` set, the identifier is hashed from
    the LaTeX it generates, and for a document with images that LaTeX names the
    random temporary folder pandoc copies the images to, so two builds of the same
    sources would differ in these 16 bytes. Derived from the version and the
    content digest instead, the identifier is the same whenever the PDF's sources
    are.
    """
    one = hashlib.sha256(
        (title_stamp(md_path) + "\n" + _content_digest(md_path)).encode("utf-8")).hexdigest()[:32]
    return f"<{one}> <{one}>"


def reference_author() -> str:
    """The author named in the reference's front matter, for the other PDFs."""
    m = re.search(r'^author:\s*"([^"]+)"\s*$', MD_PATH.read_text(encoding="utf-8"), re.M)
    if m is None:
        raise SystemExit(f"no author: line in the front matter of {MD_PATH.name}")
    return m.group(1)


#: The Subject entry of a PDF's document information: a hex string (UTF-16BE
#: after a byte-order mark, as hyperref writes non-ASCII text) or a literal one.
_PDF_SUBJECT = re.compile(rb"/Subject\s*(?:<([0-9A-Fa-f\s]*)>|\(((?:\\.|[^\\)])*)\))")
_PDF_STREAM = re.compile(rb"stream\r?\n(.*?)\r?\nendstream", re.S)


def pdf_subject(pdf_path: Path) -> Optional[str]:
    """A PDF's Subject, read with the standard library, or None if it has none.

    The build's PDF keeps its document information inside a compressed object
    stream, so each stream is inflated (zlib) and searched as well as the file's
    plain bytes. Reading the file directly means the tests need no PDF tool.
    """
    data = pdf_path.read_bytes()
    chunks = [data]
    for raw in _PDF_STREAM.findall(data):
        try:
            chunks.append(zlib.decompress(raw))
        except zlib.error:
            continue                    # an image or a font: not an object stream
    for chunk in chunks:
        m = _PDF_SUBJECT.search(chunk)
        if m is None:
            continue
        if m.group(1) is not None:
            text = bytes.fromhex(m.group(1).decode("ascii"))
            return (text[2:].decode("utf-16-be") if text.startswith(b"\xfe\xff")
                    else text.decode("latin-1"))
        return re.sub(rb"\\(.)", rb"\1", m.group(2)).decode("latin-1")
    return None


def pandoc_command(md_path: Path, out_path: Path) -> List[str]:
    """The pandoc command that builds ``md_path`` into ``out_path``.

    One command for every PDF, so the documents share the reference's styling.
    The reference keeps its front matter and title page. The other documents
    have no front matter: their first heading becomes the title
    (``--shift-heading-level-by=-1``, which moves every heading up one level),
    their sections start at LaTeX's section level, and the title block sits at
    the top of the first page (``notitlepage``). The report class stays,
    because ``reference.latex`` styles its chapters. Every PDF's date line and
    Subject carry ``title_stamp``, and its file identifier is ``trailer_id``, so a
    build with ``SOURCE_DATE_EPOCH`` set gives the same bytes wherever it runs.
    """
    stamp = title_stamp(md_path)
    cmd = [
        "pandoc", str(md_path), "-o", str(out_path),
        "--from", "markdown+pipe_tables+yaml_metadata_block+header_attributes"
                  "+fenced_code_attributes+backtick_code_blocks+footnotes"
                  "+tex_math_dollars",
        "--pdf-engine", "tectonic",
        "--include-in-header", str(TEMPLATE_PATH),
        # Lets long identifiers and paths wrap without a hyphen being inserted
        # into them. See code-breaks.lua for why a hyphen would be a
        # correctness bug rather than a cosmetic one.
        "--lua-filter", str(LUA_FILTER_PATH),
        # Sets each References anchor on its entry's first line, so a click
        # on a citation cannot land a page early. See citation-anchors.lua.
        "--lua-filter", str(CITATION_FILTER_PATH),
        # NO --number-sections. The document numbers its own sections in the
        # Markdown ("## 9. Era awareness"), and those numbers are what every
        # cross-reference in the prose cites. Letting LaTeX number as well
        # produced "1.3.3  3.3 Standalone guarantee" -- two competing schemes,
        # neither matching the citations. The Markdown's numbering wins because
        # it is the one that is stable and referenced.
        "--highlight-style", "tango",
        "-V", "documentclass=report",
        "-V", "papersize=a4",
        # Liberation Serif has the metrics of Times New Roman and an open
        # license; TeX Gyre Termes Math is a Times-style math font from the TeX
        # bundle; the mono font is set in reference.latex. A rebuild that must
        # match byte for byte needs the same font versions (Appendix G).
        "-V", "fontsize=12pt",
        "-V", "mainfont=Liberation Serif",
        "-V", "mathfont=texgyretermes-math.otf",
        "-V", "linestretch=1",
        "-V", "geometry:margin=2.1cm",
        "-V", "colorlinks=true",
        "-V", "linkcolor=Maroon",
        "-V", "urlcolor=NavyBlue",
        "-V", "toccolor=black",
        "-V", "links-as-notes=false",
        "-M", f"date={stamp}",
        "-M", f"subject={stamp}",
        "-V", f"pdf-trailer-id={trailer_id(md_path)}",
    ]
    if md_path == MD_PATH:
        cmd += ["--toc", "--toc-depth=3"]
    else:
        cmd += ["--shift-heading-level-by=-1", "--top-level-division=section",
                "-V", "classoption=notitlepage",
                "-M", f"author={reference_author()}", "-M", "lang=en-US",
                "-V", "header-includes=" + _document_header(md_path)]
        if DOC_PDFS[md_path.name]:
            # Pandoc writes LaTeX's tocdepth as one less under the report class:
            # 3 lists sections and subsections.
            cmd += ["--toc", "--toc-depth=3"]
    return cmd


_LATEX_SPECIAL = {c: "\\" + c for c in "&%$#_{}"}


def _document_header(md_path: Path) -> str:
    """LaTeX read before ``reference.latex`` for a document that is not the reference.

    It names the document in the running head (``\\fmrunninghead``), shows the
    current section on the right (``reference.latex`` shows the chapter, and these
    documents have none), and sets the contents as a section, so it follows the
    title block on the first page instead of opening a page of its own.
    """
    title = md_path.read_text(encoding="utf-8").split("\n", 1)[0]
    if not title.startswith("# "):
        raise SystemExit(f"{md_path.name} must open with its title as a level-1 heading")
    title = "".join(_LATEX_SPECIAL.get(c, c) for c in title[2:].strip())
    return ("\\newcommand{\\fmrunninghead}{" + title + "}\n"
            "\\AtBeginDocument{\\renewcommand{\\sectionmark}[1]{\\markboth{#1}{}}}\n"
            "\\makeatletter\n"
            "\\renewcommand{\\tableofcontents}{\\section*{\\contentsname}\\@starttoc{toc}}\n"
            "\\makeatother")


def build_pdf(md_path: Path = MD_PATH) -> None:
    """Render a Markdown document to PDF, next to it, via pandoc + tectonic.

    ``reference.latex`` is passed as ``--include-in-header``, not as
    ``--template``. A full template must declare every variable pandoc expects;
    a missing one either fails the build or silently drops content. Layering a
    header fragment over pandoc's own maintained template means a pandoc
    upgrade can only change decoration, never structure.
    """
    pdf_path = md_path.with_suffix(".pdf")
    cmd = pandoc_command(md_path, pdf_path)
    print("$ " + " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(DOCS_DIR), capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(res.stdout + "\n" + res.stderr + "\n")
        raise SystemExit(f"pandoc/tectonic failed with code {res.returncode}")
    if res.stderr.strip():
        print("pandoc notes:\n" + res.stderr.strip())
    print(f"wrote {pdf_path} ({pdf_path.stat().st_size:,} bytes)")


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pdf", action="store_true", help="also build the reference's PDF")
    ap.add_argument("--docs-pdf", action="store_true",
                    help="also build the PDFs of " + ", ".join(DOC_PDFS))
    ap.add_argument("--check", action="store_true",
                    help="do not write; exit 1 if artifacts are stale")
    args = ap.parse_args(argv)

    man = build_manifest()
    manifest_text = canonical_json(man)

    if not MD_PATH.exists():
        raise SystemExit(f"REFUSING TO BUILD: {MD_PATH} does not exist. The "
                         "narrative is hand-authored; this script only fills "
                         "its generated regions.")
    md_new = splice(MD_PATH.read_text(encoding="utf-8"), man)

    if args.check:
        stale = []
        if not JSON_PATH.exists() or JSON_PATH.read_text(encoding="utf-8") != manifest_text:
            stale.append(JSON_PATH.name)
        if MD_PATH.read_text(encoding="utf-8") != md_new:
            stale.append(MD_PATH.name)
        if stale:
            print("STALE: " + ", ".join(stale))
            return 1
        print("current")
        return 0

    JSON_PATH.write_text(manifest_text, encoding="utf-8")
    MD_PATH.write_text(md_new, encoding="utf-8")
    c = man["counts"]
    # Sizes on disk, as the PDF line reports. ``len(text)`` counts characters,
    # and the Markdown's multi-byte characters made it read low.
    print(f"wrote {JSON_PATH.name} ({JSON_PATH.stat().st_size:,} bytes)")
    print(f"wrote {MD_PATH.name} ({MD_PATH.stat().st_size:,} bytes)")
    print(f"  live={c['modules_live']} tests={c['modules_test']} "
          f"eras={c['eras']} "
          f"archetypes={c['archetypes']} api={c['public_api_names']}")
    print(f"  fingerprint {man['source_fingerprint']}")

    if args.pdf:
        build_pdf()
    if args.docs_pdf:
        for name in DOC_PDFS:
            build_pdf(DOCS_DIR / name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
