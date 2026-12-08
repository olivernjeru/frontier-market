"""Tests of the resting-order ledger in the tape-driven loop, and of the
opt-in endogenous price-impact overlay."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import replace as dc_replace
from datetime import date, timedelta
from typing import List

import pytest

from frontier_market.infrastructure.event_store import EventType
from frontier_market.core.orderbook.order import OrderSide, OrderStatus
from frontier_market.frictions.maker_taker import MAKER
from frontier_market.participants.behaviors import build_behavior
from frontier_market.participants.behaviors.base import buy, sell
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.participants.substrate.constraints import ConstraintSet
from frontier_market.participants.substrate.order_intent import (
    OrderAction,
    OrderIntent,
)
from frontier_market.simulation.scenario import build_scenario
from frontier_market.synthetic.fx import FXSnapshot
from frontier_market.simulation.backtest import (
    run_backtest,
    run_counterfactual_backtest,
)
from frontier_market.simulation.loop import (
    EndogenousImpactConfig,
    MarketSimulation,
)
from frontier_market.simulation.replay import counterfactual
from frontier_market.simulation.snapshot import restore, snapshot
from frontier_market.simulation.tape import PriceTape

T = "MZIM"
N = 15
DATES = [date(2024, 3, 4) + timedelta(days=i) for i in range(N)]


@pytest.fixture(scope="module")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


def _down_tape(with_range: bool = True) -> PriceTape:
    closes = {T: [100.0 - 0.5 * i for i in range(N)]}
    kw = {}
    if with_range:
        kw = {
            "highs": {T: [c + 1.0 for c in closes[T]]},
            "lows": {T: [c - 1.0 for c in closes[T]]},
        }
    return PriceTape(dates=list(DATES), closes=closes, volumes={T: [1e7] * N}, **kw)


class _OneRestingBuy:
    """Places one resting buy (limit below market) on the first day."""

    name = "one_resting_buy"

    def __init__(self, limit: float = 95.0, qty: int = 100):
        self.limit, self.qty, self.placed = limit, qty, False

    def decide(self, archetype, account, portfolio, view):
        if not self.placed:
            self.placed = True
            return [buy(T, self.qty, self.limit)]
        return []


def _one(registry, behavior, capital=1e7, archetype="institutional", pid="r1"):
    return [registry.build_participant(pid, archetype, capital=capital, behavior=behavior)]


class TestRestingOrders:
    def test_flag_off_keeps_instant_fill(self, registry):
        sim = MarketSimulation(_down_tape(), _one(registry, _OneRestingBuy()), seed=1)
        sim.step()
        # Legacy: even a below-market limit fills instantly (tape-driven).
        assert sim.participants[0].account.holdings.get(T, 0) == 100

    def test_builtin_behaviors_unchanged_by_flag(self, registry):
        # Built-ins quote AT the tape price -> marketable -> identical path.
        def factory(flag):
            sim = MarketSimulation(
                _down_tape(),
                _one(registry, build_behavior("buy_hold")),
                seed=1, enable_resting_orders=flag,
            )
            sim.run()
            return sim.participants[0].account.snapshot()
        assert factory(False) == factory(True)

    def test_resting_fill_at_limit_when_low_crosses(self, registry):
        sim = MarketSimulation(
            _down_tape(), _one(registry, _OneRestingBuy(limit=95.0)),
            seed=1, enable_resting_orders=True, order_tif_days=20,
        )
        # Low = close - 1 crosses 95.0 when close <= 96.0, i.e. index 8.
        for _ in range(8):
            sim.step()
        assert sim.participants[0].account.holdings.get(T, 0) == 0
        assert len(sim.open_orders("r1")) == 1
        sim.step()  # index 8
        acct = sim.participants[0].account
        assert acct.holdings.get(T, 0) == 100
        fill = sim.event_log.fills[0].payload
        assert fill["price"] == 95.0          # AT the limit, no frictions
        assert "order_id" in fill
        assert sim.open_orders("r1") == []

    def test_close_only_fallback(self, registry):
        sim = MarketSimulation(
            _down_tape(with_range=False), _one(registry, _OneRestingBuy(limit=95.0)),
            seed=1, enable_resting_orders=True, order_tif_days=20,
        )
        sim.run()
        # Close crosses 95.0 at index 10 (close=95.0): conservative fill.
        assert sim.participants[0].account.holdings.get(T, 0) == 100
        assert sim.event_log.fills[0].payload["date"] == DATES[10].isoformat()

    def test_expiry(self, registry):
        sim = MarketSimulation(
            _down_tape(), _one(registry, _OneRestingBuy(limit=90.0)),
            seed=1, enable_resting_orders=True, order_tif_days=3,
        )
        sim.run()
        assert sim.participants[0].account.holdings.get(T, 0) == 0
        expired = sim.event_log.of_type(EventType.ORDER_EXPIRED)
        assert len(expired) == 1

    def test_cancel_and_amend_apis(self, registry):
        sim = MarketSimulation(
            _down_tape(), _one(registry, _OneRestingBuy(limit=90.0)),
            seed=1, enable_resting_orders=True, order_tif_days=20,
        )
        sim.step()
        oid = sim.open_orders("r1")[0].order_id
        # Amend up to 97: low crosses 97 when close <= 98 (index 4).
        assert sim.amend_order("r1", oid, new_price=97.0)
        for _ in range(4):
            sim.step()
        assert sim.participants[0].account.holdings.get(T, 0) == 100
        assert sim.event_log.fills[0].payload["price"] == 97.0
        # Ownership and lifecycle guards.
        assert not sim.cancel_order("someone_else", oid)
        assert not sim.cancel_order("r1", oid)  # already filled

    def test_behavior_driven_order_actions(self, registry):
        class PlaceThenCancel:
            name = "place_then_cancel"
            def __init__(self):
                self.day = 0
            def decide(self, archetype, account, portfolio, view):
                self.day += 1
                if self.day == 1:
                    return [buy(T, 100, 90.0)]
                if self.day == 2:
                    assert len(view.open_orders) == 1  # own order visible
                    return [OrderAction("cancel", view.open_orders[0].order_id)]
                return []

        sim = MarketSimulation(
            _down_tape(), _one(registry, PlaceThenCancel()),
            seed=1, enable_resting_orders=True,
        )
        sim.run()
        assert sim.participants[0].account.holdings.get(T, 0) == 0
        assert len(sim.event_log.of_type(EventType.ORDER_CANCELED)) == 1

    def test_refused_fill_reverts_to_canceled(self, registry):
        # Submitted directly to the ledger, which checks and holds nothing:
        # submit_order would refuse the second 66.5k order on a 100k account
        # when it is placed. Here only the fill-time check stands between the
        # two orders and the account.
        class Idle:
            name = "idle"
            def decide(self, archetype, account, portfolio, view):
                return []

        from frontier_market.core.orderbook.order import OrderSide

        sim = MarketSimulation(
            _down_tape(), _one(registry, Idle(), capital=100_000.0),
            seed=1, enable_resting_orders=True, order_tif_days=20,
        )
        for _ in range(2):
            sim.order_ledger.submit(
                "r1", OrderIntent(T, OrderSide.BUY, 700, price=95.0),
                submit_index=0, tif_days=20,
            )
        sim.run()
        acct = sim.participants[0].account
        # Cash 100k covers one 66.5k fill (+fee) but not both: the second
        # reverts to CANCELED instead of corrupting the account.
        assert acct.holdings.get(T, 0) == 700
        assert acct.cash > 0
        canceled = sim.event_log.of_type(EventType.ORDER_CANCELED)
        assert len(canceled) == 1
        assert canceled[0].payload["reason"] == "refused_at_fill"
        assert canceled[0].payload["side"] == "buy"

    def test_amend_is_constraint_gated(self, registry):
        # 100 shares @90 on a 1e7 institutional account passes the 15%
        # position cap; amending to 20,000 shares (1.8M > 1.5M cap) must
        # be rejected and leave the order untouched.
        sim = MarketSimulation(
            _down_tape(), _one(registry, _OneRestingBuy(limit=90.0)),
            seed=1, enable_resting_orders=True, order_tif_days=20,
        )
        sim.step()
        oid = sim.open_orders("r1")[0].order_id
        assert not sim.amend_order("r1", oid, new_quantity=20_000)
        assert sim.open_orders("r1")[0].intent.quantity == 100
        rejected = sim.event_log.of_type(EventType.ORDER_REJECTED)
        assert len(rejected) == 1
        assert rejected[0].payload["reason"] == "constraint_check_failed"
        # A within-limits amend still works.
        assert sim.amend_order("r1", oid, new_quantity=200)
        assert sim.open_orders("r1")[0].intent.quantity == 200
        # Invalid values are rejected without raising.
        assert not sim.amend_order("r1", oid, new_quantity=0)
        assert not sim.amend_order("r1", oid, new_price=-1.0)

    def test_submit_order_is_constraint_gated(self, registry):
        from frontier_market.core.orderbook.order import OrderSide

        class Idle:
            name = "idle"
            def decide(self, archetype, account, portfolio, view):
                return []

        sim = MarketSimulation(
            _down_tape(), _one(registry, Idle()),
            seed=1, enable_resting_orders=True, order_tif_days=20,
        )
        sim.step()
        # Over the 15% position cap: rejected, nothing rests.
        too_big = OrderIntent(T, OrderSide.BUY, 20_000, price=95.0)
        assert sim.submit_order("r1", too_big) is None
        assert sim.open_orders("r1") == []
        # Within limits: rests and fills when the range crosses.
        ok = sim.submit_order("r1", OrderIntent(T, OrderSide.BUY, 100, price=95.0))
        assert ok is not None
        sim.run()
        assert sim.participants[0].account.holdings.get(T, 0) == 100
        assert sim.event_log.fills[0].payload["price"] == 95.0
        with pytest.raises(KeyError):
            sim.submit_order("nobody", too_big)

    def test_apis_require_flag(self, registry):
        sim = MarketSimulation(_down_tape(), _one(registry, _OneRestingBuy()), seed=1)
        with pytest.raises(RuntimeError):
            sim.open_orders("r1")
        with pytest.raises(RuntimeError):
            sim.cancel_order("r1", "x")

    def test_snapshot_restore_mid_flight(self, registry):
        def build():
            return MarketSimulation(
                _down_tape(), _one(registry, _OneRestingBuy(limit=95.0)),
                seed=1, enable_resting_orders=True, order_tif_days=20,
            )

        def run_out(sim):
            while not sim.is_terminal():
                if not sim.step():
                    break
            return (
                sim.participants[0].account.snapshot(),
                sim.order_ledger.snapshot(),
            )

        straight = run_out(build())
        interrupted = build()
        interrupted.step()
        interrupted.step()
        snap = snapshot(interrupted)
        interrupted.step()
        restore(interrupted, snap)
        assert run_out(interrupted) == straight

    def test_counterfactual_background_isolated_with_resting_orders(self, registry):
        def factory():
            return [
                registry.build_participant(
                    "swap_me", "institutional", capital=1e7,
                    behavior=build_behavior("buy_hold"),
                ),
                registry.build_participant(
                    "background", "retail", capital=1e6,
                    behavior=build_behavior("momentum"),
                ),
            ]

        base = run_backtest(_down_tape(), factory, enable_resting_orders=True)
        _, cf = run_counterfactual_backtest(
            _down_tape(), factory, "swap_me", _OneRestingBuy(limit=95.0),
            enable_resting_orders=True,
        )
        cf_all = run_backtest(
            _down_tape(),
            lambda: [
                registry.build_participant(
                    "swap_me", "institutional", capital=1e7,
                    behavior=_OneRestingBuy(limit=95.0),
                ),
                registry.build_participant(
                    "background", "retail", capital=1e6,
                    behavior=build_behavior("momentum"),
                ),
            ],
            enable_resting_orders=True,
        )
        assert (
            base["background"].equity_curve == cf_all["background"].equity_curve
        )
        assert cf.equity_curve == cf_all["swap_me"].equity_curve


class _Idle:
    name = "idle"

    def decide(self, archetype, account, portfolio, view):
        return []


def _unlimited_seat(registry, behavior=None, capital=100_000.0):
    """One institutional seat whose position limit cannot bind, so only the
    holds can refuse an order."""
    p = registry.build_participant(
        "r1", "institutional", capital=capital, behavior=behavior or _Idle(),
    )
    p.archetype = dc_replace(
        p.archetype, constraints=ConstraintSet(max_position_pct=100.0),
    )
    return [p]


def _resting_sim(seat, tif=20, **kw):
    return MarketSimulation(
        _down_tape(), seat, seed=1, enable_resting_orders=True,
        order_tif_days=tif, **kw,
    )


def _reasons(sim, event_type=EventType.ORDER_REJECTED):
    return [e.payload["reason"] for e in sim.event_log.of_type(event_type)]


class TestOpenOrderHolds:
    """A resting order holds the cash or shares it commits, from the moment
    it is placed until it fills, is canceled or expires."""

    def test_buy_beyond_free_cash_is_refused_when_placed(self, registry):
        sim = _resting_sim(_unlimited_seat(registry))
        sim.step()
        p = sim.participants[0]
        intent = OrderIntent(T, OrderSide.BUY, 700, price=95.0)
        first = sim.submit_order("r1", intent)
        hold = 700 * 95.0 + p.compute_fee(700 * 95.0, "buy", MAKER, record=False)
        assert first.held_cash == pytest.approx(hold)
        assert p.account.held_cash == pytest.approx(hold)
        assert p.account.cash == pytest.approx(100_000.0 - hold)
        assert sim.submit_order("r1", intent) is None
        assert _reasons(sim) == ["insufficient_free_cash"]
        sim.run()
        assert p.account.holdings.get(T, 0) == 700
        assert p.account.held_cash == 0.0
        assert sim.event_log.of_type(EventType.ORDER_CANCELED) == []

    def test_holds_return_on_cancel_expiry_and_fill(self, registry):
        sim = _resting_sim(_unlimited_seat(registry), tif=3)
        sim.step()            # orders placed now may match from index 1 to 3
        p = sim.participants[0]
        fills = sim.submit_order("r1", OrderIntent(T, OrderSide.BUY, 100, price=98.5))
        expires = sim.submit_order("r1", OrderIntent(T, OrderSide.BUY, 100, price=90.0))
        cancels = sim.submit_order("r1", OrderIntent(T, OrderSide.BUY, 100, price=91.0))
        h_fill, h_exp, h_can = fills.held_cash, expires.held_cash, cancels.held_cash
        assert p.account.held_cash == pytest.approx(h_fill + h_exp + h_can)
        assert sim.cancel_order("r1", cancels.order_id)
        assert p.account.held_cash == pytest.approx(h_fill + h_exp)
        sim.step()            # index 1: the low of 98.5 reaches the first bid
        assert p.account.holdings.get(T, 0) == 100
        assert p.account.held_cash == pytest.approx(h_exp)
        sim.run()             # index 4: the bid at 90 has expired
        assert len(sim.event_log.of_type(EventType.ORDER_EXPIRED)) == 1
        assert p.account.held_cash == 0.0
        fee = p.compute_fee(100 * 98.5, "buy", MAKER, record=False)
        assert p.account.cash == pytest.approx(100_000.0 - 100 * 98.5 - fee)

    def test_stacked_sells_cannot_exceed_settled_shares(self, registry):
        seat = _unlimited_seat(registry, capital=200_000.0)
        acct = seat[0].account
        acct.apply_buy(T, 1000, 100.0, 0.0, DATES[0] - timedelta(days=10))
        acct.process_settlements(DATES[0])
        sim = _resting_sim(seat)
        sim.step()
        first = sim.submit_order("r1", OrderIntent(T, OrderSide.SELL, 600, price=105.0))
        assert first.held_shares == 600
        assert acct.settled_holdings[T] == 400 and acct.held_shares == {T: 600}
        # The seat cannot short, so a second sell must fit the 400 still free.
        assert sim.submit_order("r1", OrderIntent(T, OrderSide.SELL, 600, price=106.0)) is None
        assert sim.submit_order("r1", OrderIntent(T, OrderSide.SELL, 400, price=106.0))
        assert acct.settled_holdings[T] == 0 and acct.held_shares == {T: 1000}
        assert _reasons(sim) == ["constraint_check_failed"]

    def test_instant_fill_cannot_spend_held_cash(self, registry):
        class BuyAtMarketOnDay2:
            name = "buy_at_market_on_day_2"

            def __init__(self):
                self.day = 0

            def decide(self, archetype, account, portfolio, view):
                self.day += 1
                return [buy(T, 400, view.prices[T])] if self.day == 2 else []

        sim = _resting_sim(_unlimited_seat(registry, behavior=BuyAtMarketOnDay2()))
        sim.step()
        sim.submit_order("r1", OrderIntent(T, OrderSide.BUY, 700, price=95.0))
        sim.run()
        # The 40k market buy does not fit the cash left free beside the hold,
        # so it is refused and logged; the resting bid fills as placed.
        rejected = sim.event_log.of_type(EventType.ORDER_REJECTED)
        assert [(e.payload["reason"], e.payload["side"]) for e in rejected] == [
            ("refused_at_fill", "buy")
        ]
        assert sim.participants[0].account.holdings.get(T, 0) == 700

    def test_amend_swaps_the_hold(self, registry):
        sim = _resting_sim(_unlimited_seat(registry))
        sim.step()
        p = sim.participants[0]
        order = sim.submit_order("r1", OrderIntent(T, OrderSide.BUY, 100, price=95.0))
        assert sim.amend_order("r1", order.order_id, new_quantity=200)
        hold = 200 * 95.0 + p.compute_fee(200 * 95.0, "buy", MAKER, record=False)
        assert order.held_cash == pytest.approx(hold)
        assert p.account.held_cash == pytest.approx(hold)
        # Beyond free cash: refused, and the order and its hold are unchanged.
        assert not sim.amend_order("r1", order.order_id, new_quantity=2_000)
        assert order.intent.quantity == 200
        assert order.held_cash == pytest.approx(hold)
        assert p.account.held_cash == pytest.approx(hold)
        assert _reasons(sim) == ["insufficient_free_cash"]

    def test_an_order_that_cannot_rest_holds_nothing(self, registry):
        from frontier_market.core.orderbook.order import OrderType

        sim = _resting_sim(_unlimited_seat(registry))
        sim.step()
        acct = sim.participants[0].account
        market = OrderIntent(T, OrderSide.BUY, 100, price=None, order_type=OrderType.MARKET)
        with pytest.raises(ValueError, match="only limit intents"):
            sim.submit_order("r1", market)
        assert acct.held_cash == 0.0 and acct.cash == pytest.approx(100_000.0)
        with pytest.raises(ValueError, match="order_tif_days"):
            _resting_sim(_unlimited_seat(registry), tif=0)

    def test_repatriation_withdraws_open_buys(self, registry):
        p = registry.build_foreign_cohort(1, currencies=["USD"])[0]
        p.behavior = _Idle()
        fx = {"FMUUSD": [
            FXSnapshot(date=d, pair="FMUUSD", rate=130.0, regime="calm",
                       depreciation_1d=0.0)
            for d in DATES
        ]}
        sim = _resting_sim([p], fx_rates_by_pair=fx)
        sim.step()
        assert sim.submit_order(
            p.participant_id, OrderIntent(T, OrderSide.BUY, 100, price=95.0)
        ) is not None
        assert p.account.held_cash > 0.0
        p.account.repatriating = True
        sim._settle_foreign_fx(sim.prices(), DATES[1])
        assert sim.open_orders(p.participant_id) == []
        assert p.account.held_cash == 0.0
        assert p.account.cash == pytest.approx(0.0)
        assert p.account.home_cash > 0.0


@pytest.mark.parametrize(
    "kw",
    [
        dict(with_market_makers=2),
        dict(with_market_makers=2, slb_market=True),
        dict(passive_limit_bps=25.0),
    ],
    ids=["market_makers", "market_makers_with_lending", "passive_limits"],
)
def test_account_holds_equal_the_holds_of_open_orders(kw):
    """After every bar, each account holds exactly what its open orders hold,
    and no free balance is negative."""
    sim = build_scenario(
        n_days=60, n_securities=20, domestic_per_archetype=1, seed=3,
        enable_resting_orders=True, **kw,
    ).simulation
    rested = 0
    while sim.step():
        by_owner = defaultdict(list)
        for order in sim.order_ledger.open_orders():
            by_owner[order.participant_id].append(order)
        rested += len(sim.order_ledger.open_orders())
        for p in sim.participants:
            orders = by_owner.get(p.participant_id, [])
            acct = p.account
            assert acct.held_cash == pytest.approx(
                sum(o.held_cash for o in orders), rel=1e-9, abs=1e-3,
            )
            shares = Counter()
            for o in orders:
                if o.held_shares:
                    shares[o.intent.ticker.upper()] += o.held_shares
            assert acct.held_shares == dict(shares)
            assert acct.held_cash >= 0.0
            assert all(v >= 0.0 for v in acct.settled_holdings.values())
    assert rested > 0, "no order rested: the invariant was checked on nothing"


class _AlwaysBuyBig:
    name = "always_buy_big"

    def __init__(self, qty: int = 20_000):
        self.qty = qty

    def decide(self, archetype, account, portfolio, view):
        return [buy(T, self.qty, view.prices[T])]


def _flat_tape(volume: float = 1e5) -> PriceTape:
    return PriceTape(
        dates=list(DATES), closes={T: [100.0] * N}, volumes={T: [volume] * N},
    )


class TestCalibratedFrictions:
    """Opt-in spread/impact models swapped into _execution_price."""

    def _sim(self, registry, **kw):
        class Idle:
            name = "idle"
            def decide(self, archetype, account, portfolio, view):
                return []
        return MarketSimulation(
            _flat_tape(), _one(registry, Idle()), seed=1, **kw,
        )

    def _intent(self, qty=1000):
        from frontier_market.core.orderbook.order import OrderSide
        return OrderIntent(T, OrderSide.BUY, qty, price=100.0)

    def test_default_uses_legacy_arithmetic(self, registry):
        sim = self._sim(registry)
        prices, volumes = {T: 100.0}, {T: 1e7}
        px = sim._execution_price(self._intent(), prices, volumes)
        participation = (1000 * 100.0) / (1e7 * 100.0)
        expected = 100.0 * (1.0 + min(0.1 * participation, 0.10) + 10.0 / 1e4)
        assert px == pytest.approx(expected)

    def test_spread_model_replaces_fixed_half_spread(self, registry):
        from frontier_market.frictions.bid_ask_spread import (
            BidAskSpreadModel,
        )
        model = BidAskSpreadModel()
        sim = self._sim(registry, spread_model=model)
        legacy = self._sim(registry)
        prices, volumes = {T: 100.0}, {T: 1e7}
        px = sim._execution_price(self._intent(), prices, volumes)
        quote = model.calculate_spread(T, 100.0)
        assert px > 100.0  # adverse for a buy
        assert px != legacy._execution_price(self._intent(), prices, volumes)
        # The spread component equals the quote's half-spread fraction.
        participation = (1000 * 100.0) / (1e7 * 100.0)
        impact = min(0.1 * participation, 0.10)
        expected = 100.0 * (1.0 + impact + quote.half_spread / quote.mid_price)
        assert px == pytest.approx(expected)

    def test_impact_model_replaces_linear_impact(self, registry):
        from frontier_market.frictions.market_impact import (
            EnhancedMarketImpactModel,
        )
        model = EnhancedMarketImpactModel()
        sim = self._sim(registry, impact_model=model)
        prices, volumes = {T: 100.0}, {T: 1e7}
        small = sim._execution_price(self._intent(qty=100), prices, volumes)
        large = sim._execution_price(self._intent(qty=100_000), prices, volumes)
        assert 100.0 <= small <= large          # adverse, monotone in size
        assert large <= 100.0 * (1.0 + 0.10 + 10.0 / 1e4)  # max_impact cap holds
        # Deterministic.
        assert large == sim._execution_price(self._intent(qty=100_000), prices, volumes)


class TestEndogenousImpact:
    def _factory(self, registry, archetype="institutional"):
        def factory():
            return [
                registry.build_participant(
                    "b1", archetype, capital=5e9, behavior=_AlwaysBuyBig(),
                )
            ]
        return factory

    def test_default_off_prices_are_raw(self, registry):
        sim = MarketSimulation(_flat_tape(), self._factory(registry)(), seed=1)
        sim.run()
        assert sim.prices()[T] == 100.0
        assert sim._impact_offsets == {}

    def test_persistent_buying_raises_prices(self, registry):
        sim = MarketSimulation(
            _flat_tape(), self._factory(registry)(), seed=1, endogenous_impact=True,
        )
        sim.run()
        assert sim.prices()[T] > 100.0
        assert sim._impact_offsets[T] > 0.0

    def test_offsets_decay_when_flow_stops(self, registry):
        class BuyOnceBig(_AlwaysBuyBig):
            def __init__(self):
                super().__init__()
                self.done = False
            def decide(self, archetype, account, portfolio, view):
                if self.done:
                    return []
                self.done = True
                return super().decide(archetype, account, portfolio, view)

        sim = MarketSimulation(
            _flat_tape(),
            [ParticipantRegistry().build_participant(
                "b1", "institutional", capital=5e9, behavior=BuyOnceBig(),
            )],
            seed=1,
            endogenous_impact=EndogenousImpactConfig(decay_half_life_days=2.0),
        )
        sim.step()
        peak = sim._impact_offsets[T]
        assert peak > 0
        for _ in range(6):  # three half-lives
            sim.step()
        assert 0 < sim._impact_offsets.get(T, 0.0) < peak * 0.2

    def test_offset_caps(self, registry):
        cfg = EndogenousImpactConfig(gamma=10.0, max_step=0.10, max_abs_offset=0.20)
        sim = MarketSimulation(
            _flat_tape(), self._factory(registry)(), seed=1, endogenous_impact=cfg,
        )
        sim.step()
        assert sim._impact_offsets[T] == pytest.approx(0.10)  # per-day cap
        sim.run()
        assert sim._impact_offsets[T] <= 0.20 + 1e-12          # absolute cap

    def test_deterministic_and_snapshot_safe(self, registry):
        def build():
            return MarketSimulation(
                _flat_tape(), self._factory(registry)(), seed=1,
                endogenous_impact=True,
            )

        a, b = build(), build()
        a.run(); b.run()
        assert a._impact_offsets == b._impact_offsets
        assert (
            a.participants[0].account.snapshot()
            == b.participants[0].account.snapshot()
        )

        interrupted = build()
        interrupted.step(); interrupted.step()
        snap = snapshot(interrupted)
        interrupted.step()
        restore(interrupted, snap)
        interrupted.run()
        assert interrupted._impact_offsets == a._impact_offsets

    def test_fx_feedback_from_foreign_flow(self, registry):
        cfg = EndogenousImpactConfig(fx_feedback_gamma=0.05)
        sim = MarketSimulation(
            _flat_tape(), self._factory(registry, archetype="foreign_investor")(),
            seed=1, endogenous_impact=cfg,
        )
        sim.run()
        # Foreign net buying appreciates the FMU: negative fx offset.
        assert sim._fx_offset < 0.0
        # Domestic flow leaves FX untouched.
        sim2 = MarketSimulation(
            _flat_tape(), self._factory(registry)(), seed=1, endogenous_impact=cfg,
        )
        sim2.run()
        assert sim2._fx_offset == 0.0

    def test_counterfactual_guards(self, registry):
        with pytest.raises(ValueError, match="identical-background"):
            counterfactual(
                _flat_tape(), self._factory(registry), "b1",
                build_behavior("buy_hold"), endogenous_impact=True,
            )
        with pytest.raises(ValueError, match="identical-background"):
            run_counterfactual_backtest(
                _flat_tape(), self._factory(registry), "b1",
                build_behavior("buy_hold"), endogenous_impact=True,
            )


def test_every_refused_fill_says_why_and_borrows_are_checked_at_entry():
    """With market makers and a lending market: a refused fill carries its
    cause, and sells the lending market cannot cover are refused when placed.
    With no minimum commission no fill is refused in this run;
    ``test_a_refused_fill_says_why_on_both_paths`` forces one on each path."""
    sim = build_scenario(
        n_days=60, n_securities=20, domestic_per_archetype=1, seed=3,
        enable_resting_orders=True, with_market_makers=2, slb_market=True,
    ).simulation
    sim.record_events = True
    sim.run()
    refused = [
        e for t in (EventType.ORDER_REJECTED, EventType.ORDER_CANCELED)
        for e in sim.event_log.of_type(t) if e.payload.get("reason") == "refused_at_fill"
    ]
    assert all(e.payload.get("cause") for e in refused)
    assert any(
        str(e.payload.get("detail", "")).startswith("no borrow")
        for e in sim.event_log.of_type(EventType.ORDER_REJECTED)
    )


def test_a_refused_fill_says_why_on_both_paths(registry):
    """A fill the account refuses is logged with its cause: ``ORDER_REJECTED``
    for an instant fill, ``ORDER_CANCELED`` for a resting one. A minimum
    commission larger than the sale, as a study may set, makes the fee exceed
    the proceeds, and the holding stays."""

    class SellHoldingOnce:
        name = "sell_holding_once"

        def __init__(self):
            self.done = False

        def decide(self, archetype, account, portfolio, view):
            if self.done:
                return []
            self.done = True
            return [sell(T, int(account.settled_holdings.get(T, 0)), view.prices[T])]

    def seat(behavior=None):
        s = _unlimited_seat(registry, behavior)
        s[0].archetype = dc_replace(s[0].archetype, minimum_commission_fmu=20_000.0)
        s[0].account.holdings[T] = 100.0
        s[0].account.settled_holdings[T] = 100.0
        return s

    instant = MarketSimulation(_down_tape(), seat(SellHoldingOnce()), seed=1)
    resting = _resting_sim(seat())
    # Submitted to the ledger directly, which checks nothing at entry.
    resting.order_ledger.submit(
        "r1", OrderIntent(T, OrderSide.SELL, 100, price=99.0),
        submit_index=0, tif_days=20,
    )
    for sim, event_type in (
        (instant, EventType.ORDER_REJECTED), (resting, EventType.ORDER_CANCELED),
    ):
        sim.record_events = True
        sim.run()
        refused = [
            e for e in sim.event_log.of_type(event_type)
            if e.payload.get("reason") == "refused_at_fill"
        ]
        assert len(refused) == 1, event_type
        assert refused[0].payload["cause"] == "fee exceeds proceeds"
        assert sim.participants[0].account.holdings[T] == 100.0


class TestOrdersThroughACorporateAction:
    """By default an open order stands through its security's ex-date; the
    "cancel" policy cancels it before the ex-date session and returns its hold."""

    def _run(self, registry, policy):
        from frontier_market.core.corporate_actions import CashDividend
        div = CashDividend(ticker=T, action_type=None, ex_date=DATES[3], dividend_per_share=2.0)
        seat = _unlimited_seat(registry, capital=1e6)
        sim = _resting_sim(seat, tif=20, corporate_actions=[div], ex_date_order_policy=policy)
        sim.record_events = True
        sim.step()
        order = sim.submit_order("r1", OrderIntent(ticker=T, side=OrderSide.BUY, quantity=100, price=50.0))
        held = seat[0].account.held_cash
        assert held > 0
        for _ in range(4):
            sim.step()
        # The ledger drops completed orders, so read the order object itself.
        return sim, order, seat[0].account, held

    def test_by_default_the_order_stands(self, registry):
        sim, order, acct, held = self._run(registry, "stand")
        assert order.status == OrderStatus.PENDING and acct.held_cash == pytest.approx(held)

    def test_the_cancel_policy_cancels_it_at_the_ex_date(self, registry):
        sim, order, acct, _ = self._run(registry, "cancel")
        assert order.status == OrderStatus.CANCELED and acct.held_cash == 0.0
        reasons = [e.payload.get("reason") for e in sim.event_log.of_type(EventType.ORDER_CANCELED)]
        assert reasons == ["corporate_action"]

    def test_an_unknown_policy_is_refused(self, registry):
        with pytest.raises(ValueError, match="ex_date_order_policy"):
            _resting_sim(_unlimited_seat(registry), ex_date_order_policy="adjust")
