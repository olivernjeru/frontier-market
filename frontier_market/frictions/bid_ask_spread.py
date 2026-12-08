"""
FME Bid-Ask Spread Model
========================

Quotes a bid and an ask around a mid price from:
1. The tick in force: R2025 Rule 5.9 from 11 September 2006, the floor's
   dealing spreads before (``core/regulatory/tick_sizes.py``).
2. A spread in ticks by liquidity tier (``SPREAD_TICK_MULTIPLIERS``; stylized).
3. Optional widening with volatility, and at the open and the close (stylized).

Tick table from 11 September 2006 (R2025 Rule 5.9):
---------------------------------------------------
- Price < 5.00: 0.01
- Price 5.00 – 10.00: 0.02
- Price 10.00 – 50.00: 0.05
- Price 50.00 – 500.00: 0.25
- Price 500.00 – 1000.00: 1.00
- Price > 1000.00: 5.00

``get_effective_cost`` adds a statutory cost rate to a spread cost: the
maximum totals of the schedule in force from 2016, 2.1 % up to 100,000 FMU and
1.7 % above, whatever the date. The fee engine (``frictions/fees.py``) charges
each era's own schedule.

Sources: ``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, sections 2.1 (ticks), 5.1
(the schedule) and 10.3 (the spread ladder, stylized).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple
import numpy as np

# Canonical tick-size helpers (single source of truth). Re-exported below so
# ``frictions.bid_ask_spread.get_tick_size`` / ``round_to_tick`` keep working.
from ..core.regulatory.tick_sizes import get_tick_size, round_to_tick


class LiquidityTier(Enum):
    """Liquidity tier classification for FME stocks."""
    TIER_1_HIGHLY_LIQUID = "tier_1"
    TIER_2_LIQUID = "tier_2"
    TIER_3_MODERATE = "tier_3"
    TIER_4_ILLIQUID = "tier_4"
    TIER_5_HIGHLY_ILLIQUID = "tier_5"


# Base spread multipliers by liquidity tier (number of ticks per tier).
# Read from the editable friction config (frictions/config/frictions.yaml)
# through the FrictionRegistry; its defaults are the calibrated constants.
from .registry import get_friction_registry as _get_friction_registry

SPREAD_TICK_MULTIPLIERS: Dict[LiquidityTier, int] = {
    LiquidityTier(_tier_value): _ticks
    for _tier_value, _ticks in _get_friction_registry().profile.spread_tick_multipliers.items()
}


# Effective transaction cost rates (FME statutory fees)
TRANSACTION_COSTS = {
    "small": 0.021,    # Up to 100,000 FMU: 2.1%
    "large": 0.017,    # Above 100,000 FMU: 1.7%
    "threshold": 100_000,  # FMU threshold
}


#: The four spread tiers a universe is ranked into, most liquid first.
SPREAD_TIER_BANDS = (
    LiquidityTier.TIER_1_HIGHLY_LIQUID,
    LiquidityTier.TIER_2_LIQUID,
    LiquidityTier.TIER_3_MODERATE,
    LiquidityTier.TIER_4_ILLIQUID,
)


def rank_into_bands(values: Mapping[str, float], bands: Sequence[Any]) -> Dict[str, Any]:
    """Split tickers into equal bands by ``values``, largest first.

    Ties are broken by ticker, so the result is deterministic. The band size is
    the ceiling of ``len(values) / len(bands)``, so an earlier band is never
    smaller than a later one; with fewer tickers than bands, the last bands are
    empty.
    """
    ranked = sorted(values, key=lambda t: (-values[t], t))
    size = max(1, -(-len(ranked) // len(bands)))
    return {t: bands[min(i // size, len(bands) - 1)] for i, t in enumerate(ranked)}


def spread_tiers(liquidity: Mapping[str, float]) -> Dict[str, LiquidityTier]:
    """Spread tiers for a universe, from a liquidity measure per ticker.

    The simulator passes each security's opening market capitalization (shares
    outstanding times initial price), which is known before trading starts. The
    synthetic volume of a security is its shares outstanding times a turnover
    ratio common to all securities, times noise, so its expected traded value is
    proportional to its market capitalization: the ranking is the
    expected-traded-value ranking, using no data from the run itself.
    """
    return rank_into_bands(liquidity, SPREAD_TIER_BANDS)


@dataclass
class BidAskQuote:
    """Represents a bid-ask quote for a security."""
    ticker: str
    bid_price: float
    ask_price: float
    mid_price: float
    spread: float
    spread_bps: float
    tick_size: float
    liquidity_tier: LiquidityTier

    @property
    def half_spread(self) -> float:
        """Half-spread (one-way transaction cost)."""
        return self.spread / 2

    @property
    def half_spread_pct(self) -> float:
        """Half-spread as percentage of mid price."""
        return (self.half_spread / self.mid_price) * 100 if self.mid_price > 0 else 0


class BidAskSpreadModel:
    """
    Models bid-ask spread for FME securities.

    Features:
    - The tick in force (R2025 Rule 5.9; the floor's table before 11 September 2006)
    - Liquidity-tier based spread widths (stylized)
    - Wider spreads at the open and the close, and with volatility (stylized)
    """

    def __init__(
        self,
        liquidity_tiers: Optional[Dict[str, LiquidityTier]] = None,
        volatility_scaling: bool = True,
        time_of_day_effects: bool = True,
    ):
        """
        Initialize spread model.

        Args:
            liquidity_tiers: Ticker-to-tier mapping (see :func:`spread_tiers`); a
                ticker not in it is ``TIER_3_MODERATE``
            volatility_scaling: Whether to widen spreads in high volatility
            time_of_day_effects: Whether to model opening/closing spread patterns
        """
        self.liquidity_tiers = dict(liquidity_tiers or {})
        self.volatility_scaling = volatility_scaling
        self.time_of_day_effects = time_of_day_effects

        # Cache for computed quotes
        self._quote_cache: Dict[str, BidAskQuote] = {}

    def get_liquidity_tier(self, ticker: str) -> LiquidityTier:
        """Get liquidity tier for a ticker."""
        return self.liquidity_tiers.get(ticker, LiquidityTier.TIER_3_MODERATE)

    def set_liquidity_tier(self, ticker: str, tier: LiquidityTier):
        """Set liquidity tier for a ticker."""
        self.liquidity_tiers[ticker] = tier
        # Invalidate cache
        if ticker in self._quote_cache:
            del self._quote_cache[ticker]

    def calculate_spread(
        self,
        ticker: str,
        mid_price: float,
        volatility: Optional[float] = None,
        bar_of_day: int = 3,  # 0-5 for 6 bars per day
        is_trading_halt: bool = False,
        on: Optional[date] = None,
    ) -> BidAskQuote:
        """
        Calculate bid-ask spread for a security.

        Args:
            ticker: Stock ticker
            mid_price: Mid/reference price in FMU
            volatility: Recent price volatility (optional, for scaling)
            bar_of_day: Current intraday bar (0=open, 5=close)
            is_trading_halt: Whether trading is halted
            on: Trading date; selects the tick table (the floor's before 11
                September 2006). ``None`` uses the automated market's table.

        Returns:
            BidAskQuote with bid, ask, and spread info
        """
        if is_trading_halt:
            # No quotes during trading halt
            return BidAskQuote(
                ticker=ticker,
                bid_price=0.0,
                ask_price=0.0,
                mid_price=mid_price,
                spread=0.0,
                spread_bps=0.0,
                tick_size=get_tick_size(mid_price, on),
                liquidity_tier=self.get_liquidity_tier(ticker),
            )

        # Get tick size for this price level
        tick_size = get_tick_size(mid_price, on)

        # Get base spread multiplier from liquidity tier
        tier = self.get_liquidity_tier(ticker)
        base_ticks = SPREAD_TICK_MULTIPLIERS.get(tier, 4)

        # Apply volatility scaling
        spread_ticks = base_ticks
        if self.volatility_scaling and volatility is not None:
            # Higher volatility = wider spread
            # Baseline volatility ~2% daily
            vol_multiplier = 1.0 + max(0, (volatility - 0.02) * 10)
            spread_ticks = int(np.ceil(base_ticks * vol_multiplier))

        # Apply time-of-day effects
        if self.time_of_day_effects:
            # Wider spreads at open and close
            if bar_of_day == 0:  # Opening
                spread_ticks = int(np.ceil(spread_ticks * 1.5))
            elif bar_of_day == 5:  # Closing
                spread_ticks = int(np.ceil(spread_ticks * 1.3))

        # Calculate spread in FMU
        spread = spread_ticks * tick_size
        half_spread = spread / 2

        # Calculate bid and ask (tick-aligned)
        bid_price = round_to_tick(mid_price - half_spread, direction="down", on=on)
        ask_price = round_to_tick(mid_price + half_spread, direction="up", on=on)

        # Ensure minimum spread of 1 tick
        if ask_price <= bid_price:
            ask_price = bid_price + tick_size

        # Recalculate actual spread
        actual_spread = ask_price - bid_price
        actual_mid = (bid_price + ask_price) / 2
        spread_bps = (actual_spread / actual_mid) * 10000 if actual_mid > 0 else 0

        return BidAskQuote(
            ticker=ticker,
            bid_price=bid_price,
            ask_price=ask_price,
            mid_price=actual_mid,
            spread=actual_spread,
            spread_bps=spread_bps,
            tick_size=tick_size,
            liquidity_tier=tier,
        )

    def get_execution_price(
        self,
        ticker: str,
        mid_price: float,
        is_buy: bool,
        quantity: int,
        adtv: float = 100000,
        volatility: Optional[float] = None,
        bar_of_day: int = 3,
    ) -> Tuple[float, float]:
        """
        Get execution price including spread cost.

        Args:
            ticker: Stock ticker
            mid_price: Mid/reference price
            is_buy: True for buy, False for sell
            quantity: Trade quantity
            adtv: Average daily trading volume
            volatility: Recent price volatility
            bar_of_day: Current intraday bar

        Returns:
            (execution_price, spread_cost) tuple
        """
        quote = self.calculate_spread(
            ticker=ticker,
            mid_price=mid_price,
            volatility=volatility,
            bar_of_day=bar_of_day,
        )

        # Base execution price (cross the spread)
        if is_buy:
            base_price = quote.ask_price
        else:
            base_price = quote.bid_price

        # Calculate spread cost
        spread_cost = abs(base_price - mid_price) * quantity

        return base_price, spread_cost

    def get_effective_cost(
        self,
        fmu_value: float,
        spread_cost: float,
    ) -> Dict[str, float]:
        """
        Calculate total effective transaction cost.

        Args:
            fmu_value: Transaction value in FMU
            spread_cost: Bid-ask spread cost

        Returns:
            Dict with cost components
        """
        # Get transaction cost rate based on size
        if fmu_value <= TRANSACTION_COSTS["threshold"]:
            tx_rate = TRANSACTION_COSTS["small"]
        else:
            tx_rate = TRANSACTION_COSTS["large"]

        # Statutory fees (already in fees.py, but we compute for reference)
        statutory_cost = fmu_value * tx_rate

        # Total effective cost
        total_cost = spread_cost + statutory_cost

        return {
            "spread_cost": spread_cost,
            "statutory_cost": statutory_cost,
            "total_cost": total_cost,
            "spread_cost_pct": (spread_cost / fmu_value) * 100 if fmu_value > 0 else 0,
            "total_cost_pct": (total_cost / fmu_value) * 100 if fmu_value > 0 else 0,
        }


# Module-level singleton for convenience
_default_model: Optional[BidAskSpreadModel] = None


def get_spread_model() -> BidAskSpreadModel:
    """Get the default spread model instance."""
    global _default_model
    if _default_model is None:
        _default_model = BidAskSpreadModel()
    return _default_model


def calculate_spread(
    ticker: str,
    mid_price: float,
    volatility: Optional[float] = None,
    bar_of_day: int = 3,
) -> BidAskQuote:
    """Convenience function to calculate spread using default model."""
    return get_spread_model().calculate_spread(
        ticker=ticker,
        mid_price=mid_price,
        volatility=volatility,
        bar_of_day=bar_of_day,
    )
