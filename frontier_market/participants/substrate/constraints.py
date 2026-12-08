"""
Constraint Set
==============

Pre-trade constraint checks every participant's orders must pass: position
limits, sector and tier exposure and the approval threshold, from its
archetype, and the short-selling check, from whether it can short in the run.

The exchange enforces these uniformly: a strategy under study and a scripted
retail trader face the same gate, so only rule-compliant strategies trade.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Mapping, Optional, Sequence

from .account import Account
from .order_intent import OrderIntent


@dataclass
class CheckResult:
    """Outcome of a constraint check."""

    ok: bool
    reason: str = ""

    def __bool__(self) -> bool:
        return self.ok


# Sentinel for "no limit".
_NO_LIMIT = None


@dataclass
class ConstraintSet:
    """Trading constraints for a participant.

    Attributes:
        max_position_pct: Max single-name weight (fraction of equity).
        max_sector_pct: Max sector weight (fraction of equity).
        max_tier_exposure: tier-label -> max fraction of equity in that tier.
        can_short_sell: Whether sells beyond settled holdings are allowed.
        can_market_make: Whether two-sided quoting is permitted.
        approval_threshold_fmu: Notional above which a trade needs approval.
        market_neutral: Tags a hedged (long/short) book: its sector and tier
            exposure is measured net (offsetting legs cancel) instead of gross,
            by the limits in :meth:`check_order` and by the risk engine's
            concentration monitor. Per-name limits are unaffected.
    """

    max_position_pct: float = 1.0
    max_sector_pct: float = 1.0
    max_tier_exposure: Mapping[str, float] = field(default_factory=dict)
    can_short_sell: bool = False
    can_market_make: bool = False
    approval_threshold_fmu: Optional[float] = _NO_LIMIT
    market_neutral: bool = False

    def check_order(
        self,
        intent: OrderIntent,
        account: Account,
        prices: Mapping[str, float],
        sector_map: Optional[Mapping[str, str]] = None,
        tier_map: Optional[Mapping[str, str]] = None,
        *,
        open_intents: Sequence[OrderIntent] = (),
        can_short: Optional[bool] = None,
    ) -> CheckResult:
        """Validate an order intent against the constraints, jointly with the
        participant's other open orders.

        Uses ``intent.price`` when set, else the marked price, to value the
        prospective position. Returns the first violation found.

        ``open_intents`` are the participant's orders that are open but not
        yet filled: its resting orders, and orders already accepted earlier in
        the same bar. The limits assume they fill. A buy is checked with the
        open buys in the same name added to the position, and a sell with the
        open sells subtracted. In the sector and tier totals every other name
        counts at the position its open orders could take it to, all its buys
        or all its sells filled, valued at the marked prices: an unfilled order
        never counts as reducing exposure. Several orders that each fit a limit
        therefore cannot exceed it together.

        The sector and tier totals are gross, each position at its absolute
        value, unless the book is ``market_neutral``, when they are net: longs
        and shorts offset. See :meth:`_group_exposure`.

        ``can_short`` is whether this participant can open a short in this
        run: its archetype must allow it and a securities-lending market must
        be attached. ``None`` uses the archetype's ``can_short_sell`` alone.
        A sell by a participant that cannot short must be covered by its free
        settled shares (``Account.settled_holdings``, which excludes shares
        held for open sells).
        """
        price = intent.price if intent.price is not None else prices.get(intent.ticker, 0.0)
        if price <= 0:
            return CheckResult(False, f"no price for {intent.ticker}")

        equity = account.equity(prices)
        if equity <= 0:
            return CheckResult(False, "non-positive equity")

        # Short-selling gate (sells beyond free settled holdings).
        may_short = self.can_short_sell if can_short is None else can_short
        if not intent.is_buy and not may_short:
            if not account.can_sell(intent.ticker, intent.quantity):
                return CheckResult(
                    False, f"short-sell not permitted for {intent.ticker}"
                )

        # Approval threshold on notional.
        notional = price * intent.quantity
        if (
            self.approval_threshold_fmu is not None
            and notional > self.approval_threshold_fmu
        ):
            return CheckResult(
                False,
                f"notional {notional:.0f} exceeds approval threshold "
                f"{self.approval_threshold_fmu:.0f}",
            )

        # Open quantities by name and side. The traded name counts the side
        # this order grows (buys for a buy, sells for a sell); the sector and
        # tier totals count both sides of every other name.
        open_buys: dict = {}
        open_sells: dict = {}
        same_side = 0
        for other in open_intents:
            side = open_buys if other.is_buy else open_sells
            side[other.ticker] = side.get(other.ticker, 0) + other.quantity
            if other.ticker == intent.ticker and other.is_buy == intent.is_buy:
                same_side += other.quantity

        # Prospective post-trade position (buys add, sells subtract), as if
        # every open order on this side fills too.
        signed = intent.quantity + same_side
        if not intent.is_buy:
            signed = -signed
        new_qty = account.holdings.get(intent.ticker, 0.0) + signed
        new_pos_value = abs(new_qty) * price

        # Single-name position limit.
        if new_pos_value > equity * self.max_position_pct + 1e-6:
            return CheckResult(
                False,
                f"position {new_pos_value:.0f} exceeds limit "
                f"{equity * self.max_position_pct:.0f}",
            )

        # Sector exposure limit.
        if sector_map and self.max_sector_pct < 1.0:
            sector = sector_map.get(intent.ticker)
            if sector is not None:
                sector_value = self._group_exposure(
                    [t for t, s in sector_map.items() if s == sector],
                    intent.ticker, new_qty * price, account, prices,
                    open_buys, open_sells,
                )
                if sector_value > equity * self.max_sector_pct + 1e-6:
                    return CheckResult(
                        False, f"sector {sector} exposure exceeds limit"
                    )

        # Liquidity-tier exposure limit.
        if tier_map and self.max_tier_exposure:
            tier = tier_map.get(intent.ticker)
            cap = self.max_tier_exposure.get(tier) if tier else None
            if cap is not None:
                tier_value = self._group_exposure(
                    [t for t, tt in tier_map.items() if tt == tier],
                    intent.ticker, new_qty * price, account, prices,
                    open_buys, open_sells,
                )
                if tier_value > equity * cap + 1e-6:
                    return CheckResult(
                        False, f"tier {tier} exposure exceeds limit {cap:.2f}"
                    )

        return CheckResult(True)

    def _group_exposure(
        self,
        names: Sequence[str],
        traded: str,
        traded_value: float,
        account: Account,
        prices: Mapping[str, float],
        open_buys: Mapping[str, int],
        open_sells: Mapping[str, int],
    ) -> float:
        """Exposure of a sector or tier in FMU, if this order fills.

        ``traded_value`` is the traded name's prospective signed value. Every
        other name in ``names`` is valued twice at its marked price: with all
        its open buys filled and with all its open sells filled.

        * Gross (the default): the sum over names of the larger absolute
          value, which is the largest position any mix of fills can reach in
          that name.
        * Net (``market_neutral``): the larger absolute value of the signed
          sum at its two extremes, every open buy filled or every open sell
          filled. The signed sum is linear in the fills, so its largest
          absolute value over every mix of fills is at one of these two.

        For a book with no short position and open sells within the shares it
        holds, both equal the long value: held shares plus open buys.
        """
        up = down = traded_value
        gross = abs(traded_value)
        for t in names:
            if t == traded:
                continue
            px = prices.get(t, 0.0)
            held = account.holdings.get(t, 0.0)
            buys_filled = (held + open_buys.get(t, 0)) * px
            sells_filled = (held - open_sells.get(t, 0)) * px
            gross += max(abs(buys_filled), abs(sells_filled))
            up += buys_filled
            down += sells_filled
        return max(abs(up), abs(down)) if self.market_neutral else gross
