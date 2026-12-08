"""The order-book path's market-wide halt: an INDEX-20 fall of more than 5 %.

``Simulator.attach_index_engine`` drives an ``IndexEngine`` from the simulator's
clock. The session's first fall of INDEX-20 by more than 5 % halts trading for
30 minutes (Rule 9.4.1(ii)): from the previous close at the opening session (the
opening auction's prints included), from the session's opening value during
continuous trading. A second fall the same session does not halt again; the
next session can.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from frontier_market.core.indices.engine import IndexEngine
from frontier_market.core.orderbook.order import OrderStatus
from frontier_market.core.simulator import Simulator

_TICKERS = ("AAA", "BBB")
_DAY = datetime(2024, 6, 19)


def _session(with_index: bool = True):
    sim = Simulator.for_date("2024-06-19")
    for ticker in _TICKERS:
        sim.add_security(ticker, reference_price=100.0)
    if with_index:
        engine = IndexEngine()
        engine.set_constituents("index20", list(_TICKERS),
                                {t: 100.0 for t in _TICKERS}, {}, {})
        sim.attach_index_engine(engine)
    sim.set_time(_DAY.replace(hour=8, minute=45))
    sim.start_trading_day()
    return sim


def _trade_all(sim, price: float, hour: int, minute: int, day: datetime = _DAY) -> None:
    """One trade per name at ``price``, then let the clock step."""
    sim.set_time(day.replace(hour=hour, minute=minute))
    for ticker in _TICKERS:
        sim.submit_order(ticker, "SELL", 100, price=price, trader_id="S")
        sim.submit_order(ticker, "BUY", 100, price=price, trader_id="B")
    sim.set_time(day.replace(hour=hour, minute=minute + 1))


def _halted(sim) -> bool:
    return sim.regulatory_engine.price_limits.is_market_halted(sim.current_time)


@pytest.mark.unit
def test_a_fall_beyond_five_percent_halts_for_thirty_minutes():
    sim = _session()
    _trade_all(sim, 94.0, 10, 0)
    assert sim.index_engine.index20.value == pytest.approx(940.0)
    assert _halted(sim)
    sim.set_time(_DAY.replace(hour=10, minute=20))
    _board, order, trades = sim.submit_order("AAA", "BUY", 100, price=94.0,
                                             trader_id="B2")
    assert order.status is OrderStatus.REJECTED and not trades
    sim.set_time(_DAY.replace(hour=10, minute=32))
    assert not _halted(sim)


@pytest.mark.unit
def test_the_halt_fires_once_per_session():
    sim = _session()
    _trade_all(sim, 94.0, 10, 0)
    sim.set_time(_DAY.replace(hour=10, minute=40))
    assert not _halted(sim)
    _trade_all(sim, 92.0, 11, 0)       # still more than 5 % below the close
    assert not _halted(sim)


@pytest.mark.unit
def test_the_next_session_can_halt_again():
    sim = _session()
    _trade_all(sim, 94.0, 10, 0)
    sim.end_trading_day()
    assert sim.index_engine.index20.previous_index == pytest.approx(940.0)
    next_day = datetime(2024, 6, 20)
    sim.set_time(next_day.replace(hour=8, minute=45))
    sim.start_trading_day()
    _trade_all(sim, 88.0, 10, 0, day=next_day)   # 940 -> 827.2, a fall of 12 %
    assert _halted(sim)


@pytest.mark.unit
def test_without_an_index_engine_nothing_halts():
    sim = _session(with_index=False)
    _trade_all(sim, 94.0, 10, 0)
    assert sim.index_engine is None and not _halted(sim)


def _open_at(sim, price: float) -> None:
    """Cross the opening auction at ``price`` in every name, then step into
    continuous trading (its first step prices the opening prints)."""
    sim.set_time(_DAY.replace(hour=9, minute=0))
    sim.start_opening_auction()
    for ticker in _TICKERS:
        sim.submit_order(ticker, "SELL", 100, price=price, trader_id="S0")
        sim.submit_order(ticker, "BUY", 100, price=price, trader_id="B0")
    sim.run_opening_auction()
    sim.end_opening_auction()                 # back to continuous matching
    sim.set_time(_DAY.replace(hour=9, minute=31))


@pytest.mark.unit
def test_a_gap_down_open_halts_against_the_previous_close():
    sim = _session()
    _open_at(sim, 94.0)                       # 1000 -> 940 at the open
    assert sim.index_engine.index20.opening_index == pytest.approx(940.0)
    assert _halted(sim)


@pytest.mark.unit
def test_continuous_trading_measures_the_fall_from_the_open():
    """Open 4 % down, then 4.2 % lower: 8 % below the close but not 5 % below
    the open, so no halt."""
    sim = _session()
    _open_at(sim, 96.0)
    assert not _halted(sim)
    _trade_all(sim, 92.0, 10, 0)
    assert sim.index_engine.index20.change_pct == pytest.approx(-8.0)
    assert not _halted(sim)


@pytest.mark.unit
def test_a_fall_from_a_strong_open_halts():
    """Open 5 % up, then 5.7 % lower: 1 % below the close, but more than 5 %
    below the open, so the market halts."""
    sim = _session()
    _open_at(sim, 105.0)
    assert not _halted(sim)
    _trade_all(sim, 99.0, 10, 0)
    assert sim.index_engine.index20.change_from_open_pct == pytest.approx(-5.714, abs=1e-3)
    assert _halted(sim)

