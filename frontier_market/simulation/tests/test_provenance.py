"""Run provenance: which code, which configuration, which world.

``simulation/provenance.py`` is what lets a saved result be matched to the code
and the configuration that produced it. It degrades without raising by design
(``source_fingerprint`` returns ``"unknown"``, ``_calibration_summary`` returns
``None``) because metadata must never break a run; that degradation is tested
here, since nothing else would notice it.
"""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

import pytest

from frontier_market.simulation import provenance
from frontier_market.simulation.provenance import (
    RunProvenance,
    config_hash,
    files_fingerprint,
    source_files,
    source_fingerprint,
)
from frontier_market.simulation.scenario import build_scenario


def _tree(root: Path) -> Path:
    for rel, text in {
        "a.py": "x = 1\n",
        "config/x.yaml": "k: 1\n",
        "config/schema.json": "{}\n",
        "tests/test_a.py": "def test(): pass\n",
        "sub/test_b.py": "def test(): pass\n",
        "sub/conftest.py": "\n",
        "docs/build.py": "print()\n",
        "notes.md": "# notes\n",
        "__pycache__/a.yaml": "cached: 1\n",
    }.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


class TestSourceFingerprint:
    def test_is_a_sha256_digest_of_this_copy(self):
        fp = source_fingerprint()
        assert re.fullmatch(r"[0-9a-f]{64}", fp), fp

    def test_matches_a_fresh_computation(self):
        root = provenance._PKG
        assert source_fingerprint() == files_fingerprint(root, source_files(root))

    def test_covers_source_and_config_only(self, tmp_path: Path):
        root = _tree(tmp_path)
        got = sorted(p.relative_to(root).as_posix() for p in source_files(root))
        assert got == ["a.py", "config/schema.json", "config/x.yaml"]

    def test_moves_with_any_edit_rename_or_new_file(self, tmp_path: Path):
        root = _tree(tmp_path)
        base = files_fingerprint(root, source_files(root))
        (root / "a.py").write_text("x = 2\n")
        assert files_fingerprint(root, source_files(root)) != base
        (root / "a.py").write_text("x = 1\n")
        assert files_fingerprint(root, source_files(root)) == base
        (root / "a.py").rename(root / "b.py")
        assert files_fingerprint(root, source_files(root)) != base

    def test_ignores_tests_and_docs(self, tmp_path: Path):
        root = _tree(tmp_path)
        base = files_fingerprint(root, source_files(root))
        (root / "tests/test_a.py").write_text("def test(): assert True\n")
        (root / "docs/build.py").write_text("print(1)\n")
        assert files_fingerprint(root, source_files(root)) == base

    def test_does_not_depend_on_where_the_tree_is(self, tmp_path: Path):
        a, b = _tree(tmp_path / "one"), _tree(tmp_path / "two")
        assert files_fingerprint(a, source_files(a)) == files_fingerprint(b, source_files(b))

    def test_a_tree_without_source_is_unknown(self, tmp_path: Path, monkeypatch):
        """Provenance is metadata: an unreadable tree must not stop a run."""
        monkeypatch.setattr(provenance, "_PKG", tmp_path / "missing")
        provenance.source_fingerprint.cache_clear()
        try:
            assert source_fingerprint() == "unknown"
        finally:
            provenance.source_fingerprint.cache_clear()


class TestConfigHash:
    def test_is_order_independent(self):
        """Two dicts describing the same configuration must agree.

        Otherwise the hash would depend on kwarg order at the call site, and
        two identical runs would look like different ones.
        """
        a = config_hash({"seed": 1, "n_days": 10, "flags": {"x": True, "y": False}})
        b = config_hash({"n_days": 10, "flags": {"y": False, "x": True}, "seed": 1})
        assert a == b

    def test_distinguishes_different_configurations(self):
        assert config_hash({"seed": 1}) != config_hash({"seed": 2})

    def test_is_stable_across_calls(self):
        cfg = {"seed": 7, "start_date": date(2024, 1, 2), "tuple": (1, 2)}
        assert config_hash(cfg) == config_hash(cfg)


class TestRunProvenanceCapture:
    def test_captures_version_fingerprint_and_hash(self):
        p = RunProvenance.capture({"seed": 3, "n_days": 5})
        assert p.version
        assert p.source_fingerprint == source_fingerprint() != "unknown"
        assert p.config_hash
        assert p.config["seed"] == 3

    def test_identical_configs_hash_identically(self):
        a = RunProvenance.capture({"seed": 3, "n_days": 5})
        b = RunProvenance.capture({"n_days": 5, "seed": 3})
        assert a.config_hash == b.config_hash

    def test_without_a_world_calibration_is_unmeasured(self):
        p = RunProvenance.capture({"seed": 3})
        assert p.calibration is None
        assert p.calibration_status == "unmeasured"

    def test_str_names_the_code_not_just_the_version(self):
        """Two copies with one version number can differ; the fingerprint cannot."""
        text = str(RunProvenance.capture({"seed": 3}))
        assert source_fingerprint()[:12] in text


class TestCalibrationIsRecorded:
    """A saved result must carry its own realism caveat.

    The other fields answer "which code, which configuration"; this one answers
    "did the price series meet the stylized-fact targets". Two runs can share
    code and configuration while sitting either side of the clustering switch.
    """

    #: Above the 400-observation decidability floor -- see
    #: ``synthetic.calibration``. Below it every world reports "undecidable"
    #: and this class would test nothing.
    _DECIDABLE_DAYS = 800

    def test_the_gaussian_default_is_recorded_as_uncalibrated(self):
        sc = build_scenario(seed=7, n_days=self._DECIDABLE_DAYS, n_securities=30)
        assert sc.provenance.calibration_status == "uncalibrated"
        assert sc.provenance.calibration["failures"]

    def test_a_clustered_world_is_recorded_as_calibrated(self):
        sc = build_scenario(seed=7, n_days=self._DECIDABLE_DAYS, n_securities=30,
                            vol_clustering=True)
        assert sc.provenance.calibration_status == "calibrated"
        assert not sc.provenance.calibration["failures"]

    def test_a_short_world_is_undecidable_not_uncalibrated(self):
        sc = build_scenario(seed=7, n_days=120, n_securities=30)
        assert sc.provenance.calibration_status == "undecidable"

    def test_the_summary_is_json_safe(self):
        """Provenance is written to artifacts, so it must serialize."""
        import json

        sc = build_scenario(seed=7, n_days=self._DECIDABLE_DAYS, n_securities=30)
        json.dumps(sc.provenance.to_dict(), default=str)

    def test_a_world_that_cannot_be_measured_does_not_break_capture(self):
        """The bare-except path, exercised rather than assumed.

        ``_calibration_summary`` swallows everything because metadata must not
        break a run -- which is precisely why it needs a test proving it
        returns ``None`` instead of propagating.
        """
        class Exploding:
            @property
            def prices(self):
                raise RuntimeError("no prices here")

        p = RunProvenance.capture({"seed": 1}, world=Exploding())
        assert p.calibration is None
        assert p.calibration_status == "unmeasured"


def test_build_scenario_attaches_provenance():
    sc = build_scenario(seed=5, n_days=30, n_securities=30)
    assert sc.provenance is not None
    assert sc.provenance.config["seed"] == 5
    assert sc.provenance.config["n_days"] == 30
