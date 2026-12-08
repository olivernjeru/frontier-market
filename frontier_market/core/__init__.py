"""
FME Core: the Exchange Engine
=============================

The exchange itself: FME's trading rules for every era, the order book and its
matching, the boards, settlement and buy-ins, securities lending, the indices,
corporate actions, market makers and the compliance checks made at trade time.
The rules follow the trading rules the sources document cites
(``docs/INSTITUTIONAL_DESIGN_SOURCES.md``); the rest of the package reads them
from here.

Subpackages:
------------
- regulatory/        - the rules by era: board lots, ticks, price limits,
                       sessions, reference prices, the calendar (``EraProfile``)
- orderbook/         - the limit order book, matching, call-over and dealer markets
- boards/            - the normal, odd-lot, block-trade and recovery boards
- settlement/        - T+N settlement and buy-ins
- slb/               - securities lending and borrowing, covered short selling
- indices/           - the four indices and their maintenance
- corporate_actions/ - dividends, splits, bonus and rights issues, buybacks
- agents/            - market-maker modes
- market_making/     - the quoting arithmetic market makers share
- compliance/        - trade-time anti-money-laundering checks
- data/              - the securities registry

Usage:
------
>>> from datetime import date
>>> from frontier_market.core import build_exchange_session
>>> report = build_exchange_session(
...     session_date=date(2024, 6, 19),
...     securities={"MZIM": 100.0, "KIBE": 50.0},
...     seed=7,
... ).run()
"""

# Regulatory framework
from .regulatory import (
    Timeline,
    get_timeline,
    EraProfile,
    MatchingMode,
    get_era_profile,
    RegulatoryEngine,
    BoardLotRules,
    TickSizeRules,
    PriceLimitRules,
    TradingSessionRules,
    TradingSession,
    ReferencePriceEngine,
)

# Order book
from .orderbook import (
    Order,
    OrderSide,
    OrderType,
    OrderStatus,
    PriceLevel,
    OrderBook,
    MatchingEngine,
)

# Boards
from .boards import (
    BoardType,
    BoardManager,
)

# Settlement
from .settlement import (
    SettlementEngine,
    SettlementObligation,
    SettlementStatus,
    BuyInProcessor,
    BuyInResult,
)

# Market makers
from .agents import (
    MarketMakerMode,
    BrokerDrivenMM,
    FormalMarketMaker,
    QuoteObligation,
    MarketMakerEngine,
)

# Main Simulator
from .simulator import Simulator

# The turnkey driver of an order-book session.
from .exchange_session import (
    ExchangeSession,
    ExchangeSessionReport,
    build_exchange_session,
)

# Core exports
__all__ = [
    "ExchangeSession",
    "ExchangeSessionReport",
    "build_exchange_session",
    # Main entry point
    "Simulator",
    # Regulatory framework
    "Timeline",
    "get_timeline",
    "EraProfile",
    "MatchingMode",
    "get_era_profile",
    "RegulatoryEngine",
    "BoardLotRules",
    "TickSizeRules",
    "PriceLimitRules",
    "TradingSessionRules",
    "TradingSession",
    "ReferencePriceEngine",
    # Order book
    "Order",
    "OrderSide",
    "OrderType",
    "OrderStatus",
    "PriceLevel",
    "OrderBook",
    "MatchingEngine",
    # Boards
    "BoardType",
    "BoardManager",
    # Settlement
    "SettlementEngine",
    "SettlementObligation",
    "SettlementStatus",
    "BuyInProcessor",
    "BuyInResult",
    # Market makers
    "MarketMakerMode",
    "BrokerDrivenMM",
    "FormalMarketMaker",
    "QuoteObligation",
    "MarketMakerEngine",
]
