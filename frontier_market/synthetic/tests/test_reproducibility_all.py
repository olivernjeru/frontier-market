"""
Comprehensive reproducibility regression test for ``frontier_market.synthetic``.

Empirically proves the package-wide invariant that synthetic data is a pure,
deterministic function of (seed, parameters): every generator and a matrix of
``SyntheticMarket.generate`` configurations must produce *byte-identical*
output when invoked twice with identical inputs, in-process and across separate
processes (the cross-process test randomizes ``PYTHONHASHSEED`` to catch any
global-state / hash-ordering leak).

Why this matters: the whole research methodology — replay,
counterfactual attribution, out-of-distribution evaluation across seeded worlds
— rests on this. See ``synthetic/README.md`` "Architectural invariants".

Four layers:
  1. ``test_generator_reproducible``       -- each generator, twice, identical.
  2. ``test_world_reproducible``           -- the world-orchestrator matrix.
  3. ``test_legacy_snapshot_defaults``     -- Default-config artifacts hash to a
     frozen value, so no change alters default output without a failing test.
     If a default changed on purpose, update the expected value and record why
     in the commit message.
  4. ``test_cross_process_world_identical``-- two fresh interpreters, different
     PYTHONHASHSEED, identical world fingerprint.

Algorithm / data structure: equality is checked via a canonical,
memory-address-free fingerprint -- a recursive normalizer (dataclass -> field
dict, enum -> [type, name], date -> isoformat, float -> ``repr`` for full
precision, fallback to sorted instance ``__dict__`` so no ``0x...`` addresses
leak) folded into a SHA-256 over a sort-keyed JSON dump. This makes the
comparison deterministic and process-independent.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import hashlib
import json
import subprocess
import sys
import textwrap
from datetime import date

import pytest

from frontier_market.synthetic.bank import SyntheticCentralBank
from frontier_market.synthetic.corporate_actions import generate_corporate_actions
from frontier_market.synthetic.fx import SyntheticFXMarket
from frontier_market.synthetic.indices import build_all_indices
from frontier_market.synthetic.news import SyntheticNewsEngine
from frontier_market.synthetic.prices import PriceSimulator
from frontier_market.synthetic.securities import (
    SyntheticSecuritiesFactory,
    generate_securities,
)
from frontier_market.synthetic.lifecycle import LifecycleConfig
from frontier_market.synthetic.macro import SyntheticMacroEconomy
from frontier_market.synthetic.news import NewsConfig
from frontier_market.synthetic.tickers import generate_tickers
from frontier_market.synthetic.trading_days import trading_days
from frontier_market.synthetic.world import SyntheticMarket


# ---------------------------------------------------------------------------
# Canonical, address-free fingerprint
# ---------------------------------------------------------------------------


def canon(o, depth: int = 0):
    """Deterministic, memory-address-free canonicalization for hashing."""
    if depth > 60:
        return "<maxdepth>"
    if o is None or isinstance(o, (bool, int, str)):
        return o
    if isinstance(o, float):
        return repr(o)  # full-precision, round-trippable, process-stable
    if isinstance(o, (dt.datetime, dt.date)):
        return o.isoformat()
    if isinstance(o, enum.Enum):
        return [type(o).__name__, o.name]
    if dataclasses.is_dataclass(o) and not isinstance(o, type):
        return {f.name: canon(getattr(o, f.name), depth + 1)
                for f in dataclasses.fields(o)}
    if isinstance(o, dict):
        return {str(k): canon(o[k], depth + 1)
                for k in sorted(o, key=lambda x: str(x))}
    if isinstance(o, (list, tuple)):
        return [canon(x, depth + 1) for x in o]
    if hasattr(o, "__dict__"):
        return {"__type__": type(o).__name__,
                **{k: canon(v, depth + 1) for k, v in sorted(vars(o).items())}}
    return str(o)


def fp(o) -> str:
    return hashlib.sha256(
        json.dumps(canon(o), sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def world_fp(w) -> str:
    """Explicit per-artifact fingerprint of a SyntheticMarket. Indices are
    fingerprinted by name + constituent tickers (the deterministic selection);
    everything else is canonicalized in full."""
    d = {
        "securities": [canon(s) for s in w.securities],
        "prices": {t: [canon(b) for b in bars]
                   for t, bars in sorted(w.prices.items())},
        "indices": {name: [r.name, list(r.tickers)]
                    for name, r in sorted(w.indices.items())},
        "policy_rates": [canon(r) for r in w.policy_rates],
        "corporate_actions": [canon(a) for a in w.corporate_actions],
        "news_events": [canon(e) for e in w.news_events],
        "fx_rates": {p: [canon(s) for s in snaps]
                     for p, snaps in sorted(w.fx_rates.items())},
        "intraday": {t: [canon(s) for s in streams]
                     for t, streams in sorted(w.intraday.items())},
        "intraday_bar_interval_seconds": canon(w.intraday_bar_interval_seconds),
    }
    return fp(d)


# ---------------------------------------------------------------------------
# Shared fixtures (kept tiny for speed; reproducibility is size-independent)
# ---------------------------------------------------------------------------

_SEED = 7
_SECS = generate_securities(25, seed=_SEED)
_DATES = trading_days(date(2024, 1, 2), 252)


# ---------------------------------------------------------------------------
# 1. Generator-level reproducibility
# ---------------------------------------------------------------------------

GENERATORS = {
    "tickers": lambda: fp([canon(t) for t in generate_tickers(40, seed=_SEED)]),
    "securities": lambda: fp([canon(s) for s in generate_securities(30, seed=_SEED)]),
    "securities_regional_delist": lambda: fp([
        canon(s) for s in SyntheticSecuritiesFactory(seed=_SEED).generate(
            30, regional_delisting=date(1977, 7, 1))]),
    "bank_policy_rates": lambda: fp([
        canon(r) for r in SyntheticCentralBank(seed=_SEED).simulate(n_days=120)]),
    "prices_daily": lambda: fp({
        t: [canon(b) for b in bars] for t, bars in
        PriceSimulator(seed=_SEED).simulate(_SECS, n_days=40).items()}),
    "fx_single": lambda: fp([
        canon(s) for s in SyntheticFXMarket(seed=_SEED).simulate(120)]),
    "fx_multi": lambda: fp({
        ccy: [canon(s) for s in SyntheticFXMarket(
            seed=_SEED, pair="FMU" + ccy).simulate(120)]
        for ccy in ("USD", "EUR", "ZAR")}),
    "news": lambda: fp([
        canon(e) for e in SyntheticNewsEngine(seed=_SEED).generate(_SECS, _DATES)]),
    "corporate_actions": lambda: fp([
        canon(a) for a in generate_corporate_actions(
            securities=_SECS, start_date=date(2024, 1, 2), n_days=252, seed=_SEED)]),
    "indices": lambda: fp({
        name: [r.name, list(r.tickers)]
        for name, r in build_all_indices(_SECS).items()}),
    "macro_structural": lambda: fp([
        canon(s) for s in SyntheticMacroEconomy(seed=_SEED).simulate(n_days=250)]),
    "macro_regime": lambda: fp([
        canon(s) for s in
        SyntheticMacroEconomy(seed=_SEED, mode="regime").simulate(n_days=250)]),
}


@pytest.mark.parametrize("name", sorted(GENERATORS))
def test_generator_reproducible(name):
    f = GENERATORS[name]
    assert f() == f(), f"{name}: generator output differs across identical calls"


# ---------------------------------------------------------------------------
# 2. SyntheticMarket.generate matrix (covers both daily-only and intraday-up)
# ---------------------------------------------------------------------------

_S, _D, _DI = 25, 20, 5

WORLDS = {
    "daily_baseline": dict(seed=_SEED, n_securities=_S, n_days=_D, daily_only=True),
    "daily_news": dict(seed=_SEED, n_securities=_S, n_days=_D, daily_only=True,
                       news=True),
    "daily_fx_multi": dict(seed=_SEED, n_securities=_S, n_days=_D, daily_only=True,
                           simulate_fx=True, fx_currencies=["USD", "EUR", "ZAR"]),
    "daily_no_corp": dict(seed=_SEED, n_securities=_S, n_days=_D, daily_only=True,
                          corporate_actions=False),
    "daily_coupled": dict(seed=_SEED, n_securities=_S, n_days=_D, daily_only=True,
                          realism_preset="coupled"),
    # W4: opt-in GARCH daily volatility clustering must be reproducible too.
    "daily_clustered": dict(seed=_SEED, n_securities=_S, n_days=_D, daily_only=True,
                            vol_clustering=True),
    "era_universe": dict(seed=_SEED, n_days=_D, daily_only=True,
                         era_aware_universe=True, start_date=date(1960, 1, 4),
                         build_indices=False),
    # Intraday-up: kept small (few names, short horizon, no index suite) so the
    # canonical microstructure path stays in the fast suite.
    "intraday_baseline": dict(seed=_SEED, n_securities=6, n_days=_DI,
                              build_indices=False),
    "intraday_full": dict(seed=_SEED, n_securities=6, n_days=_DI,
                          build_indices=False, news=True, simulate_fx=True,
                          fx_currencies=["USD", "EUR"], realism_preset="coupled"),
    "edge_one_security": dict(seed=_SEED, n_securities=1, n_days=_D, daily_only=True,
                              build_indices=False),
    "edge_one_day": dict(seed=_SEED, n_securities=_S, n_days=1, daily_only=True),
    # F1: macro-coupled tape (bank Taylor target + separable equity channels).
    "daily_macro_coupled": dict(seed=_SEED, n_securities=_S, n_days=_D,
                                daily_only=True, simulate_macro=True,
                                macro_couple=True),
    "intraday_macro_coupled": dict(seed=_SEED, n_securities=6, n_days=_DI,
                                   build_indices=False, simulate_macro=True,
                                   macro_couple=True),
    # F2: FX cross-pair correlation + macro-coupled carry + sector FX tilt.
    "daily_fx_correlated": dict(seed=_SEED, n_securities=_S, n_days=_D,
                                daily_only=True, simulate_fx=True,
                                fx_currencies=["USD", "EUR", "ZAR"],
                                fx_correlation=0.7),
    "daily_macro_fx_full": dict(seed=_SEED, n_securities=_S, n_days=_D,
                                daily_only=True, simulate_macro=True,
                                macro_couple=True, simulate_fx=True,
                                fx_currencies=["USD", "EUR"], fx_correlation=0.6),
    # F3: extended news taxonomy + clustering.
    "daily_news_extended": dict(seed=_SEED, n_securities=_S, n_days=_D,
                                daily_only=True, news=True,
                                news_config=NewsConfig(extended_events_per_year=4.0,
                                                       stress_clustering_beta=2.0)),
    # Era-aware tape dynamics (old, illiquid era).
    "daily_era_dynamics": dict(seed=_SEED, n_securities=_S, n_days=_D,
                               daily_only=True, era_aware_dynamics=True,
                               start_date=date(1960, 1, 4)),
    # Dynamic universe (IPO/delisting + no-trade mask). Covered via the
    # masked prices + dated securities in world_fp.
    "daily_dynamic_universe": dict(seed=_SEED, n_securities=_S, n_days=_D,
                                   daily_only=True, dynamic_universe=True,
                                   lifecycle_config=LifecycleConfig(
                                       ipo_probability=0.3, delist_probability=0.2,
                                       no_trade_probability=0.05)),
}


@pytest.mark.parametrize("name", sorted(WORLDS))
def test_world_reproducible(name):
    kw = WORLDS[name]
    assert world_fp(SyntheticMarket.generate(**kw)) == \
        world_fp(SyntheticMarket.generate(**kw)), \
        f"{name}: world output differs across identical generate() calls"


def test_world_macro_groundtruth_reproducible():
    """The opt-in macro ground-truth path (not part of world_fp) reproduces,
    in both structural and regime modes."""
    for mode in ("structural", "regime"):
        kw = dict(seed=_SEED, n_securities=_S, n_days=_D, daily_only=True,
                  simulate_macro=True, macro_mode=mode)
        a = SyntheticMarket.generate(**kw).macro_states
        b = SyntheticMarket.generate(**kw).macro_states
        assert len(a) == _D
        assert [canon(s) for s in a] == [canon(s) for s in b], \
            f"macro_states differ across identical generate() calls (mode={mode})"


# ---------------------------------------------------------------------------
# 3. Legacy-snapshot guard: Default-config artifacts hash to a frozen value.
#    Opt-in realism/lifecycle work (Deliverables F/B/C) must not change these.
# ---------------------------------------------------------------------------

SNAPSHOT_FN = {
    "securities_default": lambda: fp([
        canon(s) for s in generate_securities(25, seed=0)]),
    "bank_default": lambda: fp([
        canon(r) for r in SyntheticCentralBank(seed=0).simulate(n_days=60)]),
    "prices_default": lambda: fp({
        t: [canon(b) for b in bars] for t, bars in
        PriceSimulator(seed=0).simulate(
            generate_securities(25, seed=0), n_days=30).items()}),
    "world_daily_default": lambda: world_fp(SyntheticMarket.generate(
        seed=0, n_securities=25, n_days=20, daily_only=True)),
}

# Frozen fingerprints of the default artifacts. If a default changed on purpose,
# update the expected value and record why in the commit message.
#
# The four isolate what moved. ``prices_default`` is the price path before
# corporate actions and ``bank_default`` the rate path; ``securities_default``
# carries the security records (schema fields and ``canon``'s enum member
# names); ``world_daily_default`` carries everything, including volume and the
# corporate-action schedule. A change that moves only a schema field, a label
# or the corporate-action schedule leaves ``prices_default`` and
# ``bank_default`` fixed.
LEGACY_SNAPSHOTS = {
    "securities_default": "440fea93a8e252a02f59a4a0dab0ed85255dee594750bedad340e4cb80ba2913",
    "bank_default": "57334e21f42f1e92a03b8d07e22edfe0b34ef20ab257c59bc6b6c0617dad7fce",
    "prices_default": "6dc80b8a1b8043eb2bf67e59fdf9de659099a461a4ffb762e8d11ceea05aa052",
    "world_daily_default": "daf835b430477d2004449b582dc1efc884d6f8acfd8abaca4edf1ee00c05637d",
}


@pytest.mark.parametrize("name", sorted(SNAPSHOT_FN))
def test_legacy_snapshot_defaults(name):
    expected = LEGACY_SNAPSHOTS[name]
    actual = SNAPSHOT_FN[name]()
    assert actual == expected, (
        f"{name}: DEFAULT-config output changed (got {actual}, expected "
        f"{expected}). Opt-in realism/lifecycle must not alter defaults; if this "
        f"change is intentional, update LEGACY_SNAPSHOTS and explain why."
    )


# ---------------------------------------------------------------------------
# 4. Cross-process determinism (fresh interpreters, varied PYTHONHASHSEED)
# ---------------------------------------------------------------------------

# The module paths are derived from the symbols the parent actually imported
# (``__module__``), not hard-coded — so the child resolves the package the same
# way regardless of whether it was imported as ``frontier_market``
# (canonical layout) or under an aliased/bootstrapped root (e.g. a downstream
# demo). The parent's ``sys.path`` is injected into the child too, so a path
# added programmatically (conftest, a bootstrap) rather than via PYTHONPATH is
# still reachable. Without both, a bare subprocess can fail to import the
# package under a non-canonical layout even though the world is reproducible.
_WORLD_MODULE = SyntheticMarket.__module__
_PERSISTENCE_MODULE = _WORLD_MODULE.rsplit(".", 1)[0] + ".persistence"

_CHILD_TEMPLATE = textwrap.dedent(
    """
    import sys
    sys.path[:0] = {paths!r}
    import hashlib, json
    from {world_mod} import SyntheticMarket
    from {persistence_mod} import market_to_dict
    w = SyntheticMarket.generate(seed=0, n_securities=25, n_days=20, daily_only=True)
    blob = json.dumps(market_to_dict(w), sort_keys=True, default=str)
    print(hashlib.sha256(blob.encode("utf-8")).hexdigest())
    """
)


def _run_child(hashseed: str) -> str:
    import os
    env = dict(os.environ)
    env["PYTHONHASHSEED"] = hashseed
    child = _CHILD_TEMPLATE.format(
        paths=list(sys.path),
        world_mod=_WORLD_MODULE,
        persistence_mod=_PERSISTENCE_MODULE,
    )
    out = subprocess.run(
        [sys.executable, "-c", child],
        capture_output=True, text=True, env=env, check=True,
    )
    return out.stdout.strip()


def test_cross_process_world_identical():
    h0 = _run_child("0")
    h1 = _run_child("123456789")
    assert h0 and h0 == h1, (
        "world fingerprint differs across processes with different "
        f"PYTHONHASHSEED ({h0!r} vs {h1!r}) -> a global-state / hash-ordering leak"
    )
