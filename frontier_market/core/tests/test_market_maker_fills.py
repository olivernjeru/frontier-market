"""A registered market maker's fills move its inventory and realized profit.

``Simulator._record_trade`` books every trade a registered maker is party to
through ``MarketMakerEngine.update_inventory``: inventory, and realized profit on
an average-cost basis (open inventory is not marked to market). The statistics
in ``Simulator.get_market_state()`` report it. Dates are trading days.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from frontier_market.core.agents.broker_driven import BrokerDrivenMM
from frontier_market.core.agents.formal import FormalMarketMaker
from frontier_market.core.simulator import Simulator


@pytest.mark.unit
def test_average_cost_realized_profit_by_hand():
    sim = Simulator.for_date("2024-06-19")
    sim.add_security("MZIM", reference_price=11.0)
    sim.register_market_maker("MM_1", assigned_securities=["MZIM"])
    engine = sim.mm_engine
    engine.update_inventory("MM_1", "MZIM", 100, True, 10.0)    # long 100 at 10
    engine.update_inventory("MM_1", "MZIM", 100, True, 12.0)    # long 200, average 11
    engine.update_inventory("MM_1", "MZIM", 150, False, 13.0)   # closes 150: +300
    engine.update_inventory("MM_1", "MZIM", 100, False, 9.0)    # closes 50 (-100), short 50 at 9
    engine.update_inventory("MM_1", "MZIM", 50, True, 8.0)      # closes the short: +50

    maker = engine.get_market_maker("MM_1")
    assert maker.inventory == {"MZIM": 0}
    assert maker.current_daily_pnl == pytest.approx(300.0 - 100.0 + 50.0)


def _session(on: str):
    sim = Simulator.for_date(on)
    sim.add_security("MZIM", reference_price=100.0)
    maker = sim.register_market_maker("MM_1", assigned_securities=["MZIM"])
    day = datetime.strptime(on, "%Y-%m-%d")
    sim.set_time(day.replace(hour=8, minute=45))
    sim.start_trading_day()
    sim.set_time(day.replace(hour=10, minute=0))
    return sim, maker


def _maker_sells_300_then_buys_100(sim):
    sim.submit_order("MZIM", "SELL", 300, price=100.0, trader_id="MM_1")
    sim.submit_order("MZIM", "BUY", 300, price=100.0, trader_id="TK_1")
    sim.submit_order("MZIM", "BUY", 100, price=98.0, trader_id="MM_1")
    sim.submit_order("MZIM", "SELL", 100, price=98.0, trader_id="TK_2")


@pytest.mark.unit
def test_a_formal_makers_fills_show_in_the_market_state():
    sim, maker = _session("2024-06-19")
    assert isinstance(maker, FormalMarketMaker)
    _maker_sells_300_then_buys_100(sim)

    stats = sim.get_market_state()["market_makers"]["formal"]["MM_1"]
    assert stats["positions"] == {"MZIM": -200}
    assert stats["current_daily_pnl"] == pytest.approx(100 * (100.0 - 98.0))
    assert "obligations" not in stats and "compliance" not in stats


@pytest.mark.unit
def test_a_broker_driven_makers_fills_show_in_the_market_state():
    sim, maker = _session("2010-06-15")
    assert isinstance(maker, BrokerDrivenMM)
    _maker_sells_300_then_buys_100(sim)

    stats = sim.get_market_state()["market_makers"]["broker_driven"]["MM_1"]
    assert stats["positions"] == {"MZIM": -200}
    assert stats["inventory_shares"] == 200
    assert stats["total_trades"] == 2
    assert stats["total_pnl"] == pytest.approx(200.0)


@pytest.mark.unit
def test_a_trade_between_two_others_books_nothing_for_the_maker():
    sim, maker = _session("2024-06-19")
    sim.submit_order("MZIM", "SELL", 100, price=100.0, trader_id="TK_1")
    sim.submit_order("MZIM", "BUY", 100, price=100.0, trader_id="TK_2")
    assert maker.inventory == {} and maker.current_daily_pnl == 0.0
