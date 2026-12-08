"""
Unit tests for the maker/taker exchange-access fee policy
(``frontier_market.frictions.maker_taker``).

Pure-logic coverage: per-fill fee/rebate arithmetic, retail targeting, rebate
cap, role handling, budget accounting, budget-balance, and reset.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from frontier_market.frictions.maker_taker import (
    MAKER,
    TAKER,
    MakerTakerFeePolicy,
    MakerTakerSchedule,
)


def _arch(name: str):
    return SimpleNamespace(name=name)


RETAIL = _arch("retail")
INST = _arch("institutional")


class TestSchedule:
    def test_defaults_are_noop(self):
        pol = MakerTakerFeePolicy(MakerTakerSchedule())
        assert pol.adjustment(1_000_000.0, TAKER, INST) == 0.0
        assert pol.adjustment(1_000_000.0, MAKER, RETAIL) == 0.0
        assert pol.exchange_budget == 0.0

    def test_negative_retail_rebate_rejected(self):
        with pytest.raises(ValueError):
            MakerTakerSchedule(retail_rebate_bps=-1.0)

    def test_negative_cap_rejected(self):
        with pytest.raises(ValueError):
            MakerTakerSchedule(rebate_cap_fmu=-5.0)


class TestPerFillArithmetic:
    def test_taker_fee_positive(self):
        pol = MakerTakerFeePolicy(MakerTakerSchedule(taker_fee_bps=10.0))
        # 10 bps of 1,000,000 = 1000
        assert pol.adjustment(1_000_000.0, TAKER, INST) == pytest.approx(1000.0)

    def test_maker_rebate_negative(self):
        pol = MakerTakerFeePolicy(MakerTakerSchedule(maker_fee_bps=-2.0))
        # -2 bps of 1,000,000 = -200 (exchange pays the maker)
        assert pol.adjustment(1_000_000.0, MAKER, INST) == pytest.approx(-200.0)

    def test_retail_rebate_only_for_retail(self):
        sched = MakerTakerSchedule(taker_fee_bps=10.0, retail_rebate_bps=4.0)
        pol = MakerTakerFeePolicy(sched)
        # retail: 10 bps fee - 4 bps rebate = 6 bps net
        assert pol.adjustment(1_000_000.0, TAKER, RETAIL) == pytest.approx(600.0)
        # institutional: full 10 bps, no rebate
        assert pol.adjustment(1_000_000.0, TAKER, INST) == pytest.approx(1000.0)

    def test_retail_rebate_capped(self):
        sched = MakerTakerSchedule(retail_rebate_bps=10.0, rebate_cap_fmu=50.0)
        pol = MakerTakerFeePolicy(sched)
        # 10 bps of 1,000,000 = 1000, capped at 50 -> adjustment = -50
        assert pol.adjustment(1_000_000.0, MAKER, RETAIL) == pytest.approx(-50.0)

    def test_unknown_role_is_noop(self):
        pol = MakerTakerFeePolicy(MakerTakerSchedule(taker_fee_bps=10.0))
        assert pol.adjustment(1_000_000.0, None, INST) == 0.0
        assert pol.adjustment(1_000_000.0, "auction", INST) == 0.0

    def test_nonpositive_trade_value_is_noop(self):
        pol = MakerTakerFeePolicy(MakerTakerSchedule(taker_fee_bps=10.0))
        assert pol.adjustment(0.0, TAKER, INST) == 0.0


class TestBudgetAccounting:
    def test_budget_is_sum_of_adjustments(self):
        # taker fee funds maker rebate; net should be >= 0 here
        sched = MakerTakerSchedule(maker_fee_bps=-2.0, taker_fee_bps=5.0)
        pol = MakerTakerFeePolicy(sched)
        pol.adjustment(1_000_000.0, TAKER, INST)   # +500
        pol.adjustment(1_000_000.0, MAKER, INST)   # -200
        assert pol.exchange_budget == pytest.approx(300.0)
        assert pol.fees_collected == pytest.approx(500.0)
        assert pol.rebates_paid == pytest.approx(200.0)
        assert pol.n_taker_fills == 1 and pol.n_maker_fills == 1
        assert pol.taker_volume == pytest.approx(1_000_000.0)
        assert pol.maker_volume == pytest.approx(1_000_000.0)
        assert pol.is_budget_balanced()

    def test_deficit_detected(self):
        # generous retail rebate, no taker fee -> exchange runs a deficit
        sched = MakerTakerSchedule(retail_rebate_bps=5.0)
        pol = MakerTakerFeePolicy(sched)
        pol.adjustment(1_000_000.0, MAKER, RETAIL)  # -500
        assert pol.exchange_budget == pytest.approx(-500.0)
        assert pol.retail_rebates_paid == pytest.approx(500.0)
        assert not pol.is_budget_balanced()

    def test_reset_zeroes(self):
        pol = MakerTakerFeePolicy(MakerTakerSchedule(taker_fee_bps=10.0))
        pol.adjustment(1_000_000.0, TAKER, INST)
        pol.reset()
        assert pol.exchange_budget == 0.0 and pol.n_taker_fills == 0
        assert pol.taker_volume == 0.0 and pol.fees_collected == 0.0

    def test_summary_keys(self):
        pol = MakerTakerFeePolicy(MakerTakerSchedule(taker_fee_bps=10.0))
        pol.adjustment(1_000_000.0, TAKER, INST)
        s = pol.summary()
        for k in ("exchange_budget", "fees_collected", "rebates_paid",
                  "budget_balanced", "n_maker_fills", "n_taker_fills",
                  "maker_volume", "taker_volume", "taker_fee_bps"):
            assert k in s

    def test_custom_retail_set(self):
        sched = MakerTakerSchedule(retail_rebate_bps=4.0)
        pol = MakerTakerFeePolicy(sched, retail_archetypes=frozenset({"crowdfunding_investor"}))
        assert pol.adjustment(1_000_000.0, TAKER, _arch("crowdfunding_investor")) < 0
        assert pol.adjustment(1_000_000.0, TAKER, RETAIL) == 0.0  # 'retail' not in custom set


class TestQuote:
    """``quote`` prices a fill without recording it, so sizing the cash a
    resting buy holds leaves the budget and the fill counts unchanged."""

    SCHED = MakerTakerSchedule(maker_fee_bps=-2.0, taker_fee_bps=5.0,
                               retail_rebate_bps=3.0, rebate_cap_fmu=50.0)
    CASES = [
        (250_000.0, MAKER, RETAIL),   # rebate capped at 50
        (250_000.0, TAKER, INST),
        (0.0, MAKER, INST),           # no value: no-op
        (100_000.0, "auction", INST), # no role: no-op
    ]

    def test_quote_records_nothing(self):
        pol = MakerTakerFeePolicy(self.SCHED)
        for case in self.CASES:
            pol.quote(*case)
        assert pol == MakerTakerFeePolicy(self.SCHED)

    def test_quote_equals_adjustment(self):
        quotes = [MakerTakerFeePolicy(self.SCHED).quote(*c) for c in self.CASES]
        charged = [MakerTakerFeePolicy(self.SCHED).adjustment(*c) for c in self.CASES]
        assert quotes == charged
        assert quotes[0] == pytest.approx(-50.0 - 50.0)   # -2 bps, and the capped rebate


class TestTwoSidedBudget:
    """``exchange_budget_two_sided``: each fill's counterparty
    is charged the opposite role's fee, so the budget is the total fee times
    volume, less retail rebates, whoever posts."""

    SCHED = MakerTakerSchedule(maker_fee_bps=-2.0, taker_fee_bps=5.0, retail_rebate_bps=3.0)

    def test_identity_against_hand_computation(self):
        pol = MakerTakerFeePolicy(self.SCHED)
        pol.adjustment(10_000.0, MAKER, RETAIL)   # participant: -2 bps -3 bps rebate
        pol.adjustment(20_000.0, TAKER, INST)     # participant: +5 bps
        one_sided = (-2.0 * 10_000 + 5.0 * 20_000) / 1e4 - 3.0 * 10_000 / 1e4
        assert pol.exchange_budget == pytest.approx(one_sided)
        counterparty = (5.0 * 10_000 + -2.0 * 20_000) / 1e4
        expected = (-2.0 + 5.0) / 1e4 * 30_000.0 - 3.0 * 10_000 / 1e4
        assert pol.exchange_budget_two_sided == pytest.approx(pol.exchange_budget + counterparty)
        assert pol.exchange_budget_two_sided == pytest.approx(expected)

    def test_post_vs_take_mix_moves_one_sided_only(self):
        """Shifting the modeled side from taking to posting changes the
        one-sided figure, not the two-sided one."""
        takers, makers = MakerTakerFeePolicy(self.SCHED), MakerTakerFeePolicy(self.SCHED)
        for _ in range(4):
            takers.adjustment(50_000.0, TAKER, INST)
            makers.adjustment(50_000.0, MAKER, INST)
        assert takers.exchange_budget != pytest.approx(makers.exchange_budget)
        assert takers.exchange_budget_two_sided == pytest.approx(makers.exchange_budget_two_sided)

    def test_zero_schedule_and_balance_flags(self):
        pol = MakerTakerFeePolicy(MakerTakerSchedule())
        pol.adjustment(1_000_000.0, MAKER, RETAIL)
        assert pol.exchange_budget_two_sided == 0.0
        assert pol.is_budget_balanced_two_sided()
        deficit = MakerTakerFeePolicy(MakerTakerSchedule(maker_fee_bps=-8.0, taker_fee_bps=1.0))
        deficit.adjustment(100_000.0, TAKER, INST)
        assert not deficit.is_budget_balanced_two_sided()   # total fee -7 bps < 0
        s = deficit.summary()
        assert "exchange_budget_two_sided" in s and s["budget_balanced_two_sided"] is False
