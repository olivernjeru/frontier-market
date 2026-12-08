"""
FME Market Simulation Package
==============================

A deterministic, era-aware simulator of a fictional frontier stock exchange,
the Frontier Market Exchange (FME).

What this is, and what it is not
--------------------------------
**The Frontier Market Exchange (FME) is fictional.** It is a simulated research
environment. It is not a real exchange and not a replica of one. Its currency (FMU),
securities, companies, indices, participants, regulator and depository are all
invented, and no real market data is used anywhere in this package.

**It is not a trading system.** It routes no orders to any venue, is connected
to nothing, and produces no investment, legal or financial advice. Nothing it
outputs is a statement about any real market.

**Its institutional design, however, is not invented.** The rulebook follows a
real and documented regulatory environment. ``docs/INSTITUTIONAL_DESIGN_SOURCES.md``
gives the source of every institutional rule and parameter, how FME's version
differs where it does, and which values are FME's own design. Several
parameters match their source directly: the 10 % daily price limit (15 % on
the floor before automated trading) with a 5 % recovery-board band, the tick table, the removal of the 100-share board lot
and T+3 settlement.

**The ten regulatory eras follow that environment's development.** Their stages --
informal dealing, voluntary broker association, statutory regulator, floor
trading, automation, central depository, board-lot reform -- and their dates
follow its history. The names, securities and participants are FME's own.

Contains:
- core/: FME simulator, regulatory engine, orderbook, boards, settlement, agents
- participants/: Accounts, archetypes, behaviors + kits (unified participant model; market maker = kits/market_maker)
- simulation/: Self-driving step()/run() loop, replay, snapshots, fast-forward
- frictions/: Fees, bid-ask spreads, market impact (friction engines + config)
- engine/: Config loader and effective-date resolver
- risk/: Market-risk engine (monitors -> policy -> mitigations; AUTONOMOUS/SUPERVISED modes; ENFORCE/OBSERVE)
- synthetic/: Seeded synthetic-world generator
- viz/: Plots of a world, a run, the dated rules and the cost of a trade (needs the visualization extra)
- config/: YAML-driven market data configuration

Versioning
----------
``__version__`` follows semantic versioning. A release that can move the numbers
a default-configuration run produces (a default parameter value, sizing or
execution semantics, a generator default) says so in its release notes.

To identify the exact code behind a result, cite the version together with the
source fingerprint that every run records
(``simulation.provenance.source_fingerprint``): two copies with the same version
can differ, two copies with the same fingerprint cannot.
"""

__version__ = "0.1.0"

from .core import (
    Simulator,
    Timeline,
    get_timeline,
    EraProfile,
    MatchingMode,
    get_era_profile,
    RegulatoryEngine,
    OrderBook,
    Order,
    OrderSide,
    OrderType,
    BoardType,
    BoardManager,
    SettlementEngine,
    MarketMakerEngine,
)
from .frictions.fees import FeeEngine

__all__ = [
    "__version__",
    "Simulator",
    "Timeline",
    "get_timeline",
    "EraProfile",
    "MatchingMode",
    "get_era_profile",
    "RegulatoryEngine",
    "OrderBook",
    "Order",
    "OrderSide",
    "OrderType",
    "BoardType",
    "BoardManager",
    "SettlementEngine",
    "MarketMakerEngine",
    "FeeEngine",
]
