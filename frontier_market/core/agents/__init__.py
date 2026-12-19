"""
FME Market Maker Modes Module
=============================

Timeline-aware market maker implementation, under the market-making rules FME
follows (``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 1.2).

Market Maker Eras:
------------------
- Pre-2014: Broker-Driven Market Making
  - No formal requirements
  - Brokers provide liquidity informally
  - No quote obligations

- Post-2014: Formal Market Makers
  - 100M FMU capital requirement
  - 30M FMU liquid capital
  - Quote obligations (bid/ask within spread limits)
  - Assigned securities
  - Performance monitoring

Components:
-----------
- MarketMakerMode: Enum for MM types
- BrokerDrivenMM: Pre-2014 informal market making
- FormalMarketMaker: Post-2014 regulated MM
- MarketMakerEngine: Coordinator for MM activities

Usage:
------
>>> from frontier_market.core.agents import MarketMakerEngine
>>> from frontier_market.core.regulatory import RegulatoryEngine
>>> regulatory_engine = RegulatoryEngine.for_date("2024-06-19")
>>> mm_engine = MarketMakerEngine(regulatory_engine)
>>> mm_engine.set_reference_price("MZIM", 45.50)
>>> mm_engine.set_reference_price("KIBE", 38.25)
>>> _ = mm_engine.register_market_maker("MM_001", ["MZIM", "KIBE"])
>>> quotes = mm_engine.get_quotes("MM_001")  # ticker -> (bid, ask, bid size, ask size)
>>> sorted(quotes)
['KIBE', 'MZIM']
"""

from .mode import MarketMakerMode
from .broker_driven import BrokerDrivenMM
from .formal import FormalMarketMaker, QuoteObligation
from .engine import MarketMakerEngine

__all__ = [
    "MarketMakerMode",
    "BrokerDrivenMM",
    "FormalMarketMaker",
    "QuoteObligation",
    "MarketMakerEngine",
]
