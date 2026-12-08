"""``risk_engine``, wired into the daily loop.

``build_scenario(risk_engine=True)`` wires the ``risk/`` package (monitors,
policy, actions, mitigation) into ``MarketSimulation``; it is off by default.
These tests pin three properties only a live engine shows:

1. `market_index_halt_pct` binds: the halt fires above the configured
   threshold, in both directions from the 5 % default.
2. A halt stops a `step()`-driven run, not only `run()`.
3. A fired breaker leaves a durable record (`market_halt_count`), although
   `state.market_halted` clears at the next bar's `start_day`.
"""

from __future__ import annotations

import pytest

from frontier_market.risk.monitors.base import RiskContext
from frontier_market.risk.monitors.market_wide import MarketWideMonitor
from frontier_market.risk.state import RiskState
from frontier_market.simulation.scenario import build_scenario


def _signals(halt_pct: float, drop: float) -> list[str]:
    state = RiskState()
    state.prev_index = 100.0
    ctx = RiskContext(
        prices={}, participants=[], state=state,
        index_level=100.0 * (1.0 - drop),
    )
    return [s.kind for s in MarketWideMonitor(halt_pct=halt_pct).evaluate(ctx)]


# ------------------------------------------------------------- reachability


@pytest.mark.unit
def test_default_run_has_no_risk_engine():
    assert build_scenario(
        seed=4, n_days=20, n_securities=25
    ).simulation.risk_engine is None


@pytest.mark.unit
def test_opt_in_attaches_the_engine():
    sim = build_scenario(
        seed=4, n_days=20, n_securities=25, risk_engine=True
    ).simulation
    assert sim.risk_engine is not None
    sim.step()


# --------------------------------------------------------- the phantom knob


@pytest.mark.unit
@pytest.mark.parametrize(
    "halt_pct,drop,should_halt",
    [
        (0.05, 0.03, False),   # default, below threshold
        (0.05, 0.06, True),    # default, above threshold
        (0.02, 0.03, True),    # tighter: a 3% drop must halt
        (0.20, 0.06, False),   # looser: a 6% drop must not halt
        (0.20, 0.15, False),
        (0.20, 0.25, True),
    ],
)
def test_halt_pct_binds_in_both_directions(halt_pct, drop, should_halt):
    """The configured threshold decides, not a fixed 5 %."""
    kinds = _signals(halt_pct, drop)
    assert ("market_halt" in kinds) is should_halt, (
        f"halt_pct={halt_pct}, drop={drop}: got {kinds}. If a loosened "
        "threshold still halts, the configured value is not reaching the "
        "monitor's halt test."
    )


@pytest.mark.unit
def test_the_default_threshold_is_unchanged_by_the_fix():
    """At the 0.05 default a 3 % drop does not halt and a 6 % drop does."""
    assert "market_halt" not in _signals(0.05, 0.03)
    assert "market_halt" in _signals(0.05, 0.06)


# ------------------------------------------------------- halt actually halts


def _breaker_sim():
    """A run whose INDEX-20 has a genuine 3.1 % fall (its largest one-day fall),
    with the market-wide halt threshold at 3 % so that fall trips it."""
    sim = build_scenario(
        seed=9, n_days=400, n_securities=30,
        risk_engine=True, compute_indices=True,
    ).simulation
    sim.risk_engine.config.market_index_halt_pct = 0.03
    sim.risk_engine._monitors = sim.risk_engine._build_monitors()
    return sim


@pytest.mark.slow
def test_a_market_halt_stops_a_step_driven_run():
    """A market halt stops a run driven by `step()`, not only one driven by `run()`."""
    sim = _breaker_sim()

    bars = 0
    while sim.step():
        bars += 1

    assert sim.risk_engine.state.market_halt_count >= 1, (
        "fixture no longer trips the breaker; pick a seed that does or this "
        "test passes vacuously"
    )
    assert sim.halted
    assert bars < 400, (
        f"the breaker fired but all {bars} bars still executed -- step() is "
        "not honoring the halt"
    )
    assert sim._termination_reason() == "terminal_halt"


@pytest.mark.slow
def test_a_fired_breaker_leaves_a_durable_record():
    """`market_halted` is transient by design; the count must survive."""
    sim = _breaker_sim()
    while sim.step():
        pass
    assert sim.risk_engine.state.market_halt_count >= 1


@pytest.mark.unit
def test_halt_count_round_trips_through_a_snapshot():
    state = RiskState()
    state.market_halt_count = 3
    restored = RiskState.from_snapshot(state.snapshot())
    assert restored.market_halt_count == 3


@pytest.mark.unit
def test_pre_2026_08_12_risk_snapshot_still_restores():
    snap = RiskState().snapshot()
    snap.pop("market_halt_count")
    restored = RiskState.from_snapshot(snap)
    assert restored.market_halt_count == 0


# ------------------------------------------------ the index the monitor reads


@pytest.mark.slow
def test_the_monitor_reads_the_real_index_when_one_exists():
    """The monitor reads the INDEX-20 itself, not a mean of raw prices.

    A market-wide halt is defined on the INDEX-20 -- geometric, 20
    constituents. Feeding the monitor a different series means the rule and the
    measurement disagree. With `compute_indices=True` the loop passes the live
    INDEX-20 into `assess`.
    """
    sim = build_scenario(
        seed=9, n_days=60, n_securities=30,
        risk_engine=True, compute_indices=True,
    ).simulation

    seen: list[float] = []
    original = sim.risk_engine.assess

    def spy(participants, prices, **kwargs):
        seen.append(kwargs.get("index_level"))
        return original(participants, prices, **kwargs)

    sim.risk_engine.assess = spy
    for _ in range(5):
        sim.step()

    assert seen, "assess was never called"
    assert all(v is not None for v in seen), (
        "index_level was None, so the engine fell back to its raw-price mean"
    )
    # The INDEX-20 starts near 2440; a raw-price mean of these names is ~1e2.
    assert max(seen) > 1000.0, (
        f"index levels {seen[:3]} look like a price mean, not the INDEX-20"
    )


# ------------------------------------------------ freeze recovery (unfreeze)


class TestFreezeRecovery:
    """``RiskPolicy.propose_recovery`` lifts a freeze when the breach clears.

    Without it, a participant frozen on one bad bar would stay frozen for the
    rest of the run; under ``ENFORCE`` that restricts the seat to
    position-reducing trades and removes it from the market.
    """

    @staticmethod
    def _breach(pid: str = "p1"):
        from frontier_market.risk.signals import RiskSignal, Severity
        return RiskSignal(
            monitor="drawdown", kind="daily_loss", severity=Severity.HARD,
            scope="participant", participant_id=pid,
            reason="daily loss 0.10 exceeds 0.05",
        )

    @staticmethod
    def _engine(**cfg):
        from frontier_market.risk.config import RiskConfig
        from frontier_market.risk.engine import RiskEngine
        return RiskEngine(RiskConfig(**cfg))

    @pytest.mark.unit
    def test_a_breach_freezes(self):
        eng = self._engine()
        eng.mitigate([self._breach()], day_index=1)
        assert eng.is_frozen("p1")

    @pytest.mark.unit
    def test_recovery_unfreezes(self):
        """A breach that clears lifts the freeze."""
        eng = self._engine()
        eng.mitigate([self._breach()], day_index=1)
        eng.mitigate([], day_index=2)          # no breach this bar
        assert not eng.is_frozen("p1")

    @pytest.mark.unit
    def test_a_continuing_breach_stays_frozen(self):
        eng = self._engine()
        eng.mitigate([self._breach()], day_index=1)
        eng.mitigate([self._breach()], day_index=2)
        assert eng.is_frozen("p1")

    @pytest.mark.unit
    def test_one_participant_recovering_does_not_release_another(self):
        eng = self._engine()
        eng.mitigate([self._breach("p1"), self._breach("p2")], day_index=1)
        eng.mitigate([self._breach("p2")], day_index=2)
        assert not eng.is_frozen("p1")
        assert eng.is_frozen("p2")

    @pytest.mark.unit
    def test_no_participant_monitor_means_no_blind_release(self):
        """The precondition.

        "Frozen and no hard signal" only means "recovered" when a
        participant-scoped monitor actually evaluated everyone. With drawdown
        monitoring off, nothing produces participant signals at all, so the
        same inference would release every frozen seat on the next bar.
        """
        eng = self._engine(enable_drawdown=False)
        eng.state.freeze("p9", "manual")
        eng.mitigate([], day_index=2)
        assert eng.is_frozen("p9")


# ------------------------------------------------- the mitigation vocabulary


@pytest.mark.unit
def test_every_mitigation_kind_has_a_proposer():
    """No member may exist that nothing can ever propose.

    There is no forced liquidation, ticker halt, quote widening or margin call:
    every HARD signal is scoped to a participant or to the whole market, none to
    a ticker, and the daily loop has neither a margin system nor a quoting hook.
    """
    from frontier_market.risk.actions import MitigationKind

    assert {k.name for k in MitigationKind} == {
        "FREEZE_PARTICIPANT", "UNFREEZE_PARTICIPANT", "MARKET_HALT",
    }


@pytest.mark.unit
def test_there_is_no_downsize_verdict():
    """Measured dead, then removed -- see risk/actions.py for the numbers."""
    from frontier_market.risk.actions import Decision, Verdict

    assert {v.name for v in Verdict} == {"ALLOW", "REJECT"}
    assert not hasattr(Decision, "downsize")
    assert not hasattr(Decision(Verdict.ALLOW), "quantity")
