"""
Call-Over Batch Auction (the call-over decades, 1954 to 10 September 2006)
==========================================================================

Before electronic continuous trading (the 2006 ATS), the exchange traded by
*call-over*: securities were called one at a time and brokers cried bids and
offers, which crossed at a single clearing price per call. There was no
continuous book — a security traded once (or a few times) per session at one
price, and only the matched volume traded; the rest went unfilled.

This module provides a lightweight, order-book-free clearing over the daily
tape loop's participant intents (it does not need the full :class:`Order`
machinery). The clearing price is found by the same maximum-matched-volume rule
the electronic opening auction uses: the price that maximizes
crossed volume, constrained to a band around the reference (tape) price, with
ties broken toward the reference.

Methodology: single-price call auction / maximum-volume
clearing (a.k.a. uniform-price double auction). All crossing trades execute at
one clearing price; the heavy side is rationed by price priority (best-priced
orders fill first). This mirrors ``core/orderbook/matching.py::run_auction`` but
operates on plain (side, quantity, price) intents so the tape-driven loop can
batch-clear a day's flow.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, List, Optional


@dataclass
class CallOverIntent:
    """One order entering the call. ``price=None`` means a market order."""

    key: Any            # caller's handle (e.g. (participant, intent))
    is_buy: bool
    quantity: int
    price: Optional[float] = None


@dataclass
class CallOverFill:
    key: Any
    quantity: int       # filled quantity (<= requested; heavy side may ration)
    price: float


@dataclass
class CallOverResult:
    clearing_price: Optional[float]
    matched_quantity: int
    fills: List[CallOverFill] = field(default_factory=list)


def _demand_at(intents: List[CallOverIntent], price: float) -> int:
    """Buy quantity willing to trade at ``price`` (market buys always cross)."""
    return sum(
        i.quantity for i in intents
        if i.is_buy and (i.price is None or i.price >= price)
    )


def _supply_at(intents: List[CallOverIntent], price: float) -> int:
    """Sell quantity willing to trade at ``price`` (market sells always cross)."""
    return sum(
        i.quantity for i in intents
        if (not i.is_buy) and (i.price is None or i.price <= price)
    )


def clear_call_over(
    intents: List[CallOverIntent],
    reference_price: float,
    price_band: float = 0.10,
) -> CallOverResult:
    """Clear a single call at the maximum-matched-volume price.

    Args:
        intents: all buy/sell intents entering this call (one ticker).
        reference_price: tape reference (prev close / today's close); the
            clearing price is constrained to ``[ref*(1-band), ref*(1+band)]``.
        price_band: half-width of the allowed price band (default +/-10%,
            the current Normal-Board daily limit; the run loop passes the
            day's limit, 15 % in the call-over eras).

    Returns:
        :class:`CallOverResult` with the clearing price, total matched quantity
        and per-intent fills (all at the clearing price). Empty when nothing
        crosses.
    """
    if reference_price <= 0 or not intents:
        return CallOverResult(clearing_price=None, matched_quantity=0)

    lo, hi = reference_price * (1.0 - price_band), reference_price * (1.0 + price_band)

    # Candidate clearing prices: limit prices within the band, plus the
    # reference itself (so an all-market call still clears at the reference).
    candidates = {reference_price}
    for i in intents:
        if i.price is not None and lo <= i.price <= hi:
            candidates.add(i.price)

    best_price: Optional[float] = None
    best_volume = 0
    for p in sorted(candidates):
        volume = min(_demand_at(intents, p), _supply_at(intents, p))
        if volume > best_volume or (
            volume == best_volume and volume > 0 and best_price is not None
            and abs(p - reference_price) < abs(best_price - reference_price)
        ):
            best_volume, best_price = volume, p

    if not best_volume or best_price is None:
        return CallOverResult(clearing_price=None, matched_quantity=0)

    # Crossing intents at the clearing price.
    buys = [i for i in intents if i.is_buy and (i.price is None or i.price >= best_price)]
    sells = [i for i in intents if (not i.is_buy) and (i.price is None or i.price <= best_price)]
    # Price priority on each side: best-priced first (market orders are best).
    buys.sort(key=lambda i: (-(float("inf") if i.price is None else i.price)))
    sells.sort(key=lambda i: (float("inf") if i.price is None else i.price))

    fills: List[CallOverFill] = []
    # Allocate exactly ``best_volume`` to each side by price priority (the heavy
    # side rations; the light side fills fully).
    for side in (buys, sells):
        remaining = best_volume
        for i in side:
            if remaining <= 0:
                break
            q = min(i.quantity, remaining)
            if q > 0:
                fills.append(CallOverFill(key=i.key, quantity=q, price=best_price))
                remaining -= q

    return CallOverResult(
        clearing_price=best_price, matched_quantity=best_volume, fills=fills
    )


__all__ = ["CallOverIntent", "CallOverFill", "CallOverResult", "clear_call_over"]
