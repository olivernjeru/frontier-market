"""Run provenance: which code, and which configuration, produced a result.

:class:`RunProvenance` records:

- ``version``: ``frontier_market.__version__``.
- ``source_fingerprint``: a SHA-256 over the package's source and configuration
  files (:func:`source_fingerprint`). It identifies the exact code a run used,
  including any change made between two releases that share a version number.
- ``config_hash``: a stable digest of the resolved scenario parameters, so two
  results can be matched without trusting file names or notes.
- ``calibration``: the realism verdict of the world the run used, when measured.

The config hash covers the arguments a scenario was built from, not the world it
produced. Two runs with the same source fingerprint and the same config hash are
expected to be identical, and ``simulation/tests/test_run_fingerprint.py`` checks
that expectation on the default scenarios.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

#: The installed package directory, whose files the source fingerprint covers.
_PKG = Path(__file__).resolve().parent.parent

#: Files that determine behavior: source code and configuration data.
_SOURCE_SUFFIXES = (".py", ".yaml", ".yml", ".json")

#: Directories whose files never affect a run: tests, documentation tooling,
#: archive folders and bytecode caches.
_SKIP_DIRS = frozenset({"tests", "docs", "_archive", "__pycache__"})

_UNKNOWN = "unknown"


def source_files(root: Path) -> List[Path]:
    """The source and configuration files under ``root`` that a run depends on.

    Tests and their helpers, documentation tooling and caches are left out, so
    the selection is the same in a source checkout and in an installed wheel.
    """
    out = []
    for p in root.rglob("*"):
        rel = p.relative_to(root)
        if (p.is_file() and p.suffix in _SOURCE_SUFFIXES
                and not _SKIP_DIRS.intersection(rel.parts[:-1])
                and not p.name.startswith("test_") and p.name != "conftest.py"):
            out.append(p)
    return out


def files_fingerprint(root: Path, paths: Iterable[Path]) -> str:
    """SHA-256 over the sorted ``(path relative to root, SHA-256 of its bytes)`` pairs.

    Hashing each file's digest together with its relative path makes the result
    independent of where the tree sits on disk and of the order the files were
    found in, and sensitive to a renamed, added or removed file as well as to an
    edited one.
    """
    h = hashlib.sha256()
    for p in sorted(paths, key=lambda q: q.relative_to(root).as_posix()):
        h.update(p.relative_to(root).as_posix().encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(p.read_bytes()).hexdigest().encode("ascii"))
        h.update(b"\n")
    return h.hexdigest()


@lru_cache(maxsize=1)
def source_fingerprint() -> str:
    """Fingerprint of this copy's source and configuration, or ``"unknown"``.

    Computed once per process. Never raises: provenance is metadata, and failing
    to read it must not stop a simulation from running. A tree with no source
    files reports ``"unknown"`` rather than the digest of nothing, which would
    look like a real fingerprint.
    """
    try:
        files = source_files(_PKG)
        return files_fingerprint(_PKG, files) if files else _UNKNOWN
    except OSError:
        return _UNKNOWN


def _canonical(value: Any) -> Any:
    """Reduce a config value to something JSON-stable and order-independent."""
    if isinstance(value, Mapping):
        return {str(k): _canonical(v) for k, v in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [_canonical(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)      # dates, enums, anything else: stable repr


def config_hash(config: Mapping[str, Any]) -> str:
    """Stable 16-hex digest of a resolved scenario configuration.

    Order-independent (keys are sorted) so an equivalent config always hashes
    the same regardless of how the caller assembled it.
    """
    blob = json.dumps(_canonical(config), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True)
class RunProvenance:
    """What produced a run. Attach it to results; cite the version and fingerprint."""

    version: str
    source_fingerprint: str
    config_hash: str
    config: Dict[str, Any] = field(default_factory=dict)
    #: How realistic the world this run used was, from ``synthetic.calibration``;
    #: ``None`` when not measured. The other fields say which code and which
    #: configuration; this one says whether the price series met the package's
    #: stylized-fact targets. The two are independent: two runs can share code
    #: and configuration and still sit either side of the volatility-clustering
    #: switch. Recording the verdict with the run means a saved result carries
    #: its own realism caveat.
    #:
    #: Three states, not two (see ``CalibrationReport.is_decidable``):
    #: ``calibrated``, ``uncalibrated``, or ``undecidable`` when the horizon is
    #: too short to tell clustering from its absence.
    calibration: Optional[Dict[str, Any]] = None

    @classmethod
    def capture(
        cls,
        config: Mapping[str, Any],
        world: Any = None,
    ) -> "RunProvenance":
        from frontier_market import __version__

        resolved = dict(_canonical(config))
        return cls(
            version=__version__,
            source_fingerprint=source_fingerprint(),
            config_hash=config_hash(resolved),
            config=resolved,
            calibration=_calibration_summary(world) if world is not None else None,
        )

    @property
    def calibration_status(self) -> str:
        """``"calibrated"`` / ``"uncalibrated"`` / ``"undecidable"`` / ``"unmeasured"``."""
        if not self.calibration:
            return "unmeasured"
        if self.calibration.get("is_calibrated"):
            return "calibrated"
        if not self.calibration.get("is_decidable"):
            return "undecidable"
        return "uncalibrated"

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def __str__(self) -> str:
        return (
            f"frontier_market {self.version} (source {self.source_fingerprint[:12]}), "
            f"config {self.config_hash}, world {self.calibration_status}"
        )


def _calibration_summary(world: Any) -> Optional[Dict[str, Any]]:
    """Compact, JSON-safe calibration verdict for ``world``.

    Never raises. Provenance is metadata: a world that cannot be measured must
    not stop a simulation, for the same reason ``source_fingerprint`` degrades to
    ``"unknown"`` instead of propagating an ``OSError``.
    """
    try:
        from ..synthetic.calibration import validate_market_calibration

        report = validate_market_calibration(world)
        return {
            "is_calibrated": bool(report.is_calibrated),
            "is_decidable": bool(report.is_decidable),
            "failures": list(report.failures),
            "summary": {k: float(v) for k, v in report.summary.items()},
        }
    except Exception:  # pragma: no cover - metadata must never break a run
        return None
