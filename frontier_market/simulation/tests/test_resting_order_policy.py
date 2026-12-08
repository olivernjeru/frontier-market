"""The resting-order limit-price policy.

Why this exists
---------------
Every built-in directional behavior quotes at the tape price. The loop rests an
order only when it is non-marketable (buy below / sell above the current
price), so with ``enable_resting_orders`` alone nothing a directional seat
sends qualifies: no ``ORDER_ACCEPTED`` events and a run fingerprint identical
to the flag being off. Only ``market_maker`` (2014+) rests, being the only
archetype that quotes away from the mid.
``test_no_inert_flags`` therefore counts orders submitted, not the existence of
a ledger object.

Two properties are pinned here
------------------------------
1. ``passive_limit_bps`` gives directional behaviors a way to be
   non-marketable (``TestPassiveLimitPolicy``).
2. A resting order fills at the open, not its limit, on a session that
   gapped through it (``TestGapAwareRestingFills``); see the class docstring
   for why filling at the limit would penalize the resting side.
"""

from __future__ import annotations

from collections import Counter
from datetime import date

import pytest

from frontier_market.core.orderbook.order import OrderSide, OrderType
from frontier_market.participants.substrate.order_intent import OrderIntent
from frontier_market.simulation.loop import (
    MarketSimulation,
    _resting_fill_price,
)
from frontier_market.simulation.scenario import build_scenario
from frontier_market.simulation.tape import PriceTape

from .test_run_fingerprint import run_fp

_BASE = dict(seed=5, n_days=120, n_securities=30, start_date=date(2024, 1, 2))


def _counts(sc) -> Counter:
    return Counter(e.event_type.name for e in sc.simulation.event_log.events())


def _resting_fills(sc) -> list:
    """Fills that came from the ledger -- they carry an ``order_id``."""
    return [
        e for e in sc.simulation.event_log.events()
        if e.event_type.name == "TRADE_EXECUTED" and "order_id" in e.payload
    ]


# =============================================================================
# The measurement that motivated the work
# =============================================================================


@pytest.mark.slow
class TestTheFlagAloneRestsNothing:
    """Pins the state of the world this change starts from.

    Not a bug report about today's code -- it is still true, and correctly so:
    a behavior that wants to trade at the touch should not be forced to rest.
    Pinned because the moment it becomes false, ``passive_limit_bps`` has
    started binding somewhere it was not asked to.
    """

    def test_directional_roster_rests_nothing_and_moves_no_number(self):
        off = build_scenario(**_BASE)
        fp_off = run_fp(off.simulation, off.simulation.run())

        on = build_scenario(**_BASE, enable_resting_orders=True)
        fp_on = run_fp(on.simulation, on.simulation.run())

        assert _counts(on)["ORDER_ACCEPTED"] == 0
        assert fp_on == fp_off, (
            "enable_resting_orders alone must stay behavior-neutral for a "
            "roster with no liquidity provider seated"
        )

    def test_a_liquidity_provider_does_rest(self):
        """The other half: the market maker quotes away from the mid, so its
        orders rest heavily."""
        sc = build_scenario(
            **_BASE, enable_resting_orders=True, with_market_makers=2,
        )
        sc.simulation.run()
        assert _counts(sc)["ORDER_ACCEPTED"] > 1000


# =============================================================================
# The passive limit policy
# =============================================================================


@pytest.mark.slow
class TestPassiveLimitPolicy:
    """``passive_limit_bps`` makes directional orders rest."""

    def test_none_is_byte_identical(self):
        """The default-safety control."""
        a = build_scenario(**_BASE, enable_resting_orders=True)
        fa = run_fp(a.simulation, a.simulation.run())
        b = build_scenario(
            **_BASE, enable_resting_orders=True, passive_limit_bps=None,
        )
        fb = run_fp(b.simulation, b.simulation.run())
        assert fa == fb

    def test_orders_rest_and_fill(self):
        """At 25 bps orders both rest and fill.

        Both halves matter. Orders that rest but never fill would be a policy
        that silently mutes the roster -- the freeze-out failure in a new
        costume.
        """
        sc = build_scenario(
            **_BASE, enable_resting_orders=True, passive_limit_bps=25,
        )
        sc.simulation.run()
        counts = _counts(sc)
        assert counts["ORDER_ACCEPTED"] > 500
        fills = _resting_fills(sc)
        assert len(fills) > 500
        assert len(fills) / counts["ORDER_ACCEPTED"] > 0.5

    @pytest.mark.parametrize("bps", [10, 50, 250])
    def test_a_wider_offset_rests_more_and_fills_less(self, bps):
        """The economics must be monotone, or the knob is not modeling
        anything: quoting further from the touch means more orders resting and
        a lower share of them filling.

        Measured fill rates: 10 bps 81.0 %, 25 bps 79.3 %, 50 bps 75.1 %,
        100 bps 69.3 %, 250 bps 46.2 %.
        """
        sc = build_scenario(
            **_BASE, enable_resting_orders=True, passive_limit_bps=bps,
        )
        sc.simulation.run()
        counts = _counts(sc)
        rate = len(_resting_fills(sc)) / counts["ORDER_ACCEPTED"]
        assert counts["ORDER_ACCEPTED"] > 0
        if bps == 10:
            assert rate > 0.75
        elif bps == 250:
            assert rate < 0.60, "a 250bp offset must miss a large share of fills"

    def test_it_requires_the_ledger_and_says_so(self):
        """Silently doing nothing is the failure this guards against.

        A non-marketable limit with no ledger has nowhere to rest, so it would
        simply never trade -- a knob that mutes the roster while appearing to
        configure it.
        """
        tape = PriceTape(
            dates=[date(2024, 1, 2)], closes={"AAA": [100.0]},
            volumes={"AAA": [1e6]},
        )
        with pytest.raises(ValueError, match="enable_resting_orders"):
            MarketSimulation(
                tape, [], seed=1, enable_resting_orders=False,
                passive_limit_bps=25,
            )

    def test_a_non_positive_offset_is_rejected(self):
        tape = PriceTape(
            dates=[date(2024, 1, 2)], closes={"AAA": [100.0]},
            volumes={"AAA": [1e6]},
        )
        with pytest.raises(ValueError, match="passive_limit_bps must be > 0"):
            MarketSimulation(
                tape, [], seed=1, enable_resting_orders=True,
                passive_limit_bps=0,
            )


@pytest.mark.unit
class TestFullExitsStayMarketable:
    """A policy knob may delay or shrink exposure. It may not lock the door.

    Same principle as the odd-lot liquidation carve-out and the buys-only event
    damper, both in ``_shape_order`` already: a seat trying to leave a position
    entirely must not be made to queue for it.
    """

    @staticmethod
    def _seat(holdings):
        from frontier_market.participants.registry import (
            ParticipantRegistry,
        )
        p = ParticipantRegistry().build_participant("retail_x", "retail")
        p.account.holdings.update(holdings)
        return p

    @staticmethod
    def _view(**kw):
        from frontier_market.participants.behaviors import MarketView
        from frontier_market.core.regulatory.era_profile import (
            get_era_profile,
        )
        return MarketView(
            prices={"AAA": 100.0}, tickers=["AAA"],
            era_profile=get_era_profile(date(2024, 6, 19)), **kw,
        )

    def test_a_full_exit_keeps_the_tape_price(self):
        seat = self._seat({"AAA": 500})
        view = self._view(passive_limit_bps=100)
        intent = OrderIntent(
            ticker="AAA", side=OrderSide.SELL, quantity=500, price=100.0,
        )
        shaped, reason = seat._shape_order(intent, view)
        assert shaped is not None, reason
        assert shaped.price == pytest.approx(100.0), (
            "a full exit was re-priced away from the touch and would have to "
            "queue to leave"
        )

    def test_over_selling_the_holding_also_counts_as_an_exit(self):
        seat = self._seat({"AAA": 400})
        view = self._view(passive_limit_bps=100)
        intent = OrderIntent(
            ticker="AAA", side=OrderSide.SELL, quantity=500, price=100.0,
        )
        shaped, _ = seat._shape_order(intent, view)
        assert shaped.price == pytest.approx(100.0)

    def test_a_partial_trim_is_made_passive(self):
        """The seat is not trying to leave, so the policy applies."""
        seat = self._seat({"AAA": 1000})
        view = self._view(passive_limit_bps=100)
        intent = OrderIntent(
            ticker="AAA", side=OrderSide.SELL, quantity=300, price=100.0,
        )
        shaped, _ = seat._shape_order(intent, view)
        assert shaped.price == pytest.approx(101.0)

    def test_a_buy_is_priced_below_the_touch(self):
        seat = self._seat({})
        view = self._view(passive_limit_bps=100)
        intent = OrderIntent(
            ticker="AAA", side=OrderSide.BUY, quantity=300, price=100.0,
        )
        shaped, _ = seat._shape_order(intent, view)
        assert shaped.price == pytest.approx(99.0)
        assert shaped.order_type == OrderType.LIMIT

    def test_an_already_passive_quote_is_left_alone(self):
        """A behavior that quotes away from the touch knows something the
        policy does not.

        Re-pricing every intent would rewrite a market maker's
        inventory-skewed bid of 97.00 against a mid of 100.00 to 99.75 at
        25 bp, discarding the entire output of ``compute_quote`` and the
        inventory control that makes the archetype work. The policy's job is
        to make marketable orders passive, not to impose one price on everyone.
        """
        from frontier_market.participants.registry import (
            ParticipantRegistry,
        )
        maker = ParticipantRegistry().build_participant("mm_1", "market_maker")
        view = self._view(passive_limit_bps=25)
        quote = OrderIntent(
            ticker="AAA", side=OrderSide.BUY, quantity=100_000, price=97.0,
        )
        shaped, why = maker._shape_order(quote, view)
        assert shaped is not None, why
        assert shaped.price == pytest.approx(97.0)

    def test_a_per_archetype_value_overrides_the_run_wide_one(self):
        seat = self._seat({})
        seat.archetype.passive_limit_bps = 100.0
        shaped, _ = seat._shape_order(
            OrderIntent(ticker="AAA", side=OrderSide.BUY, quantity=300, price=100.0),
            self._view(passive_limit_bps=25),
        )
        assert shaped.price == pytest.approx(99.0), "the archetype value lost"

    def test_a_declared_zero_means_always_take_liquidity(self):
        """0.0 must be distinguishable from "no opinion".

        A falsy-or here would silently discard an intended zero.
        """
        seat = self._seat({})
        seat.archetype.passive_limit_bps = 0.0
        shaped, _ = seat._shape_order(
            OrderIntent(ticker="AAA", side=OrderSide.BUY, quantity=300, price=100.0),
            self._view(passive_limit_bps=25),
        )
        assert shaped.price == pytest.approx(100.0)

    def test_the_run_wide_knob_is_the_master_switch(self):
        """An archetype value alone must not enable passive quoting.

        Otherwise declaring one in YAML would move every default run and would
        bypass the ``enable_resting_orders`` requirement, which is validated
        against the run-wide setting rather than the archetype's.
        """
        seat = self._seat({})
        seat.archetype.passive_limit_bps = 100.0
        shaped, _ = seat._shape_order(
            OrderIntent(ticker="AAA", side=OrderSide.BUY, quantity=300, price=100.0),
            self._view(),
        )
        assert shaped.price == pytest.approx(100.0)

    def test_it_is_a_no_op_when_unset(self):
        seat = self._seat({})
        intent = OrderIntent(
            ticker="AAA", side=OrderSide.BUY, quantity=300, price=100.0,
        )
        shaped, _ = seat._shape_order(intent, self._view())
        assert shaped.price == pytest.approx(100.0)


# =============================================================================
# Gap-aware fills
# =============================================================================


@pytest.mark.unit
class TestGapAwareRestingFills:
    """A resting order cannot execute at a price the market never printed.

    Filling at the limit through a gap would penalize the resting party, on both
    sides:

    * buy limit 95, session opens 88 -> it fills at 88, not 95, seven points
      better than the limit;
    * sell limit 105, session opens 112 -> it fills at 112.

    Measured over 120 bars / 30 names / 2 makers (``_BASE``): 826 of 2,946
    resting fills (28.0 %) were priced through a gap. (The gap-related backtest
    bias -- claiming fills the market never offered -- lives in the crossing
    test: a buy needs ``low <= limit``.)
    """

    @staticmethod
    def _intent(side, price):
        return OrderIntent(ticker="AAA", side=side, quantity=100, price=price)

    def test_a_buy_gapping_down_fills_at_the_open(self):
        assert _resting_fill_price(
            self._intent(OrderSide.BUY, 95.0), 88.0
        ) == pytest.approx(88.0)

    def test_a_sell_gapping_up_fills_at_the_open(self):
        assert _resting_fill_price(
            self._intent(OrderSide.SELL, 105.0), 112.0
        ) == pytest.approx(112.0)

    def test_without_a_gap_the_limit_stands(self):
        # Buy at 95, opened at 96 and traded down through the limit later.
        assert _resting_fill_price(
            self._intent(OrderSide.BUY, 95.0), 96.0
        ) == pytest.approx(95.0)
        assert _resting_fill_price(
            self._intent(OrderSide.SELL, 105.0), 101.0
        ) == pytest.approx(105.0)

    def test_no_open_means_the_limit_exactly(self):
        """The default-safety property: every hand-built tape lacks ``opens``
        and is therefore bit-identical across this change."""
        assert _resting_fill_price(
            self._intent(OrderSide.BUY, 95.0), None
        ) == pytest.approx(95.0)

    @pytest.mark.parametrize("open_px", [1.0, 50.0, 94.999, 95.0, 95.001, 200.0])
    def test_a_fill_is_never_worse_than_the_limit(self, open_px):
        """The defining property of a limit order, asserted over a sweep rather
        than at the two hand-picked points above."""
        buy = _resting_fill_price(self._intent(OrderSide.BUY, 95.0), open_px)
        sell = _resting_fill_price(self._intent(OrderSide.SELL, 95.0), open_px)
        assert buy <= 95.0 + 1e-9
        assert sell >= 95.0 - 1e-9

    def test_a_nonsense_open_is_ignored(self):
        assert _resting_fill_price(
            self._intent(OrderSide.BUY, 95.0), 0.0
        ) == pytest.approx(95.0)


@pytest.mark.slow
class TestLiquidityProvidersQuotePassively:
    """The liquidity-provider archetype quotes away from the mid.

    The formal market maker's inventory-skewed quotes mostly rest; only an
    inventory extreme makes a side marketable.
    """

    @staticmethod
    def _leg_census(scenario_kwargs, archetypes):
        from frontier_market.participants.participant import Participant

        census = Counter()
        original = Participant.act

        def patched(self, view, *a, **kw):
            out = original(self, view, *a, **kw)
            if self.archetype.name in archetypes:
                for it in out:
                    price = getattr(it, "price", None)
                    if price is None:
                        continue
                    px = view.prices.get(it.ticker, 0.0)
                    if px <= 0:
                        continue
                    passive = (
                        (it.is_buy and price < px)
                        or ((not it.is_buy) and price > px)
                    )
                    census["passive" if passive else "marketable"] += 1
            return out

        Participant.act = patched
        try:
            sc = build_scenario(**scenario_kwargs)
            sc.simulation.run()
        finally:
            Participant.act = original
        return census

    def test_the_market_maker_mostly_rests(self):
        census = self._leg_census(
            dict(**_BASE, enable_resting_orders=True, with_market_makers=2),
            {"market_maker"},
        )
        total = census["passive"] + census["marketable"]
        assert total > 1000
        assert census["passive"] / total > 0.60


@pytest.mark.slow
class TestGapFillsReachTheRun:
    """The unit above proves the arithmetic; this proves it is wired.

    A helper that is correct and uncalled is the defect this repository keeps
    finding, so the end-to-end assertion is the one that matters.
    """

    def test_the_tape_carries_opens(self):
        sc = build_scenario(**_BASE)
        assert sc.tape.opens, "PriceTape.opens was dropped by from_synthetic_market"
        assert len(sc.tape.opens[sc.tape.tickers[0]]) == len(sc.tape)

    def test_some_fills_are_priced_off_the_open(self):
        """Measured 28.0 % of resting fills. Asserted loosely (>1 %) so the
        test tracks the mechanism, not one seed's exact tape.
        """
        sc = build_scenario(
            **_BASE, enable_resting_orders=True, with_market_makers=2,
        )
        sc.simulation.run()
        fills = _resting_fills(sc)
        assert fills
        gapped = [
            e for e in fills
            if abs(e.payload["price"] - e.payload["limit_price"]) > 1e-9
        ]
        assert len(gapped) / len(fills) > 0.01, (
            "no resting fill was priced off the session open -- the gap-aware "
            "path is not reached from the run"
        )

    def test_the_event_log_reports_the_price_paid(self):
        """The event log carries the price paid, with the limit beside it, so
        an event-log consumer sees a fill priced through a gap."""
        sc = build_scenario(
            **_BASE, enable_resting_orders=True, with_market_makers=2,
        )
        sc.simulation.run()
        for e in _resting_fills(sc):
            assert "limit_price" in e.payload
            if e.payload["side"] == "buy":
                assert e.payload["price"] <= e.payload["limit_price"] + 1e-9
            else:
                assert e.payload["price"] >= e.payload["limit_price"] - 1e-9
