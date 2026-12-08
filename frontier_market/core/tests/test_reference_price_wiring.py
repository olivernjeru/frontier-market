"""The FME reference-price engine, driven by ``Simulator``.

``core/regulatory/reference_price.py`` implements the FME reference-price
mechanism -- VWAP of the session, rounded to tick, clamped to the daily price
limits, with a 100-share closing threshold -- and
cites the rules for each. ``Simulator.end_trading_day``'s default close is
instead ``BoardManager.get_main_board_price()`` -- the last trade, or the mid --
which satisfies none of those rules, so the engine is opt-in on ``Simulator``
(default ``None``). These tests drive the engine through ``Simulator`` rather
than calling it directly, because in-isolation coverage cannot show whether a
run ever reaches it.

The trap this file exists to catch
----------------------------------
``TradingSession.allows_continuous_execution`` is ``self == REGULAR``, and
``REGULAR`` exists only in ``CONTINUOUS_LOB`` eras: it is ``False`` in every
phase of both pre-2006 eras, so gating VWAP contribution on it would record no
trades for 1935-2005, with no test failing. ``TestEraCoverage`` is the direct
negative control; the era-blindness is a property of the predicate, not of its
name.

Measured constraints these tests are built around
-------------------------------------------------
Every number below was measured, not guessed: prices far from the reference
would be rejected by the +/-10 % daily price limit, no trade would occur, and a
test could pass by falling through to the previous reference.

* Daily price limit (NORMAL board, 2024) is +/-10 %: with ``reference_price``
  100.0 only [90.0, 110.0] is accepted.
* Tick size at ~100 is 0.25.
* Orders in the ``CLOSE`` window are rejected outright, so a phase-exclusion
  test written through ``submit_order`` cannot help but pass -- which is why
  ``TestSessionBoundaries`` drives ``_record_trade`` directly instead.
* Sub-lot quantities route to ``BoardType.ODD_LOTS`` and do not feed the
  VWAP: the rules keep odd-lot prices out of the average price, and
  ``_record_trade`` counts only boards that set it
  (``BoardType.sets_average_price``). ``TestOddLotsAreNotCounted`` pins it.
"""

from __future__ import annotations

from datetime import datetime, time

import pytest

from frontier_market.core.orderbook.book import Trade
from frontier_market.core.orderbook.order import OrderSide
from frontier_market.core.regulatory.board_lots import BoardType
from frontier_market.core.regulatory.reference_price import (
    ReferencePriceEngine,
)
from frontier_market.core.regulatory.tick_sizes import get_tick_size
from frontier_market.core.simulator import Simulator

TICKER = "MZIM"
REF = 100.0


def _sim(on: str = "2024-06-03", *, engine: bool = True) -> Simulator:
    sim = Simulator.for_date(on)
    if engine:
        sim.reference_price_engine = ReferencePriceEngine()
    sim.add_security(TICKER, reference_price=REF)
    sim.start_trading_day()
    return sim


def _at(sim: Simulator, hh: int, mm: int) -> None:
    sim.set_time(datetime.combine(sim.current_time.date(), time(hh, mm)))


def _cross(sim: Simulator, price: float, qty: int) -> None:
    """Force one trade at ``price`` for ``qty`` shares, and prove it happened.

    The assertion is the whole point: without it a rejected order (price limit,
    phase, board lot) produces no trade, without an error, and the calling
    test would pass for the wrong reason.
    """
    before = sim.total_trades
    sim.submit_order(TICKER, "SELL", qty, price=price, trader_id="S")
    sim.submit_order(TICKER, "BUY", qty, price=price, trader_id="B")
    assert sim.total_trades > before, (
        f"no trade printed at {price} x {qty} -- the order was rejected, so "
        "this test would assert nothing"
    )


class TestVwapReplacesTheLastTradeClose:
    """The close must be the VWAP, not the final print."""

    #: Legs chosen so the VWAP (96.0) differs from the last trade (108.0), both
    #: sit inside the measured [90, 110] limit band, both are whole ticks, and
    #: the total (400 shares over 2 trades) clears both statutory exceptions.
    #: VWAP = (92.0*300 + 108.0*100) / 400 = 38,400 / 400 = 96.0
    #:
    #: Both quantities are >= the 100-share board lot on purpose. A 50-share
    #: leg routes to ``BoardType.ODD_LOTS``, which neither close counts, so the
    #: comparison would be measuring board routing rather than
    #: VWAP-versus-last-trade (``TestOddLotsAreNotCounted``).
    _LEGS = ((92.0, 300), (108.0, 100))

    def _run(self, *, engine: bool) -> Simulator:
        sim = _sim(engine=engine)
        _at(sim, 10, 30)
        for px, qty in self._LEGS:
            _cross(sim, px, qty)
        sim.end_trading_day()
        return sim

    def test_engine_close_is_the_vwap(self):
        assert self._run(engine=True).reference_prices[TICKER] == pytest.approx(96.0)

    def test_negative_control_legacy_close_is_the_last_trade(self):
        """Proves the assertion above is not true by construction."""
        assert self._run(engine=False).reference_prices[TICKER] == pytest.approx(108.0)

    def test_the_close_feeds_the_next_days_price_limits(self):
        """Why this matters beyond bookkeeping: it moves the limit bands."""
        e = self._run(engine=True).regulatory_engine.price_limits.get_limits(TICKER)
        legacy = self._run(engine=False).regulatory_engine.price_limits.get_limits(TICKER)
        assert e != legacy, (
            "the two close definitions produced identical price limits; this "
            "test can no longer detect the difference it exists to measure"
        )


class TestOddLotsAreNotCounted:
    """Odd-lot prints do not set the average price, on either close.

    The rules keep odd-lot prices out of the equity average price, which is
    the next session's reference. Flow: 92.0 x 300 and 96.0 x 100 on NORMAL,
    then 108.0 x 50 on ODD_LOTS. Counting the odd lot would move the engine's
    VWAP from 93.0 to about 94.67; the default close is the last NORMAL print.
    """

    _LEGS = ((92.0, 300), (96.0, 100), (108.0, 50))

    def _run(self, *, engine: bool) -> Simulator:
        sim = _sim(engine=engine)
        _at(sim, 10, 30)
        for px, qty in self._LEGS:
            _cross(sim, px, qty)
        sim.end_trading_day()
        return sim

    def test_the_engine_close_leaves_out_the_odd_lot(self):
        assert self._run(engine=True).reference_prices[TICKER] == pytest.approx(93.0)

    def test_the_legacy_close_is_the_last_normal_board_print(self):
        assert self._run(engine=False).reference_prices[TICKER] == pytest.approx(96.0)


class TestStatutoryExceptionsApplyEndToEnd:
    """The rules the default close does not apply."""

    def test_a_single_trade_sets_the_reference(self):
        """One trade of at least 100 shares is the session's VWAP: no rule keeps
        the previous reference after a single trade."""
        sim = _sim()
        _at(sim, 10, 30)
        _cross(sim, 105.0, 500)                # One trade, well over 100 shares
        assert sim.reference_price_engine.get_session_trade_count(TICKER) == 1
        sim.end_trading_day()
        assert sim.reference_prices[TICKER] == pytest.approx(105.0)

    def test_below_the_hundred_share_threshold_keeps_the_previous_reference(self):
        # After July 2025 the board lot is one share, so these sub-100 trades
        # are normal-board trades that count; before it they are odd lots,
        # which never count toward the average price at all.
        sim = _sim("2025-09-01")
        _at(sim, 10, 30)
        _cross(sim, 95.0, 20)
        _cross(sim, 96.0, 30)                  # 50 shares over 2 trades
        assert sim.reference_price_engine.get_session_volume(TICKER) == 50
        sim.end_trading_day()
        assert sim.reference_prices[TICKER] == pytest.approx(REF)

    def test_no_trades_keeps_the_previous_reference(self):
        sim = _sim()
        sim.end_trading_day()
        assert sim.reference_prices[TICKER] == pytest.approx(REF)

    def test_the_close_is_rounded_to_a_valid_tick(self):
        sim = _sim()
        _at(sim, 10, 30)
        _cross(sim, 90.0, 100)
        _cross(sim, 95.0, 200)                 # raw VWAP 93.3333..., off-tick
        raw = sim.reference_price_engine.calculate_vwap(TICKER)
        assert raw == pytest.approx(93.3333333, abs=1e-5)
        sim.end_trading_day()

        close = sim.reference_prices[TICKER]
        tick = get_tick_size(close)
        assert close != pytest.approx(raw), "the close was not rounded at all"
        assert close / tick == pytest.approx(round(close / tick)), (
            f"close {close} is not a whole multiple of tick {tick}"
        )


class TestSessionBoundaries:
    def test_a_trade_outside_the_contributing_phase_is_excluded(self):
        """Driven through ``_record_trade`` on purpose.

        Writing this through ``submit_order`` would be vacuous: orders in the
        ``CLOSE`` window are rejected before they can trade (measured), so the
        exclusion would never be exercised. Calling the recorder directly is
        the only way to prove the phase gate -- rather than order validation --
        is what keeps the print out of the VWAP.
        """
        sim = _sim()
        _at(sim, 10, 30)
        _cross(sim, 92.0, 100)
        _cross(sim, 92.0, 100)
        volume_in_session = sim.reference_price_engine.get_session_volume(TICKER)
        assert volume_in_session == 200

        _at(sim, 15, 5)                         # CLOSE: does not contribute
        assert not sim._contributes_to_reference_price()
        sim._record_trade(Trade(
            trade_id="LATE", ticker=TICKER, price=108.0, quantity=400,
            buyer_order_id="b", seller_order_id="s",
            buyer_trader_id="B", seller_trader_id="S",
            aggressor_side=OrderSide.BUY, timestamp=sim.current_time,
        ), BoardType.NORMAL)
        assert sim.reference_price_engine.get_session_volume(TICKER) == 200, (
            "a post-session print leaked into the regular-session VWAP"
        )

        sim.end_trading_day()
        assert sim.reference_prices[TICKER] == pytest.approx(92.0)

    def test_a_day_does_not_leak_into_the_next(self):
        sim = _sim()
        _at(sim, 10, 30)
        _cross(sim, 92.0, 200)
        _cross(sim, 92.0, 200)
        sim.end_trading_day()
        assert sim.reference_prices[TICKER] == pytest.approx(92.0)
        assert sim.reference_price_engine.get_session_volume(TICKER) == 0, (
            "the session accumulator was not cleared at end_trading_day"
        )

        # Second session: yesterday's 400 shares at 92 must be gone, so the
        # close is purely today's VWAP. New band is 92 +/- 10% = [82.8, 101.2].
        _at(sim, 10, 30)
        _cross(sim, 100.0, 200)
        _cross(sim, 100.0, 200)
        sim.end_trading_day()
        assert sim.reference_prices[TICKER] == pytest.approx(100.0), (
            "yesterday's trades are still in the VWAP accumulator"
        )


class TestEraCoverage:
    """The negative control for the ``allows_continuous_execution`` trap.

    ``allows_continuous_execution`` is ``False`` in every phase of the two pre-2006 eras,
    so a naive gate records nothing there. Each era must accumulate trades.
    """

    @pytest.mark.parametrize(
        "on, hh, mm, expected_phase",
        [
            ("1935-06-03", 10, 30, "CALL_TRADING"),     # OTC_DEALER -> "DEALER"
            ("1985-06-03", 10, 15, "OPENING_AUCTION"),  # CALL_OVER  -> "CALL" (10:00-12:00 floor)
            ("2024-06-03", 10, 30, "REGULAR"),          # CONTINUOUS -> "CONTINUOUS"
        ],
    )
    def test_every_matching_mode_contributes(self, on, hh, mm, expected_phase):
        sim = Simulator.for_date(on)
        sim.reference_price_engine = ReferencePriceEngine()
        sim.add_security(TICKER, reference_price=REF)
        sim.start_trading_day()
        _at(sim, hh, mm)
        assert sim.trading_session.value == expected_phase
        assert sim._contributes_to_reference_price(), (
            f"{on}: phase {expected_phase} does not contribute to the reference "
            "price -- the engine would never see a trade in this era (this is "
            "exactly the allows_continuous_execution trap)"
        )

    def test_the_continuous_predicate_would_have_broken_the_old_eras(self):
        """Pins the reason the gate is not ``allows_continuous_execution``.

        If this ever starts failing, ``REGULAR`` has become reachable in a
        pre-2006 era and the era-aware gate can be simplified.
        """
        for on, hh, mm in (("1935-06-03", 10, 30), ("1985-06-03", 10, 15)):
            sim = Simulator.for_date(on)
            _at(sim, hh, mm)
            assert not sim.trading_session.allows_continuous_execution, (
                f"{on}: allows_continuous_execution is now True; the trap this gate "
                "avoids may no longer exist"
            )

    def test_the_gate_can_say_no(self):
        """Otherwise the parametrized test above could pass by always saying yes."""
        sim = Simulator.for_date("2024-06-03")
        sim.reference_price_engine = ReferencePriceEngine()
        _at(sim, 3, 0)                          # BEFORE_HOURS
        assert not sim._contributes_to_reference_price()


class TestDefaultIsUnchanged:
    def test_no_engine_by_default(self):
        assert Simulator.for_date("2024-06-03").reference_price_engine is None

    def test_legacy_path_still_records_trades_for_settlement(self):
        """The wiring must not have disturbed the existing _record_trade work."""
        sim = _sim(engine=False)
        _at(sim, 10, 30)
        _cross(sim, 95.0, 100)
        assert sim.total_trades > 0 and sim.total_volume > 0
