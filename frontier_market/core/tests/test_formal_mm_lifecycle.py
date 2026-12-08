"""Formal market-maker lifecycle and the quote-compliance boundary.

Two properties, each of which would fail without an error:

1. ``Simulator.start_trading_day`` resets the makers' daily state and keeps the
   registry. Register-then-start is the natural ordering, so clearing the
   registry at the open would make a maker registered before it vanish: no
   exception, an empty quote dict, and 0 % quote presence.

2. A quote targeted exactly at ``max_spread_pct`` is compliant. A comparison
   with no tolerance would let binary floating-point representation decide the
   verdict: across 49,901 prices (1.00-500.00, step 0.01), 49.1 % would be
   recorded in breach while quoting precisely to spec, always in the punitive
   direction.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from frontier_market.core.agents.formal import FormalMarketMaker
from frontier_market.core.simulator import Simulator

NOW = datetime(2016, 6, 3, 10, 0)


def _sim(price: float = 25.0, ticker: str = "MZIM") -> Simulator:
    sim = Simulator.for_date(datetime(2016, 6, 3, 9, 0))
    sim.add_security(ticker, reference_price=price)
    return sim


class TestRegistrySurvivesDayStart:
    def test_maker_registered_before_open_still_exists_after(self):
        sim = _sim()
        sim.register_market_maker("mm1", assigned_securities=["MZIM"])
        sim.start_trading_day()
        assert "mm1" in sim.mm_engine.formal_mms

    def test_maker_still_quotes_after_day_start(self):
        """The failure this guards against is silent: an empty dict, not an
        exception."""
        sim = _sim()
        sim.register_market_maker("mm1", assigned_securities=["MZIM"])
        sim.start_trading_day()
        quotes = sim.get_mm_quotes("mm1", ["MZIM"])
        assert quotes, "registered maker must still quote after the day starts"
        bid, ask, bid_sz, ask_sz = quotes["MZIM"]
        assert bid < ask and bid_sz > 0 and ask_sz > 0

    @pytest.mark.parametrize("price", [0.9, 25.0, 45.5, 137.0, 480.0])
    def test_quotes_are_on_the_tick_inside_the_computed_spread(self, price):
        """get_mm_quotes returns prices the book accepts, snapped inward, so the
        quote never widens past the spread the maker computed (just inside its
        maximum)."""
        sim = _sim(price)
        sim.register_market_maker("mm1", assigned_securities=["MZIM"])
        sim.start_trading_day()
        bid, ask, _, _ = sim.get_mm_quotes("mm1", ["MZIM"])["MZIM"]
        ticks = sim.regulatory_engine.tick_sizes
        assert ticks.is_valid_price(bid) and ticks.is_valid_price(ask)
        raw_bid, raw_ask, _, _ = sim.mm_engine.formal_mms["mm1"].calculate_quotes(
            "MZIM", sim.mm_engine.reference_prices["MZIM"],
            sim.regulatory_engine.current_datetime,
        )
        assert raw_bid <= bid < ask
        assert ask <= raw_ask or ask == ticks.round_to_tick(
            bid + ticks.get_tick_size(bid), "up")

    def test_day_start_begins_presence_tracking(self):
        """Starting the day begins presence tracking; without it, presence
        would stay at 0 %."""
        sim = _sim()
        sim.register_market_maker("mm1", assigned_securities=["MZIM"])
        sim.start_trading_day()
        ob = sim.mm_engine.formal_mms["mm1"].obligations["MZIM"]
        assert ob._session_start is not None

    def test_registration_order_does_not_matter(self):
        before = _sim()
        before.register_market_maker("mm1", assigned_securities=["MZIM"])
        before.start_trading_day()

        after = _sim()
        after.start_trading_day()
        after.register_market_maker("mm1", assigned_securities=["MZIM"])

        assert (
            bool(before.get_mm_quotes("mm1", ["MZIM"]))
            == bool(after.get_mm_quotes("mm1", ["MZIM"]))
            is True
        )


class TestSpreadBoundaryIsNotDecidedByFloatError:
    @pytest.mark.parametrize(
        "price", [1.02, 1.05, 13.35, 25.0, 42.0, 78.9, 123.45, 499.99]
    )
    def test_quoting_to_spec_is_never_a_breach(self, price):
        mm = FormalMarketMaker(mm_id="m")
        mm.assign_security("X")
        bid, ask, bs, asz = mm.calculate_quotes("X", price, NOW)
        ob = mm.obligations["X"]
        ob.update_quote(bid, ask, bs, asz, NOW)
        assert ob.is_compliant(price)
        assert ob.spread_violations == 0

    @pytest.mark.slow
    def test_no_breach_across_a_dense_price_sweep(self):
        """A quote the maker has just placed is compliant at every price from 1.00
        to 200.00, in steps of 0.01."""
        mm = FormalMarketMaker(mm_id="m")
        breaches = 0
        n = 0
        price = 1.00
        while price <= 200.0:
            ticker = f"T{n}"
            mm.assign_security(ticker)
            bid, ask, bs, asz = mm.calculate_quotes(ticker, price, NOW)
            ob = mm.obligations[ticker]
            ob.update_quote(bid, ask, bs, asz, NOW)
            breaches += not ob.is_compliant(price)
            mm.remove_security(ticker)
            n += 1
            price = round(price + 0.01, 2)
        assert breaches == 0, f"{breaches}/{n} prices spuriously in breach"

    def test_maker_quotes_strictly_inside_its_limit(self):
        """A desk at its exact cap has no margin for a tick of movement."""
        mm = FormalMarketMaker(mm_id="m")
        mm.assign_security("X")
        bid, ask, _, _ = mm.calculate_quotes("X", 100.0, NOW)
        ob = mm.obligations["X"]
        assert (ask - bid) / 100.0 < ob.max_spread_pct

    def test_a_real_breach_is_still_caught(self):
        """The tolerance guards representation, not genuine over-wide quotes."""
        mm = FormalMarketMaker(mm_id="m")
        mm.assign_security("X")
        ob = mm.obligations["X"]
        ob.update_quote(97.0, 103.0, 1000, 1000, NOW)      # 6% vs a 5% cap
        assert not ob.is_compliant(100.0)

    def test_exactly_at_the_limit_is_compliant(self):
        """"Max 5%" permits 5% — the operator is >, not >=."""
        mm = FormalMarketMaker(mm_id="m")
        mm.assign_security("X")
        ob = mm.obligations["X"]
        ob.update_quote(97.5, 102.5, 1000, 1000, NOW)      # exactly 5%
        assert ob.is_compliant(100.0)

    def test_tolerance_cannot_excuse_a_meaningful_breach(self):
        """1 bp over the cap is still a breach: the tolerance is ~1e-9."""
        mm = FormalMarketMaker(mm_id="m")
        mm.assign_security("X")
        ob = mm.obligations["X"]
        half = (0.05 + 0.0001) / 2 * 100.0
        ob.update_quote(100.0 - half, 100.0 + half, 1000, 1000, NOW)
        assert not ob.is_compliant(100.0)


class TestClockInvariant:
    """``Simulator.set_time`` is the only clock; every sub-clock follows it.

    Both propagations were missing: the regulatory clock froze at construction
    (halts never expired, PRE_TRADING orders executed), and the order books were
    never timed at all (``Order.submit_time`` fell back to wall-clock, so
    identical runs produced different timestamps).
    """

    def test_regulatory_clock_follows_the_simulator(self):
        sim = _sim()
        sim.advance_time(120)
        assert sim.regulatory_engine.current_datetime == sim.current_time
        sim.set_time(datetime(2016, 6, 3, 14, 30))
        assert sim.regulatory_engine.current_datetime == sim.current_time

    def test_market_halts_expire(self):
        sim = _sim()
        reg = sim.regulatory_engine
        reg.price_limits.trigger_market_halt(reg.current_datetime, duration_minutes=30)
        assert reg.get_current_session().name == "MARKET_HALT"
        sim.set_time(sim.current_time + timedelta(minutes=45))
        assert reg.get_current_session().name != "MARKET_HALT"

    def test_pre_trading_orders_are_rejected(self):
        """Session enforcement was bypassed while the clock was frozen."""
        from frontier_market.core import OrderSide
        from frontier_market.core.orderbook import OrderType

        sim = _sim()
        sim.start_trading_day()          # opens at 08:45 = PRE_TRADING
        _bt, order, _tr = sim.submit_order(
            ticker="MZIM", side=OrderSide.BUY, order_type=OrderType.LIMIT,
            price=24.0, quantity=100, trader_id="B1",
        )
        assert order.status.name == "REJECTED"

    def test_order_timestamps_are_simulated_and_reproducible(self):
        """Wall-clock timestamps broke the determinism guarantee."""
        from frontier_market.core import OrderSide
        from frontier_market.core.orderbook import OrderType

        def run():
            sim = _sim()
            sim.set_time(datetime(2016, 6, 3, 10, 0))
            stamps = []
            for i in range(2):
                _bt, o, _ = sim.submit_order(
                    ticker="MZIM", side=OrderSide.BUY, order_type=OrderType.LIMIT,
                    price=24.0, quantity=100, trader_id=f"T{i}",
                )
                stamps.append(o.submit_time)
                sim.advance_time(30)
            return stamps

        a, b = run(), run()
        assert a == b, "identical runs must produce identical timestamps"
        assert a[0].year == 2016, "must use simulated time, not wall-clock"
        assert (a[1] - a[0]) == timedelta(minutes=30)

    def test_security_added_mid_session_starts_on_the_sim_clock(self):
        sim = _sim()
        sim.set_time(datetime(2016, 6, 3, 13, 0))
        sim.add_security("KIBE", reference_price=40.0)
        board = sim.securities["KIBE"]
        book = board.get_board(list(board.boards)[0])
        assert book.current_time == sim.current_time


class TestPresenceNowMeasurable:
    def test_compliant_quoting_accrues_full_presence(self):
        """Both defects together made presence unmeasurable: the maker was
        deleted, and had it survived, half its tickers read as in breach."""
        from datetime import timedelta

        sim = _sim()
        sim.register_market_maker("mm1", assigned_securities=["MZIM"])
        sim.start_trading_day()
        mm = sim.mm_engine.formal_mms["mm1"]
        ob = mm.obligations["MZIM"]

        t = sim.current_time
        for _ in range(10):
            bid, ask, bs, asz = mm.calculate_quotes("MZIM", 25.0, t)
            ob.update_quote(bid, ask, bs, asz, t)
            t += timedelta(seconds=60)
            ob.tick_presence(t, 25.0)

        assert ob.presence_pct == pytest.approx(1.0)
        assert ob.presence_compliant
