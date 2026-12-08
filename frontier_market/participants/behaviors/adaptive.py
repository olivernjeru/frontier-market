"""
Adaptive liquidity behavior: post or take under a maker/taker fee schedule
==========================================================================

A participant with a simple, transparent liquidity demand (mean reversion toward
an equal-weight target, so it buys and sells) that makes one choice per order:
Post as a maker or take as a taker, given the fee schedule ``schedule``. Use it
with ``build_scenario(maker_taker_policy=...)`` and the same schedule, so the
participant adapts to the fees it pays.

Two fill roles, aligned with the daily loop's two paths:
    - Take  -> a MARKET order: fills at once at the price series +/- half-spread
      + impact (the aggressor path), and pays the taker fee.
    - Post  -> a LIMIT order priced inside the price series (buy below, sell
      above, on the tick grid): it rests and fills only when the day's range
      crosses it (the passive path). It earns the maker fee or rebate, but bears
      fill risk and adverse selection: a resting buy fills only as the price
      falls to it.

Two adaptation margins (deterministic, no learning):

1. The propensity to post rises with the maker-versus-taker incentive:

    post_prob = clip(base_post_prob + adapt_gain * (taker_fee_bps - maker_fee_bps), 0, 1)

2. A maker rebate passes through into a tighter posting distance, the
   neutralization margin of Colliard and Foucault (2012):

    distance_bps = max(post_distance_bps - passthrough_gain * maker_rebate_bps, 0)

   The posted price is snapped to the tick grid (``tick_multiple`` times the
   tick) and must stay at least one grid step inside the price. Where the grid
   binds, pass-through is blocked; this is the mechanism by which tick size makes
   the split between maker and taker fees matter (Foucault, Kadan and Kandel,
   2013; Chao, Yao and Ye, 2019). ``tick_multiple`` 1 is a fine grid; larger
   values coarsen it.

With ``adapt=False`` the participant ignores the schedule on both margins (fixed
``base_post_prob``, fixed distance). The post-or-take choice for each order is a
deterministic hash of (participant id, ticker, day) compared with ``post_prob``:
it varies across participants and orders, but needs no shared random draw, so
runs replay exactly. The price series is shared and exogenous, so changing the
schedule never moves prices.

Whether a large maker rebate pays off is not built in: a rebate raises
``post_prob``, and posted orders fill adversely (a resting buy fills as the
price falls to it), so the fee saving can be offset by worse execution and
unfilled demand.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

from .base import MarketView, buy, personality, sell
from ..substrate.account import Account
from ..substrate.order_intent import OrderIntent
from ..substrate.portfolio import Portfolio
from ...core.orderbook.order import OrderSide, OrderType
from ...frictions.bid_ask_spread import get_tick_size
from ...frictions.maker_taker import MakerTakerSchedule


def _hash01(participant_id: str, ticker: str, day: int) -> float:
    """Deterministic uniform in [0, 1) from (id, ticker, day). No RNG draw, so
    it cannot perturb other agents (counterfactual-safe)."""
    key = f"adapt|{participant_id}|{ticker}|{day}".encode("utf-8")
    return (int.from_bytes(hashlib.sha256(key).digest()[:8], "big") / 2 ** 64)


def _clip(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def _post_price(
    px: float, distance_bps: float, is_buy: bool, tick_multiple: int, on=None,
) -> float:
    """Tick-grid-snapped posting price, at least one grid step inside the tape.

    The grid step is ``tick_multiple`` x the tick at the tape price on the
    trading date ``on`` (Rule 5.9 from 11 September 2006, the floor's spreads
    before; ``None`` is Rule 5.9).
    Snapping toward the tape (ceil for buys, floor for sells) then enforcing a
    one-step minimum is what makes the grid bind for small distances: any
    pass-through beyond the grid floor is blocked (Chao-Yao-Ye mechanism).
    """
    grid = get_tick_size(px, on) * max(1, int(tick_multiple))
    raw = px * (1.0 - distance_bps / 10_000.0) if is_buy else px * (1.0 + distance_bps / 10_000.0)
    if is_buy:
        snapped = min(round(raw / grid) * grid, px - grid)
    else:
        snapped = max(round(raw / grid) * grid, px + grid)
    return round(snapped, 6)


@dataclass
class AdaptiveLiquidityBehavior:
    """Mean-reversion liquidity demand with an adaptive post-vs-take decision."""

    name: str = "adaptive_liquidity"
    schedule: MakerTakerSchedule = field(default_factory=MakerTakerSchedule)
    adapt: bool = True
    universe: Optional[Sequence[str]] = None
    n_target: int = 8                 # equal-weight over the first n_target tickers
    trade_fraction: float = 0.25      # fraction of the gap traded per rebalance
    post_distance_bps: float = 25.0   # how far inside to post as a maker
    base_post_prob: float = 0.5       # fixed post propensity (used when adapt=False)
    adapt_gain: float = 0.05          # d(post_prob)/d(bps of taker-maker incentive)
    passthrough_gain: float = 1.0     # bps of tighter posting per bps of maker rebate
    tick_multiple: int = 1            # posting grid = tick_multiple x Rule 5.9 tick
    min_trade_notional: float = 1000.0

    def post_prob(self) -> float:
        if not self.adapt:
            return _clip(self.base_post_prob, 0.0, 1.0)
        incentive = self.schedule.taker_fee_bps - self.schedule.maker_fee_bps
        return _clip(self.base_post_prob + self.adapt_gain * incentive, 0.0, 1.0)

    def post_distance(self) -> float:
        """Effective posting distance in bps: adaptive agents pass a maker rebate
        through into tighter quotes (up to the grid floor applied in _post_price)."""
        if not self.adapt:
            return self.post_distance_bps
        rebate = max(0.0, -self.schedule.maker_fee_bps)
        return max(0.0, self.post_distance_bps - self.passthrough_gain * rebate)

    def decide(
        self,
        archetype: object,
        account: Account,
        portfolio: Portfolio,
        view: MarketView,
    ) -> List[OrderIntent]:
        if not personality(account, archetype).acts_today(view.day_index, account):
            return []
        universe = [t for t in (self.universe or view.tickers)
                    if view.prices.get(t, 0.0) > 0][: self.n_target]
        if not universe:
            return []

        equity = account.equity(view.prices)
        if equity <= 0:
            return []
        target_val = equity / len(universe)
        pp = self.post_prob()

        orders: List[OrderIntent] = []
        for t in universe:
            px = view.prices[t]
            cur_val = account.holdings.get(t, 0.0) * px
            trade_val = (target_val - cur_val) * self.trade_fraction
            if abs(trade_val) < self.min_trade_notional:
                continue
            qty = int(abs(trade_val) / px)
            if qty <= 0:
                continue
            side_buy = trade_val > 0
            # a SELL needs settled shares (no shorting here); skip if none
            if not side_buy and account.settled_holdings.get(t, 0.0) < qty:
                qty = int(account.settled_holdings.get(t, 0.0))
                if qty <= 0:
                    continue

            post = _hash01(account.participant_id, t, view.day_index) < pp
            if post:
                limit = _post_price(
                    px, self.post_distance(), side_buy, self.tick_multiple,
                    # The dated tick table applies in era-aware runs only.
                    on=view.current_date if view.era_profile is not None else None,
                )
                if limit <= 0:
                    continue
                orders.append(buy(t, qty, limit) if side_buy else sell(t, qty, limit))
            else:  # take: marketable
                orders.append(OrderIntent(
                    t, OrderSide.BUY if side_buy else OrderSide.SELL, qty,
                    price=None, order_type=OrderType.MARKET,
                ))
        return orders
