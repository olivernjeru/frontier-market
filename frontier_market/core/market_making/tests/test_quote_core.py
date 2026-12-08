"""Unit tests for the shared market-maker quote core."""

from __future__ import annotations

import pytest

from frontier_market.core.market_making import (
    QuoteParams,
    compute_quote,
    is_toxic,
    update_fair_value,
)
from frontier_market.core.regulatory.tick_sizes import TickSizeRules

TICKS = TickSizeRules()


def _params(**kw):
    base = dict(inventory_skew_coef=0.01, spread_vol_coef=2.0, max_inventory=1_000.0)
    base.update(kw)
    return QuoteParams(**base)


def _quote(inventory=0.0, vol=0.5, fair_value=100.0, toxic=False, **pkw):
    return compute_quote(
        fair_value=fair_value, fallback_mid=100.0, inventory=inventory,
        vol_estimate=vol, tick_rules=TICKS, max_spread_pct=0.10,
        params=_params(**pkw), toxic=toxic,
    )


# ---------------------------------------------------------------- fair value


def test_fair_value_first_observation_initializes():
    assert update_fair_value(0.0, 100.0, 0.10) == 100.0
    assert update_fair_value(-5.0, 100.0, 0.10) == 100.0


def test_fair_value_lowpass():
    assert update_fair_value(100.0, 110.0, 0.10) == pytest.approx(101.0)


def test_fair_value_bad_smoothing_raises_once_initialized():
    with pytest.raises(ValueError):
        update_fair_value(100.0, 110.0, 0.0)
    with pytest.raises(ValueError):
        update_fair_value(100.0, 110.0, 1.5)


# ------------------------------------------------------------------- toxic


def test_toxic_window_not_full_is_false():
    assert is_toxic([1.0] * 5, window=30) is False


def test_toxic_one_sided_flow_is_true():
    assert is_toxic([1.0] * 30, window=30) is True


def test_toxic_balanced_flow_is_false():
    assert is_toxic([1.0, -1.0] * 15, window=30) is False


# ------------------------------------------------------------------- quote


def test_quote_symmetric_when_flat():
    q = _quote(inventory=0.0, inventory_skew_coef=0.0)
    assert q.quote_mid == pytest.approx(100.0)
    assert q.bid_price < q.ask_price
    assert q.allow_bid and q.allow_ask


def test_long_inventory_skews_mid_down():
    flat = _quote(inventory=0.0)
    long_ = _quote(inventory=500.0)
    assert long_.quote_mid < flat.quote_mid
    assert long_.bid_price <= flat.bid_price
    assert long_.ask_price <= flat.ask_price


def test_side_suppression_at_inventory_limits():
    assert _quote(inventory=1_000.0).allow_bid is False    # at +max -> no more buying
    assert _quote(inventory=-1_000.0).allow_ask is False   # at -max -> no more selling
    assert _quote(inventory=0.0).allow_bid and _quote(inventory=0.0).allow_ask


def test_half_spread_floored_at_tick_and_capped():
    # Zero vol -> half-spread floored at one tick (ask one tick above bid).
    z = _quote(vol=0.0, inventory_skew_coef=0.0)
    assert z.ask_price > z.bid_price
    # Huge vol -> capped at max_spread_pct/2 of the mid (5% of 100 = 5).
    big = _quote(vol=1e6, inventory_skew_coef=0.0)
    assert big.half_spread == pytest.approx(5.0, rel=0.05)


def test_toxic_widens_half_spread():
    calm = _quote(vol=0.5, toxic=False, inventory_skew_coef=0.0)
    tox = _quote(vol=0.5, toxic=True, inventory_skew_coef=0.0)
    assert tox.half_spread >= calm.half_spread
