"""Can each archetype's configuration survive its own fee tier?

Why this exists
---------------
An archetype's ``avg_holding_period_days`` and its ``fee_tier`` are declared in
different blocks of ``config/investor_types_comprehensive.yaml``. Their product
is not a detail -- it is the fraction of capital the configuration spends every
year before any price, signal or execution model gets a say
(``InvestorArchetype.implied_annual_cost_drag``):

    drag = 2 * (brokerage_rate + statutory levies) * (252 / avg_holding_period_days)

At the configured values retail spends 10.5 %/yr (2.10 % a side, 101 days) and
``proprietary_trader`` 29.8 %/yr (21 days); ``market_maker`` at a 1-day horizon
would spend 574.6 %/yr before the spread it earns, which is why it is exempt
below. A configuration that is self-destructive by construction is easy to miss
when the behavior cannot realize the turnover the configuration demands (the ADV
participation caps or resting orders throttle it): a config writing a cheque
its behavior cannot cash is a worse failure than an obvious one, because
nothing reports it.

These tests assert the invariant rather than the numbers, so they keep working
when the taxonomy grows and they fail the moment a new archetype is given a
horizon its fee tier cannot support.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from frontier_market.core.regulatory.era_profile import get_era_profile
from frontier_market.participants.behaviors.base import MarketView, buy, sell
from frontier_market.participants.registry import ParticipantRegistry

#: Ceiling on ``InvestorArchetype.implied_annual_cost_drag``.
#:
#: A declared modeling policy, not a measured constant, and stated as such. A
#: directional strategy's plausible gross alpha is order 5-10 %/yr, so a
#: structural cost drag above ~30 %/yr means the archetype cannot be profitable
#: under any strategy and its configuration is describing something impossible.
#: Raising this is allowed -- with a comment saying what makes the new value
#: defensible.
MAX_DEFENSIBLE_ANNUAL_COST_DRAG = 0.30

#: Archetypes the drag formula does not describe, with the reason each is
#: exempt. Kept as an explicit allow-list so an exemption is a decision someone
#: made rather than a silent gap.
#:
#: Minimal. ``issuer`` (0.06 %/yr) is not listed: its config sits inside the
#: ceiling, so ``test_exemptions_are_still_needed`` would reject it, and
#: exempting it would only hide a future regression.
DRAG_EXEMPT = {
    "market_maker": (
        "earns the spread rather than paying it, so turnover is revenue; "
        "conditional on enable_resting_orders=True, without which the seat "
        "pays as an aggressor on both legs and the drag becomes live "
        "(simulation/README.md, 'Resting orders', gives the measured returns)"
    ),
}


# Class-scoped, one instance per test class, and defined at module level: pytest
# 9.1 deprecates class-scoped fixtures written as instance methods, and pytest 10
# removes them (seen in the release gate).
@pytest.fixture(scope="class")
def registry():
    return ParticipantRegistry()


@pytest.fixture(scope="module")
def archetypes():
    return ParticipantRegistry().archetypes


class TestConfiguredTurnoverIsAffordable:
    def test_no_archetype_spends_its_book_on_commission(self, archetypes):
        """The invariant. Would have caught all three at authoring time."""
        breaches = {
            name: a.implied_annual_cost_drag
            for name, a in archetypes.items()
            if name not in DRAG_EXEMPT
            and a.implied_annual_cost_drag > MAX_DEFENSIBLE_ANNUAL_COST_DRAG
        }
        assert not breaches, (
            "archetypes whose own config consumes more than "
            f"{MAX_DEFENSIBLE_ANNUAL_COST_DRAG:.0%} of capital a year in "
            "commission:\n"
            + "\n".join(
                f"  {n}: {d:.1%}/yr -- either lengthen "
                "avg_holding_period_days or lower the fee tier"
                for n, d in sorted(breaches.items(), key=lambda kv: -kv[1])
            )
        )

    def test_every_exemption_names_a_real_archetype(self, archetypes):
        """A stale exemption would silently excuse a real breach."""
        unknown = set(DRAG_EXEMPT) - set(archetypes)
        assert not unknown, f"DRAG_EXEMPT names archetypes that do not exist: {unknown}"

    @pytest.mark.parametrize("name", sorted(DRAG_EXEMPT))
    def test_exemptions_are_still_needed(self, archetypes, name):
        """An exemption that no longer binds should be deleted, not left to rot.

        If an exempt archetype's config drops under the ceiling on its own, the
        exemption has become dead weight that would hide a future regression.
        """
        drag = archetypes[name].implied_annual_cost_drag
        assert drag > MAX_DEFENSIBLE_ANNUAL_COST_DRAG, (
            f"{name} is exempt but its drag is now {drag:.1%}/yr, inside the "
            "ceiling. Remove it from DRAG_EXEMPT so it is guarded like the rest."
        )


class TestTheCalibratedArchetypes:
    """Pins the calibration to its sources, so a later edit that quietly
    changes it has to argue with the citation."""

    def test_retail_matches_the_barber_odean_active_quintile(self, archetypes):
        """Barber & Odean (2000), J. Finance 55(2): the most active fifth turns
        over 21.49 % a month (Table V, Panel A), "more than 250 percent" a year."""
        retail = archetypes["retail"]
        turns = 252.0 / retail.avg_holding_period_days
        assert turns == pytest.approx(2.5, rel=0.05), (
            f"retail turns over {turns:.2f}x/yr; the sourced anchor is 2.5"
        )
        # The drag follows from FME's schedule at that turnover: two sides at
        # 2.10 % (1.76 % brokerage and 0.34 % levies) times 2.5 round trips.
        assert retail.implied_annual_cost_drag == pytest.approx(0.105, abs=0.002)

    def test_proprietary_trader_sits_inside_the_declared_ceiling(self, archetypes):
        drag = archetypes["proprietary_trader"].implied_annual_cost_drag
        assert drag <= MAX_DEFENSIBLE_ANNUAL_COST_DRAG
        # And is not gratuitously conservative -- it is meant to be the
        # shortest horizon the ceiling permits, i.e. still a fast desk.
        assert drag > 0.15


class TestTheMinimumEconomicTicket:
    def test_no_shipped_archetype_carries_a_minimum_commission(self, archetypes):
        """The statutory schedule sets maximum rates and no minimum for
        secondary trades (the sources document cites it), so
        every shipped threshold is 0.0 and the ticket rule is inactive in
        default runs. Adding a minimum is a sourced decision, not an edit."""
        carrying = {
            name: a.minimum_commission_fmu
            for name, a in archetypes.items()
            if a.minimum_commission_fmu != 0.0 or a.minimum_economic_trade_value != 0.0
        }
        assert not carrying, carrying

    def test_breakeven_is_where_the_two_fee_components_cross(self, archetypes):
        """With a minimum set, the minimum equals the percentage brokerage
        exactly at the threshold, for every archetype's rate."""
        for name, a in archetypes.items():
            floor = replace(a, minimum_commission_fmu=100.0).minimum_economic_trade_value
            assert floor > 0, name
            assert floor * a.brokerage_rate == pytest.approx(100.0, rel=1e-9), (
                f"{name}: breakeven {floor} does not equate the fee components"
            )

    def test_retail_breakeven_with_a_100_fmu_minimum(self, archetypes):
        retail = replace(archetypes["retail"], minimum_commission_fmu=100.0)
        assert retail.minimum_economic_trade_value == pytest.approx(5_681.82, abs=0.01)

    def test_threshold_is_the_configured_brokerage_rate(self, archetypes):
        """The reference rate is the configured brokerage rate, so the threshold
        is ``minimum / brokerage_rate`` exactly. Compared with ``==``, not
        ``approx``: a one-ulp difference could flip a ticket that lands on the
        boundary."""
        for name, a in archetypes.items():
            assert a.minimum_ticket_reference_rate == a.brokerage_rate, name
            if a.brokerage_rate > 0 and a.minimum_commission_fmu > 0:
                assert a.minimum_economic_trade_value == (
                    a.minimum_commission_fmu / a.brokerage_rate
                ), name

    def test_a_rate_cut_does_not_raise_the_threshold(self, archetypes):
        """Measured on the live rate, a brokerage cut to 1.00 % would move
        retail's threshold from 5,682 to 10,000 FMU, refusing orders that had
        just become cheaper."""
        retail = replace(archetypes["retail"], minimum_commission_fmu=100.0)
        cut = replace(retail, brokerage_rate=0.01)
        assert cut.brokerage_rate < retail.brokerage_rate
        assert retail.minimum_economic_trade_value > 0
        assert cut.minimum_economic_trade_value == retail.minimum_economic_trade_value

    def test_an_in_place_rate_change_does_not_move_the_threshold(self, archetypes):
        # A private copy: the registry's archetype is shared by every seat.
        retail = replace(archetypes["retail"], minimum_commission_fmu=100.0)
        before = retail.minimum_economic_trade_value
        assert before > 0
        retail.brokerage_rate = 0.01
        assert retail.minimum_economic_trade_value == before

    def test_the_minimum_commission_stays_live(self, archetypes):
        """Freezing the threshold itself, rather than the reference rate, would
        re-create the defect for a cut to the minimum commission."""
        retail = archetypes["retail"]
        assert replace(
            retail, minimum_commission_fmu=50.0
        ).minimum_economic_trade_value == pytest.approx(2_840.91, abs=0.01)
        assert replace(
            retail, minimum_commission_fmu=200.0
        ).minimum_economic_trade_value == pytest.approx(11_363.64, abs=0.01)


#: A date in the 100-share board-lot era (1954 to 7 August 2025), so every ticket
#: below also passes through the board-lot rule, as a real order would.
_LOT_ERA_DATE = date(2024, 3, 4)
_PRICE = 5.0
#: 100..4,000 shares at 5 FMU: tickets of 500..20,000 FMU in steps of 500,
#: straddling the threshold of every fee variant below.
_GRID = range(100, 4_001, 100)
#: The minimum commission the ticket-rule tests set on retail.
_BASE_MINIMUM = 100.0

_CUTS = {
    "brokerage 1.76 -> 1.00 %": {"brokerage_rate": 0.01},
    "minimum 100 -> 50 FMU": {"minimum_commission_fmu": 50.0},
}
_HIKES = {
    "brokerage 1.76 -> 2.50 %": {"brokerage_rate": 0.025},
    "minimum 100 -> 200 FMU": {"minimum_commission_fmu": 200.0},
}


class TestTheTicketRuleIsMonotoneInFees:
    """A cheaper trade is never refused, and a dearer one is never newly
    admitted.

    Exercised through ``Participant._shape_order``, the one choke point, rather
    than through the property alone: before this class no test asserted on the
    ``below_minimum_ticket`` refusal at all. Fees change through
    ``dataclasses.replace`` on one seat. The registry's archetype is never
    mutated, because every seat in the process shares it.
    """

    @staticmethod
    def _admitted(registry, **change):
        # The rule needs a minimum commission, and no shipped archetype has
        # one, so the base case sets 100 FMU and the changes apply on top.
        seat = registry.build_participant("r1", "retail", capital=1e6)
        params = {"minimum_commission_fmu": _BASE_MINIMUM, **change}
        seat.archetype = replace(registry.archetype("retail"), **params)
        view = MarketView(
            prices={"MZIM": _PRICE},
            tickers=["MZIM"],
            current_date=_LOT_ERA_DATE,
            era_profile=get_era_profile(_LOT_ERA_DATE),
        )
        admitted, reasons = set(), set()
        for qty in _GRID:
            shaped, reason = seat._shape_order(buy("MZIM", qty, _PRICE), view)
            if shaped is None:
                reasons.add(reason)
            else:
                admitted.add(qty)
        # Only the rule under test may refuse: the grid is whole lots, and the
        # view carries no news, no calendar and no participation cap.
        assert reasons <= {"below_minimum_ticket"}, reasons
        return frozenset(admitted)

    def test_the_grid_straddles_the_configured_threshold(self, registry):
        """Guards against a vacuous pass: some tickets refused, some admitted."""
        base = self._admitted(registry)
        assert base and base != frozenset(_GRID)
        assert min(base) * _PRICE == 6_000, "first whole lot at or above 5,682"

    @pytest.mark.parametrize("change", list(_CUTS.values()), ids=list(_CUTS))
    def test_a_cut_never_refuses_an_admitted_order(self, registry, change):
        assert self._admitted(registry, **change) >= self._admitted(registry)

    @pytest.mark.parametrize("change", list(_HIKES.values()), ids=list(_HIKES))
    def test_a_hike_never_admits_a_refused_order(self, registry, change):
        assert self._admitted(registry, **change) <= self._admitted(registry)

    def test_a_rate_cut_admits_exactly_the_configured_set(self, registry):
        """The threshold does not read the live rate, so a rate cut leaves
        the admitted set as configured; only the fee charged falls."""
        base = self._admitted(registry)
        assert self._admitted(registry, brokerage_rate=0.01) == base

    def test_the_minimum_commission_still_moves_it(self, registry):
        base = self._admitted(registry)
        assert self._admitted(registry, minimum_commission_fmu=50.0) > base
        assert self._admitted(registry, minimum_commission_fmu=200.0) < base


class TestTheFloorUnderTheLiquidityCap:
    """Where the participation cap allows less than the minimum economic
    ticket, the ticket rule falls to the minimum commission, not to zero: an
    order worth less than the minimum commission would open a position whose
    sale ``Account.apply_sell`` refuses, because the fee exceeds the proceeds.

    A proprietary seat with a 3,000 FMU minimum, so its full threshold is
    3,000 / 0.009 = 333,333 FMU; the name trades at 5 FMU under a 10 % cap.
    """

    _MINIMUM = 3_000.0

    def _seat(self, registry, held=0):
        seat = registry.build_participant("p1", "proprietary_trader", capital=1e9)
        seat.archetype = replace(
            registry.archetype("proprietary_trader"),
            minimum_commission_fmu=self._MINIMUM,
        )
        if held:
            seat.account.holdings["MZIM"] = float(held)
            seat.account.settled_holdings["MZIM"] = float(held)
        return seat

    @staticmethod
    def _view(shares_traded):
        # No volume history, so the tradable value is today's: shares x 5 FMU.
        return MarketView(
            prices={"MZIM": _PRICE},
            tickers=["MZIM"],
            volumes={"MZIM": shares_traded},
            current_date=_LOT_ERA_DATE,
            era_profile=get_era_profile(_LOT_ERA_DATE),
            max_participation=0.10,
        )

    def test_the_floor_falls_to_the_minimum_commission_where_the_cap_binds(self, registry):
        seat = self._seat(registry)
        floor = seat.archetype.minimum_economic_trade_value
        view = self._view(200_000)  # the cap allows 100,000 FMU, below the floor
        assert 0.10 * view.tradable_value("MZIM") < floor
        shaped, reason = seat._shape_order(buy("MZIM", 500, _PRICE), view)
        assert shaped is None and reason == "below_minimum_ticket"  # 2,500 FMU
        for qty in (600, 20_000):  # 3,000 FMU (the minimum) and 100,000 (the cap)
            shaped, reason = seat._shape_order(buy("MZIM", qty, _PRICE), view)
            assert shaped is not None and shaped.quantity == qty, (qty, reason)

    def test_the_full_floor_applies_where_the_cap_does_not_bind(self, registry):
        seat = self._seat(registry)
        view = self._view(1_000_000)  # the cap allows 500,000 FMU, above the floor
        shaped, reason = seat._shape_order(buy("MZIM", 20_000, _PRICE), view)
        assert shaped is None and reason == "below_minimum_ticket"  # 100,000 FMU
        shaped, _ = seat._shape_order(buy("MZIM", 70_000, _PRICE), view)
        assert shaped is not None  # 350,000 FMU

    def test_a_full_exit_below_the_minimum_commission_is_still_placed(self, registry):
        """The odd-lot liquidation carve-out runs first: a seat may always
        offer its whole holding, whatever it is worth."""
        seat = self._seat(registry, held=500)
        shaped, reason = seat._shape_order(sell("MZIM", 500, _PRICE), self._view(200_000))
        assert shaped is not None and shaped.quantity == 500, reason
