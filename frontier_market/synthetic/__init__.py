"""
Synthetic Market Generator
==========================

Generates a fully synthetic market for FME, the fictional exchange whose rules
live in ``frontier_market.core``: non-real tickers, companies and prices.

Purpose:
    - Eliminate real-market data dependence in research outputs.
    - Enable stress / regime-shift scenarios that no single observed history contains.
    - Multiple independent seeded worlds for proper out-of-distribution
      evaluation.
    - Keep the market's frictions (T+3, ticks, halts, fees, etc.): synthetic
      securities trade under the same ``frontier_market.core`` engines.

Modules:
    tickers     -- Deterministic seeded ticker generator; domain-evocative
                   pseudo-tickers.
    securities  -- Synthetic company factory (name, sector, ISIN, outstanding
                   shares, listing-segment assignment).
    prices      -- Calibrated daily price-series simulator.
    intraday    -- Intraday path: sessions, bars, volume profile, L2 book,
                   market maker.
    indices     -- SYN-20/25/10/ASI constituent generation.
    bank        -- Synthetic central bank with policy-rate dynamics.
    macro       -- Latent macro driver (growth/inflation/risk-appetite
                   + Taylor-rule policy target); structural or regime-switching.
    fx          -- FMU exchange-rate process (one or more pairs).
    news        -- Seeded news stream with price impacts.
    corporate_actions -- Dividends, splits, bonus and rights issues, buybacks.
    lifecycle   -- Listing / delisting schedule and the active mask.
    trading_days -- Shared weekday- and holiday-aware date axis.
    world       -- Top-level factory wiring everything together.
    calibration, stylized_facts, validation_report -- Moment targets, the
                   stylized-fact battery and its curves, and its multi-seed
                   report.
    microstructure -- Opt-in L2 books and market-maker quote streams.
    persistence -- JSON and parquet save/load.
    batch       -- Multi-seed world generation.
    demo        -- Runnable end-to-end example.

Invariants:
    - All ISINs use a prefix no country holds (default ``ZZ``, an ISO 3166-1
      user-assigned code), so they are visibly not real.
    - Every synthetic security still validates against frontier_market rules
      (board lot, tick size, listing segment, etc.).
    - Generation is deterministic from a seed.
"""

from .bank import (
    RateSnapshot,
    SyntheticCentralBank,
    simulate_policy_path,
)
from .batch import (
    generate_multi_seed_universes,
    generate_multi_seed_universes_parallel,
    stack_latest_prices,
)
from .calibration import (
    CalibrationReport,
    CouplingDiagnostics,
    StylizedFactTargets,
    MeasuredMoments,
    compute_moments,
    measure_couplings,
    validate_couplings,
    validate_market_calibration,
)
from .indices import (
    IndexBuildResult,
    build_all_indices,
    build_all_reconstituted_series,
    build_syn10,
    build_syn20,
    build_syn25,
    build_syn_asi,
)
from .macro import (
    SECTOR_FX_EXPORT_BETA,
    SECTOR_RATE_DURATION_BETA,
    EquityCoupling,
    MacroConfig,
    MacroEquityConfig,
    MacroState,
    SyntheticMacroEconomy,
    build_equity_coupling,
    simulate_foreign_rate,
    simulate_macro,
)
from .lifecycle import (
    LifecycleConfig,
    LifecycleResult,
    build_lifecycle,
)
from .persistence import (
    SCHEMA_VERSION,
    load_market,
    market_from_dict,
    market_to_dict,
    save_market,
)
from .stylized_facts import (
    StylizedFact,
    StylizedFactError,
    StylizedFactReport,
    StylizedFactThresholds,
    daily_acf_curves,
    daily_excess_kurtosis,
    intraday_volume_profile,
    kurtosis_by_block,
    require_stylized_facts,
    validate_stylized_facts,
)
from .prices import (
    OHLCVBar,
    PriceSimulator,
    simulate_prices,
)
from .securities import (
    FME_SECTORS,
    SyntheticSecuritiesFactory,
    SyntheticSecurity,
    generate_securities,
)
from .tickers import TickerGenerator, generate_tickers
from .world import SyntheticMarket

__all__ = [
    # Tickers
    "TickerGenerator",
    "generate_tickers",
    # Securities
    "SyntheticSecurity",
    "SyntheticSecuritiesFactory",
    "FME_SECTORS",
    "generate_securities",
    # Prices
    "OHLCVBar",
    "PriceSimulator",
    "simulate_prices",
    # Indices
    "IndexBuildResult",
    "build_all_indices",
    "build_all_reconstituted_series",
    "build_syn10",
    "build_syn20",
    "build_syn25",
    "build_syn_asi",
    # Bank
    "RateSnapshot",
    "SyntheticCentralBank",
    "simulate_policy_path",
    # Macro (latent driver)
    "MacroConfig",
    "MacroState",
    "SyntheticMacroEconomy",
    "simulate_macro",
    "MacroEquityConfig",
    "EquityCoupling",
    "build_equity_coupling",
    "simulate_foreign_rate",
    "SECTOR_RATE_DURATION_BETA",
    "SECTOR_FX_EXPORT_BETA",
    # Lifecycle
    "LifecycleConfig",
    "LifecycleResult",
    "build_lifecycle",
    # World
    "SyntheticMarket",
    # Stylized-fact battery
    "StylizedFact",
    "StylizedFactError",
    "StylizedFactReport",
    "StylizedFactThresholds",
    "validate_stylized_facts",
    "require_stylized_facts",
    "daily_acf_curves",
    "daily_excess_kurtosis",
    "kurtosis_by_block",
    "intraday_volume_profile",
    # Calibration
    "StylizedFactTargets",
    "MeasuredMoments",
    "CalibrationReport",
    "compute_moments",
    "validate_market_calibration",
    "CouplingDiagnostics",
    "measure_couplings",
    "validate_couplings",
    # Batch
    "generate_multi_seed_universes",
    "generate_multi_seed_universes_parallel",
    "stack_latest_prices",
    # Persistence
    "SCHEMA_VERSION",
    "market_to_dict",
    "market_from_dict",
    "save_market",
    "load_market",
]
