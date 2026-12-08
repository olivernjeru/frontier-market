"""
Shared Market-Maker Quote Core
==============================

The single quoting "brain" shared by both market-maker implementations:

- :class:`~...kits.market_maker.kit.MarketMakerKit` — the daily, multi-name
  participant behavior that trades in ``MarketSimulation``.
- :class:`~....synthetic.intraday.market_maker.SyntheticMarketMaker` — the
  per-security, intraday research / benchmark MM.

Before this module the two duplicated (and diverged on) the core inventory-aware
quoting logic; the kit in particular had a near-inert inventory skew, no
independent fair value, and only ever quoted an ask once it held settled
inventory (bid-heavy at t=0). Centralizing the math here gives one definition of:

- a single-pole low-pass **fair-value** tracker (``update_fair_value``),
- an **inventory skew** that pulls the quote mid against the held position
  (price units per share),
- a **volatility-scaled half-spread**, floored at one tick and capped at
  ``max_spread`` (``compute_quote``),
- an adverse-selection **toxic-flow** widener (``is_toxic``),
- inventory-limit **side suppression** (don't add to an already-maxed side).

Everything here is a set of pure functions over explicit inputs plus two small
value types (:class:`QuoteParams`, :class:`QuoteResult`); each caller keeps its
own state (the kit per ticker on the participant's account; the synthetic MM in
its ``MMState``). That keeps the two frameworks' very different state containers
intact while guaranteeing identical quoting math. No randomness — deterministic
and replay-safe.

Algorithm / reference
---------------------
Standard inventory-aware market making (Ho-Stoll / Avellaneda-Stoikov family,
simplified): quote symmetrically around a fair value that is skewed toward
mean-zero inventory, with a spread that scales with volatility and widens under
one-sided (toxic) flow. (inventory management) and (two-sided
continuous quoting) ground the behavior for the FME.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ...infrastructure.exact_sum import exact_sum


@dataclass(frozen=True)
class QuoteParams:
    """The shared, tunable quoting knobs (see module docstring)."""

    inventory_skew_coef: float   # price units of mid shift per share of inventory
    spread_vol_coef: float       # half_spread = vol_estimate * this (tick-floored)
    max_inventory: float         # |inventory| beyond which the adding side is cut
    toxic_widen_multiplier: float = 2.0
    toxic_flow_window_bars: int = 30
    fair_value_smoothing: float = 0.10  # low-pass alpha for the fair-value tracker


@dataclass(frozen=True)
class QuoteResult:
    """A computed two-sided quote (prices + which sides are permitted)."""

    quote_mid: float
    half_spread: float
    bid_price: float
    ask_price: float
    allow_bid: bool   # False when long inventory is at/above +max_inventory
    allow_ask: bool   # False when short inventory is at/below -max_inventory


def update_fair_value(prev_fair_value: float, mid: float, smoothing: float) -> float:
    """Single-pole low-pass fair value: ``v_t = (1-a) v_{t-1} + a*mid``.

    The first observation (``prev_fair_value <= 0``) initializes directly.
    """
    if prev_fair_value <= 0.0:
        return mid
    if not (0.0 < smoothing <= 1.0):
        raise ValueError("smoothing must be in (0, 1]")
    return (1.0 - smoothing) * prev_fair_value + smoothing * mid


def is_toxic(recent_signed_flow: Sequence[float], window: int) -> bool:
    """Adverse-selection heuristic: True once the recent window is full and the
    net signed flow is >80 % one-sided (gross-normalized)."""
    if len(recent_signed_flow) < window:
        return False
    net = exact_sum(recent_signed_flow)
    gross = exact_sum(abs(x) for x in recent_signed_flow)
    if gross == 0:
        return False
    return abs(net) / gross > 0.8


def compute_quote(
    *,
    fair_value: float,
    fallback_mid: float,
    inventory: float,
    vol_estimate: float,
    tick_rules,
    max_spread_pct: float,
    params: QuoteParams,
    toxic: bool,
) -> QuoteResult:
    """Compute a two-sided quote from fair value, inventory, and volatility.

    Mirrors the reference inventory-aware MM math (identical for both callers):

        v          = fair_value if > 0 else fallback_mid
        quote_mid  = v - inventory_skew_coef * inventory
        half       = clamp(vol_estimate * spread_vol_coef, tick, max_spread/2)
        half      *= toxic_widen_multiplier   (if toxic, re-capped at max_spread/2)
        bid/ask    = round_to_tick(quote_mid -/+ half), with ask > bid guaranteed

    ``tick_rules`` is any object exposing ``get_tick_size(price)`` and
    ``round_to_tick(price)`` (``core.regulatory.tick_sizes.TickSizeRules``).
    """
    v = fair_value if fair_value > 0.0 else fallback_mid
    quote_mid = v - params.inventory_skew_coef * inventory

    tick = tick_rules.get_tick_size(quote_mid)
    half = max(tick, params.spread_vol_coef * vol_estimate)
    max_half = (max_spread_pct / 2.0) * quote_mid
    half = min(half, max_half)
    if toxic:
        half = min(half * params.toxic_widen_multiplier, max_half)

    bid_price = tick_rules.round_to_tick(quote_mid - half)
    ask_price = tick_rules.round_to_tick(quote_mid + half)
    if ask_price <= bid_price:
        ask_price = tick_rules.round_to_tick(
            bid_price + tick_rules.get_tick_size(bid_price)
        )

    return QuoteResult(
        quote_mid=quote_mid,
        half_spread=half,
        bid_price=bid_price,
        ask_price=ask_price,
        allow_bid=inventory < params.max_inventory,
        allow_ask=inventory > -params.max_inventory,
    )
