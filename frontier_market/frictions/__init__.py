"""
FME Frictions
=============

Single, browsable home for every friction that governs trading on the
Frontier Market Exchange (FME) — i.e. everything that makes trading cost
something or constrains how it can be done. To see or edit what the FME
charges and how it impacts prices, look here.

Friction engines
----------------
- :class:`FeeEngine` (``fees.py``): brokerage, levies, VAT, day-trading
  rebates — timeline-aware, YAML-driven.
- :class:`BidAskSpreadModel` (``bid_ask_spread.py``): liquidity-tier
  spreads, tick-aligned quotes.
- :class:`EnhancedMarketImpactModel` (``market_impact.py``): square-root-law
  price impact and slippage (Toth et al. 2011; Almgren et al. 2005); no
  parameter is fitted to market data.

Regulatory frictions (tick sizes, price limits, board lots, halts) are
deeply coupled to the timeline engine and remain in
``frontier_market.core.regulatory`` — they are cataloged in ``README.md``.

The :class:`FrictionRegistry` (``registry.py``) is the one place that
aggregates the editable friction knobs (see ``config/``).
"""

from __future__ import annotations

from ..core.fee_breakdown import FeeBreakdown
from .fees import FeeEngine
from .maker_taker import (
    MAKER,
    TAKER,
    MakerTakerFeePolicy,
    MakerTakerSchedule,
)
from .bid_ask_spread import (
    LiquidityTier,
    BidAskQuote,
    BidAskSpreadModel,
    get_spread_model,
    calculate_spread,
    get_tick_size,
    round_to_tick,
)
from .market_impact import EnhancedMarketImpactModel
from .registry import FrictionRegistry, FrictionProfile, get_friction_registry

__all__ = [
    "FeeBreakdown",
    "MAKER",
    "TAKER",
    "MakerTakerFeePolicy",
    "MakerTakerSchedule",
    # Fees
    "FeeEngine",
    # Spreads
    "LiquidityTier",
    "BidAskQuote",
    "BidAskSpreadModel",
    "get_spread_model",
    "calculate_spread",
    "get_tick_size",
    "round_to_tick",
    # Market impact
    "EnhancedMarketImpactModel",
    # Registry
    "FrictionRegistry",
    "FrictionProfile",
    "get_friction_registry",
]
