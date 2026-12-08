"""Tests for the behavior/strategy registry (behaviors/registry.py)."""

from __future__ import annotations

import random
import textwrap
from pathlib import Path

import pytest

from frontier_market.participants.behaviors import (
    BEHAVIOR_FACTORIES,
    BEHAVIORS,
    MarketView,
    StrategySpec,
    build_behavior,
    build_strategy_participant,
    import_strategy_module,
    list_behaviors,
    load_strategy_specs,
    register_behavior,
)
from frontier_market.participants.behaviors.param_momentum import ParamMomentum
from frontier_market.participants.participant import build_participant
from frontier_market.participants.registry import ParticipantRegistry

TICKERS = ["MZIM", "KIBE", "RAFA", "KAGA", "JIRA"]
_CONFIG_DIR = Path(__file__).resolve().parent.parent.parent / "config"


@pytest.fixture(scope="module")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


@pytest.fixture
def clean_registrations():
    """Remove any behavior names a test registers."""
    before = set(BEHAVIOR_FACTORIES)
    yield
    for name in set(BEHAVIOR_FACTORIES) - before:
        BEHAVIOR_FACTORIES.pop(name, None)


def _rising_view() -> MarketView:
    hist = {t: [10.0 * (1.0 + 0.01 * i) for i in range(40)] for t in TICKERS}
    prices = {t: hist[t][-1] for t in TICKERS}
    return MarketView(prices=prices, tickers=TICKERS, history=hist, rng=random.Random(0))


# ------------------------------------------------------------- registration


class TestRegistration:
    def test_builtins_and_example_bootstrapped(self):
        names = list_behaviors()
        assert set(BEHAVIORS).issubset(names)
        assert "param_momentum" in names

    def test_builtin_factory_returns_shared_singleton(self):
        assert build_behavior("momentum") is BEHAVIORS["momentum"]

    def test_unknown_name_raises(self):
        with pytest.raises(KeyError):
            build_behavior("does_not_exist")

    def test_duplicate_registration_raises_unless_override(self, clean_registrations):
        @register_behavior("dup_test")
        class A:
            name = "dup_test"
            def decide(self, archetype, account, portfolio, view):
                return []

        with pytest.raises(ValueError):
            @register_behavior("dup_test")
            class B:
                name = "dup_test"
                def decide(self, archetype, account, portfolio, view):
                    return []

        @register_behavior("dup_test", override=True)
        class C:
            name = "dup_test"
            def decide(self, archetype, account, portfolio, view):
                return []

        assert isinstance(build_behavior("dup_test"), C)

    def test_factory_returning_non_behavior_rejected(self, clean_registrations):
        register_behavior("broken")(lambda: object())
        with pytest.raises(TypeError):
            build_behavior("broken")


# ---------------------------------------------------------------- example


class TestParamMomentum:
    def test_params_applied(self):
        b = build_behavior("param_momentum", lookback=7, top_k=3)
        assert isinstance(b, ParamMomentum)
        assert (b.lookback, b.top_k) == (7, 3)

    def test_invalid_params_rejected(self):
        with pytest.raises(ValueError):
            build_behavior("param_momentum", lookback=0)
        with pytest.raises(ValueError):
            build_behavior("param_momentum", top_k=0)

    def test_deterministic_decide(self, registry):
        """Determinism = the same participant repeats, not that two agree.

        Asserting that two participants' intents are equal would enshrine
        same-archetype cloning as correct behavior. Two distinct participant
        ids must not produce identical order streams; see
        :meth:`test_same_archetype_seats_differ`.
        """
        view = _rising_view()
        def intents_for(pid):
            p = registry.build_participant(
                pid, "institutional", capital=50_000_000,
                behavior=build_behavior("param_momentum", lookback=10, top_k=3),
            )
            return [(i.ticker, i.side, i.quantity, i.price) for i in p.act(view)]

        assert intents_for("d1") == intents_for("d1")

    def test_same_archetype_seats_differ(self, registry):
        """Two seats of one archetype are not one agent's stream replayed."""
        view = _rising_view()
        def intents_for(pid):
            p = registry.build_participant(
                pid, "institutional", capital=50_000_000,
                behavior=build_behavior("param_momentum", lookback=10, top_k=3),
            )
            return [(i.ticker, i.side, i.quantity, i.price) for i in p.act(view)]

        one = intents_for("d1")
        assert one, "rising tape: it buys"
        assert one != intents_for("d2")


# -------------------------------------------------------------- yaml specs


class TestSpecs:
    def test_load_specs_round_trip(self, tmp_path):
        f = tmp_path / "strategies.yaml"
        f.write_text(textwrap.dedent("""\
            strategies:
              fast:
                behavior: param_momentum
                params: {lookback: 10, top_k: 5}
                archetype: institutional
                capital: 500000000
              plain:
                behavior: buy_hold
        """))
        specs = load_strategy_specs(f)
        assert specs["fast"] == StrategySpec(
            name="fast", behavior="param_momentum",
            params={"lookback": 10, "top_k": 5},
            archetype="institutional", capital=500000000,
        )
        assert specs["plain"].behavior == "buy_hold"
        assert specs["plain"].capital is None

    def test_unknown_key_rejected(self, tmp_path):
        f = tmp_path / "bad.yaml"
        f.write_text("strategies:\n  s:\n    behavior: buy_hold\n    typo_key: 1\n")
        with pytest.raises(ValueError):
            load_strategy_specs(f)

    def test_missing_behavior_rejected(self, tmp_path):
        f = tmp_path / "bad.yaml"
        f.write_text("strategies:\n  s:\n    archetype: retail\n")
        with pytest.raises(ValueError):
            load_strategy_specs(f)

    def test_shipped_config_is_valid(self, registry):
        specs = load_strategy_specs(_CONFIG_DIR / "strategies.yaml")
        assert specs
        for spec in specs.values():
            assert spec.behavior in list_behaviors()
            assert spec.archetype in registry.list_archetypes()


# ------------------------------------------------------------ script import


class TestImportStrategyModule:
    def test_script_registers_and_runs(self, tmp_path, clean_registrations, registry):
        script = tmp_path / "my_strategy.py"
        script.write_text(textwrap.dedent("""\
            from frontier_market.participants.behaviors import register_behavior

            @register_behavior("scripted_idle")
            class ScriptedIdle:
                name = "scripted_idle"
                def __init__(self, verbosity=0):
                    self.verbosity = verbosity
                def decide(self, archetype, account, portfolio, view):
                    return []
        """))
        import_strategy_module(script)
        b = build_behavior("scripted_idle", verbosity=2)
        assert b.verbosity == 2
        assert b.decide(None, None, None, _rising_view()) == []

        # Re-import re-executes the registration: explicit override required.
        with pytest.raises(ValueError):
            import_strategy_module(script)

    def test_missing_file(self):
        with pytest.raises(FileNotFoundError):
            import_strategy_module("/nonexistent/strategy.py")


# ------------------------------------------------------- participant wiring


class TestParticipantWiring:
    def test_build_participant_behavior_override(self, registry):
        override = build_behavior("buy_hold")
        p = build_participant(
            "x1", registry.archetype("retail"), capital=1_000_000, behavior=override,
        )
        assert p.behavior is override

    def test_build_participant_default_unchanged(self, registry):
        p = build_participant("x2", registry.archetype("retail"), capital=1_000_000)
        assert p.behavior is BEHAVIORS["momentum"]  # retail trading_style

    def test_build_strategy_participant(self):
        spec = StrategySpec(
            name="fast", behavior="param_momentum",
            params={"lookback": 7, "top_k": 2},
            archetype="institutional", capital=123_000_000,
        )
        p = build_strategy_participant(spec, "strat_1")
        assert p.participant_id == "strat_1"
        assert p.archetype.name == "institutional"
        assert p.account.initial_cash == 123_000_000
        assert isinstance(p.behavior, ParamMomentum)
        assert (p.behavior.lookback, p.behavior.top_k) == (7, 2)
