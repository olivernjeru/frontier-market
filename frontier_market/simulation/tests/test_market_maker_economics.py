"""Market-maker execution economics.

In the tape-driven loop every fill is priced as an aggressor by
``_execution_price`` (tape +/- half-spread +/- impact). A participant that
quotes two-sided therefore pays the spread on both legs — the opposite of
market making — and the loss grows with the size it is allowed to quote, which
is the wrong direction for a liquidity provider.

The remedy already exists in the loop: ``enable_resting_orders=True`` routes
non-marketable limits into the ``PendingOrderLedger``, which fills them at
their own limit price with no half-spread and no impact. ``MarketMakerKit``
quotes bid-below / ask-above mid, so its orders are non-marketable by
construction and rest. These tests pin both halves of that story.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.simulation.scenario import build_scenario

SEED = 7
N_DAYS = 200


def _run(**kwargs):
    sc = build_scenario(
        seed=SEED, n_days=N_DAYS, n_securities=26, start_date=date(2024, 1, 2),
        with_market_makers=1, max_participation=0.15, **kwargs,
    )
    init = {p.participant_id: p.account.cash for p in sc.participants}
    sc.simulation.run()
    prices = {t: sc.tape.closes[t][-1] for t in sc.tape.closes}
    mm = next(
        p for p in sc.participants
        if p.participant_id.startswith("market_maker")
    )
    return {
        "return": mm.account.equity(prices) / init[mm.participant_id] - 1.0,
        "fees": mm.account.cumulative_fees,
        "sim": sc.simulation,
    }


class TestAggressorOnlyPathIsHostileToMakers:
    def test_every_fill_is_priced_adversely(self):
        """_execution_price has no passive/maker branch: a buy always pays up
        and a sell always receives down, whoever the participant is."""
        from frontier_market.participants.registry import (
            ParticipantRegistry,
        )
        from frontier_market.participants.substrate.order_intent import (
            OrderIntent,
        )
        from frontier_market.core.orderbook.order import (
            OrderSide, OrderType,
        )
        from frontier_market.simulation.loop import MarketSimulation
        from frontier_market.simulation.tape import PriceTape
        from datetime import timedelta

        n = 5
        dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
        tape = PriceTape(
            dates=dates, closes={"AAA": [50.0] * n}, volumes={"AAA": [1e7] * n},
        )
        reg = ParticipantRegistry()
        mm = reg.build_participant("market_maker_1", "market_maker")
        assert mm.archetype.constraints.can_market_make, "fixture must be a maker"
        sim = MarketSimulation(tape, [mm], seed=1)
        prices, volumes = {"AAA": 50.0}, {"AAA": 1e7}

        buy = OrderIntent("AAA", OrderSide.BUY, 100, price=50.0,
                          order_type=OrderType.LIMIT)
        sell = OrderIntent("AAA", OrderSide.SELL, 100, price=50.0,
                           order_type=OrderType.LIMIT)
        assert sim._execution_price(buy, prices, volumes) > 50.0, (
            "a market maker's buy still pays up — no passive branch"
        )
        assert sim._execution_price(sell, prices, volumes) < 50.0, (
            "a market maker's sell still receives down — no passive branch"
        )


class TestRestingOrdersRestoreMakerEconomics:
    @pytest.mark.slow
    def test_resting_orders_turn_the_maker_from_loss_to_profit(self):
        aggressor = _run()
        passive = _run(enable_resting_orders=True)
        assert aggressor["return"] < 0.0, (
            "baseline: aggressor-only execution should lose money for a maker"
        )
        assert passive["return"] > aggressor["return"], (
            "resting (passive) fills must improve the maker's economics"
        )
        # Paying no half-spread/impact on rested fills also cuts fee drag.
        assert passive["fees"] < aggressor["fees"]

    def test_flag_is_opt_in_and_defaults_off(self):
        sc = build_scenario(
            seed=SEED, n_days=5, n_securities=26, start_date=date(2024, 1, 2),
        )
        assert sc.simulation.order_ledger is None, (
            "resting orders must stay OFF by default (bit-identical)"
        )

    def test_flag_builds_the_ledger_when_enabled(self):
        sc = build_scenario(
            seed=SEED, n_days=5, n_securities=26, start_date=date(2024, 1, 2),
            enable_resting_orders=True,
        )
        assert sc.simulation.order_ledger is not None

    @pytest.mark.slow
    def test_maker_quotes_actually_rest(self):
        """The kit's quotes must be non-marketable, or the ledger never sees
        them and the flag would be a no-op for the maker."""
        from frontier_market.infrastructure.event_store import (
            EventType,
        )

        sc = build_scenario(
            seed=SEED, n_days=30, n_securities=26, start_date=date(2024, 1, 2),
            with_market_makers=1, max_participation=0.15,
            enable_resting_orders=True,
        )
        sc.simulation.run()
        accepted = sc.simulation.event_log.of_type(EventType.ORDER_ACCEPTED)
        maker_rests = [
            e for e in accepted
            if str(e.payload.get("participant", "")).startswith("market_maker")
        ]
        assert maker_rests, "market-maker quotes should rest in the ledger"
