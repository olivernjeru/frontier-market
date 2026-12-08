"""History-only warmup prefix.

Long-lookback signals were dead for the first N bars of every run because
``MarketView.history`` accumulates from the tape's first bar: the balanced
(hnwi) style needs 64 observations for its 63-day trend, so hnwi sat silently
inert for 64 bars — longer than an entire short study.

``PriceTape.with_warmup(n)`` moves the first n bars into a history-only prefix
that behaviors can see but nobody can trade. The prefix sits outside
``len(tape)``, so every trading index stays 0-based.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.tape import PriceTape

N = 160
TICKERS = [f"T{i:02d}" for i in range(5)]


def _tape(n: int = N) -> PriceTape:
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
    return PriceTape(
        dates=dates,
        closes={t: [50.0 * (1.002 ** i) for i in range(n)] for t in TICKERS},
        volumes={t: [1e7] * n for t in TICKERS},
    )


def _first_fill_index(tape: PriceTape):
    reg = ParticipantRegistry()
    h = reg.build_participant("h_1", "hnwi")
    sim = MarketSimulation(tape, [h], seed=1)
    for _ in range(len(tape)):
        if not sim.step():
            break
        if any(q > 0 for q in h.account.holdings.values()):
            return sim.current_index
    return None


class TestTapeWarmupMechanics:
    def test_prefix_is_not_tradeable_and_not_counted(self):
        base = _tape(100)
        warmed = base.with_warmup(30)
        assert len(warmed) == 70, "warmup must not be part of the trading tape"
        assert warmed.warmup_bars == 30
        # The first tradeable bar is the base tape's bar 30.
        assert warmed.dates[0] == base.dates[30]
        assert warmed.closes[TICKERS[0]][0] == base.closes[TICKERS[0]][30]

    def test_history_is_backfilled_from_the_prefix(self):
        base = _tape(100)
        warmed = base.with_warmup(30)
        # At the very first tradeable bar, a 20-bar window is fully populated
        # from the prefix instead of returning a single observation.
        hist = warmed.history_at(0, 20)[TICKERS[0]]
        assert len(hist) == 20
        assert hist == base.closes[TICKERS[0]][11:31]
        # Newest observation is still today's close.
        assert hist[-1] == warmed.closes[TICKERS[0]][0]

    def test_history_window_longer_than_prefix_is_truncated_not_padded(self):
        warmed = _tape(100).with_warmup(10)
        hist = warmed.history_at(0, 50)[TICKERS[0]]
        assert len(hist) == 11, "10 warmup bars + today, never padded with zeros"

    def test_volume_history_is_backfilled_too(self):
        warmed = _tape(100).with_warmup(30)
        vh = warmed.volume_history_at(0, 20)[TICKERS[0]]
        assert len(vh) == 20 and all(v == 1e7 for v in vh)

    def test_no_warmup_is_unchanged(self):
        base = _tape(50)
        assert base.with_warmup(0) is base
        assert base.history_at(0, 20)[TICKERS[0]] == [base.closes[TICKERS[0]][0]]

    def test_rejects_consuming_the_whole_tape(self):
        with pytest.raises(ValueError, match="no tradeable bars"):
            _tape(50).with_warmup(50)

    def test_length_validation_rejects_ragged_prefix(self):
        with pytest.raises(ValueError, match="warmup close"):
            PriceTape(
                dates=[date(2024, 1, 1)],
                closes={"A": [1.0]},
                warmup_dates=[date(2023, 12, 31), date(2023, 12, 30)],
                warmup_closes={"A": [1.0]},        # length 1, expected 2
            )


class TestHnwiTradesFromDayOne:
    def test_without_warmup_hnwi_is_inert_for_64_bars(self):
        assert _first_fill_index(_tape()) == 64

    def test_with_64_warmup_bars_hnwi_trades_immediately(self):
        assert _first_fill_index(_tape().with_warmup(64)) == 1

    def test_partial_warmup_shifts_entry_proportionally(self):
        assert _first_fill_index(_tape().with_warmup(32)) == 32


class TestScenarioWarmup:
    def test_warmup_is_additive_not_subtractive(self):
        from frontier_market.simulation.scenario import build_scenario

        sc = build_scenario(
            seed=7, n_days=40, n_securities=26,
            start_date=date(2024, 1, 2), warmup_bars=64,
        )
        assert len(sc.tape) == 40, "the study window must not shrink"
        assert sc.tape.warmup_bars == 64

    def test_hnwi_deploys_in_a_short_study_only_with_warmup(self):
        from frontier_market.simulation.scenario import build_scenario

        def hnwi_positions(warmup):
            sc = build_scenario(
                seed=7, n_days=50, n_securities=26,
                start_date=date(2024, 1, 2), warmup_bars=warmup,
            )
            sc.simulation.run()
            return [
                sum(1 for q in p.account.holdings.values() if q > 0)
                for p in sc.participants
                if p.participant_id.startswith("hnwi")
            ]

        assert all(n == 0 for n in hnwi_positions(0)), "baseline: inert"
        assert all(n > 0 for n in hnwi_positions(64)), "warmed: must deploy"

    def test_active_mask_stays_aligned_with_the_shifted_tape(self):
        # world.active_mask is indexed by bar position, so it must shift with
        # the tape or every no-trade day lands on the wrong bar.
        from frontier_market.simulation.scenario import _shift_mask

        mask = {"AAA": [True] * 10 + [False] * 5}
        shifted = _shift_mask(mask, 10)
        assert shifted["AAA"] == [False] * 5
        assert _shift_mask(mask, 0) == mask
        assert _shift_mask(None, 5) is None
