"""``fee_engine_factory``, the era-correct fee engine every run charges through.

``MarketSimulation`` builds ``frictions.fees.fee_engine_factory()`` unless it is
given another factory, and assigns each participant its engine at the start of
every session. The statutory schedule is archetype-blind: on a 50,000 buy every
archetype faces the same maximum, 1,060.00 at the default fee date. So the hook
is ``factory(date, participant)``, and each engine carries that archetype's
negotiated brokerage discount and minimum commission
(``frictions.fees.participant_fee_engine``); VAT follows the schedule's dated
table.
"""

from __future__ import annotations

import datetime as dt

import pytest

from frontier_market.core.fee_breakdown import FeeBreakdown
from frontier_market.frictions.fees import (
    ARCHETYPE_RATE_REFERENCE_DATE,
    FeeEngine,
    participant_fee_engine,
    regulatory_brokerage_max,
)
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.scenario import build_scenario


@pytest.fixture(scope="module")
def archetypes():
    return ParticipantRegistry().archetypes


# ---------------------------------------------------------------- reachability


@pytest.mark.unit
def test_every_run_charges_through_a_fee_engine():
    sim = build_scenario(seed=4, n_days=20, n_securities=25).simulation
    assert sim.fee_engine_factory is not None
    sim.step()
    engines = [p.fee_engine for p in sim.participants]
    assert all(isinstance(e, FeeEngine) for e in engines)


@pytest.mark.unit
def test_a_custom_factory_replaces_the_era_engine():
    """A factory passed to the loop prices every fill, and the fees booked are
    exactly what its engines charged."""
    charged = []

    class TenthOfAPercent:
        def equity_trade_cost(self, value, side, quantity=None):
            charged.append(0.001 * value)
            return FeeBreakdown({"brokerage": 0.001 * value})

    engine = TenthOfAPercent()
    scenario = build_scenario(seed=4, n_days=20, n_securities=25)
    sim = MarketSimulation(
        scenario.tape, scenario.participants, seed=4,
        fee_engine_factory=lambda on, participant: engine,
    )
    sim.run()
    assert all(p.fee_engine is engine for p in sim.participants)
    booked = sum(p.account.cumulative_fees for p in sim.participants)
    assert booked > 0
    # Holds price a fill that has not happened; every booked fee was charged.
    assert booked <= sum(charged) + 1e-6


# ------------------------------------------------------------ differentiation


@pytest.mark.unit
def test_archetypes_do_not_collapse_to_one_fee():
    """A shared engine would make these all equal."""
    sim = build_scenario(seed=4, n_days=20, n_securities=25).simulation
    sim.step()
    totals = {
        p.archetype.name: p.fee_engine.equity_trade_cost(50_000.0, "buy").total
        for p in sim.participants
    }
    assert len(set(round(v, 6) for v in totals.values())) > 1, (
        "every archetype resolved to an identical fee -- the engine is being "
        f"shared rather than built per participant: {totals}"
    )


@pytest.mark.unit
def test_a_cheaper_archetype_pays_less_than_a_dearer_one():
    """Ordering must follow the configured negotiated rates."""
    sim = build_scenario(
        seed=4, n_days=20, n_securities=25,
        with_market_makers=1, extra_archetypes=("passive_investor",),
    ).simulation
    sim.step()
    by_name = {p.archetype.name: p for p in sim.participants}
    retail, fund = by_name.get("retail"), by_name.get("fund_manager")
    assert retail is not None and fund is not None

    # 5m ticket: far above the odd-lot cap, so the negotiated rate dominates.
    r = retail.fee_engine.equity_trade_cost(5_000_000.0, "buy").total
    f = fund.fee_engine.equity_trade_cost(5_000_000.0, "buy").total
    assert retail.archetype.brokerage_rate > fund.archetype.brokerage_rate
    assert r > f, (
        f"retail negotiates {retail.archetype.brokerage_rate} and fund_manager "
        f"{fund.archetype.brokerage_rate}, but retail paid {r} vs {f}"
    )


@pytest.mark.unit
def test_multiplier_is_the_configured_rate_over_the_reference_cap():
    """The discount is the archetype's rate over the cap the rates are set
    against (1.76 %), whatever the cap on the run's dates (1.78 % in 2010)."""
    reference = regulatory_brokerage_max(ARCHETYPE_RATE_REFERENCE_DATE)
    assert reference == pytest.approx(0.0176)
    on = dt.date(2010, 3, 1)
    assert regulatory_brokerage_max(on) == pytest.approx(0.0178)

    sim = build_scenario(
        seed=4, n_days=20, n_securities=25, start_date=on,
    ).simulation
    sim.step()
    for p in sim.participants:
        expected = min(1.0, max(0.0, p.archetype.brokerage_rate / reference))
        assert p.fee_engine.brokerage_rate_multiplier == pytest.approx(expected)


@pytest.mark.unit
@pytest.mark.parametrize(
    "on, cap",
    [
        (dt.date(2003, 3, 3), 0.0180),
        (dt.date(2010, 3, 1), 0.0178),
        (dt.date(2022, 8, 12), 0.0176),
    ],
)
def test_each_archetype_pays_the_same_share_of_each_cap(archetypes, on, cap):
    """Retail sits at the cap and pays each schedule's maximum; the market
    maker pays the same share of every cap."""
    retail = participant_fee_engine(on, archetypes["retail"])
    maker = participant_fee_engine(on, archetypes["market_maker"])
    assert retail.equity_trade_cost(50_000.0, "buy")["brokerage"] == pytest.approx(
        cap * 50_000.0
    )
    assert maker.equity_trade_cost(50_000.0, "buy")["brokerage"] == pytest.approx(
        cap * 50_000.0 * 0.008 / 0.0176
    )


@pytest.mark.unit
def test_the_documented_50000_buy(archetypes):
    """The figures the factory's docstring quotes."""
    on = dt.date(2022, 8, 12)
    assert FeeEngine(on=on).equity_trade_cost(50_000.0, "buy").total == pytest.approx(1_060.0)
    assert participant_fee_engine(on, archetypes["retail"]).equity_trade_cost(
        50_000.0, "buy"
    ).total == pytest.approx(1_060.0)
    assert participant_fee_engine(on, archetypes["market_maker"]).equity_trade_cost(
        50_000.0, "buy"
    ).total == pytest.approx(580.0)


# ------------------------------------------------------------- era correctness


@pytest.mark.unit
@pytest.mark.parametrize(
    "on,expected_line",
    [
        (dt.date(1990, 6, 1), "stamp_duty"),
        (dt.date(1990, 6, 1), "physical_settlement_cost"),
        (dt.date(2003, 6, 1), "physical_settlement_cost"),
    ],
)
def test_era_specific_statutory_lines_appear(on, expected_line):
    """Lines that only some eras charge."""
    breakdown = FeeEngine(on=on).equity_trade_cost(50_000.0, "buy")
    assert expected_line in breakdown


@pytest.mark.unit
def test_modern_era_has_neither_stamp_duty_nor_physical_settlement():
    breakdown = FeeEngine(on=dt.date(2022, 8, 12)).equity_trade_cost(50_000.0, "buy")
    assert "stamp_duty" not in breakdown
    assert "physical_settlement_cost" not in breakdown


@pytest.mark.unit
def test_brokerage_is_degressive_across_the_sourced_threshold():
    """The large-trade tier is cheaper per unit: from 2016, 1.76 % up to
    100,000 FMU and at most 1.36 % above."""
    engine = FeeEngine(on=dt.date(2022, 8, 12))
    small = engine.equity_trade_cost(50_000.0, "buy")["brokerage"] / 50_000.0
    large = engine.equity_trade_cost(5_000_000.0, "buy")["brokerage"] / 5_000_000.0
    assert large < small, "the large-trade tier must be cheaper per unit"


# -------------------------------------------------------- minimum commission


@pytest.mark.unit
def test_minimum_commission_defaults_to_no_change():
    a = FeeEngine(on=dt.date(2022, 8, 12)).equity_trade_cost(50_000.0, "buy")
    b = FeeEngine(
        on=dt.date(2022, 8, 12), minimum_commission=0.0
    ).equity_trade_cost(50_000.0, "buy")
    assert a == b


@pytest.mark.unit
@pytest.mark.parametrize("on", [dt.date(2021, 6, 1), dt.date(2022, 8, 12)])
def test_minimum_commission_floors_brokerage_not_the_statutory_lines(on):
    """A floor on the grand total would silently inflate statutory levies. The
    floor covers brokerage and its VAT (charged on the first date, not the
    second)."""
    bare = FeeEngine(on=on).equity_trade_cost(20_000.0, "buy")
    floored = FeeEngine(on=on, minimum_commission=5_000.0).equity_trade_cost(
        20_000.0, "buy"
    )

    for line in ("cmr_investor_fee", "fme_fee", "cdr_fee"):
        assert floored[line] == pytest.approx(bare[line]), (
            f"{line} moved; the floor must not touch statutory levies"
        )
    charge = floored["brokerage"] + floored.get("vat_on_brokerage", 0.0)
    assert charge + floored["minimum_commission_topup"] == pytest.approx(5_000.0)


@pytest.mark.unit
def test_total_stays_authoritative_under_the_floor():
    """The total includes the top-up, and equals the sum of the components."""
    breakdown = FeeEngine(
        on=dt.date(2022, 8, 12), minimum_commission=5_000.0
    ).equity_trade_cost(20_000.0, "buy")
    assert "minimum_commission_topup" in breakdown
    assert breakdown.total == pytest.approx(sum(breakdown.values()))


# ------------------------------------------------- the schedule's own cliffs


@pytest.mark.unit
def test_the_odd_lot_schedule_is_non_monotonic_and_that_is_faithful():
    """Pinned so the schedule's own cliff is visible and not smoothed blindly.

    An odd lot (fewer shares than one board lot) worth up to 3,000 FMU pays the
    fixed odd-lot commission of 100 FMU; above 3,000 it pays the odd-lot rate.
    So 30 shares at 100 FMU pay more than 31 shares at 100 FMU. The schedule
    states it this way (the sources document quotes it); a change to marginal
    tiering needs a source.
    """
    engine = FeeEngine(on=dt.date(2022, 8, 12))
    at_threshold = engine.equity_trade_cost(3_000.0, "buy", quantity=30)
    above = engine.equity_trade_cost(3_100.0, "buy", quantity=31)
    assert at_threshold.info["tier"] == "odd_lots"
    assert at_threshold["brokerage"] == 100.0
    assert at_threshold.total == pytest.approx(112.20)
    assert above.total == pytest.approx(67.10)


@pytest.mark.unit
def test_a_board_lot_trade_pays_the_percentage_at_any_value():
    """The odd-lot commission is for odd lots only. A board-lot trade worth
    2,000 FMU pays the small-trade rate, and a trade priced without its
    quantity is priced as a board-lot trade."""
    engine = FeeEngine(on=dt.date(2024, 6, 3))
    board_lot = engine.equity_trade_cost(2_000.0, "buy", quantity=100)
    assert board_lot.info["tier"] == "small_trades"
    assert board_lot["brokerage"] == pytest.approx(0.0176 * 2_000.0)
    assert engine.equity_trade_cost(2_000.0, "buy").total == board_lot.total
    odd_lot = engine.equity_trade_cost(2_000.0, "buy", quantity=50)
    assert odd_lot.info["tier"] == "odd_lots" and odd_lot["brokerage"] == 100.0


@pytest.mark.unit
@pytest.mark.parametrize(
    "on, brokerage",
    [
        (dt.date(2003, 6, 2), 100.0),  # every statutory schedule from 19 July 2002
        (dt.date(2010, 6, 1), 100.0),
        (dt.date(2024, 6, 3), 100.0),
        (dt.date(2025, 9, 1), 0.0176 * 2_000.0),  # one-share board lot: no odd lots
    ],
)
def test_the_odd_lot_commission_follows_the_era(on, brokerage):
    """50 shares worth 2,000 FMU: an odd lot while the board lot is 100 shares,
    a whole-lot trade once the board lot is one share."""
    charged = FeeEngine(on=on).equity_trade_cost(2_000.0, "buy", quantity=50)
    assert charged["brokerage"] == pytest.approx(brokerage)


@pytest.mark.unit
@pytest.mark.parametrize(
    "on, value, odd_rate, board_rate",
    [
        # 1.8 % for odd lots against 1.78 % for board lots
        (dt.date(2010, 6, 1), 5_000.0, 0.018, 0.0178),
        # 1.76 % on an odd lot of any value, against 1.36 % on a large board lot
        (dt.date(2022, 8, 12), 200_000.0, 0.0176, 0.0136),
    ],
)
def test_an_odd_lot_above_the_threshold_pays_the_odd_lot_rate(
    on, value, odd_rate, board_rate
):
    engine = FeeEngine(on=on)
    odd = engine.equity_trade_cost(value, "sell", quantity=50)
    board = engine.equity_trade_cost(value, "sell", quantity=100)
    assert odd.info["tier"] == "odd_lots"
    assert odd["brokerage"] == pytest.approx(odd_rate * value)
    assert board["brokerage"] == pytest.approx(board_rate * value)
