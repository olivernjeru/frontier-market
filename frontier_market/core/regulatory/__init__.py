"""
FME Regulatory Module
=====================

Timeline-aware regulatory framework: FME's trading rules, in one place, for
every era (sources: ``docs/INSTITUTIONAL_DESIGN_SOURCES.md``).

Timelines Supported:
--------------------
- Pre-1954 to 2001: the OTC, regional, domestic and statutory call-over eras
- 2002 to 10 September 2006 / 11 September 2006 to 2013: floor call-over before
  automation, then automated continuous trading
- 2014 to 6 October 2021: formal market makers
- 7 October 2021 to 2022: share buybacks permitted
- 2023 to 7 August 2025: odd-lot + block-trade boards
- From 8 August 2025: 1 share board lots (current)

Per-era parameters live in the era registry (``era_profile.py``); ``Timeline``
delegates to it.

Components:
-----------
- Timeline: Enum for regulatory eras (stable identifiers)
- EraProfile / get_era_profile: per-era parameter table + date resolution
- MatchingMode: market microstructure mode (OTC dealer / call-over / continuous)
- RegulatoryEngine: Main rules engine
- BoardLotRules: Board lot configuration per timeline
- TickSizeRules: Price spread requirements
- PriceLimitRules: Daily price movement limits
- TradingSessionRules: Trading hours and auction timing
- ReferencePriceEngine: VWAP reference price
"""

from .timeline import (
    Timeline,
    get_timeline,
    settlement_cycle_for_date,
    hft_prohibited_for_date,
)
from .era_profile import (
    EraProfile,
    MatchingMode,
    ERA_PROFILES,
    get_era_profile,
    get_era_profile_by_id,
    dividend_wht_on,
    foreign_investors_allowed_on,
    normal_board_limit_on,
    settlement_is_physical_on,
)
from .engine import RegulatoryEngine
from .board_lots import (
    BoardLotRules,
    BoardType,
    BLOCK_TRADE_MAX_PCT,
    BLOCK_TRADE_HIGH_VALUE_MIN_PCT,
    BLOCK_TRADE_LOW_VALUE_MIN_PCT,
    BLOCK_TRADE_VALUE_THRESHOLD,
)
from .tick_sizes import TickSizeRules
from .price_limits import PriceLimitRules
from .trading_sessions import TradingSessionRules, TradingSession, OrderValidity
from .reference_price import ReferencePriceEngine, TradeSummary
from .listing_segment import ListingSegment, SecurityListing
from .calendar import MarketCalendar, frontier_public_holidays

__all__ = [
    "Timeline",
    "get_timeline",
    "settlement_cycle_for_date",
    "hft_prohibited_for_date",
    "EraProfile",
    "MatchingMode",
    "ERA_PROFILES",
    "get_era_profile",
    "get_era_profile_by_id",
    "dividend_wht_on",
    "foreign_investors_allowed_on",
    "normal_board_limit_on",
    "settlement_is_physical_on",
    "RegulatoryEngine",
    "BoardLotRules",
    "BoardType",
    "TickSizeRules",
    "PriceLimitRules",
    "TradingSessionRules",
    "TradingSession",
    "OrderValidity",
    "ReferencePriceEngine",
    "TradeSummary",
    "ListingSegment",
    "SecurityListing",
    "MarketCalendar",
    "frontier_public_holidays",
]
