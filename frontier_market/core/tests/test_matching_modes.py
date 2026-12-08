"""
Tests for the pre-electronic matching primitives:
- ``call_over.clear_call_over`` (single-price max-volume batch auction), and
- ``dealer_market.DealerMarket`` (OTC inventory + search + bargaining).
"""

from __future__ import annotations

import random

import pytest

from frontier_market.core.orderbook.call_over import (
    CallOverIntent,
    clear_call_over,
)
from frontier_market.core.orderbook.dealer_market import (
    DealerMarket,
    DealerMarketConfig,
    dealer_config_for_era,
)
from frontier_market.core.regulatory import get_era_profile


@pytest.mark.unit
class TestCallOver:
    def test_single_clearing_price_max_volume(self):
        # Buyers up to 102, sellers down to 99 -> they cross; clearing maximizes
        # matched volume within the +/-10% band around 100.
        intents = [
            CallOverIntent(key="b1", is_buy=True, quantity=100, price=101.0),
            CallOverIntent(key="b2", is_buy=True, quantity=50, price=99.0),
            CallOverIntent(key="s1", is_buy=False, quantity=80, price=99.0),
            CallOverIntent(key="s2", is_buy=False, quantity=60, price=101.0),
        ]
        res = clear_call_over(intents, reference_price=100.0)
        assert res.clearing_price is not None
        assert res.matched_quantity > 0
        # All fills execute at the single clearing price.
        assert {f.price for f in res.fills} == {res.clearing_price}
        # Matched quantity equals total filled per side.
        buy_filled = sum(f.quantity for f in res.fills if f.key.startswith("b"))
        sell_filled = sum(f.quantity for f in res.fills if f.key.startswith("s"))
        assert buy_filled == res.matched_quantity == sell_filled

    def test_no_cross_returns_empty(self):
        # Best bid 98 < best ask 102 -> no crossing.
        intents = [
            CallOverIntent(key="b", is_buy=True, quantity=100, price=98.0),
            CallOverIntent(key="s", is_buy=False, quantity=100, price=102.0),
        ]
        res = clear_call_over(intents, reference_price=100.0)
        assert res.matched_quantity == 0
        assert res.fills == []

    def test_market_orders_cross_at_reference(self):
        intents = [
            CallOverIntent(key="b", is_buy=True, quantity=70, price=None),
            CallOverIntent(key="s", is_buy=False, quantity=100, price=None),
        ]
        res = clear_call_over(intents, reference_price=50.0)
        assert res.clearing_price == 50.0
        assert res.matched_quantity == 70  # min(demand 70, supply 100)

    def test_heavy_side_rationed_by_priority(self):
        # Demand 200 vs supply 100 -> sells fill fully, buys rationed to 100 by
        # price priority (the 120-priced buy beats the 101-priced buy).
        intents = [
            CallOverIntent(key="b_hi", is_buy=True, quantity=100, price=120.0),
            CallOverIntent(key="b_lo", is_buy=True, quantity=100, price=101.0),
            CallOverIntent(key="s", is_buy=False, quantity=100, price=99.0),
        ]
        res = clear_call_over(intents, reference_price=100.0, price_band=0.30)
        assert res.matched_quantity == 100
        filled = {f.key: f.quantity for f in res.fills}
        assert filled.get("b_hi", 0) == 100  # priority buy fills fully
        assert filled.get("b_lo", 0) == 0    # rationed out


@pytest.mark.unit
class TestDealerMarket:
    def test_buy_pays_above_sell_receives_below_mid(self):
        d = DealerMarket(DealerMarketConfig(contact_probability=1.0, bargaining_power=0.0))
        rng = random.Random(0)
        buy = d.negotiate(side_is_buy=True, quantity=10, mid=100.0, rng=rng)
        d2 = DealerMarket(DealerMarketConfig(contact_probability=1.0, bargaining_power=0.0))
        sell = d2.negotiate(side_is_buy=False, quantity=10, mid=100.0, rng=rng)
        assert buy is not None and sell is not None
        assert buy.price > 100.0   # agent buys at the ask
        assert sell.price < 100.0  # agent sells at the bid

    def test_search_failure_returns_none(self):
        d = DealerMarket(DealerMarketConfig(contact_probability=0.0))
        assert d.negotiate(True, 10, 100.0, random.Random(0)) is None

    def test_inventory_shifts_quotes(self):
        # After the dealer accumulates a long inventory (agent keeps selling to
        # it), its reservation price falls, so subsequent quotes are lower.
        d = DealerMarket(DealerMarketConfig(contact_probability=1.0, inventory_aversion=0.2))
        bid0, ask0 = d.quote(100.0)
        rng = random.Random(1)
        for _ in range(20):
            d.negotiate(side_is_buy=False, quantity=1000, mid=100.0, rng=rng)  # agent sells -> dealer long
        assert d.inventory > 0
        bid1, ask1 = d.quote(100.0)
        assert ask1 < ask0 and bid1 < bid0  # quotes drift down with long inventory

    def test_inventory_cap_declines(self):
        d = DealerMarket(DealerMarketConfig(contact_probability=1.0, max_inventory=100.0))
        rng = random.Random(2)
        # Agent sells 200 -> dealer would go +200 long, beyond the 100 cap.
        assert d.negotiate(side_is_buy=False, quantity=200, mid=100.0, rng=rng) is None

    def test_era_config_ties_to_friction_scalars(self):
        pre = get_era_profile("1940-01-01")     # PRE_1954: spread x4, no_trade 0.6
        cfg = dealer_config_for_era(pre, base_half_spread=0.02)
        assert cfg.base_half_spread == pytest.approx(0.08)        # 0.02 * 4
        assert cfg.contact_probability == pytest.approx(0.4)      # 1 - 0.6
