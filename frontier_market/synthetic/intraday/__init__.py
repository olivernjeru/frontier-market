"""
Synthetic Intraday Generation
=============================

Rule-grounded intraday simulator for the synthetic market.

Layered model (intraday-up, then aggregate to daily):

    sessions -- Trading-day session schedule
    price_path     -- Per-tick true-price simulation
    volume_profile -- U-shape volume + auction concentration
    order_book     -- L2 order book snapshots per tick
    market_maker -- Sophisticated era-aware MM
    bars           -- OHLCV bar aggregation + auction prints

Time-step:
    ``bar_interval_seconds`` is a continuous parameter. Default 60 s
    (a human trader's timescale). Sub-minute values allow research at
    high-frequency cadences; from 1 October 2019 they log a notice
    (sources document, section 2.8). The interval must be positive;
    there is no event-driven (one record per trade) mode.

Era awareness:
    Every component reads from
    :class:`frontier_market.core.regulatory.timeline.Timeline` so
    sessions, MM availability, board lots, price limits and HFT
    policy reflect the era of each simulated date.

See ``intraday/README.md`` for the full model specification with rule
section cross-references.
"""

from .bars import (
    IntradayBar,
    IntradayBarStream,
    VWAP_MIN_VOLUME,
    aggregate_bars,
    aggregate_to_daily,
    build_intraday_bars,
    closing_auction_print,
    opening_auction_print,
)
from .market_maker import (
    DEFAULT_MAX_SPREAD_PCT,
    DEFAULT_MIN_QUANTITY,
    MarketMakerConfig,
    MMQuote,
    MMQuotePair,
    MMQuoteSide,
    MMState,
    MMStatus,
    SyntheticMarketMaker,
)
from .order_book import (
    BookLevel,
    L2BookStream,
    L2Snapshot,
    OrderBookConfig,
    generate_l2_snapshots,
)
from .price_path import (
    NORMAL_BOARD_LIMIT_PCT,
    RECOVERY_BOARD_LIMIT_PCT,
    PathBar,
    PricePath,
    PricePathConfig,
    simulate_intraday_path,
)
from .sessions import (
    SESSION_SCHEDULE_AMENDED,
    SESSION_SCHEDULE_ORIGINAL,
    SESSION_SCHEDULE_CONTINUOUS,
    SESSION_SCHEDULE_CALL_OVER,
    SessionPhase,
    SessionWindow,
    TradingDaySchedule,
    schedule_for_date,
)
from .volume_profile import (
    VolumeBar,
    VolumeProfile,
    VolumeProfileConfig,
    make_volume_profile,
)

__all__ = [
    # sessions
    "SESSION_SCHEDULE_AMENDED",
    "SESSION_SCHEDULE_ORIGINAL",
    "SESSION_SCHEDULE_CONTINUOUS",
    "SESSION_SCHEDULE_CALL_OVER",
    "SessionPhase",
    "SessionWindow",
    "TradingDaySchedule",
    "schedule_for_date",
    # price_path
    "NORMAL_BOARD_LIMIT_PCT",
    "RECOVERY_BOARD_LIMIT_PCT",
    "PathBar",
    "PricePath",
    "PricePathConfig",
    "simulate_intraday_path",
    # order_book
    "BookLevel",
    "L2BookStream",
    "L2Snapshot",
    "OrderBookConfig",
    "generate_l2_snapshots",
    # bars
    "IntradayBar",
    "IntradayBarStream",
    "VWAP_MIN_VOLUME",
    "aggregate_bars",
    "aggregate_to_daily",
    "build_intraday_bars",
    "closing_auction_print",
    "opening_auction_print",
    # market_maker
    "DEFAULT_MAX_SPREAD_PCT",
    "DEFAULT_MIN_QUANTITY",
    "MarketMakerConfig",
    "MMQuote",
    "MMQuotePair",
    "MMQuoteSide",
    "MMState",
    "MMStatus",
    "SyntheticMarketMaker",
    # volume_profile
    "VolumeBar",
    "VolumeProfile",
    "VolumeProfileConfig",
    "make_volume_profile",
]
