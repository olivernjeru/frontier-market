---
title: "frontier_market"
subtitle: "A Deterministic, Era-Aware Simulator of a Fictional Frontier Stock Exchange --- Complete Technical Reference"
author: "Oliver Njeru"
lang: en-US
document:
  id: frontier-market-technical-reference
  version: "0.1.1"
  status: current
  scope: "frontier_market and all of its contents"
  method: "mechanical extraction from source; see Section 1.4"
package:
  name: frontier_market
  version: "0.1.1"
  python_requires: ">=3.11"
  license: Apache-2.0
counts:
  modules_live: 167
  modules_test: 173
  loc_live: 45014
  loc_test: 34608
  eras: 10
  archetypes: 11
  behaviors: 13
  roster_presets: 4
  public_api_names: 355
  subpackages: 26
abstract: |
  frontier_market is a deterministic, era-aware simulator of a synthetic frontier
  stock exchange. It generates its own securities, prices, macroeconomy, news and
  corporate actions; runs a population of heterogeneous participants against them
  under regulatory and cost frictions; and enforces exchange rules spanning ten
  regulatory eras from a pre-1954 over-the-counter dealer market to a modern
  continuous limit order book. The exchange is fictional --- its names,
  securities, companies, currency and prices are invented, and it is not a trading
  system --- but its institutional design is not: the rulebook, and the dates of
  its rule changes, follow the rules of Kenya's capital markets, and the sources
  document (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`) gives the source of every
  institutional rule and parameter and where FME differs. No real market data is
  used anywhere.
  Two parallel
  execution models are provided --- a daily tape-driven loop whose counterfactual
  replay is exact from 11 September 2006, and an exchange-grade order book with genuine bilateral
  counterparties --- and the document explains why they are kept separate.
  Determinism is enforced by frozen fingerprints. Every count, interface and
  module entry here is extracted from the code; every measured figure names the
  run that produced it.
---

# Document control

<!-- BEGIN GENERATED: document-control -->

| Field | Value |
| :------------------------ | :---------------------------------------------------------------- |
| Package | `frontier_market` |
| Package version | `0.1.1` |
| Document version | 1.0 |
| Scope | `frontier_market` and every directory beneath it |
| Method | mechanical extraction from source (§1.4) |
| Source fingerprint | `70ae3eedbec753eb802ff417c34e3649` `c863f837ced00fcd310f7c02d2676777` |
| Live modules | 167 (45,014 lines) |
| Test modules | 173 (34,608 lines) |
| Regulatory eras | 10 |
| Participant archetypes | 11 |
| Registered behaviors | 13 |
| Public API names | 355 |
| Generator | `frontier_market/docs/build_reference.py` |
| Manifest | `frontier_market/docs/frontier_market.capabilities.json` |
| Currency guard | `frontier_market/tests/test_technical_reference_is_current.py` |

<!-- END GENERATED: document-control -->

Every value in the table above is extracted from the code by
`frontier_market/docs/build_reference.py` and re-checked by
`frontier_market/tests/test_technical_reference_is_current.py`. If any of them
is wrong, that test fails.

---

# Part I --- Overview

## 1. Introduction

### 1.1 What `frontier_market` is

`frontier_market` is a deterministic, era-aware simulator of a fictional frontier
stock exchange, the **Frontier Market Exchange (FME)**. It models the equity market:
trading in a dealer market, a call-over or a continuous order book; price limits and
halts; settlement and buy-ins; securities lending; fees and taxes; indices; corporate
actions; and an anti-money-laundering gate. It generates its own securities, prices,
macroeconomic state, policy rate, exchange rates and news. It does not model bonds,
derivatives or market surveillance.

The FME quotes in the **Frontier Market Unit (FMU)**. The FME is fictional. Its rules, era boundaries
and institutions follow the documented history of a frontier equity market,
Kenya's in this version --- founding as an association of stockbrokers, a
regional multi-country phase, the collapse of that bloc, the arrival of a
statutory regulator, and electronic automation --- but the exchange, its
securities, its companies and its participants do not exist.

Four things distinguish it from a generic backtester:

1. **It generates its own world.** Prices, volumes, sectors, issued shares,
   corporate actions, a central bank, a latent macroeconomy, FX, news flow and
   listing/delisting lifecycles are all produced from a seed
   (`synthetic/world.py::SyntheticMarket`). There is no data dependency and no
   license to acquire.
2. **It is era-aware.** Ten regulatory eras are encoded as immutable records
   (`core/regulatory/era_profile.py::ERA_PROFILES`). The era sets how trades
   clear, what the board lot and the daily price limit are, which participant
   archetypes may exist and what the friction multipliers are; rules that change
   on their own dates (the settlement cycle, dividend tax, ticks, session hours
   and the AML gate) follow dated schedules.
3. **It is deterministic and the determinism is enforced.** Identical seed and
   inputs produce byte-identical output, verified across processes under varied
   `PYTHONHASHSEED`, and pinned by frozen SHA-256 fingerprints of complete runs
   (`simulation/tests/test_run_fingerprint.py`).
4. **It models frictions as first-class objects.** Fees resolved by effective
   date from statutory schedules, bid-ask spreads, a square-root market-impact
   law, board lots, tick sizes, price limits, settlement cycles, physical
   certificate handling before dematerialization, and withholding tax.

### 1.2 What `frontier_market` is not

Stating this precisely matters more than the capability list, because most
misuse comes from over-reading the scope.

- **It is not a source of real market data.** Every price is synthetic. No
  result obtained here is a statement about any real exchange, index or
  security.
- **It is not a tick-faithful reconstruction of history.** The pre-1954 dealer
  market is a stylization combining three named academic frameworks
  (Section 21), chosen to be tractable, not archival.
- **It is not a live trading system.** There is no venue connectivity, no order
  gateway and no risk system intended for capital at risk.
- **It is not a compliance product.** Its pre- and post-trade compliance checks
  model a regulatory regime for research and training. They are not fit for
  regulatory filing.

### 1.3 Scope of this document

This document covers `frontier_market` and every directory beneath
it.

It does not cover the repository-level `tests/` layer or `ARCHITECTURE.drawio`,
except where those bear directly on `frontier_market`.

Why the market's rules are what they are, what each one trades off, and what
follows from it in a run, is the subject of `docs/MARKET_DESIGN.md`. A short guide
for readers who do not write code is `docs/FME_EXPLAINED.md`.

### 1.4 How this document was produced, and why that matters {#method}

**Every mechanical fact here is extracted from the code, not transcribed from
other documentation.** Facts come from three sources, in this order of authority:

| Source | What it establishes | Mechanism |
| :---------- | :------------------------------------------------------ | :----------------------- |
| Static AST extraction | module inventory, LOC, classes, functions, import graph | `docs/build_reference.py`, `ast` module |
| Live introspection | `__all__` surfaces, enum members, dataclass fields, constructor defaults, era/archetype/behavior registries | `importlib` + `inspect` on the imported package |
| Measured runs | test outcomes, per-era trade counts, fee breakdowns | executed and recorded, with the command given |

Claims that could not be established by one of those three routes are either
omitted, or confined to **Part VI**, which is labeled as derived content and
is not code-verified.

**Two kinds of measurement appear in this document, and they are distinguished.**
Figures introduced as *measured for this document* were produced while writing
it, with the command given so a reader can repeat them --- the per-era
counterparty topology in Section 7.3 and the fee breakdown in Section 16.1.
Every other figure is a **recorded
measurement**: a result a module's own documentation records, reproduced here
with its stated conditions (seed,
horizon, universe size). Recorded measurements were not re-run for this
document; they are attributed, not independently confirmed, and are identified
by the conditions they carry.

The constructor arities the prose states are checked against the code by
`test_prose_arities_match_the_entry_point_tables`.

The mechanical sections of this document --- the counts table, the era matrix,
the archetype tables, the public API index, the enum index, the entry-point
parameter tables, the configuration inventory and the module compendia --- are
written by `docs/build_reference.py` into marked regions and regenerated on
demand. `frontier_market/tests/test_technical_reference_is_current.py` fails
if they drift from the code.

### 1.5 Provenance handle

This document is pinned to the code by its **source fingerprint**: SHA-256 folded
over the sorted `(relative path, SHA-256 of bytes)` pairs of the package's source
and configuration files, leaving out tests and documentation tooling. It is the
value `simulation.provenance.source_fingerprint()` returns and every run records,
so a result can be matched to the reference that describes its code. It appears
in the counts table in Section 2.1 and in the machine-readable manifest. A
rename, an edit or a deletion all move it.

---

## 2. Capabilities at a glance

### 2.1 The package in numbers

<!-- BEGIN GENERATED: counts -->

| Measure | Value |
| :--------------------------------------------------------------- | -------------------------: |
| Live modules | 167 |
| Live modules excluding `__init__.py` | 138 |
| Test modules | 173 |
| Total `.py` files | 340 |
| Live lines of code | 45,014 |
| Test lines of code | 34,608 |
| Regulatory eras | 10 |
| Participant archetypes | 11 |
| Registered behaviors | 13 |
| Roster presets | 4 |
| Exported public API names | 355 |
| Importable subpackages | 26 |
| Package version | `0.1.1` |
| Source fingerprint | `70ae3eedbec753eb…` |

<!-- END GENERATED: counts -->

All figures above are extracted, not counted by hand. `docs/` is excluded from
every total and from the fingerprint: it is documentation machinery, not part of
the simulator, and counting it would make module totals move whenever the build
tooling changed.

### 2.2 Capability summary

| Domain | What is implemented | Where |
| :------------------------- | :--------------------------------------------- | :--------------------------- |
| Matching | Continuous price/time-priority LOB; single-price maximum-volume call auction; OTC dealer market with search and bargaining | `core/orderbook/` |
| Auctions | Opening cross with residual parking; closing call; era-correct session phases | `core/orderbook/matching.py`, `core/regulatory/trading_sessions.py` |
| Order model | 9 order types, the validities DAY/GTC/GTD/IOC/FOK, stop and market-if-touched activation, enum coercion at construction | `core/orderbook/order.py` |
| Boards | 7 board types incl. odd lots, block trade, buy-in, recovery, restricted | `core/boards/manager.py` |
| Regulatory | Board lots, the 6-tier tick table and the floor's 4-tier one, daily price limits, listing segments, trading calendar with holidays, order validation, VWAP reference price | `core/regulatory/` |
| Settlement | Dated T+14 to T+3 cycle, obligations, failure and buy-in | `core/settlement/` |
| Short selling | Covered shorts, securities borrowing and lending, 110 % collateral, disclosure and a position cap | `core/slb/` |
| Corporate actions | Dividends, splits, bonuses, rights, buybacks; capital changes adjust the indices | `core/corporate_actions/` |
| Indices | Four indices (10/20/25/all-share), maintained through a run, and a circuit breaker | `core/indices/` |
| Participants | 11 archetypes over a shared substrate, 13 behaviors, 2 stateful kits, per-seat heterogeneity | `participants/` |
| Frictions | Statutory fee schedules by effective date, spreads, square-root impact law | `frictions/` |
| Compliance | Era-gated pre-trade sanctions and frozen-account checks, with a blocked account's open orders canceled at the open; post-trade cash-transaction reports and a daily-total flag | `core/compliance/`, `simulation/compliance.py` |
| Market risk | 6 monitors, policy, autonomous or supervised mitigation, per-participant enforcement | `risk/` |
| World generation | Securities, prices, macro, central bank, FX, news, lifecycle, intraday microstructure, calibration, persistence, batch | `synthetic/` |
| Simulation | Daily loop, replay, exact counterfactuals from 11 September 2006, snapshots, fast-forward, backtest, metrics, provenance | `simulation/` |
| Infrastructure | Event store with deterministic identity, settlement risk, exact float sums | `infrastructure/` |
| Plots | Prices, equity, market health, stylized facts, dated rules, trade cost | `viz/` |

### 2.3 The three turnkey entry points

```python
# 1. A configured daily-loop study, world and roster included.
from frontier_market.simulation.scenario import build_scenario
scenario = build_scenario(seed=7, n_days=252, n_securities=60, era_aware=True)
result = scenario.simulation.run()

# 2. A single exchange-grade order-book session on a given date.
from datetime import date
from frontier_market.core import build_exchange_session
report = build_exchange_session(
    session_date=date(2024, 6, 19),
    securities={"MZIM": 100.0, "KIBE": 50.0},
    seed=7,
).run()

# 3. A synthetic world on its own, with no trading at all.
from frontier_market.synthetic import SyntheticMarket
world = SyntheticMarket.generate(seed=7, n_securities=25, n_days=60, daily_only=True)
```

Their complete parameter tables are in Section 4.4.

---

## 3. Architecture

### 3.1 Subpackage layout

```text
frontier_market/
├── core/            exchange engine and the market's rules by era
│   ├── regulatory/  eras, timeline, calendar, sessions, ticks, lots,
│   │                price limits, listing segments, reference price
│   ├── orderbook/   order, price level, book, matching, call-over, dealer
│   ├── boards/      board manager and board types
│   ├── settlement/  obligations, settlement engine, buy-in
│   ├── slb/         securities lending, collateral, short-selling rules
│   ├── indices/     index engine and the four index definitions
│   ├── corporate_actions/  dividends, splits, rights, buybacks
│   ├── agents/      order-book-side market-maker agents and presence
│   ├── compliance/  pre- and post-trade compliance checks
│   ├── market_making/  shared quoting primitive and presence accumulator
│   └── data/        securities registry
├── participants/    the unified participant model
│   ├── substrate/   account, portfolio, constraints, lifecycle, intents
│   ├── behaviors/   the decision strategies
│   └── kits/        stateful behaviors (market maker, buyback issuer)
├── simulation/      the daily tape-driven loop and everything around it
├── synthetic/       the world generator
│   └── intraday/    intraday bars, L2 books, MM streams, sessions
├── risk/            market-risk engine
│   └── monitors/    the six risk monitors, over seven modules
├── frictions/       fees, spreads, market impact
├── engine/          config loader and resolver
├── infrastructure/  event store, settlement risk, exact float sums
├── viz/             plots (the optional visualization extra)
└── config/          YAML market data
```

### 3.2 Dependency direction

The package is a layered system and the layering is enforced by convention plus
one hard test:

```text
config/  engine/  infrastructure/        (foundational, no upward imports)
        ↓
core/regulatory/                          (self-contained rule tables)
        ↓
core/orderbook/  core/boards/  core/settlement/  core/slb/  core/indices/
        ↓
core/simulator.py  core/intraday_session.py
        ↓
core/exchange_session.py                  ← order-book entry point
        ─────────────────────────────────
participants/substrate/ → participants/behaviors/ → participants/
        ↓
frictions/  risk/
        ↓
simulation/loop.py → simulation/scenario.py   ← daily-loop entry point
        ↑
synthetic/                                 (feeds the tape and the calendar)

viz/                                       (plots: reads core/, frictions/ and
                                            synthetic/; nothing imports it)
```

`core/regulatory/era_profile.py` imports nothing from the rest of
the package --- not even `timeline.py`, which imports *it*. The comment in that
module records why: keeping the direction one-way is what lets the era table be
the single source of truth without a cycle.

### 3.3 Standalone guarantee

`frontier_market` imports nothing outside itself; `tests/test_standalone.py`
checks every module for it.

`infrastructure/` is the home for domain-agnostic utilities, and a module lives
there only if production code imports it.

### 3.4 Diagrams

`ARCHITECTURE.drawio`, next to `frontier_market/`, holds seven pages: *Package
architecture*, *From seed to outputs*, *One trading day*, *A trade's journey*,
*Settlement and buy-in*, *Securities lending* and *Era timeline*. What can be checked
is machine-checked against the code by `tests/test_architecture_diagram_is_current.py`:
the pages and the version each names, that no two boxes partly overlap, and on the
first page the module counts and each subpackage's imports, which point down the page
except the arrows drawn dashed. The reachability matrix is the table in
`simulation/README.md`, checked by `simulation/tests/test_reachability.py`.

---

## 4. Installation, dependencies and execution

### 4.1 Runtime requirements

Python **3.11 or newer** (the test suite needs `tomllib`).
Required dependencies, from `pyproject.toml`, each verified to have a live
importer:

| Package | Constraint | Why it is required |
| :------------ | :------------ | :---------------------------------------------------------------- |
| `numpy` | `>=2.0` | numerical core throughout |
| `PyYAML` | `>=6.0` | market-data configuration loading |
| `hijridate` | `>=2.0` | lunar-calendar holidays in `core/regulatory/calendar.py` |

Optional extras: `visualization` (`matplotlib`, for the plots in `viz/`),
`parquet` (`pyarrow`, for Parquet persistence in `synthetic/persistence.py`) and
`dev` (`pytest`, `pyarrow` and `matplotlib`, to run the tests).

### 4.2 Import resolution warning {#import-warning}

A practical hazard, because it produces wrong results rather than an error: if
more than one checkout of this repository exists and one is
installed as an editable package, `import frontier_market` may resolve to the other
checkout. Modern editable installs register a meta-path finder, so "`PYTHONPATH`
wins" is an assumption rather than a guarantee.

Verify before trusting any run:

```python
import frontier_market as fm; print(fm.__file__)
```

`docs/build_reference.py` performs this check at start-up and refuses to build
against the wrong tree.

### 4.3 Running

From the repository root, with the dependencies installed:

```bash
python -m pytest -q                  # full suite
python -m pytest -m "not slow" -q    # fast subset
```

With `pytest-xdist` installed, `-n auto` runs the suite in parallel.

Fifteen test directories belong to the simulator: the repository-level `tests/`
and fourteen under `frontier_market/`. The configured set is asserted against
the filesystem by `tests/test_suite_configuration.py`, because `pytest` ignores
a `testpaths` entry that does not exist, and the directory would then go unrun
without an error.

### 4.4 Entry-point parameter reference

<!-- BEGIN GENERATED: entry-points -->

#### `simulation.MarketSimulation` — 40 parameters (2 required, 38 optional)

| Parameter | Type | Default |
| :-------------------------------- | :------------------------------------ | :------------------- |
| `tape` | `PriceTape` | **required** |
| `participants` | `List[Participant]` | **required** |
| `seed` | `int` | `0` |
| `history_window` | `int` | `64` |
| `execution` | `Optional[ExecutionConfig]` | `None` |
| `termination` | `Optional[TerminationConfig]` | `None` |
| `fee_engine_factory` | — | `None` |
| `sector_map` | `Optional[Mapping[str, str]]` | `None` |
| `tier_map` | `Optional[Mapping[str, str]]` | `None` |
| `event_log` | `Optional[EventLog]` | `None` |
| `record_events` | `bool` | `True` |
| `atomic_steps` | `bool` | `False` |
| `slb_market` | `Optional[object]` | `None` |
| `corporate_actions` | `Optional[Sequence[CorporateAction]]` | `None` |
| `buyback_programs` | `Optional[Mapping[str, BuybackProgram]]` | `None` |
| `cash_interest_rates` | `Optional[Mapping[date, float]]` | `None` |
| `news_by_date` | `Optional[Mapping[date, Sequence[object]]]` | `None` |
| `fx_rates` | `Optional[Sequence[object]]` | `None` |
| `fx_rates_by_pair` | `Optional[Mapping[str, Sequence[object]]]` | `None` |
| `calendar` | `Optional[object]` | `None` |
| `injected_events` | `Optional[Sequence[Mapping[str, object]]]` | `None` |
| `enable_resting_orders` | `bool` | `False` |
| `order_tif_days` | `Optional[int]` | `5` |
| `endogenous_impact` | `Union[bool, EndogenousImpactConfig]` | `False` |
| `spread_model` | `Optional[object]` | `None` |
| `impact_model` | `Optional[object]` | `None` |
| `maker_taker_policy` | `Optional[object]` | `None` |
| `risk_engine` | `Optional[object]` | `None` |
| `index_engine` | `Optional[object]` | `None` |
| `index_halt_on_breaker` | `bool` | `False` |
| `compliance` | `Optional[object]` | `None` |
| `era_aware` | `bool` | `False` |
| `delistings` | `Optional[Mapping[str, date]]` | `None` |
| `listings` | `Optional[Mapping[str, date]]` | `None` |
| `active_mask` | `Optional[Mapping[str, Sequence[bool]]]` | `None` |
| `max_participation` | `Optional[float]` | `None` |
| `passive_limit_bps` | `Optional[float]` | `None` |
| `settlement_cycle_days` | `Optional[int]` | `None` |
| `spread_multipliers` | `Optional[Mapping[date, Mapping[str, float]]]` | `None` |
| `ex_date_order_policy` | `str` | `'stand'` |

#### `simulation.build_scenario` — 40 parameters (0 required, 40 optional)

| Parameter | Type | Default |
| :-------------------------------- | :------------------------------------ | :------------------- |
| `seed` | `int` | `0` |
| `start_date` | `Optional[date]` | `None` |
| `n_days` | `int` | `252` |
| `n_securities` | `Optional[int]` | `None` |
| `domestic_per_archetype` | `int` | `2` |
| `n_foreign` | `int` | `0` |
| `foreign_currencies` | `Optional[Sequence[str]]` | `None` |
| `simulate_fx` | `bool` | `False` |
| `realism_preset` | `Optional[str]` | `None` |
| `dynamic_universe` | `bool` | `False` |
| `buybacks` | `bool` | `False` |
| `vol_clustering` | `bool` | `False` |
| `compute_indices` | `bool` | `False` |
| `index_halt_on_breaker` | `bool` | `False` |
| `compliance` | `bool` | `False` |
| `with_market_makers` | `int` | `0` |
| `extra_archetypes` | `Sequence[str]` | `[]` |
| `era_aware` | `bool` | `True` |
| `turnover_ratio` | `Optional[float]` | `None` |
| `max_participation` | `Optional[float]` | `0.1` |
| `warmup_bars` | `int` | `0` |
| `enable_resting_orders` | `bool` | `False` |
| `order_tif_days` | `Optional[int]` | `5` |
| `passive_limit_bps` | `Optional[float]` | `None` |
| `ex_date_order_policy` | `str` | `'stand'` |
| `risk_engine` | `bool` | `False` |
| `slb_market` | `bool` | `False` |
| `tier_map` | `bool` | `False` |
| `cash_interest` | `bool` | `False` |
| `news` | `bool` | `False` |
| `news_config` | `Optional[NewsConfig]` | `None` |
| `news_spread_widening` | `float` | `0.0` |
| `event_calendar` | `bool` | `False` |
| `endogenous_impact` | `Union[bool, EndogenousImpactConfig]` | `False` |
| `settlement_day_count` | `str` | `'business'` |
| `lock_sale_proceeds` | `bool` | `True` |
| `settlement_cycle_days` | `Optional[int]` | `None` |
| `maker_taker_policy` | `Optional[object]` | `None` |
| `injected_events` | `Optional[Sequence[Mapping[str, object]]]` | `None` |
| `lifecycle_config` | `Optional[LifecycleConfig]` | `None` |

#### `core.build_exchange_session` — 13 parameters (2 required, 11 optional)

| Parameter | Type | Default |
| :-------------------------------- | :------------------------------------ | :------------------- |
| `session_date` | `date` | **required** |
| `securities` | `Dict[str, float]` | **required** |
| `seed` | `int` | `0` |
| `n_makers` | `int` | `1` |
| `n_takers` | `int` | `3` |
| `tick_minutes` | `int` | `5` |
| `maker_quantity` | `int` | `1000` |
| `taker_quantity` | `int` | `500` |
| `taker_intensity` | `float` | `0.08` |
| `measure_presence` | `bool` | `True` |
| `reference_price_engine` | `Optional[object]` | `None` |
| `risk_engine` | `Optional[object]` | `None` |
| `index_engine` | `Optional[object]` | `None` |

#### `synthetic.SyntheticMarket.generate` — 48 parameters (0 required, 48 optional)

| Parameter | Type | Default |
| :-------------------------------- | :------------------------------------ | :------------------- |
| `seed` | `int` | `0` |
| `n_securities` | `Optional[int]` | `None` |
| `n_days` | `int` | `252` |
| `start_date` | `Optional[date]` | `None` |
| `build_indices` | `bool` | `True` |
| `simulate_bank` | `bool` | `True` |
| `flight_pressure_beta` | `float` | `0.0` |
| `intraday_bar_interval_seconds` | `Optional[float]` | `60.0` |
| `daily_only` | `bool` | `False` |
| `corporate_actions` | `bool` | `True` |
| `corporate_actions_config` | `Optional[CorporateActionsConfig]` | `None` |
| `buybacks` | `bool` | `False` |
| `holiday_aware_dates` | `bool` | `False` |
| `volume_return_coupling` | `float` | `0.0` |
| `vol_clustering` | `bool` | `False` |
| `market_return_ar1` | `float` | `0.0` |
| `garch_leverage_inverted` | `bool` | `False` |
| `garch_leverage` | `Optional[float]` | `None` |
| `uniform_tick_size` | `Optional[float]` | `None` |
| `realism_preset` | `Optional[str]` | `None` |
| `news` | `bool` | `False` |
| `news_config` | `Optional[NewsConfig]` | `None` |
| `simulate_fx` | `bool` | `False` |
| `fx_market` | `Optional[SyntheticFXMarket]` | `None` |
| `fx_currencies` | `Optional[Sequence[str]]` | `None` |
| `fx_equity_beta` | `float` | `0.0` |
| `extra_corporate_actions` | `Sequence[CorporateAction]` | `[]` |
| `extra_news_events` | `Sequence[NewsEvent]` | `[]` |
| `era_aware_universe` | `bool` | `False` |
| `simulate_macro` | `bool` | `False` |
| `macro_mode` | `str` | `'structural'` |
| `macro_config` | `Optional[MacroConfig]` | `None` |
| `macro_couple` | `bool` | `False` |
| `macro_equity_config` | `Optional[MacroEquityConfig]` | `None` |
| `fx_correlation` | `float` | `0.0` |
| `era_aware_dynamics` | `bool` | `False` |
| `turnover_ratio` | `Optional[float]` | `None` |
| `market_vol` | `Optional[float]` | `None` |
| `sector_vol` | `Optional[float]` | `None` |
| `per_asset_idio_vol_mean` | `Optional[float]` | `None` |
| `dynamic_universe` | `bool` | `False` |
| `lifecycle_config` | `Optional[LifecycleConfig]` | `None` |
| `news_driven_lifecycle` | `bool` | `False` |
| `require_calibration` | `Optional[bool]` | `None` |
| `require_stylized_facts` | `bool` | `False` |
| `intraday_price_config` | `Optional['PricePathConfig']` | `None` |
| `intraday_volume_config` | `Optional['VolumeProfileConfig']` | `None` |
| `microstructure` | `Optional[MicrostructureConfig]` | `None` |

<!-- END GENERATED: entry-points -->

---

# Part II --- Execution models

## 5. Two models, kept separate

`frontier_market` provides two independent ways to advance a market. **They must
not be merged**, and understanding why is the single most important structural
fact about the package.

| | Daily tape-driven loop | Exchange-grade order book |
| :------------------ | :--------------------------------- | :------------------------------------ |
| Class | `simulation.MarketSimulation` | `core.Simulator` + `core.IntradaySession` |
| Entry point | `simulation.build_scenario` | `core.build_exchange_session` |
| Granularity | one bar per day | intraday session clock |
| Counterparty | the tape from 11 September 2006; before, the call's other seats or the dealer | another participant |
| Price formation | exogenous, from the tape; before 11 September 2006, the call or the dealer | endogenous, from the book |
| Counterfactual replay | **exact** from 11 September 2006 | not exact |
| Order lifecycle | `PendingOrderLedger` (opt-in resting) | full book, auctions, stops |
| Scales to | thousands of days | one session at a time |

In the daily loop, from 11 September 2006 and on every day of a run with
`era_aware=False`, participants trade **against the tape**: a fill prints at the
tape price moved adversely by a half-spread plus a participation-rate impact.
Participants therefore do not move each other's prices, and each draws from its
own random stream (`view.rng`, seeded from the run seed and the seat's id). That
is what makes counterfactual replay *exact* --- swap one participant's behavior
and every other participant's results are unchanged, because no channel links
one seat to another. Before that date an era-aware run clears each day's orders
in a call (Section 21.3), which crosses the seats' own orders, or before 1954
with the dealer (Section 21.1), whose quotes move with its inventory and whose
search draws on the loop's own random stream: one seat's orders then change
another's fills. Measured with `build_scenario(seed=0, n_days=60, n_securities=30)` and
`retail_1` swapped to `buy_hold`: 3 of 5 other seats ended with different equity
from 4 March 1935, 1 of 5 from 4 March 1985, and none of 9 from 4 March 2008.
`counterfactual()` and `run_counterfactual_backtest()` therefore refuse an
era-aware run with a day before 11 September 2006, in the same guard that
refuses endogenous impact (Section 6.2) and a risk engine that is not
replay-safe (Section 18). Objects passed in keep state as they run:
`run_counterfactual_backtest()` gives each of its two runs a deep copy (and
refuses buyback programs, which the factory's issuers share with the loop),
and `counterfactual()` expects them built afresh. The guarantee covers the participants: the recorded
10-name index can differ, because its review ranks names partly by the
session's deals, which count every seat's fills
(`core/indices/maintenance.py`). No seat reads an index, and both circuit
breakers read the 20-name index, ranked by market capitalization.

In the order-book path, agents genuinely interact. Prices form from their own
flow, so counterfactual replay is not exact. That is inherent to a real matching
venue, not a defect.

Wiring the order book into the daily loop would destroy the exactness property
that is the daily loop's entire reason to exist. This is enforced mechanically
by `core/tests/test_exchange_session.py::test_the_daily_loop_is_untouched_by_this_module`,
not merely documented.

**Choose the daily loop** for portfolio studies, long horizons, counterfactual
attribution (from 11 September 2006), strategy comparison and anything requiring
exact reproducibility of a background.

**Choose the order book** when you need a genuine bilateral counterparty ---
which means market-microstructure work and quote-obligation measurement,
neither of which the tape can supply.

## 6. The daily tape-driven loop

### 6.1 What one step does

```text
corporate-action effects (opt-in)  →  cash interest (opt-in)  →  settle (T+N)
  →  start day (refresh fees)      →  collect participant intents
  →  execute with frictions        →  book fills
  →  mark-to-market                →  close day
```

`run()` advances until terminal: the horizon is exhausted, all participants are
bankrupt, or a terminal halt fires. `step()` advances one bar and
`test_step_by_step_equals_run` asserts that `run()` equals *N* calls to `step()`.
`fast_forward()` advances with designated participants idle while every
money-affecting event still fires.

### 6.2 Execution model

On a day that fills from the price series (Section 5), a fill's price is the tape
price moved adversely by a half-spread plus impact. The governing configuration
is `simulation/loop.py::ExecutionConfig`:

| Field | Default | Meaning |
| :-------------------- | ---------: | :----------------------------------------------------------- |
| `half_spread_bps` | `10.0` | half the bid-ask spread charged to an aggressor |
| `impact_coef` | `0.1` | coefficient on the participation term |
| `max_impact` | `0.1` | the **only** ceiling on impact (see Section 23.2) |

Termination is governed by `TerminationConfig`: `bankruptcy_equity_fraction`
`0.05`, `stop_when_all_bankrupt` `True`, `max_steps` `None`.

An **opt-in endogenous-impact mode** (`EndogenousImpactConfig`: `gamma` `0.05`,
`decay_half_life_days` `10.0`, `max_abs_offset` `0.5`, `max_step` `0.1`,
`fx_feedback_gamma` `0.0`) lets aggregate flow feed back into the tape. Enabling
it forfeits exact counterfactuals, and `counterfactual()` refuses to run against
a simulation configured that way rather than returning a wrong answer.

### 6.3 Resting orders and gap-aware fills

Resting limit orders are opt-in (`enable_resting_orders=True`), tracked by
`simulation/orders.py::PendingOrderLedger`, with a default time-in-force of five
days.

Two details are load-bearing:

- **Crossing test.** A buy only fills on a day whose low reached the limit. This
  is where the classic backtest bias --- claiming fills the market never offered
  --- would live, and it is already correct.
- **Fill price.** An order resting through a gap fills at the **open**, not at
  its limit, because a resting order cannot execute at a price the market never
  printed: a buy limit at 95 on a day that opens at 88 fills at 88. Measured over
  120 days, 30 names and two market makers (seed 5, from 2 January 2024), 826 of
  2,946 resting fills (28.0 %) were priced through a gap.

Resting fills pay no half-spread and no impact, because those model *aggressing*
flow. That asymmetry lets a two-sided quoter earn the spread instead of paying it.
Over 400 days with one market maker at a 15 % participation cap, seeds 0 to 4,
the `market_maker` seat returns −23.8 % on average without resting orders
(−38.7 % to −15.0 %) and −6.3 % with them (−14.2 % to +0.5 %): resting narrows
the loss without making the seat profitable on every seed.

**Holds at order entry.** A resting order puts what it commits on hold in its
participant's account when it is placed (`Account.hold`): a buy holds its limit
value plus its fee as a maker, a sell holds the free settled shares it delivers.
Held amounts stay in equity but leave free cash and the sellable settled
holdings, so no later order or fill can spend the same cash or sell the same
shares, and an order the account cannot cover is refused when it is placed. The
holds return when the order fills, is canceled or expires. Position, sector and
tier limits count a participant's open orders as if they fill
(`ConstraintSet.check_order`, `open_intents`); the sector and tier totals are
gross, each position at its absolute value, and net for a `market_neutral`
book, where longs and shorts offset. A participant without a
securities-lending market cannot short, whatever its archetype allows, and a
short sale is refused when it is placed unless the lending market can lend
it (`SLBMarket.locate`). A fill books in full or not at all; a refused fill is
logged with the reason `refused_at_fill` and its cause.

### 6.4 The 40 constructor parameters

`MarketSimulation` exposes 40 parameters (Section 4.4), and `build_scenario`
reaches every one of them; `simulation/tests/test_reachability.py` checks this
on every run. `settlement_cycle_days` is a per-run T+N override; it beats the
`frictions.yaml` registry override, which beats the era table.
`spread_multipliers` scales the half-spread an aggressing fill pays, by session
and security; `build_scenario(news_spread_widening=...)` sets it from the news
stream. `ex_date_order_policy` says what a corporate action does to the open
orders in its security: they stand (the default) or are canceled before the
ex-date session. Almost every subsystem
beyond the bare loop --- the risk engine, SLB, corporate actions, buybacks, news,
FX, indices, compliance, cash interest, the event calendar, liquidity caps ---
is **opt-in and off by default**, so a default run is bit-identical across every
one of those additions. `simulation/tests/test_no_inert_flags.py` catches the
failure mode that creates: a flag that is wired but has no measurable effect.

## 7. The exchange-grade order book

### 7.1 Composition

`core/simulator.py::Simulator` is the exchange. It composes a
`RegulatoryEngine`, a `BoardManager` per security, a `SettlementEngine`, a
`MarketMakerEngine`, and optionally a risk engine, a reference-price engine and an
index engine (`attach_index_engine`), whose INDEX-20 circuit breaker then halts
the order book (Section 14). The market-maker engine books each registered
maker's fills (inventory, and realized profit on an average-cost basis) and
measures formal makers' quote presence; their quoting obligation is measured,
not enforced.
`core/intraday_session.py::IntradaySession` drives it through a session clock. A
session starts only on a trading day of FME's calendar: `start_trading_day`
refuses weekends and public holidays, because order expiry and settlement follow
the same calendar.
`core/exchange_session.py::build_exchange_session` is the turnkey driver and
stands to `Simulator` as `build_scenario` stands to `MarketSimulation`.

### 7.2 Era dispatch

`Simulator` dispatches matching on the active era's `MatchingMode`:

- **`CONTINUOUS_LOB`** --- submit-time continuous matching plus an opening
  auction.
- **`CALL_OVER`** --- boards are armed in auction accumulation; `submit_order`
  queues without matching; `run_call(label)` clears every security once at a
  single price and re-arms, so a day runs a morning and a closing call.
- **`OTC_DEALER`** --- `submit_order` routes to a per-ticker `DealerBook`; there
  is no order book, fills are sparse because contact is a Bernoulli search, and
  price comes from the dealer quote plus bargaining.

### 7.3 Measured counterparty topology {#topology}

The claim that the three eras produce structurally different markets is
verifiable in one command. Measured independently for this document, with
`securities={"MZIM": 100.0, "KIBE": 50.0}`, `seed=7`:

| Session date | Matching mode | Trades | Volume | Topology |
| :-------------- | :--------------- | --------: | --------: | :--------------------------------------------------- |
| 2024-06-19 | `CONTINUOUS_LOB` | 33 | 16,500 | every trade involves the maker `MM_1`; no dealer |
| 1985-06-17 | `CALL_OVER` | 6 | 3,000 | includes a genuine taker-to-taker cross (`TK_1`↔`TK_2`) |
| 1940-06-17 | `OTC_DEALER` | 121 | 117,000 | **a star --- 121 of 121 trades involve `DEALER`** |

The star topology is not incidental. It is why the OTC era can never produce a
compliance ring: in a star there is no cycle, and every agent is trivially
100 % concentrated on one counterparty.

`report.presence` --- quote-obligation measurement --- is populated only for the
2024 session. It is `None` before 2014 because no formal market makers existed
to bear an obligation.

### 7.4 Two closing prices, and they disagree

`Simulator` can compute a session close two ways, and **which one you get
changes the next day's price limits**, because the close feeds
`set_previous_close()`.

| | `reference_price_engine=None` (default) | `ReferencePriceEngine()` |
| :-------------------------- | :----------------------------------------- | :-------------------------- |
| Source | last trade, else the mid, on the board the security trades on | session VWAP |
| Tick rounding | no | yes |
| Clamped to price limits | no | yes |
| 100-share closing threshold | no | yes |
| Odd-lot, block-trade and buy-in prints | excluded | excluded |

The default satisfies none of the rules the rule-faithful engine implements. The
engine is nonetheless opt-in, so existing order-book studies keep their results.
The daily loop never touches `Simulator`, so neither setting can
affect the frozen baselines.

### 7.5 Recorded hazards on this path

These are documented in `core/DOCUMENTATION.md`; they change how results must
be read:

- **`Simulator.trades` is the only complete trade log.** Walking `board.trades`
  misses the OTC dealer path entirely, because `_submit_dealer` has no book to
  append to. A pre-1954 session read that way reports zero trades while its
  reference prices visibly move.
- **`_submit_dealer` ignores the order's limit price.** A limit order in a
  pre-1954 era fills at the dealer's price whatever the caller set, with no
  error: the dealer negotiates the price, and a test pins this.
- **The OTC reference price is unbounded.** No price limit applies on the dealer
  path and each fill re-anchors the reference. Measured at 1940 / seed 7: 62
  fills, balanced flow, per-fill step σ 4.06 %, random-walk expectation ±31.7 %
  against an actual +37.4 %. It is a random walk with wide OTC steps, not a
  ratchet. No band is imposed: a market with no exchange has no rule that would
  impose one.

## 8. Choosing between them

| If you need... | Use |
| :------------------------------------------------------------------------- | :--------------- |
| Exact counterfactual attribution | daily loop, from 11 September 2006 |
| Long horizons (hundreds to thousands of days) | daily loop |
| Portfolio and strategy comparison | daily loop |
| Snapshot / restore / fast-forward | daily loop |
| A real (buyer, seller) pair | order book |
| Quote-obligation presence measurement | order book |
| Auction mechanics, stops, price/time priority | order book |
| Endogenous price formation | order book |

---

# Part III --- Domain model

## 9. Era awareness

### 9.1 The registry

`core/regulatory/era_profile.py` holds one immutable frozen dataclass per era in
an ordered list, `ERA_PROFILES`. Date-to-era resolution is a single linear scan
over inclusive `(start, end)` bounds (`get_era_profile`).

A registry of records rather than a property per attribute with a branch per era
keeps the edit cost of a new era at one appended literal, against
O(eras × attributes) branch edits, and puts the whole matrix in one place to
audit side by side.

### 9.2 Summary

| Era | Period | Matching | Lot | AML gate | Listings |
| :----------------- | :----------------------- | :----------------- | -----: | :---------- | ----------: |
| `pre_1954` | …–1953-12-31 | `otc_dealer` | 1 | no | 3 |
| `1954_1974` | 1954-01-01–1974-12-31 | `call_over` | 100 | no | 58 |
| `1975_1989` | 1975-01-01–1989-12-14 | `call_over` | 100 | no | 57 |
| `1989_2001` | 1989-12-15–2001-12-31 | `call_over` | 100 | no | 58 |
| `2002_2006` | 2002-01-01–2006-09-10 | `call_over` | 100 | no | 50 |
| `2006_2013` | 2006-09-11–2013-12-31 | `continuous_lob` | 100 | from 2010-06-28 | 56 |
| `2014_2021` | 2014-01-01–2021-10-06 | `continuous_lob` | 100 | yes | 66 |
| `2021_2022` | 2021-10-07–2022-12-31 | `continuous_lob` | 100 | yes | 66 |
| `2023_2025` | 2023-01-01–2025-08-07 | `continuous_lob` | 100 | yes | 66 |
| `post_july_2025` | 2025-08-08–… | `continuous_lob` | 1 | yes | 66 |

An era id names the years its range spans. Rules that change inside an era are
dated schedules rather than era fields (Section 9.3).

The complete field-by-field matrix is Appendix B.

### 9.3 What the era controls

`matching_mode` selects the clearing mechanism. Three stylized values carry the
era's liquidity: `spread_multiplier` and `impact_multiplier` (×4.0 and ×3.0
before 1954, falling era by era to ×1.0 from 8 August 2025) and
`no_trade_probability` (0.60 before 1954, 0.40 to 1974, 0.45 to 1989, 0.20 to
2001, 0.10 to 10 September 2006 and 0 after). An era-aware run reads them in two
places: the multipliers price the daily loop's aggressing fills in the
continuous eras (Section 6.2), and before 1954 the spread multiplier widens the
dealer's quote and the no-trade probability sets its contact probability
(Section 21.1). A call reads none of them. The generator reads them only with
`era_aware_dynamics=True`, which scales a world's volatility and volume and,
with `dynamic_universe=True`, draws the era's days without a trade.
`build_scenario` never passes it, so its runs have no such day unless the caller
passes `dynamic_universe=True` with a `lifecycle_config` that sets a no-trade
probability. `has_formal_market_makers`,
`has_statutory_regulator` and `buybacks_permitted` gate which archetypes may be
seated. `typical_listed_count`, the era's mean listed count, sizes the synthetic
universe when a study gives no size. `normal_board_limit_pct` is the normal board's daily limit: 15 % in the
call-over eras, 10 % otherwise, read by the order book, the generators' clamps and
the run loop's call-over clearing (`normal_board_limit_on` by date).

Rules that change on their own dates are dated schedules in `era_profile.py`,
read by date: the settlement cycle (`settlement_cycle_for_date`: T+14 before 1954,
T+7 from 1954, T+5 from 2000-08-01, T+4 from 2004-11-10, T+3 from 2011-07-04),
which both drivers read; physical settlement before 2004-11-10
(`settlement_is_physical_on`, a 0.10 % certificate-handling cost); foreign
investors from 1995-01-01 (`foreign_investors_allowed_on`); and the dividend
withholding rates (`dividend_wht_on`). The session hours and the tick table are
dated too (Section 10).

## 10. The regulatory engine

`core/regulatory/` is self-contained and foundational --- 11 modules, 3,828
lines, importing nothing else in the package.

**Tick sizes** (`tick_sizes.py::TICK_TABLE`) --- the canonical six-tier table,
from 11 September 2006, imported by `frictions/bid_ask_spread.py` and
`frictions/market_impact.py` rather than redefined:

| Price range (FMU) | Tick |
| :------------------------------------------------------------------------ | ----------------: |
| < 5.00 | 0.01 |
| 5.00 – 10.00 | 0.02 |
| 10.00 – 50.00 | 0.05 |
| 50.00 – 500.00 | 0.25 |
| 500.00 – 1000.00 | 1.00 |
| ≥ 1000.00 | 5.00 |

Before 11 September 2006 the floor's table applies (`FLOOR_TICK_TABLE`): 0.05
below 20, 0.25 to 50, 0.50 to 100, 1.00 above. A caller that knows the date passes
it (`get_tick_size(price, on)`, `TickSizeRules(on=...)`). `round_to_tick` uses
integer arithmetic with an epsilon, because `45.05 / 0.05 == 900.9999999999999`
in binary floating point.

**Price limits** (`price_limits.py::PriceLimitRules`) --- Normal board ±10 % from
the previous session VWAP, ±15 % in the call-over eras
(`EraProfile.normal_board_limit_pct`, the floor's limit); Recovery board ±5 %; Block Trade board ±30 % from a
one-month average; newly listed securities have no day-one limit, nor does a
session in which the issuer announces, the first session ex entitlement or a
security untraded for over three months (Rule 5.10.5). Reference price falls back
to a carried-forward value with no trade or fewer than 100 shares. The class also
holds security halts (the rest of the session; the next session without the
limit) and the market-wide halt; it does not decide when the market halts
(Section 14).

**Board lots** (`board_lots.py`) --- era-scaled, 1 share pre-1954, 100 shares
from 1954 to 7 August 2025, 1 share again from 8 August 2025. A security added with
`on_recovery_board=True` trades on the Recovery board and its ±5 % band, odd
lots included, for the rest of the run: nothing removes it, and no era rule
gates the board.

**Calendar** (`core/regulatory/calendar.py`) --- trading days, weekends and holidays, including
lunar-calendar holidays via `hijridate`, and from 1984 the rule that moves a holiday
falling on a Sunday to the next day that is not a holiday.

**Sessions** (`trading_sessions.py::TradingSessionRules`) --- a stateless
predicate and timing table, era-correct and dated: `get_current_session` never
returns the continuous `REGULAR` phase before 11 September 2006, and the session
hours follow their dates (Section 9.3). Call-over eras report two
`OPENING_AUCTION` calls bracketing a non-continuous `CALL_TRADING` window; the
OTC era reports `CALL_TRADING` across the open session.

**Order validation** (`core/regulatory/engine.py::RegulatoryEngine`) ---
`validate_order` checks the price band, the tick, the lot and the validity
against the session, and on the trading system refuses a market-type order for a
security with no trade in the previous session (Rules 5.10.3 and 5.10.7). IOC and FOK are refused where there is no continuous
session, which includes every call-over and OTC era, because an
immediate-or-cancel order is anachronistic there.

**Reference price** (`reference_price.py::ReferencePriceEngine`) --- the
rule-faithful VWAP close described in Section 7.4.

**Listing segments** (`listing_segment.py`) --- main/growth, restricted and
unrestricted.

## 11. Order book and matching

`core/orderbook/` --- 7 modules, 2,876 lines.

`order.py` defines `Order`, `OrderSide`, `OrderType`, `OrderStatus` and
`OrderValidity`. Enum-typed fields are coerced at construction, accepting a
member's **name or value**, so both `STOP_LMT` and `STOP_LIMIT` resolve and
anything else raises. `Simulator.submit_order` types three fields as
`Union[str, Enum]`, and a string that reached the book uncoerced would compare
unequal to every member: an IOC would rest all day, with no error. Coercing in
`Order` itself makes the invariant hold for every construction path.

`price_level.py` is a FIFO queue of orders at one price. `book.py` is the
single-security limit order book. `core/orderbook/matching.py` is the matching engine:
continuous matching, `run_auction` (maximum-volume opening cross),
`run_call_over`, and opt-in stop self-activation.

Two API distinctions that are easy to get wrong:

- **`get_active_orders()` is not "what is in the book".** It reports the
  submission registry --- every order the book has seen that is still active. Use
  `get_resting_orders()` for what is actually in the market, and
  `is_resting(order)` for one order.
- **`bids` and `asks` are not dicts.** They are a sorted-price container;
  iterating one does not yield prices. Use `.items()`, which already yields
  levels in book order.

The opening auction has three exits --- no bids or asks, no equilibrium price,
and a cross occurred --- and **all three** must park leftover interest into the
continuous book: otherwise an order left from a one-sided pre-open would stay
`PENDING` and full size in `get_active_orders()` but sit in no price level, unable
ever to trade. IOC and FOK residual is canceled rather than parked, because
"execute now or not at all" cannot be honored by resting.

`end_auction` invokes `run_auction` a second time for every queued ticker, so
everything the auction does must be idempotent. `_add_to_book` enforces this
itself rather than trusting call sites: a residual added twice would report
1,600 shares of depth for an 800-share order.

Depth shows each level's displayed quantity: the hidden part of an iceberg order
is left out, although it trades. A level's cached totals are updated after every
fill against it (`PriceLevel.record_fill`), so depth and the fill-or-kill check
see only what still rests.

## 12. Settlement

`core/settlement/` --- obligations, the settlement engine and buy-in, 881
lines. The cycle is dated (`settlement_cycle_for_date`, Section 9.3): T+14
before 1954, T+7 from 1954, T+5 from 2000-08-01, T+4 from 2004-11-10, T+3 from
2011-07-04. A failure to deliver goes to the FME buy-in mechanism (`buyin.py`),
priced 2 % above the higher of the previous session's average and the market
price (Rules 6.4.1.4-6.4.1.5); with no sellers the transaction is rescinded
(Rule 6.4.1.6). `infrastructure/settlement_risk.py::SettlementRiskModel` supplies
counterparty exposure, margin and stress; it is wired into the order-book path
only, through `risk/monitors/settlement.py`, because the tape loop has no
counterparty to be exposed to.

## 13. Securities lending and covered short selling

`core/slb/` --- 7 modules, 1,270 lines. Methodology: covered short-selling
regulations requiring pre-borrow, declaration, disclosure above 5 % of issued
shares per holder, and a 10 % cap on each participant's short position in a
security (`MAX_PARTICIPANT_SHORT`; the regulations count related persons, which
FME does not model), with regulator suspension powers. Short selling is refused before 29 December 2017
(`SHORT_SELLING_EFFECTIVE_DATE`).

| Module | Owns |
| :------------------ | :---------------------------------------------------------------------- |
| `core/slb/core.py` | `SLBRequest`/`SLBTransaction`, `MIN_SLB_QUANTITY` (100), `MAX_LOAN_DAYS`, `DEFAULT_SLB_DATE` |
| `core/slb/matching.py` | two-sided borrow/lend matching by rate |
| `short_selling.py` | the 5 % disclosure rule, the 10 % position cap, suspensions |
| `collateral.py` | the 110 % requirement and the margin-call penalty (the collateral is on the `Account`; `SLBMarket` marks it to market daily) |
| `core/slb/fees.py` | borrow-fee accrual |
| `market.py` | `SLBMarket`, the service the simulation talks to |

Off by default. Enabled with `build_scenario(slb_market=True)`. Measured over
250 days with a `long_short_fund` seated (seed 5, 30 names, 2022): off gives
`can_short=False`, 0 short positions, 0 SLB transactions; on gives `True`, 25
and 197.

Three recorded hazards: the matching engine has no clock of its own and the
driver must inject the date; `MIN_SLB_QUANTITY` constrains requests, not returns
(returning a covered single share returns one share, not the 100-share
minimum); and "no issuance data" is not "no breach" --- the disclosure and
aggregate predicates return `False` and `0.0` for an unknown issuer, which is
indistinguishable from a genuine pass, so a vacuous-answer counter is
incremented and exposed.

Eligibility is era- and index-gated: refused before 29 December 2017 and for
non-Index-20 names, both relaxed by an explicit `enforce_rules=False` research
toggle.

## 14. Corporate actions and indices

`core/corporate_actions/` implements dividends, splits, bonuses, rights and
buybacks over a common base, with all adjustments following index methodology.
Buybacks are era-gated on `buybacks_permitted`. A holder-effects dispatch
subtlety is recorded in the code: dispatch must be by enum **name**, not
`isinstance`, because two import trees can produce distinct classes for the same
logical action.

`core/indices/` computes four indices --- `Index10`, `Index20`, `Index25` and
`AllShareIndex` --- from a live price and share vector: `Index20` as an
equal-weighted geometric mean of price relatives, the others market-capitalization
weighted with a divisor. `IndexMaintenance` keeps them current through a run:
capital changes on their ex-date, delisted members replaced from a reserve list,
listings joining the all-share index, and six-monthly reviews; no change moves the
level. `Index20` carries a circuit breaker for a fall of more than 5 %: from the
previous close through the opening prints, from the session's opening value
during continuous trading (Rule 9.4.1(ii)). The daily loop can halt the run on it
(`index_halt_on_breaker`). On the order-book path,
`Simulator.attach_index_engine` (or `build_exchange_session(index_engine=...)`)
updates the indices at every clock step from NORMAL-board prices, and a
session's first fall beyond 5 % halts trading for 30 minutes; the next session
measures from the new close. Off unless attached; the measured effect is in
`core/indices/README.md`.

Opt-in via `build_scenario(compute_indices=True)`, which configures constituents
from the **simulated** universe rather than the engine's defaults. A legitimate
edge case: an era-aware universe below the minimum constituent count --- only the
pre-1954 OTC era --- yields no engine at all, with a warning rather than an
exception, because an index suite is meaningless in an era with roughly three
listings.

## 15. Participants

### 15.1 Structure

Each participant composes a shared substrate --- `Account`, `Portfolio`,
`ConstraintSet`, `LifecycleState` --- with one `Behavior`. A behavior is a pure
function `decide(archetype, account, portfolio, view) -> [OrderIntent]`.
Behaviors never mutate the market and never see each other, which, with fills
from the price series (Section 5), is what makes the daily loop's counterfactual
property hold.

`Participant.act` calls the behavior, shapes the result, and drops whatever the
constraint gate refuses.

Each participant in a roster has its own `participant_id`. The daily loop keys
accounts, random streams and snapshots by it, and `MarketSimulation` refuses a
roster that repeats one; `build_scenario` refuses an `extra_archetypes` entry
that the default mix already seats, or one listed twice, for the same reason.

### 15.2 Archetypes

<!-- BEGIN GENERATED: archetypes -->

All 11 archetypes as registered by `participants/registry.py::ParticipantRegistry`. Capital figures are FMU.

| Archetype | Style | Typical capital | Brok. | Rebal | Hold | Max | Shrt | Make |
| :------------------ | :---------------- | -----------------: | -------: | -------: | ------: | -----: | :-----: | :-----: |
| `retail` | `momentum` | 500,000 | 1.76% | 5 | 101 | 15 | no | no |
| `hnwi` | `balanced` | 20,000,000 | 1.40% | 10 | 90 | 20 | no | no |
| `institutional` | `value` | 1,000,000,000 | 1.20% | 21 | 180 | 25 | no | no |
| `fund_manager` | `quantitative` | 5,000,000,000 | 1.00% | 1 | 60 | 28 | yes | no |
| `market_maker` | `market_maker` | 5,000,000,000 | 0.80% | 0.042 | 1 | 28 | yes | yes |
| `foreign_investor` | `macro` | 5,000,000,000 | 1.10% | 30 | 365 | 15 | no | no |
| `crowdfunding_investor` | `buy_hold` | 50,000 | 1.76% | 90 | 365 | 5 | no | no |
| `proprietary_trader` | `arbitrage` | 2,000,000,000 | 0.90% | 1 | 21 | 28 | yes | yes |
| `passive_investor` | `index_tracking` | 2,000,000,000 | 1.00% | 30 | 365 | 25 | no | no |
| `long_short_fund` | `long_short` | 3,000,000,000 | 0.90% | 5 | 30 | 20 | yes | no |
| `issuer` | `buyback_issuer` | 2,000,000,000 | 0.80% | 1 | 9999 | 1 | no | no |

No archetype carries a minimum commission: the statutory schedule sets maximum rates and no minimum for secondary trades.

*Brok.* = brokerage rate; *Rebal* = rebalancing frequency in days; *Hold* = average holding period in days; *Max* = maximum concurrent names; *Shrt* = may short sell; *Make* = may market make.

Constraint sets and risk limits:

| Archetype | Max position | Max sector | Tier-3 cap | Approval threshold | Neutral | Daily loss |
| :---------------------- | --------------: | ------------: | ------------: | --------------------: | :--------: | ------------: |
| `retail` | 5.00% | 40.00% | 20% | 10,000,000 | no | — |
| `hnwi` | 10.00% | 45.00% | 25% | 50,000,000 | no | — |
| `institutional` | 15.00% | 50.00% | 10% | 100,000,000 | no | — |
| `fund_manager` | 20.00% | 60.00% | 15% | 500,000,000 | no | — |
| `market_maker` | 25.00% | 70.00% | 30% | 1,000,000,000 | no | — |
| `foreign_investor` | 15.00% | 50.00% | 5% | 200,000,000 | no | — |
| `crowdfunding_investor` | 25.00% | 80.00% | 100% | 100,000 | no | — |
| `proprietary_trader` | 20.00% | 60.00% | 20% | 500,000,000 | no | 2% |
| `passive_investor` | 15.00% | 50.00% | 5% | 100,000,000 | no | — |
| `long_short_fund` | 10.00% | 50.00% | 10% | 500,000,000 | yes | 3% |
| `issuer` | 100.00% | 100.00% | — | — | no | — |

<!-- END GENERATED: archetypes -->

### 15.3 Behaviors

Thirteen behaviors are registered. Eleven are selected by an archetype; two ---
`param_momentum` and `adaptive_liquidity` --- are registered but unselected.
`param_momentum` is the worked example for the parameterized registry:
`build_behavior("param_momentum", lookback=10, top_k=5)`. `adaptive_liquidity`
chooses between posting and taking under a maker/taker fee schedule, for runs
with `build_scenario(maker_taker_policy=...)`. Both are reachable through
`build_behavior`, a `StrategySpec`, or `config/strategies.yaml`, and both run in
the test suite.

Two behaviors are **kits** --- stateful, instantiated per seat rather than
shared: `market_maker` (per-name fair value via a single-pole low-pass filter)
and `buyback_issuer` (its bound `BuybackProgram`). A kit carrying
run-affecting state **must** implement `snapshot_state()` / `restore_state()`;
`simulation/snapshot.py` calls them duck-typed. A kit without them restores to a
cold start with no error, and the numbers still look plausible, which is what
makes the omission dangerous. Pinned by
`participants/tests/test_behavior_state_contract.py`.

### 15.4 Order sizing

Sizing passes through a standard chain in `participants/behaviors/base.py`:

```text
approval_capped(...)  →  liquidity_capped(...)  →  target_buy_quantity(...)
```

- `approval_capped` applies the archetype's compliance approval threshold.
- `liquidity_capped` applies an **opt-in** participation cap as a share of
  trailing average daily volume (`MarketSimulation(max_participation=...)`).
  `build_scenario` defaults it to `0.1`; `MarketSimulation` itself defaults it to
  `None`. Without it, institutional archetypes size orders at thousands of
  percent of a name's daily traded value and the loop fills them in full.

Two further rules are applied by `Participant._shape_order`: the era's
`min_board_lot`, and a minimum economic trade value below which a minimum
commission would exceed the ad-valorem fee. That threshold reads a rate fixed when
the archetype is built (`minimum_ticket_reference_rate`), so a fee cut never
raises it; it is inactive for an archetype without a minimum commission, which is
every shipped archetype. A sell disposing of a whole remaining holding is exempt
from both while the era has an odd-lots board.

### 15.5 Seat heterogeneity

`personality()` derives a deterministic per-seat `Personality` from the
participant id, so two seats of the same archetype are not byte-identical clones:
without it, same-archetype seats would make identical decisions.

### 15.6 A recorded calibration limit

`avg_holding_period_days` binds for only **2 of the 11** trading styles.
`matured_exits` is its sole enforcement point and is called by `value` and
`balanced` only. The other nine --- including `momentum`, `quantitative` and
`arbitrage`, the styles behind `retail`, `fund_manager` and
`proprietary_trader` --- exit on their own signal and never consult the field, so
recalibrating it does not recalibrate those archetypes. Turnover for those seats
is set by their signal and by `rebalancing_frequency_days`.

## 16. Frictions

`frictions/` --- 6 modules, 1,681 lines.

### 16.1 Fees

`frictions/fees.py::FeeEngine` resolves the applicable schedule **by effective
date** from `config/market_data/fees.yaml`, which encodes the fee schedules
across the full timeline (the exchange's commission scales before 2002, the
statutory schedules after, and dated tables for stamp duty and VAT) together with
their sources and a `status` field distinguishing recorded from estimated rates.

A worked example, measured for this document --- `FeeEngine(on=date(2024, 6, 19))`,
`equity_trade_cost(1_000_000.0)`:

| Component | FMU |
| :------------------------------------------------------------- | ---------------------------: |
| Brokerage | 13,600.00 |
| Regulator investor fee | 1,200.00 |
| Investor compensation fund | 100.00 |
| Exchange fee | 1,200.00 |
| Depository fee | 800.00 |
| Depository guarantee fund fee | 100.00 |
| Contract-note stamp duty | 200.00 |
| **Total** | **17,200.00** |

No VAT is charged: on this date the VAT table in `fees.yaml` gives brokerage a rate
of zero.

**The components and the total are kept apart.** `equity_trade_cost` returns a
`FeeBreakdown` (`core/fee_breakdown.py`): a read-only mapping from component name to
amount, with the amount charged in `.total` and labels such as the brokerage tier in
`.info`. The total is not one of the values, so summing the values gives the total
and no caller can count the charge twice. Every fee and levy calculation in the
package returns this type.

Two module constants define behavior that is easy to get wrong:

- `DEFAULT_FEE_DATE = 2022-08-12`. A default-constructed engine resolves its
  schedule and its era from this fixed date, not from the wall clock, so the same
  script gives the same fees in any year.
- `PHYSICAL_SETTLEMENT_RATE = 0.0010` --- certificate handling before
  dematerialization (10 November 2004), zero after.

### 16.2 Spreads

`frictions/bid_ask_spread.py` models spreads from the dated tick table (the
floor's before 11 September 2006), a four-tier liquidity classification and
market-maker quoting behavior, scaled by the era's `spread_multiplier`.

### 16.3 Market impact

See Section 23.

## 17. Compliance

The simulator models a trade-time compliance gate, opt-in through
`build_scenario(compliance=True)`: `simulation/compliance.py::ComplianceMonitor`
runs the two checks in `core/compliance/hooks.py` in the daily loop.

- **Pre-trade:** an order from a sanctioned trader or a frozen account is
  refused; its intent is dropped, as a risk reject is. At each trading day's
  open, before the resting-order pass, such an account's open orders are
  canceled (`ORDER_CANCELED`, reason `compliance_block`) and their holds
  released, so an account sanctioned or frozen during a run cannot trade
  through orders placed before.
- **Post-trade:** every booked fill is checked, on the taker, maker and batch
  paths. A fill at or above the cash-reporting threshold is filed as a
  cash-transaction report, whether it looks suspicious or not. Otherwise, the
  first fill of the day that finds the trader's total for the day at or above
  the threshold raises a daily-total flag, at most once per trader per day;
  this flag is FME's own, since no source adds transactions together.
  `ComplianceMonitor.filings` holds both, each with its `kind`.
- **Era gating:** the gate passes everything before `AML_REGIME_START`
  (2010-06-28, the day the source framework's AML statute commenced), and the
  threshold steps up to the USD 15,000 equivalent (from USD 10,000) on
  `AML_THRESHOLD_UPLIFT` (2023-10-06, when the regulations that set the lower
  amount were replaced). Both are re-checked at the open of every trading day,
  so a run that crosses either date switches on that day.

Not modeled: AML risk scoring and graduated responses, customer due diligence and
onboarding, counterparty ring detection, and record retention.

## 18. Market risk

`risk/` --- 17 modules, driver-agnostic, **opt-in**; with no engine attached both
drivers run bit-identically.

```text
monitors (IDENTIFY)          policy + control (DECIDE)        actions (MITIGATE)
  drawdown       ─┐  RiskMode: AUTONOMOUS | SUPERVISED | OFF   freeze participant
  concentration  ─┤  EnforcementPolicy: ENFORCE | OBSERVE      unfreeze on recovery
  market_wide    ─┼→ DecisionChannel (supervised)              reject order
  liquidity      ─┤                                            market halt
  stress         ─┤
  settlement     ─┘
```

- **`AUTONOMOUS`** --- auto-mitigate per policy; deterministic; snapshot, replay
  and counterfactual safe.
- **`SUPERVISED`** --- route each discretionary mitigation to a
  `DecisionChannel` (deterministic callback, terminal human, or external agent).
  Live channels are recorded and replay through a `RecordedChannel`;
  `counterfactual()` and `run_counterfactual_backtest()` refuse a live engine,
  in the same guard that refuses endogenous impact.
- **`OFF`** --- no-op.

Enforcement is per participant: `ENFORCE` gives a participant autonomous
mitigation, while `OBSERVE` gives it the risk *signal* only --- it still faces the
hard per-intent `ConstraintSet` gate, but is never forced out of a position.

**Concentration is net-aware for hedged books.** When an archetype carries
`ConstraintSet.market_neutral`, sector and portfolio exposure are summed
*signed*, so offsetting long/short legs cancel and a balanced book is not
mis-flagged. Every other participant keeps the gross measure byte for byte. The
pre-trade sector and tier limits measure the same books net and every other
book gross.

## 19. The synthetic world generator

`synthetic/` --- 20 modules at the top level plus 7 intraday, 8,953 + 2,418
lines. `SyntheticMarket.generate` exposes 48 parameters (Section 4.4).

| Component | Module | What it produces |
| :------------ | :----------------------- | :----------------------------------------------------- |
| Tickers | `tickers.py` | seeded pseudo-tickers |
| Securities | `securities.py` | company, sector, ISIN (`ZZ` prefix), issued shares, listing segment |
| Prices | `prices.py` | daily OHLCV from a multi-factor model (Section 22.1) |
| Indices | `indices.py` | SYN-10/20/25/all-share constituent baskets |
| Central bank | `bank.py` | policy-rate dynamics |
| Macro | `synthetic/macro.py` | latent growth / inflation / risk-appetite with a Taylor-rule target |
| FX | `fx.py` | multi-currency rates and equity coupling |
| News | `news.py` | event flow driving volume, spread and delisting |
| Corporate actions | `synthetic/corporate_actions.py` | dividends, splits, bonuses, rights, buyback programs |
| Lifecycle | `synthetic/lifecycle.py` | listings, IPOs, delistings, an active mask |
| Microstructure | `microstructure.py` | spread/depth parameters |
| Intraday | `synthetic/intraday/` | bars, price paths, L2 order books, MM streams, sessions, volume profiles |
| Calibration | `calibration.py` | moment measurement and coupling validation |
| Persistence | `persistence.py` | schema-versioned save/load (JSON and Parquet) |
| Batch | `batch.py` | multi-seed universes, serial and parallel |

**Invariants**, asserted by test: all ISINs carry a visibly non-real prefix; every synthetic security validates
against the regulatory rules (board lot, tick size, listing segment); and
generation is deterministic from a seed.

Every stream is a seeded `random.Random`. The ticker, security, price, bank and
FX generators take integer offsets from the master seed; the newer ones hash a
namespaced key with SHA-256, which is stable, cross-platform and independent of
`PYTHONHASHSEED`. The registry in `synthetic/COUPLED_ECONOMY_DESIGN.md` lists
both; a new stream takes a new namespace, never a new offset.

## 20. Infrastructure

Three live modules, owned by the package so it stays standalone:

| Module | Consumers | Provides |
| :---------- | :-------------------------------------------- | :--------------------------------- |
| `event_store.py` | `simulation/events.py`, `simulation/loop.py`, `risk/engine.py`, `risk/report.py` | `EventType`, `Event`, `EventStore` (in memory, indexed; a restore replaces one run's events) |
| `settlement_risk.py` | `risk/monitors/settlement.py` | `SettlementRiskModel`, counterparty and margin types |
| `exact_sum.py` | every float total in the package | `exact_sum`, the exactly rounded sum (Section 25) |

`infrastructure/__init__.py` is load-bearing: every consumer imports through the
package, so a re-export naming a removed module is an `ImportError` at
`simulation/loop.py` import time, not a quiet leftover.

---

# Part IV --- Methodology and theoretical grounding

Every model below is named, sourced and mapped to its implementation. Full
bibliographic entries are in the References section.

## 21. Market-microstructure models

### 21.1 The OTC dealer market

`core/orderbook/dealer_market.py` combines three classical models to represent
the pre-1954 market.

**Dealer pricing.** Following [Ho and Stoll (1981)](#ref-ho1981), the dealer
quotes around a reservation price that shifts *away* from its inventory: a long
inventory pushes quotes down to offload, a short inventory pushes them up to
cover. In their model the spread is the revenue-maximizing spread for the demand
the dealer faces plus a premium for the risk each trade adds (p. 62); here the
half-spread is a fixed fraction of the mid (`base_half_spread`), a stylized value.
As implemented:

$$r = \text{mid}\cdot\left(1 - \text{inventory\_aversion}\cdot\frac{\text{inventory}}{\text{inventory\_scale}}\right), \qquad \text{quotes} = r\,(1 \pm \text{base\_half\_spread})$$

**Search.** In an over-the-counter market, counterparties must find each other
([Duffie et al., 2005](#ref-duffie2005)). Each attempt here finds one with
probability `contact_probability`, which `dealer_config_for_era` sets to one
minus the era's `no_trade_probability`, and at least 0.05: 0.40 before 1954. A
failed search is no trade.

**Bargaining.** Once a counterparty is found, the price splits the gap between
the dealer's quote and the mid by the agent's `bargaining_power`: at 0 the agent
trades at the quote, at 1 at the mid. The default, 0.5, splits the gap equally,
the solution of [Nash (1950)](#ref-nash1950) with linear utilities.

**Stated limitation.** This is a stylization, chosen so that each decision is
just a side and a size, which keeps it tractable; it is not a tick-faithful
reconstruction of historical dealer behavior.

### 21.2 Adverse selection in quoting

`participants/kits/market_maker/kit.py` cites [Glosten and Milgrom (1985)](#ref-glosten1985)
and [Copeland and Galai (1983)](#ref-copeland1983): a maker quoting against
possibly informed flow must widen its spread to cover its expected losses to
informed traders. This is the theoretical basis for the news-driven toxic-spread
widener.

**Measured at the defaults.** The maker's half-spread follows volatility: over
60 days with two makers (seeds 0 to 3), none of a run's 3,360 quotes sits at the
`max_spread_pct/2` cap of 5 %, and the median half-spread is 2.5 to 2.8 % of the
mid. The news-driven widener doubles it, which would cross the cap for 61 to
85 % of quotes, so under an event the kit raises its own ceiling to a 7.5 %
half-spread (`toxic_max_spread_mult`); with `news=True`, 334 of 340 toxic quotes
widen by the full 2.0x (`participants/kits/README.md`).

### 21.3 Call-over auction

`core/orderbook/call_over.py` and
`core/orderbook/matching.py::run_auction` implement a
single-price call auction clearing at maximum matched volume, with the heavy side
rationed by price priority and only matched volume trading. The opening auction
follows the exchange's rule; the call-over applies the same rule once per call, a
stylization of the floor (sources document, Section 2.2).

### 21.4 The call-over without an intermediary

The call-over seats no intermediary, because the exchange had no jobbers or other
trading intermediaries (sources document, Section 10.1). A call clears only between
investors and nobody may short, so a seller must hold stock. In era-aware call-over
runs every seat therefore opens
with a portfolio worth 50 % of its capital (stylized;
`simulation/scenario.py::_CALL_OVER_OPENING_PORTFOLIO_PCT`); later eras start in
cash. The calls stay thin although about half of the orders are sales: in four
250-day runs from 1985, 48 of the 2,451 calls of a security that receive an
order hold both a buyer and a seller, and each of the 48 clears, for 96 fills
in all. The count does not change between opening fractions of 5 % and 50 %.

## 22. Statistical and econometric models

### 22.1 The price model

`synthetic/prices.py` uses a multi-factor log-return decomposition, with the
market and industry factors that [King (1966)](#ref-king1966) found in stock
returns:

$$r_{i,t} = \beta_i^M f^M_t + \beta_i^S f^S_{s(i),t} + \varepsilon_{i,t}$$

with a daily market factor $f^M_t \sim N(\mu/252,\ \sigma_M/\sqrt{252})$, a
sector factor $f^S_t \sim N(0,\ \sigma_S/\sqrt{252})$, and an idiosyncratic term.
Market beta is drawn from $N(1.0, 0.30)$, sector loading from $N(1.0, 0.20)$.
Daily moves are clamped to the day's Normal-Board band: ±10 %, and ±15 % in the
call-over eras.

### 22.2 Volatility clustering

Opt-in `vol_clustering=True` replaces the constant market-factor variance with a
**GARCH(1,1)** recursion ([Bollerslev, 1986](#ref-bollerslev1986)) carrying an
asymmetry term from [Glosten et al. (1993)](#ref-glosten1993):

$$\sigma^2_t = \omega + (\alpha + \lambda\,\mathbb{1}[\varepsilon_{t-1}<0])\,\varepsilon^2_{t-1} + \beta\sigma^2_{t-1}, \qquad \omega = \sigma^2_\infty\left(1 - \alpha - \tfrac{\lambda}{2} - \beta\right)$$

**The $\lambda/2$ term is load-bearing** in both the recursion and the guard. It
is the GJR covariance-stationarity condition and the only way the unconditional
variance is preserved: without it, parameters that look stationary can sum to a
persistence above one, an explosive process with no finite unconditional level.
Default off, and the disabled path consumes no RNG, so output is byte-identical
to the Gaussian model.

**A modeling tension.** The daily clamp truncates extreme daily moves, so a
hard-limit market cannot exhibit fat *daily* return tails: clustering raises
kurtosis and the clamp caps it. This is faithful to a price-limit market, and
unbounded fat tails live at intraday frequency or with the clamp disabled. The
calibrator removes each corporate action's ex-date effect before it measures;
measured on raw closes, every split and bonus ex-date would read as a market
move.

### 22.3 Macroeconomy

`synthetic/macro.py` implements a latent macro driver with:

- **Ornstein–Uhlenbeck** mean reversion for the three latent factors, growth,
  inflation and risk appetite ([Uhlenbeck & Ornstein, 1930](#ref-uhlenbeck1930)),
  the process [Vasicek (1977)](#ref-vasicek1977) used for the short rate;
- a **Taylor rule** policy-rate target ([Taylor, 1993](#ref-taylor1993));
- optional **regime switching** ([Hamilton, 1989](#ref-hamilton1989)) over four regimes:
  expansion, slowdown, recession, crisis, as an O(*n*) categorical chain against
  a fixed transition matrix.

### 22.4 Robust volatility estimation

`simulation/loop.py` estimates per-name daily volatility from a **median absolute
deviation** scaled by the Gaussian consistency factor
$1/\Phi^{-1}(0.75) = 1.4826$ ([Hampel, 1974](#ref-hampel1974); [Rousseeuw & Croux, 1993](#ref-rousseeuw1993)),
which makes MAD × 1.4826 a consistent estimator of σ for normal data while
keeping MAD's 50 % breakdown point. Below `_MIN_VOL_OBSERVATIONS = 8` returns the
estimator declines to answer and the impact model uses its documented default,
rather than reporting a number from three observations.

### 22.5 Intraday bar construction

`synthetic/intraday/bars.py` gives each continuous bar a high-low range. For a
driftless Brownian price over one bar the expected log range is
$E[\ln(H/L)] = \sigma_{\text{bar}}\sqrt{8/\pi} \approx 1.596\,\sigma_{\text{bar}}$,
from the same range distribution as the high-low volatility estimator of
[Parkinson (1980)](#ref-parkinson1980); $\sigma_{\text{bar}}$ is estimated from
the path's realized per-bar returns. Auction bars keep a zero range, since an
auction prints one price.

## 23. Market impact

### 23.1 The square-root law

`frictions/market_impact.py` implements

$$\frac{\Delta P}{P} = Y\,\sigma_{\text{daily}}\sqrt{Q/V}$$

for a metaorder of size *Q* against daily traded volume *V*. The sources, as
cited in the module:

- [Tóth et al. (2011)](#ref-toth2011) state the law in this form, with *Y* "of
  order unity" and published exponents between 0.4 and 0.7. They add their own
  data, nearly 500,000 futures trades (an exponent of 0.5 for small-tick and 0.6
  for large-tick contracts), and explain the square root by a latent order book
  whose liquidity vanishes near the current price.
- [Almgren et al. (2005)](#ref-almgren2005) scale impact by the stock's daily
  volatility times a function of trade size relative to volume, the
  $\sigma \cdot f(Q/V)$ factorization used here. For temporary impact they fit
  an exponent of 3/5, not 1/2.
- [Bouchaud et al. (2018, Chapter 12)](#ref-bouchaud2018) review the square-root
  law for metaorders.

FME sets *Y* = 0.7 (`IMPACT_SQRT_LAW_PREFACTOR`), within the order-unity range.

### 23.2 Why the form matters

The impact scales with each name's own daily volatility, as the factorization
above has it: a constant in its place would charge every name the same
impact at a given participation, whatever its volatility.
`ExecutionConfig.max_impact` is the only cap on it, so the caller's ceiling is
the one that binds.

## 24. Assumptions and limits

Collected here so they are not scattered:

1. **Everything is synthetic.** No result is a statement about a real market.
2. **From 11 September 2006 the daily loop has no price impact between
   participants.** This is the price paid for exact counterfactuals. Before that
   date a call or the dealer links them, and the counterfactual functions refuse
   such a run (Section 5). If you need agents to move each other's prices, use
   the order book or enable endogenous impact and accept losing exactness.
3. **Pre-1954 microstructure is a stylization** (Section 21.1).
4. **The OTC reference price is unbounded** (Section 7.5): no rule imposes a band
   on a market with no exchange.
5. **Daily fat tails are structurally suppressed** by the daily clamp
   (Section 22.2), faithfully to a price-limit market.
6. **`avg_holding_period_days` binds for only 2 of 11 styles**
   (Section 15.6).
7. **Fee values found in no source are marked `stylized`** in the configuration
   and are stylized: the transfer duty before December 1967 and from 14 June 1985
   to 6 June 1990, the contract-note amounts before June 1985, and the regulator's
   transaction fee from July 1997 to 18 July 2002. The statutory schedules from
   19 July 2002 are checked against their text.
8. **`_submit_dealer` ignores limit prices** (Section 7.5).

---

# Part V --- Verification, determinism and provenance

## 25. Determinism architecture

Same seed plus same inputs produces byte-identical output. This is enforced at
five layers:

1. **Generator reproducibility** ---
   `synthetic/tests/test_reproducibility_all.py` fingerprints every generator and
   the full world matrix.
2. **Loop reproducibility** --- `simulation/tests/test_run_fingerprint.py` runs
   the seed × era × flag matrix twice and requires identity, and asserts
   `run()` equals *N* × `step()`.
3. **Frozen defaults** --- default-configuration runs must hash to a committed
   value (Section 26).
4. **Cross-process identity** --- two fresh interpreters under different
   `PYTHONHASHSEED` values must produce the same fingerprint. This is what makes
   the SHA-256 sub-seeding, rather than Python's hash, load-bearing.
5. **Cross-version identity** --- Python 3.12 made the built-in `sum()` of floats
   compensated, and 3.11 adds left to right, so the two round some totals
   differently in the last bit. Every float total goes through
   `infrastructure/exact_sum.py::exact_sum`, which rounds exactly with
   `math.fsum`, so a run gives the same bytes on Python 3.11, 3.12 and 3.13.
   `simulation/tests/test_run_fingerprint.py` replaces the built-in with
   left-to-right addition and requires the frozen fingerprints to hold.

Equality is checked by a single canonical, memory-address-free normalizer
(`canon`): recursively, a dataclass becomes a field dict, an enum becomes
`[type, name]`, a date becomes an ISO string, a float becomes its `repr` for full
precision, and the fallback is a sorted `__dict__` so no `0x…` addresses leak.
It is folded into a SHA-256 over a sort-keyed JSON dump. The loop suite
**imports** it from the synthetic suite rather than reimplementing it, so the two
can never disagree about what "identical" means.

**Event-log identity is also deterministic:** the run id derives from the seed,
the event id from `(correlation_id, sequence_number)`, and the timestamp from the
simulated tape date. A restore makes the log the snapshot's and sets the
sequence counter back, so an `atomic_steps` rollback, or a restore into the same
simulation, keeps no event of the days it undoes and records them again with
the same ids.

The event log is kept **out** of the run fingerprint. The frozen baselines answer
"did the numbers a study reports move"; folding in the log would make every added
or reworded event a behavior change. The two properties are tested separately.

## 26. Frozen baselines

<!-- BEGIN GENERATED: frozen-baselines-note -->

The 4 committed run fingerprints, read from `simulation/tests/test_run_fingerprint.py::FROZEN_DEFAULTS`. A change that moves one of these values must update it and say why in the release notes.

| Baseline | SHA-256 of the canonicalized run |
| :---------------------------- | :------------------------------------------------------------ |
| `default_seed0` | `551086442ae0341138f1c3172f311877`  `8fae45ed0e6a09c7aa5b41dc050a7065` |
| `era_1935_otc` | `aaad3d8afa613c9a3244d40c89f10f76`  `ecaf9970e11a3995b39a07b62ed52b38` |
| `era_1985_callover` | `1475d9341aa4e642d7bf6252ca7f75ad`  `8761b9a267ea394798eec70287439c41` |
| `era_2024_lob` | `4d0f2d9388aaf9272e908b80d81d3dec`  `12ac33837df7f2b46237593c5177d28d` |

<!-- END GENERATED: frozen-baselines-note -->

Four default configurations are pinned by SHA-256 in
`simulation/tests/test_run_fingerprint.py::FROZEN_DEFAULTS`: `default_seed0`,
`era_1935_otc`, `era_1985_callover` and `era_2024_lob`. Any change that moves one
must update the frozen value and say why in the release notes. Without that, an
intended change of default is indistinguishable from a bug, and results produced
before the change are not comparable with results produced after it.

**To identify the code behind a result, cite the version and the source
fingerprint** (Sections 1.5 and 28). The version marks releases; the fingerprint
identifies the exact source and configuration, including any change made
between two releases.

## 27. Test architecture

The counts table (§2.1) gives the size of the test layer beside the production
code it guards; Section 4.3 gives the commands that run it.

Beyond unit and integration tests, several **guard families** each catch a
failure that would otherwise pass without an error:

| Guard family | Representative module | Catches |
| :-------------- | :-------------------------------------------- | :------------------------------ |
| Reproducibility | `synthetic/tests/test_reproducibility_all.py` | non-determinism in any generator |
| Frozen baselines | `simulation/tests/test_run_fingerprint.py` | a default output moving unannounced |
| Inert flags | `simulation/tests/test_no_inert_flags.py` | a knob that is wired but has no effect |
| Reachability | `simulation/tests/test_reachability.py` | a subsystem no run can reach |
| Wall-clock | `simulation/tests/test_no_wall_clock_on_the_live_path.py` | `date.today()` on a live path |
| Public API contract | `simulation/tests/test_public_api_contract.py` | an unannounced surface change |
| Standalone | `tests/test_standalone.py` | an import outside the package |
| Diagram currency | `tests/test_architecture_diagram_is_current.py` | a diagram drifting from the code |
| Document currency | `frontier_market/tests/test_technical_reference_is_current.py` | **this document** drifting from the code |

Two practices hold throughout the suite:

1. **A test asserts what the rules require,** not what the code happens to do, so
   it cannot pin a defect in place.
2. **A test double returns the real return type,** so it cannot hide a contract
   error the real component would expose.

## 28. Provenance for a published study

To make a result reproducible by a third party, record all of:

1. **The version and the source fingerprint** of the code
   (`RunProvenance.version` and `RunProvenance.source_fingerprint`). Two copies
   with the same version can differ; two with the same fingerprint cannot.
2. **The seed** and every non-default parameter.
3. **Which execution model** was used --- daily loop or order book.
4. **Which opt-in subsystems** were enabled, since almost everything is off by
   default.
5. **The run fingerprint**, obtainable the same way the frozen baselines are
   computed.

`simulation/provenance.py` records run provenance programmatically, and
`simulation/backtest.py` provides `save_report` / `load_report`.

## 29. Known limitations and inert flags

Section 24 collects the modeling assumptions. Two operational limitations
belong here instead:

- **`index_halt_on_breaker` is a modifier, not a behavior.** Alone it changes
  nothing, because it only matters in a run where the breaker actually fires.
  It is listed in the inert-flag suite's known-inert set for that reason, and
  that entry is a statement about the test horizon, not about the flag being
  broken.
- **`compute_indices=True` can legitimately produce no engine.** An era-aware
  universe below the minimum constituent count --- only the pre-1954 OTC era ---
  has no baskets, so the builder logs a warning and returns `None`. A caller who
  explicitly asks for too few securities still gets a `ValueError`, because that
  is a misconfiguration rather than a historical fact.

---

# Part VI --- Applications

> **DERIVED CONTENT --- NOT CODE-VERIFIED**
>
> **Everything in Part VI is interpretation, not extraction.** Parts I–V state
> what the code does and can be checked against it. This part states what the
> code could be *used for*. Each subsection names the specific verified
> capability and file it rests on, and states its caveats. Read the capability
> citation, not the framing.

## 30. How to read this part

Each application below gives the claim, the verified capabilities it depends on
with their locations, and its caveats; a use case that needs something the package
lacks says so. The traceability matrix in Section 38 collapses the whole part
into capability-to-application pairs.

## 31. Academic and quantitative research

**The claim.** `frontier_market` is usable as a research instrument for market
microstructure, market design, execution, and the economics of frontier and
emerging equity markets.

**Rests on.**

- Exact counterfactual replay from 11 September 2006
  (`simulation/replay.py::counterfactual`), which permits genuine attribution:
  change one participant, and every other participant's results stay the same.
- Frozen fingerprints (`simulation/tests/test_run_fingerprint.py`) and
  cross-process determinism, which make a published result reproducible by a
  reader.
- Ten regulatory eras (`core/regulatory/era_profile.py`), which permit
  comparative-institutional work --- the same participants under call-over
  versus continuous matching --- that real data cannot support, because no market
  runs two microstructures concurrently.
- Named, cited models (Part IV) rather than unattributed heuristics.
- `synthetic/calibration.py`, which measures generated moments against targets.

**Caveats.**

- Results are statements about a *model*, never about a real market. Any paper
  using this must say so.
- The daily loop has no inter-participant price impact by construction
  (Section 5). A study about participants affecting each other must use the
  order-book path or enable endogenous impact and forfeit exactness.
- Fee values found in no source are marked `stylized` in the configuration
  (Section 24, item 7).
- The version alone does not identify the code; cite the source fingerprint
  with it (Section 26).

## 32. Education

**The claim.** The package supports university and graduate teaching in market
microstructure, financial regulation, and computational finance.

**Rests on.**

- Ten eras with genuinely different microstructures, so students can *see* what
  a call-over market does differently from a continuous book --- the measured
  topology in Section 7.3 is a one-command demonstration that a dealer market is
  a star and a book is not.
- `synthetic/demo.py` and the three turnkey entry points, which produce a
  working market in a few lines.
- Determinism, so an exercise gives every student the same answer and grading is
  tractable.
- Named academic models with citations (Part IV), so a course can move directly
  between paper and implementation.
- Regulatory machinery --- price limits, board lots, tick sizes, settlement
  cycles, circuit breakers, the AML reporting thresholds by era --- as executable
  rules rather than prose.
- `viz/`, which draws the dated rules, the cost of a trade through the eras, a
  world's prices, the stylized facts and a run's market health from the same
  lookups a run uses.

**Caveats.**

- There is no courseware: no notebooks, no exercises, no solutions, no lecture
  material. The substrate is here; the pedagogy is not.
- The codebase is large (the counts table, §2.1) and its documentation assumes
  a practitioner reader.
- The plots are static images: there is no interactive dashboard or
  animation.

## 33. Corporate training and certification

**The claim.** The determinism and the regulatory model together support
assessable training --- which is a stronger claim than "training", because
assessment requires that everyone's run agree.

**Rests on.**

- Frozen fingerprints and cross-process determinism: an exercise has *one*
  correct numeric answer, independent of machine, OS and Python hash seed. This
  is the property that makes certification mechanically gradeable, and it is the
  single strongest argument for this use case.
- The compliance gate --- sanctions screening, frozen accounts and era-dated
  cash-reporting thresholds --- as a live system trainees operate rather than
  read about.
- The risk engine's `SUPERVISED` mode with a `TerminalChannel`, which routes each
  discretionary mitigation to a human decision and **records it**
  (`risk/control.py`). A recorded decision log replayed through a
  `RecordedChannel` is, structurally, an assessment artifact.
- Era-specific rules, allowing scenario design against a chosen regulatory
  regime.
- Settlement failure and buy-in (`core/settlement/buyin.py`) for operations
  training.

**Caveats.**

- No assessment framework, scoring rubric, scenario library or learner-management
  integration exists.
- The compliance model is a research model. It must not be represented as
  training against any real jurisdiction's requirements, and any certification
  built on it certifies competence with *this simulator*.
- `SUPERVISED` mode with a live channel makes `counterfactual()` refuse, by
  design --- so an assessed session is not replayable as an exact counterfactual.

## 34. Public training

**The claim.** The package can back public-facing market education --- how an
exchange works, why settlement takes time, what a price limit does, what a market
maker is for.

**Rests on.**

- Historical progression across ten eras as a narrative spine, from a
  gentleman's-agreement dealer market to an electronic book.
- Frictions made visible and itemized: the fee breakdown in Section 16.1 is a
  concrete answer to "what does trading actually cost".
- Everything being synthetic, which removes any risk of a learner mistaking an
  exercise for advice about a real security.

**Caveats.**

- No user interface of any kind. Public training would require a front end that
  does not exist.
- Content requires a domain expert; the package supplies mechanics, not
  explanation.
- The FMU and the FME are fictional, which is an advantage for safety and a
  disadvantage for immediate relevance to a lay audience.

## 35. Niche and specialist training

**The claim.** Several narrow, hard-to-train topics have unusually good support
here, because the package models them as first-class mechanisms rather than
approximations.

| Niche | Rests on | Caveat |
| :--------------- | :----------------------------------------- | :------------------------------ |
| Securities lending and covered shorts | `core/slb/` --- 110 % collateral, margin calls, 5 % disclosure, 10 % position cap per participant, suspensions | Off by default; needs issuance data or every short is refused |
| Settlement operations and fails | `core/settlement/` --- obligations, failure, buy-in, dated cycles | Buy-in is modeled, not procedurally detailed |
| Market-making economics | `participants/kits/market_maker/`, `core/market_making/quote_core.py` | Needs resting orders, or the maker pays the spread on both legs (Section 6.3) |
| Pre-electronic microstructure | `core/orderbook/dealer_market.py`, `call_over.py` | Stylized, not archival (Section 21.1) |
| Trade-time AML checks | `core/compliance/hooks.py`, `simulation/compliance.py` | Sanctions, frozen accounts and cash-reporting flags only; no risk scoring, due diligence or ring detection |
| Corporate-action processing | `core/corporate_actions/`, index divisor adjustment | Dispatch-by-enum-name subtlety (Section 14) |
| Circuit breakers and halts | `risk/monitors/market_wide.py`, `Index20` | Breaker rarely fires at short horizons |

## 36. Testing financial software with synthetic data

**The claim.** A generated world is test data for software that handles market
data: backtesters, data pipelines, and corporate-action and index calculators.

**Rests on.**

- `synthetic/world.py::SyntheticMarket.generate`, which produces prices and
  volumes, corporate actions with their ex and payment dates, index constituents
  and index series, listings and delistings, and intraday bars and order books.
- `synthetic/persistence.py` (`save_market`, `load_market`): schema-versioned JSON
  and Parquet files.
- Determinism: the same seed and version give the same bytes, so a test fixture
  stays fixed, and no data license is needed.

**Caveats.**

- The files follow FME's own schema and conventions (the FMU, `ZZ` ISINs, FME's
  rules), not a real feed format.
- The data's statistical properties are those of the model (Part IV), not of any
  real market.

## 37. Rule-change analysis

**The claim.** A study can compare the same participants under two versions of a
rule (a tick table, a price limit, a settlement cycle, short selling, a fee
schedule, call-over against continuous matching) with everything else held
fixed.

**Rests on.**

- The daily loop's exogenous tape: runs with the same seed that differ in one rule
  see the same price path (Section 5), and from 11 September 2006 exact
  counterfactual replay (`simulation/replay.py::counterfactual`) holds every
  other participant's results constant.
- The rules as data: the era registry (`core/regulatory/era_profile.py`), the
  dated schedules (`config/market_data/fees.yaml`, the tick and session tables),
  `build_scenario`'s `maker_taker_policy` and `slb_market`, and the
  settlement-cycle override in `frictions/config/frictions.yaml`.

**Caveats.**

- A rule's effect can be built into the model by construction: when the
  participants' rules or the measure chosen make the result follow arithmetically
  from the setup, the comparison measures the encoding, not the rule. Check first
  that FME produces the behavior the question needs.
- From 11 September 2006 the daily loop has no inter-participant price impact
  (Section 5), and whether a scripted participant trades does not depend on what
  the trade costs: a levy reaches its orders only through its equity, by which it
  sizes them (`participants/README.md`). A study of fee levels therefore cannot show
  a participation response.
- Results are statements about the model, never about a real market.

## 38. Capability-to-application traceability

| Verified capability | Location | Rsch | Educ | Cert | Publ | Nich | Test | Rule |
| :------------------------- | :--------------------------------------- | :-----: | :-----: | :-----: | :-----: | :-----: | :-----: | :-----: |
| Exact counterfactual replay, from 2006 | `simulation/replay.py` | P | S | S | | | | P |
| Frozen fingerprints | `simulation/tests/` `test_run_fingerprint.py` | P | P | P | S | S | P | P |
| Ten-era registry | `core/regulatory/` `era_profile.py` | P | P | P | P | P | S | P |
| Three matching modes | `core/orderbook/` | P | P | P | P | P | S | P |
| Bilateral counterparties | `core/exchange_session.py` | P | P | P | | P | S | S |
| 11 archetypes, 13 behaviors | `participants/` | P | P | S | S | S | | P |
| Statutory fee resolution | `frictions/fees.py` | P | P | P | P | S | S | P |
| Square-root impact law | `frictions/market_impact.py` | P | P | S | | P | | S |
| SLB and covered shorts | `core/slb/` | P | S | P | | P | | S |
| Trade-time AML checks | `core/compliance/` | P | P | P | S | P | | S |
| Risk `OBSERVE` / `SUPERVISED` | `risk/` | P | S | P | | P | | S |
| Snapshot and restore | `simulation/snapshot.py` | P | S | S | | | S | S |
| Schema-versioned persistence | `synthetic/persistence.py` | P | | S | | | P | |
| Multi-seed batch worlds | `synthetic/batch.py` | P | | S | | | P | S |
| Settlement and buy-in | `core/settlement/` | S | P | P | P | P | S | P |
| Index suite, circuit breaker | `core/indices/` | P | P | S | P | P | S | S |

Columns: **Rsch** research (§31), **Educ** education (§32), **Cert** corporate
training and certification (§33), **Publ** public training (§34), **Nich** niche
and specialist training (§35), **Test** testing financial software (§36), **Rule**
rule-change analysis (§37).

Cells: **P** primary dependency, **S** secondary, blank not material.

---

# References

## Academic works

[]{#ref-almgren2005}Almgren, R., Thum, C., Hauptmann, E., & Li, H. (2005). Direct
estimation of equity market impact. *Risk*, *18*(7), 57–62.

[]{#ref-bollerslev1986}Bollerslev, T. (1986). Generalized autoregressive
conditional heteroskedasticity. *Journal of Econometrics*, *31*(3), 307–327.
<https://doi.org/10.1016/0304-4076(86)90063-1>

[]{#ref-bouchaud2018}Bouchaud, J.-P., Bonart, J., Donier, J., & Gould, M.
(2018). *Trades, quotes and prices: Financial markets under the microscope*.
Cambridge University Press. <https://doi.org/10.1017/9781316659335>

[]{#ref-copeland1983}Copeland, T. E., & Galai, D. (1983). Information effects on
the bid-ask spread. *The Journal of Finance*, *38*(5), 1457–1469.
<https://doi.org/10.1111/j.1540-6261.1983.tb03834.x>

[]{#ref-duffie2005}Duffie, D., Gârleanu, N., & Pedersen, L. H. (2005).
Over-the-counter markets. *Econometrica*, *73*(6), 1815–1847.
<https://doi.org/10.1111/j.1468-0262.2005.00639.x>

[]{#ref-glosten1993}Glosten, L. R., Jagannathan, R., & Runkle, D. E. (1993). On
the relation between the expected value and the volatility of the nominal excess
return on stocks. *The Journal of Finance*, *48*(5), 1779–1801.
<https://doi.org/10.1111/j.1540-6261.1993.tb05128.x>

[]{#ref-glosten1985}Glosten, L. R., & Milgrom, P. R. (1985). Bid, ask and
transaction prices in a specialist market with heterogeneously informed traders.
*Journal of Financial Economics*, *14*(1), 71–100.
<https://doi.org/10.1016/0304-405X(85)90044-3>

[]{#ref-hamilton1989}Hamilton, J. D. (1989). A new approach to the economic
analysis of nonstationary time series and the business cycle. *Econometrica*,
*57*(2), 357–384. <https://doi.org/10.2307/1912559>

[]{#ref-hampel1974}Hampel, F. R. (1974). The influence curve and its role in
robust estimation. *Journal of the American Statistical Association*, *69*(346),
383–393. <https://doi.org/10.1080/01621459.1974.10482962>

[]{#ref-ho1981}Ho, T., & Stoll, H. R. (1981). Optimal dealer pricing under
transactions and return uncertainty. *Journal of Financial Economics*, *9*(1),
47–73. <https://doi.org/10.1016/0304-405X(81)90020-9>

[]{#ref-king1966}King, B. F. (1966). Market and industry factors in stock price
behavior. *The Journal of Business*, *39*(1, Pt. 2), 139–190.
<https://doi.org/10.1086/294847>

[]{#ref-nash1950}Nash, J. F. (1950). The bargaining problem. *Econometrica*,
*18*(2), 155–162. <https://doi.org/10.2307/1907266>

[]{#ref-parkinson1980}Parkinson, M. (1980). The extreme value method for
estimating the variance of the rate of return. *The Journal of Business*,
*53*(1), 61–65. <https://doi.org/10.1086/296071>

[]{#ref-rousseeuw1993}Rousseeuw, P. J., & Croux, C. (1993). Alternatives to the
median absolute deviation. *Journal of the American Statistical Association*,
*88*(424), 1273–1283. <https://doi.org/10.1080/01621459.1993.10476408>

[]{#ref-taylor1993}Taylor, J. B. (1993). Discretion versus policy rules in
practice. *Carnegie-Rochester Conference Series on Public Policy*, *39*,
195–214. <https://doi.org/10.1016/0167-2231(93)90009-L>

[]{#ref-toth2011}Tóth, B., Lempérière, Y., Deremble, C., de Lataillade, J.,
Kockelkoren, J., & Bouchaud, J.-P. (2011). Anomalous price impact and the
critical nature of liquidity in financial markets. *Physical Review X*, *1*(2),
Article 021006. <https://doi.org/10.1103/PhysRevX.1.021006>

[]{#ref-uhlenbeck1930}Uhlenbeck, G. E., & Ornstein, L. S. (1930). On the theory
of the Brownian motion. *Physical Review*, *36*(5), 823–841.
<https://doi.org/10.1103/PhysRev.36.823>

[]{#ref-vasicek1977}Vasicek, O. (1977). An equilibrium characterization of the
term structure. *Journal of Financial Economics*, *5*(2), 177–188.
<https://doi.org/10.1016/0304-405X(77)90016-2>

## Regulatory and institutional sources

**FME is fictional.** Its names, tickers, companies, currency, index levels and
prices are invented, and it must never be presented as a real exchange or as a
replica of one.

**Its institutional design is not invented.** FME's rulebook, and the dates on
which its rules change, follow the rules of Kenya's capital markets. The sources
document, `docs/INSTITUTIONAL_DESIGN_SOURCES.md`, gives the source of every
institutional rule and parameter (the official text, with its edition and rule
number, or a published study), how FME's version differs where it does, and which
values are FME's own design. Fee values found in no source are marked
`status: stylized` in the configuration.

## Package documentation

- `frontier_market/synthetic/COUPLED_ECONOMY_DESIGN.md` --- coupled-economy
  design and the RNG namespace registry.
- The leaf documentation under each subpackage.

---

# Appendices

## Appendix A --- Public API index {#appendix-a}

<!-- BEGIN GENERATED: public-api -->

These 355 names, exported via `__all__` across 26 importable subpackages, are the supported interface. The rest of the package ships with them as implementation detail and may change in any release. Until version 1.0, the supported names may change too.

**`frontier_market.core`** — 35 exported

> `ExchangeSession`, `ExchangeSessionReport`, `build_exchange_session`, `Simulator`, `Timeline`, `get_timeline`, `EraProfile`, `MatchingMode`, `get_era_profile`, `RegulatoryEngine`, `BoardLotRules`, `TickSizeRules`, `PriceLimitRules`, `TradingSessionRules`, `TradingSession`, `ReferencePriceEngine`, `Order`, `OrderSide`, `OrderType`, `OrderStatus`, `PriceLevel`, `OrderBook`, `MatchingEngine`, `BoardType`, `BoardManager`, `SettlementEngine`, `SettlementObligation`, `SettlementStatus`, `BuyInProcessor`, `BuyInResult`, `MarketMakerMode`, `BrokerDrivenMM`, `FormalMarketMaker`, `QuoteObligation`, `MarketMakerEngine`

**`frontier_market.core.orderbook`** — 18 exported

> `Order`, `OrderSide`, `OrderType`, `OrderStatus`, `OrderValidity`, `PriceLevel`, `OrderBook`, `Trade`, `MatchingEngine`, `CallOverIntent`, `CallOverFill`, `CallOverResult`, `clear_call_over`, `DealerMarket`, `DealerBook`, `DealerMarketConfig`, `DealerFill`, `dealer_config_for_era`

**`frontier_market.core.regulatory`** — 27 exported

> `Timeline`, `get_timeline`, `settlement_cycle_for_date`, `hft_prohibited_for_date`, `EraProfile`, `MatchingMode`, `ERA_PROFILES`, `get_era_profile`, `get_era_profile_by_id`, `dividend_wht_on`, `foreign_investors_allowed_on`, `normal_board_limit_on`, `settlement_is_physical_on`, `RegulatoryEngine`, `BoardLotRules`, `BoardType`, `TickSizeRules`, `PriceLimitRules`, `TradingSessionRules`, `TradingSession`, `OrderValidity`, `ReferencePriceEngine`, `TradeSummary`, `ListingSegment`, `SecurityListing`, `MarketCalendar`, `frontier_public_holidays`

**`frontier_market.core.boards`** — 2 exported

> `BoardType`, `BoardManager`

**`frontier_market.core.settlement`** — 6 exported

> `SettlementEngine`, `SettlementObligation`, `SettlementStatus`, `BuyInProcessor`, `BuyInResult`, `BUYIN_TRIGGER_TIME`

**`frontier_market.core.slb`** — 11 exported

> `SLBRequest`, `SLBRequestSide`, `SLBTransaction`, `SLBTransactionStatus`, `CollateralManager`, `SLBMatchingEngine`, `ShortSellingManager`, `ShortPosition`, `SLBFeeCalculator`, `SLBMarket`, `SHORT_SELLING_EFFECTIVE_DATE`

**`frontier_market.core.indices`** — 6 exported

> `Index20`, `AllShareIndex`, `Index25`, `Index10`, `IndexEngine`, `IndexMaintenance`

**`frontier_market.core.corporate_actions`** — 7 exported

> `CorporateAction`, `CorporateActionType`, `CashDividend`, `StockSplit`, `BonusIssue`, `RightsIssue`, `BuybackProgram`

**`frontier_market.core.agents`** — 5 exported

> `MarketMakerMode`, `BrokerDrivenMM`, `FormalMarketMaker`, `QuoteObligation`, `MarketMakerEngine`

**`frontier_market.core.compliance`** — 3 exported

> `PreTradeCheck`, `PostTradeCheck`, `CheckResult`

**`frontier_market.core.data`** — 1 exported

> `SecuritiesRegistry`

**`frontier_market.core.market_making`** — 7 exported

> `PresenceAccumulator`, `presence_ratio`, `QuoteParams`, `QuoteResult`, `compute_quote`, `is_toxic`, `update_fair_value`

**`frontier_market.engine`** — 6 exported

> `load_yaml`, `get_config_root`, `set_config_root`, `clear_yaml_cache`, `resolve_effective_item`, `is_active`

**`frontier_market.frictions`** — 17 exported

> `FeeBreakdown`, `MAKER`, `TAKER`, `MakerTakerFeePolicy`, `MakerTakerSchedule`, `FeeEngine`, `LiquidityTier`, `BidAskQuote`, `BidAskSpreadModel`, `get_spread_model`, `calculate_spread`, `get_tick_size`, `round_to_tick`, `EnhancedMarketImpactModel`, `FrictionRegistry`, `FrictionProfile`, `get_friction_registry`

**`frontier_market.participants`** — 16 exported

> `Account`, `Portfolio`, `ConstraintSet`, `CheckResult`, `RiskLimits`, `LifecycleState`, `OrderIntent`, `InvestorArchetype`, `MarketView`, `Behavior`, `get_behavior`, `BEHAVIORS`, `Participant`, `build_participant`, `ParticipantRegistry`, `get_participant_registry`

**`frontier_market.participants.substrate`** — 8 exported

> `Account`, `PendingSettlement`, `Portfolio`, `ConstraintSet`, `CheckResult`, `RiskLimits`, `LifecycleState`, `OrderIntent`

**`frontier_market.participants.behaviors`** — 12 exported

> `Behavior`, `MarketView`, `BEHAVIORS`, `get_behavior`, `BEHAVIOR_FACTORIES`, `StrategySpec`, `build_behavior`, `build_strategy_participant`, `import_strategy_module`, `list_behaviors`, `load_strategy_specs`, `register_behavior`

**`frontier_market.participants.kits`** — 0 exported

> *(no `__all__`; nothing is exported as public API)*

**`frontier_market.risk`** — 22 exported

> `RiskEngine`, `RiskConfig`, `RiskMode`, `EnforcementPolicy`, `RiskPolicy`, `SettlementMonitor`, `RiskState`, `RiskSignal`, `Severity`, `Decision`, `Verdict`, `Mitigation`, `MitigationKind`, `AppliedMitigation`, `DecisionChannel`, `AutonomousChannel`, `CallbackChannel`, `AgentChannel`, `TerminalChannel`, `RecordedChannel`, `ChannelResponse`, `Outcome`

**`frontier_market.risk.monitors`** — 6 exported

> `RiskContext`, `RiskMonitor`, `ConcentrationMonitor`, `DrawdownMonitor`, `LiquidityMonitor`, `MarketWideMonitor`

**`frontier_market.infrastructure`** — 8 exported

> `Event`, `EventType`, `EventStore`, `CounterpartyRisk`, `SettlementRiskModel`, `DeliveryFailureModel`, `MarginRequirement`, `exact_sum`

**`frontier_market.simulation`** — 24 exported

> `PriceTape`, `EventLog`, `MarketSimulation`, `ExecutionConfig`, `EndogenousImpactConfig`, `TerminationConfig`, `RunResult`, `PendingOrder`, `PendingOrderLedger`, `ComplianceMonitor`, `snapshot`, `restore`, `simulate`, `counterfactual`, `CalendarEntry`, `EventCalendar`, `branch_tape_with_action`, `FinancialMetrics`, `BacktestConfig`, `BacktestReport`, `run_backtest`, `run_counterfactual_backtest`, `load_report`, `save_report`

**`frontier_market.synthetic`** — 59 exported

> `TickerGenerator`, `generate_tickers`, `SyntheticSecurity`, `SyntheticSecuritiesFactory`, `FME_SECTORS`, `generate_securities`, `OHLCVBar`, `PriceSimulator`, `simulate_prices`, `IndexBuildResult`, `build_all_indices`, `build_all_reconstituted_series`, `build_syn10`, `build_syn20`, `build_syn25`, `build_syn_asi`, `RateSnapshot`, `SyntheticCentralBank`, `simulate_policy_path`, `MacroConfig`, `MacroState`, `SyntheticMacroEconomy`, `simulate_macro`, `MacroEquityConfig`, `EquityCoupling`, `build_equity_coupling`, `simulate_foreign_rate`, `SECTOR_RATE_DURATION_BETA`, `SECTOR_FX_EXPORT_BETA`, `LifecycleConfig`, `LifecycleResult`, `build_lifecycle`, `SyntheticMarket`, `StylizedFact`, `StylizedFactError`, `StylizedFactReport`, `StylizedFactThresholds`, `validate_stylized_facts`, `require_stylized_facts`, `daily_acf_curves`, `daily_excess_kurtosis`, `kurtosis_by_block`, `intraday_volume_profile`, `StylizedFactTargets`, `MeasuredMoments`, `CalibrationReport`, `compute_moments`, `validate_market_calibration`, `CouplingDiagnostics`, `measure_couplings`, `validate_couplings`, `generate_multi_seed_universes`, `generate_multi_seed_universes_parallel`, `stack_latest_prices`, `SCHEMA_VERSION`, `market_to_dict`, `market_from_dict`, `save_market`, `load_market`

**`frontier_market.synthetic.intraday`** — 40 exported

> `SESSION_SCHEDULE_AMENDED`, `SESSION_SCHEDULE_ORIGINAL`, `SESSION_SCHEDULE_CONTINUOUS`, `SESSION_SCHEDULE_CALL_OVER`, `SessionPhase`, `SessionWindow`, `TradingDaySchedule`, `schedule_for_date`, `NORMAL_BOARD_LIMIT_PCT`, `RECOVERY_BOARD_LIMIT_PCT`, `PathBar`, `PricePath`, `PricePathConfig`, `simulate_intraday_path`, `BookLevel`, `L2BookStream`, `L2Snapshot`, `OrderBookConfig`, `generate_l2_snapshots`, `IntradayBar`, `IntradayBarStream`, `VWAP_MIN_VOLUME`, `aggregate_bars`, `aggregate_to_daily`, `build_intraday_bars`, `closing_auction_print`, `opening_auction_print`, `DEFAULT_MAX_SPREAD_PCT`, `DEFAULT_MIN_QUANTITY`, `MarketMakerConfig`, `MMQuote`, `MMQuotePair`, `MMQuoteSide`, `MMState`, `MMStatus`, `SyntheticMarketMaker`, `VolumeBar`, `VolumeProfile`, `VolumeProfileConfig`, `make_volume_profile`

**`frontier_market.config`** — 0 exported

> *(no `__all__`; nothing is exported as public API)*

**`frontier_market.viz`** — 9 exported

> `plot_prices`, `plot_equity`, `plot_market_health`, `plot_stylized_facts`, `plot_rules`, `plot_trading_cost`, `rule_steps`, `cost_steps`, `save_figure`

<!-- END GENERATED: public-api -->

## Appendix B --- Complete era matrix {#appendix-b}

<!-- BEGIN GENERATED: era-matrix -->

Every field of all 10 `EraProfile` records, transposed so one row is one field and one column is one era. Source: `core/regulatory/era_profile.py`. Split into blocks of 5 eras for legibility; no field is omitted.

**Eras 1–5 (pre_1954 … 2002_2006)**

| Field | pre_1954 | 1954_1974 | 1975_1989 | 1989_2001 | 2002_2006 |
| :--------------------------- | :----------- | :----------- | :----------- | :----------- | :----------- |
| `era_id` | `pre_1954` | `1954_1974` | `1975_1989` | `1989_2001` | `2002_2006` |
| `start` | `None` | `1954-01-01` | `1975-01-01` | `1989-12-15` | `2002-01-01` |
| `end` | `1953-12-31` | `1974-12-31` | `1989-12-14` | `2001-12-31` | `2006-09-10` |
| `matching_mode` | `otc_dealer` | `call_over` | `call_over` | `call_over` | `call_over` |
| `min_board_lot` | `1` | `100` | `100` | `100` | `100` |
| `has_odd_lots_board` | `False` | `True` | `True` | `True` | `True` |
| `has_block_trade_board` | `False` | `False` | `False` | `False` | `False` |
| `has_formal_market_makers` | `False` | `False` | `False` | `False` | `False` |
| `has_statutory_regulator` | `False` | `False` | `False` | `True` | `True` |
| `regional_listings` | `False` | `True` | `False` | `False` | `False` |
| `typical_listed_count` | `3` | `58` | `57` | `58` | `50` |
| `spread_multiplier` | `4` | `3` | `3` | `2` | `1.8` |
| `impact_multiplier` | `3` | `2.5` | `2.5` | `1.8` | `1.6` |
| `no_trade_probability` | `0.6` | `0.4` | `0.45` | `0.2` | `0.1` |
| `listing_rate` | `0` | `0.02595` | `0.005263` | `0.01739` | `0.006667` |
| `delisting_rate` | `0` | `0.01597` | `0.005263` | `0.01546` | `0.01` |
| `buybacks_permitted` | `False` | `False` | `False` | `False` | `False` |
| `normal_board_limit_pct` | `0.1` | `0.15` | `0.15` | `0.15` | `0.15` |

**Eras 6–10 (2006_2013 … post_july_2025)**

| Field | 2006_2013 | 2014_2021 | 2021_2022 | 2023_2025 | post_july_2025 |
| :--------------------------- | :----------- | :----------- | :----------- | :----------- | :---------------- |
| `era_id` | `2006_2013` | `2014_2021` | `2021_2022` | `2023_2025` | `post_july_2025` |
| `start` | `2006-09-11` | `2014-01-01` | `2021-10-07` | `2023-01-01` | `2025-08-08` |
| `end` | `2013-12-31` | `2021-10-06` | `2022-12-31` | `2025-08-07` | `None` |
| `matching_mode` | `continuous_lob` | `continuous_lob` | `continuous_lob` | `continuous_lob` | `continuous_lob` |
| `min_board_lot` | `100` | `100` | `100` | `100` | `1` |
| `has_odd_lots_board` | `True` | `True` | `True` | `True` | `False` |
| `has_block_trade_board` | `False` | `False` | `False` | `True` | `True` |
| `has_formal_market_makers` | `False` | `True` | `True` | `True` | `True` |
| `has_statutory_regulator` | `True` | `True` | `True` | `True` | `True` |
| `regional_listings` | `False` | `False` | `False` | `False` | `False` |
| `typical_listed_count` | `56` | `66` | `66` | `66` | `66` |
| `spread_multiplier` | `1.5` | `1.25` | `1.1` | `1.05` | `1` |
| `impact_multiplier` | `1.4` | `1.2` | `1.1` | `1.05` | `1` |
| `no_trade_probability` | `0` | `0` | `0` | `0` | `0` |
| `listing_rate` | `0.03333` | `0.01743` | `0.006079` | `0.006079` | `0.006079` |
| `delisting_rate` | `0.004444` | `0.01089` | `0.006079` | `0.006079` | `0.006079` |
| `buybacks_permitted` | `False` | `False` | `True` | `True` | `True` |
| `normal_board_limit_pct` | `0.1` | `0.1` | `0.1` | `0.1` | `0.1` |

Era labels:

| Era | Label |
| :------------------------ | :---------------------------------------------------------------- |
| `pre_1954` | Pre-1954: OTC gentleman's agreement |
| `1954_1974` | 1954-1974: Regional multi-territory call-over |
| `1975_1989` | 1975-1989: Domestic-only broker club (after the regional breakup) |
| `1989_2001` | 1989-2001: Statutory regulator established, floor open outcry |
| `2002_2006` | 2002-2006: Pre-automation floor call-over |
| `2006_2013` | 2006-2013: Automated continuous trading |
| `2014_2021` | 2014-2021: Formal market makers |
| `2021_2022` | 2021-2022: Share buybacks permitted |
| `2023_2025` | 2023-August 2025: Odd-lot + block-trade boards |
| `post_july_2025` | From 8 August 2025: 1-share minimum (current) |

Era descriptions:

- **`pre_1954`** — Pre-1954: informal over-the-counter dealing in a pre-exchange frontier economy; no formal exchange, no statutory rules; fixed standard commissions, physical certificate delivery, bilateral dealer negotiation.
- **`1954_1974`** — 1954-1974: the exchange constituted as a voluntary association of stockbrokers; a regional market listing companies of neighboring territories; call-over; no statutory regulator.
- **`1975_1989`** — 1975-1989: domestic-only after the regional bloc dissolved (neighboring-territory listings removed); exchange controls, foreign investors excluded; first state divestiture through the exchange; call-over; no statutory regulator.
- **`1989_2001`** — 1989-2001: a capital-markets statute creates a statutory regulator; the exchange incorporates and trades by floor-based open outcry; foreign portfolio investors are admitted and delivery against payment shortens settlement; a central depository is chartered late in the era, ahead of automation.
- **`2002_2006`** — 2002-2006: floor trading before automation; brokers supply the liquidity, with no designated market makers; the central depository dematerializes settlement late in the era.
- **`2006_2013`** — 2006-2013: automated continuous order-driven trading; brokers supply the liquidity, with no designated market makers.
- **`2014_2021`** — 2014-2021: market-participant rules seat formal market makers
- **`2021_2022`** — 2021-2022: listed companies may buy back their own shares
- **`2023_2025`** — 2023-August 2025: odd lots of 1 to 99 shares on their own board
- **`post_july_2025`** — From 8 August 2025: a board lot of one share (current)

<!-- END GENERATED: era-matrix -->

## Appendix C --- Enumerations and configuration {#appendix-c}

### C.1 Enumerations

<!-- BEGIN GENERATED: enums -->

| Enum | Module | Members |
| :-------------------- | :----------------------- | :-------------------------------------------- |
| `BoardType` (7) | `core.boards.manager` | `NORMAL`, `ODD_LOTS`, `BLOCK_TRADE`, `BUY_IN`, `BULLETIN`, `RECOVERY`, `RESTRICTED_NORMAL` |
| `OrderSide` (2) | `core.orderbook.order` | `BUY`, `SELL` |
| `OrderStatus` (8) | `core.orderbook.order` | `NEW`, `PENDING`, `PARTIALLY_FILLED`, `FILLED`, `CANCELED`, `REJECTED`, `EXPIRED`, `STOPPED` |
| `OrderType` (9) | `core.orderbook.order` | `LIMIT`, `MARKET`, `MARKET_TO_LIMIT`, `MFMO`, `MFLO`, `MITO`, `STOP`, `STOP_LIMIT`, `ICEBERG` |
| `MatchingMode` (3) | `core.regulatory.era_profile` | `OTC_DEALER`, `CALL_OVER`, `CONTINUOUS_LOB` |
| `Timeline` (10) | `core.regulatory.timeline` | `PRE_1954`, `ERA_1954_1974`, `ERA_1975_1989`, `ERA_1989_2001`, `ERA_2002_2006`, `ERA_2006_2013`, `ERA_2014_2021`, `ERA_2021_2022`, `ERA_2023_2025`, `POST_JULY_2025` |
| `OrderValidity` (5) | `core.regulatory.trading_sessions` | `DAY`, `GTC`, `GTD`, `IOC`, `FOK` |
| `TradingSession` (8) | `core.regulatory.trading_sessions` | `BEFORE_HOURS`, `PRE_TRADING`, `OPENING_AUCTION`, `REGULAR`, `CLOSE`, `AFTER_HOURS`, `MARKET_HALT`, `CALL_TRADING` |
| `EventType` (15) | `infrastructure.event_store` | `ORDER_ACCEPTED`, `ORDER_REJECTED`, `ORDER_CANCELED`, `ORDER_MODIFIED`, `ORDER_EXPIRED`, `TRADE_EXECUTED`, `CORPORATE_ACTION_APPLIED`, `BUYBACK_EXECUTED`, `TRADING_HALTED`, `MARKET_OPENED`, `MARKET_CLOSED`, `IMPACT_CAP_SATURATED`, `RISK_BREACH_DETECTED`, `RISK_MITIGATION_APPLIED`, `RISK_DECISION_RECORDED` |
| `MitigationKind` (3) | `risk.actions` | `FREEZE_PARTICIPANT`, `UNFREEZE_PARTICIPANT`, `MARKET_HALT` |
| `EnforcementPolicy` (2) | `risk.config` | `ENFORCE`, `OBSERVE` |
| `RiskMode` (3) | `risk.config` | `OFF`, `AUTONOMOUS`, `SUPERVISED` |
| `Severity` (4) | `risk.signals` | `OK`, `WARN`, `SOFT`, `HARD` |

<!-- END GENERATED: enums -->

### C.2 Configuration and data files

<!-- BEGIN GENERATED: config-inventory -->

| File | Kind | Bytes |
| :--------------------------------------------------------- | :-------------- | ----------------: |
| `config/investor_types_comprehensive.yaml` | yaml | 22,604 |
| `config/market_data/fees.yaml` | yaml | 19,215 |
| `config/market_data/securities.yaml` | yaml | 8,894 |
| `config/strategies.yaml` | yaml | 1,650 |
| `frictions/config/frictions.yaml` | yaml | 2,389 |

<!-- END GENERATED: config-inventory -->

## Appendix D --- Module compendium: live code {#appendix-d}

<!-- BEGIN GENERATED: compendium-live -->

167 live modules, 45,014 lines, grouped by directory. Every entry is generated by AST extraction; the import edges are resolved from the syntax tree, not matched textually.

### `(package root)/` — 1 module, 94 LOC

#### `__init__.py` {#mod-init-py}

FME Market Simulation Package — A deterministic, era-aware simulator of a fictional frontier stock exchange, the Frontier Market Exchange (FME).

**94 LOC** · the package root  
**Imports** `core/__init__.py`, `frictions/fees.py`  
**Imported by** `simulation/provenance.py`, `tests/test_fme_explained_is_current.py`, `viz/tests/test_plots.py`, `viz/tests/test_viz_imports.py`  

### `config/` — 1 module, 17 LOC

#### `config/__init__.py` {#mod-config-init-py}

Configuration data for the FME simulator.

**17 LOC** · module `config`  

### `core/` — 5 modules, 2,079 LOC

#### `core/__init__.py` {#mod-core-init-py}

FME Core: the Exchange Engine — The exchange itself: FME's trading rules for every era, the order book and its matching, the boards, settlement and buy-ins, securities lending, the indices, corporate actions, market makers and the compliance checks made at trade time.

**142 LOC** · module `core`  
**Imports** `core/agents/__init__.py`, `core/boards/__init__.py`, `core/exchange_session.py`, `core/orderbook/__init__.py`, `core/regulatory/__init__.py`, `core/settlement/__init__.py`, `core/simulator.py`  
**Imported by** `__init__.py`, `core/tests/test_auction_parking.py`, `core/tests/test_formal_mm_lifecycle.py`, `core/tests/test_order_enum_coercion.py`, `core/tests/validate_regulatory_accuracy.py`, `tests/test_regulatory_accuracy.py`  

#### `core/exchange_session.py` {#mod-core-exchange-session-py}

Turnkey driver for the order-book exchange path.

**523 LOC** · module `core.exchange_session`  
**Classes** `ExchangeSessionReport`, `MakerAgent`, `TakerAgent`, `ExchangeSession`  
**Functions** `build_exchange_session`  
**Imports** 10 modules — `core/` (2), `core/agents/` (2), `core/boards/` (1), `core/market_making/` (1), `core/orderbook/` (1), `core/regulatory/` (2), `infrastructure/` (1). *(full list in the manifest)*  
**Imported by** `core/__init__.py`, `core/tests/test_exchange_session.py`  

#### `core/fee_breakdown.py` {#mod-core-fee-breakdown-py}

The parts of a charge, with its total kept apart from them.

**77 LOC** · module `core.fee_breakdown`  
**Classes** `FeeBreakdown`  
**Imports** `infrastructure/exact_sum.py`  
**Imported by** `core/slb/fees.py`, `core/tests/test_fee_breakdown.py`, `frictions/__init__.py`, `frictions/fees.py`, `frictions/market_impact.py`, `frictions/tests/test_fee_engine_wiring.py`  

#### `core/intraday_session.py` {#mod-core-intraday-session-py}

Intraday Session Driver — Advances the exchange-grade `Simulator` through a trading day: it owns the clock, detects phase transitions, lets registered agents act on each tick, and collects the resulting trades.

**250 LOC** · module `core.intraday_session`  
**Classes** `SessionAgent`, `SessionObserver`, `PhaseInterval`, `IntradaySessionResult`, `IntradaySession`  
**Imports** `core/regulatory/trading_sessions.py`, `infrastructure/exact_sum.py`  
**Imported by** `core/exchange_session.py`, `core/tests/test_presence_harness.py`  

#### `core/simulator.py` {#mod-core-simulator-py}

FME Simulator — Main coordinator class that ties all core components together.

**1087 LOC** · module `core.simulator`  
**Classes** `Simulator`  
**Imports** 9 modules — `core/agents/` (1), `core/boards/` (1), `core/orderbook/` (3), `core/regulatory/` (2), `core/settlement/` (1), `infrastructure/` (1). *(full list in the manifest)*  
**Imported by** 19 modules — `core/` (2), `core/tests/` (16), `tests/` (1). *(full list in the manifest)*  

### `core/agents/` — 6 modules, 1,296 LOC

#### `core/agents/__init__.py` {#mod-core-agents-init-py}

FME Market Maker Modes Module — Timeline-aware market maker implementation, under the market-making rules FME follows (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 1.2).

**54 LOC** · module `core.agents`  
**Imports** `core/agents/broker_driven.py`, `core/agents/engine.py`, `core/agents/formal.py`, `core/agents/mode.py`  
**Imported by** `core/__init__.py`, `core/simulator.py`, `core/tests/test_core_integration.py`  

#### `core/agents/broker_driven.py` {#mod-core-agents-broker-driven-py}

Broker-Driven Market Making — Pre-2014 informal market making simulation.

**154 LOC** · module `core.agents.broker_driven`  
**Classes** `BrokerDrivenMM`  
**Imports** `core/orderbook/__init__.py`  
**Imported by** `core/agents/__init__.py`, `core/agents/engine.py`, `core/tests/test_market_maker_fills.py`  

#### `core/agents/engine.py` {#mod-core-agents-engine-py}

Market Maker Engine — Coordinates market maker activities based on timeline.

**328 LOC** · module `core.agents.engine`  
**Classes** `MarketMakerEngine`  
**Imports** `core/agents/broker_driven.py`, `core/agents/formal.py`, `core/agents/mode.py`, `core/regulatory/__init__.py`  
**Imported by** `core/agents/__init__.py`  

#### `core/agents/formal.py` {#mod-core-agents-formal-py}

Formal Market Maker (Post-2014) — A formal market maker under the market-making rules FME follows.

**423 LOC** · module `core.agents.formal`  
**Classes** `QuoteStatus`, `QuoteObligation`, `FormalMarketMaker`  
**Imports** `core/market_making/presence.py`  
**Imported by** `core/agents/__init__.py`, `core/agents/engine.py`, `core/exchange_session.py`, `core/tests/test_formal_mm_lifecycle.py`, `core/tests/test_market_maker_fills.py`, `core/tests/test_presence_harness.py`  

#### `core/agents/mode.py` {#mod-core-agents-mode-py}

Market Maker Mode Definitions — Defines the types of market makers based on FME timeline.

**22 LOC** · module `core.agents.mode`  
**Classes** `MarketMakerMode`  
**Imported by** `core/agents/__init__.py`, `core/agents/engine.py`  

#### `core/agents/presence_harness.py` {#mod-core-agents-presence-harness-py}

Quote-Presence Harness — Drives quote-presence measurement across a trading session, and reports it.

**315 LOC** · module `core.agents.presence_harness`  
**Classes** `TickerPresence`, `MakerPresence`, `SessionPresenceReport`, `PresenceHarness`  
**Imports** `core/regulatory/trading_sessions.py`  
**Imported by** `core/exchange_session.py`, `core/tests/test_presence_harness.py`  

### `core/boards/` — 2 modules, 451 LOC

#### `core/boards/__init__.py` {#mod-core-boards-init-py}

FME Board System Module — Implements FME's parallel trading boards with automatic order routing.

**45 LOC** · module `core.boards`  
**Imports** `core/boards/manager.py`, `core/regulatory/board_lots.py`  
**Imported by** 10 modules — `core/` (3), `core/tests/` (7). *(full list in the manifest)*  

#### `core/boards/manager.py` {#mod-core-boards-manager-py}

FME Board Manager — Manages parallel trading boards with automatic order routing.

**406 LOC** · module `core.boards.manager`  
**Classes** `BoardManager`  
**Imports** `core/orderbook/__init__.py`, `core/orderbook/book.py`, `core/regulatory/__init__.py`, `core/regulatory/board_lots.py`  
**Imported by** `core/boards/__init__.py`, `core/tests/test_presence_harness.py`  

### `core/compliance/` — 2 modules, 201 LOC

#### `core/compliance/__init__.py` {#mod-core-compliance-init-py}

Pre- and post-trade compliance checks for the FME market simulation — `PreTradeCheck` refuses orders from sanctioned or frozen accounts.

**22 LOC** · module `core.compliance`  
**Imports** `core/compliance/hooks.py`  

#### `core/compliance/hooks.py` {#mod-core-compliance-hooks-py}

Trade-Level AML Hooks — Pre-trade and post-trade compliance checks, run by `simulation.compliance.ComplianceMonitor`.

**179 LOC** · module `core.compliance.hooks`  
**Classes** `CheckResult`, `PreTradeCheck`, `PostTradeCheck`  
**Imported by** `core/compliance/__init__.py`, `core/tests/test_scenarios.py`, `simulation/compliance.py`, `simulation/tests/test_opt_in_integrations.py`  

### `core/corporate_actions/` — 6 modules, 641 LOC

#### `core/corporate_actions/__init__.py` {#mod-core-corporate-actions-init-py}

Corporate Actions module for FME market simulation.

**17 LOC** · module `core.corporate_actions`  
**Imports** `core/corporate_actions/base.py`, `core/corporate_actions/buybacks.py`, `core/corporate_actions/dividends.py`, `core/corporate_actions/rights.py`, `core/corporate_actions/splits.py`  
**Imported by** 15 modules — `participants/kits/buyback_issuer/` (1), `participants/kits/buyback_issuer/tests/` (1), `simulation/` (3), `simulation/tests/` (5), `synthetic/` (3), `synthetic/tests/` (2). *(full list in the manifest)*  

#### `core/corporate_actions/base.py` {#mod-core-corporate-actions-base-py}

Corporate Actions — Base classes and enums — Provides the CorporateAction base dataclass and CorporateActionType enum used by all specific action processors (dividends, splits, rights, buybacks).

**64 LOC** · module `core.corporate_actions.base`  
**Classes** `CorporateActionType`, `CorporateAction`  
**Imports** `core/indices/engine.py`  
**Imported by** `core/corporate_actions/__init__.py`, `core/corporate_actions/dividends.py`, `core/corporate_actions/rights.py`, `core/corporate_actions/splits.py`, `core/tests/test_corporate_actions.py`, `core/tests/test_index_maintenance.py`, `core/tests/test_scenarios.py`  

#### `core/corporate_actions/buybacks.py` {#mod-core-corporate-actions-buybacks-py}

Share Buyback Rules — Implements FME's constraints on listed-company share buybacks.

**214 LOC** · module `core.corporate_actions.buybacks`  
**Classes** `BuybackProgram`  
**Imported by** `core/corporate_actions/__init__.py`, `core/tests/test_corporate_actions.py`, `simulation/tests/test_snapshot_fidelity.py`  

#### `core/corporate_actions/dividends.py` {#mod-core-corporate-actions-dividends-py}

Cash Dividend Processing — Handles the ex-dividend reference price:.

**53 LOC** · module `core.corporate_actions.dividends`  
**Classes** `CashDividend`  
**Imports** `core/corporate_actions/base.py`  
**Imported by** `core/corporate_actions/__init__.py`, `core/tests/test_corporate_actions.py`, `core/tests/test_index_maintenance.py`, `core/tests/test_scenarios.py`  

#### `core/corporate_actions/rights.py` {#mod-core-corporate-actions-rights-py}

Rights Issue Processing — Handles nil-paid rights period and reference price adjustment.

**139 LOC** · module `core.corporate_actions.rights`  
**Classes** `RightsIssue`  
**Imports** `core/corporate_actions/base.py`, `core/indices/engine.py`  
**Imported by** `core/corporate_actions/__init__.py`, `core/tests/test_corporate_actions.py`  

#### `core/corporate_actions/splits.py` {#mod-core-corporate-actions-splits-py}

Stock Split & Bonus Issue Processing — Stock Split: Shares × ratio, Price ÷ ratio Divisor adjustment: **No** (market cap unchanged).

**154 LOC** · module `core.corporate_actions.splits`  
**Classes** `StockSplit`, `BonusIssue`  
**Imports** `core/corporate_actions/base.py`, `core/indices/engine.py`  
**Imported by** `core/corporate_actions/__init__.py`, `core/tests/test_corporate_actions.py`, `core/tests/test_index_maintenance.py`, `core/tests/test_scenarios.py`  

### `core/data/` — 2 modules, 171 LOC

#### `core/data/__init__.py` {#mod-core-data-init-py}

FME Core Data Module — Reference-data access for the exchange engine.

**19 LOC** · module `core.data`  
**Imports** `core/data/securities_registry.py`  

#### `core/data/securities_registry.py` {#mod-core-data-securities-registry-py}

Securities Registry — Loads the FME securities list from `frontier_market/config/market_data/securities.yaml` and exposes a look-up API returning `SecurityListing` instances.

**152 LOC** · module `core.data.securities_registry`  
**Classes** `SecuritiesRegistry`  
**Imports** `core/regulatory/listing_segment.py`  
**Imported by** `core/data/__init__.py`, `core/indices/index20.py`, `core/indices/index25.py`, `core/tests/test_securities_registry.py`, `tests/test_regulatory_accuracy.py`  

### `core/indices/` — 7 modules, 1,465 LOC

#### `core/indices/__init__.py` {#mod-core-indices-init-py}

FME Index Calculations — Implements the four major FME equity indices:.

**32 LOC** · module `core.indices`  
**Imports** `core/indices/all_share.py`, `core/indices/engine.py`, `core/indices/index10.py`, `core/indices/index20.py`, `core/indices/index25.py`, `core/indices/maintenance.py`  

#### `core/indices/all_share.py` {#mod-core-indices-all-share-py}

All-Share Index (ASI) — Market-capitalization weighted index of all listed equities.

**184 LOC** · module `core.indices.all_share`  
**Classes** `AllShareIndex`  
**Imports** `infrastructure/exact_sum.py`  
**Imported by** `core/indices/__init__.py`, `core/indices/engine.py`, `core/tests/test_indices.py`, `synthetic/indices.py`, `synthetic/tests/test_indices.py`  

#### `core/indices/engine.py` {#mod-core-indices-engine-py}

Index Engine — Coordinator that orchestrates all four FME equity indices and integrates with the simulator's regulatory engine for circuit breakers.

**284 LOC** · module `core.indices.engine`  
**Classes** `IndexEngine`  
**Imports** `core/indices/all_share.py`, `core/indices/index10.py`, `core/indices/index20.py`, `core/indices/index25.py`, `core/indices/maintenance.py`, `core/regulatory/__init__.py`  
**Imported by** 11 modules — `core/corporate_actions/` (3), `core/indices/` (2), `core/tests/` (3), `simulation/` (1), `simulation/tests/` (1), `synthetic/` (1). *(full list in the manifest)*  

#### `core/indices/index10.py` {#mod-core-indices-index10-py}

Index 10 — Float-adjusted market capitalization weighted index, 10 constituents.

**165 LOC** · module `core.indices.index10`  
**Classes** `Index10`  
**Imported by** `core/indices/__init__.py`, `core/indices/engine.py`, `core/tests/test_indices.py`, `synthetic/indices.py`, `synthetic/tests/test_indices.py`  

#### `core/indices/index20.py` {#mod-core-indices-index20-py}

Index 20 — Equal-weighted geometric mean of 20 large ordinary stocks.

**201 LOC** · module `core.indices.index20`  
**Classes** `Index20`  
**Imports** `core/data/securities_registry.py`  
**Imported by** `core/indices/__init__.py`, `core/indices/engine.py`, `core/tests/test_indices.py`, `core/tests/test_securities_registry.py`, `synthetic/indices.py`, `synthetic/tests/test_indices.py`  

#### `core/indices/index25.py` {#mod-core-indices-index25-py}

Index 25 — Free-float market-cap weighted index with capping factor.

**219 LOC** · module `core.indices.index25`  
**Classes** `Index25`  
**Imports** `core/data/securities_registry.py`, `infrastructure/exact_sum.py`  
**Imported by** `core/indices/__init__.py`, `core/indices/engine.py`, `core/tests/test_indices.py`, `core/tests/test_securities_registry.py`, `synthetic/indices.py`, `synthetic/tests/test_indices.py`  

#### `core/indices/maintenance.py` {#mod-core-indices-maintenance-py}

Index maintenance — Keeps the four indices of `IndexEngine` current as the market changes: corporate actions on their ex-date, delisted members, new listings and six-monthly reviews.

**380 LOC** · module `core.indices.maintenance`  
**Classes** `IndexMaintenance`  
**Functions** `rank_by_market_cap`, `rank_by_mix`  
**Imports** `core/indices/engine.py`, `infrastructure/exact_sum.py`  
**Imported by** `core/indices/__init__.py`, `core/indices/engine.py`, `core/tests/test_index_maintenance.py`, `simulation/scenario.py`, `synthetic/indices.py`  

### `core/market_making/` — 3 modules, 284 LOC

#### `core/market_making/__init__.py` {#mod-core-market-making-init-py}

Market-making core — Framework-agnostic market-maker quoting math shared by both MM implementations (the participant `MarketMakerKit` and the intraday `SyntheticMarketMaker`).

**29 LOC** · module `core.market_making`  
**Imports** `core/market_making/presence.py`, `core/market_making/quote_core.py`  
**Imported by** `core/market_making/tests/test_quote_core.py`, `participants/kits/market_maker/kit.py`, `participants/kits/market_maker/tests/test_market_maker_kit.py`, `synthetic/intraday/market_maker.py`  

#### `core/market_making/presence.py` {#mod-core-market-making-presence-py}

Quote-Presence Core — The single definition of market-maker *presence*: what fraction of the time a maker was eligible to quote did it actually maintain a compliant two-sided quote (`min_presence_pct` default 0.80).

**110 LOC** · module `core.market_making.presence`  
**Classes** `PresenceAccumulator`  
**Functions** `presence_ratio`  
**Imported by** `core/agents/formal.py`, `core/market_making/__init__.py`, `core/tests/test_presence_harness.py`, `synthetic/intraday/market_maker.py`  

#### `core/market_making/quote_core.py` {#mod-core-market-making-quote-core-py}

Shared Market-Maker Quote Core — The single quoting "brain" shared by both market-maker implementations:.

**145 LOC** · module `core.market_making.quote_core`  
**Classes** `QuoteParams`, `QuoteResult`  
**Functions** `update_fair_value`, `is_toxic`, `compute_quote`  
**Imports** `infrastructure/exact_sum.py`  
**Imported by** `core/exchange_session.py`, `core/market_making/__init__.py`  

### `core/orderbook/` — 7 modules, 2,895 LOC

#### `core/orderbook/__init__.py` {#mod-core-orderbook-init-py}

FME Order Book Module — Full limit order book implementation with FME-specific rules.

**83 LOC** · module `core.orderbook`  
**Imports** `core/orderbook/book.py`, `core/orderbook/call_over.py`, `core/orderbook/dealer_market.py`, `core/orderbook/matching.py`, `core/orderbook/order.py`, `core/orderbook/price_level.py`  
**Imported by** 9 modules — `core/` (2), `core/agents/` (1), `core/boards/` (1), `core/tests/` (5). *(full list in the manifest)*  

#### `core/orderbook/book.py` {#mod-core-orderbook-book-py}

FME Order Book Implementation — Full limit order book with FME-specific rules and regulatory integration.

**910 LOC** · module `core.orderbook.book`  
**Classes** `SortedPriceLevels`, `Trade`, `OrderBook`  
**Imports** `core/orderbook/order.py`, `core/orderbook/price_level.py`, `core/regulatory/board_lots.py`  
**Imported by** `core/boards/manager.py`, `core/orderbook/__init__.py`, `core/orderbook/matching.py`, `core/simulator.py`, `core/tests/test_exchange_path_prework.py`, `core/tests/test_reference_price_wiring.py`, `core/tests/test_scenarios.py`  

#### `core/orderbook/call_over.py` {#mod-core-orderbook-call-over-py}

Call-Over Batch Auction (the call-over decades, 1954 to 10 September 2006) — Before electronic continuous trading (the 2006 ATS), the exchange traded by *call-over*: securities were called one at a time and brokers cried bids and offers, which crossed at a single clearing price per call.

**142 LOC** · module `core.orderbook.call_over`  
**Classes** `CallOverIntent`, `CallOverFill`, `CallOverResult`  
**Functions** `clear_call_over`  
**Imported by** `core/orderbook/__init__.py`, `core/tests/test_matching_modes.py`, `simulation/loop.py`  

#### `core/orderbook/dealer_market.py` {#mod-core-orderbook-dealer-market-py}

OTC Dealer Market (pre-exchange "gentleman's agreement" microstructure) — Models the pre-1954 informal over-the-counter market, where there was no exchange, no order book and no continuous matching: an investor wanting to trade had to *find* a broker-dealer, who quoted a price around their own inventory position, and the two *bargained*….

**210 LOC** · module `core.orderbook.dealer_market`  
**Classes** `DealerMarketConfig`, `DealerFill`, `DealerMarket`, `DealerBook`  
**Functions** `dealer_config_for_era`  
**Imported by** `core/orderbook/__init__.py`, `core/simulator.py`, `core/tests/test_matching_modes.py`, `simulation/loop.py`, `simulation/snapshot.py`  

#### `core/orderbook/matching.py` {#mod-core-orderbook-matching-py}

FME Matching Engine — Coordinates order matching across the order book with FME-specific rules.

**796 LOC** · module `core.orderbook.matching`  
**Classes** `AuctionResult`, `MatchingEngine`  
**Imports** `core/orderbook/book.py`, `core/orderbook/order.py`, `core/regulatory/board_lots.py`, `core/regulatory/era_profile.py`  
**Imported by** `core/orderbook/__init__.py`, `core/tests/test_call_over_limit_and_market_orders.py`, `core/tests/test_order_enum_coercion.py`, `core/tests/test_stop_activation.py`  

#### `core/orderbook/order.py` {#mod-core-orderbook-order-py}

FME Order Representation — Defines the Order class and related enums for the limit order book.

**542 LOC** · module `core.orderbook.order`  
**Classes** `OrderSide`, `OrderType`, `OrderStatus`, `Order`  
**Imports** `core/regulatory/trading_sessions.py`  
**Imported by** 36 modules — `core/` (1), `core/orderbook/` (4), `core/tests/` (10), `participants/` (1), `participants/behaviors/` (2), `participants/substrate/` (1), `participants/tests/` (5), `risk/tests/` (1), `simulation/` (2), `simulation/tests/` (8), `tests/` (1). *(full list in the manifest)*  

#### `core/orderbook/price_level.py` {#mod-core-orderbook-price-level-py}

Price Level Implementation — A price level contains all orders at a specific price in the order book.

**212 LOC** · module `core.orderbook.price_level`  
**Classes** `PriceLevel`  
**Imports** `core/orderbook/order.py`  
**Imported by** `core/orderbook/__init__.py`, `core/orderbook/book.py`  

### `core/regulatory/` — 11 modules, 3,860 LOC

#### `core/regulatory/__init__.py` {#mod-core-regulatory-init-py}

FME Regulatory Module — Timeline-aware regulatory framework: FME's trading rules, in one place, for every era (sources: `docs/INSTITUTIONAL_DESIGN_SOURCES.md`).

**95 LOC** · module `core.regulatory`  
**Imports** 10 modules — `core/regulatory/` (10). *(full list in the manifest)*  
**Imported by** 18 modules — `core/` (3), `core/agents/` (1), `core/boards/` (1), `core/indices/` (1), `core/tests/` (7), `participants/tests/` (1), `simulation/tests/` (2), `tests/` (2). *(full list in the manifest)*  

#### `core/regulatory/board_lots.py` {#mod-core-regulatory-board-lots-py}

Boards and board lots by era — Timeline-aware board lot definitions for routing orders to appropriate boards.

**346 LOC** · module `core.regulatory.board_lots`  
**Classes** `BoardType`, `BoardLotRules`  
**Imports** `core/regulatory/timeline.py`  
**Imported by** 15 modules — `core/boards/` (2), `core/orderbook/` (2), `core/regulatory/` (3), `core/tests/` (5), `synthetic/tests/` (2), `tests/` (1). *(full list in the manifest)*  

#### `core/regulatory/calendar.py` {#mod-core-regulatory-calendar-py}

FME Holiday Calendar & Business Day Calculator — Comprehensive Frontier public holiday calendar for computing settlement dates (T+N business days).

**368 LOC** · module `core.regulatory.calendar`  
**Classes** `MarketCalendar`  
**Functions** `frontier_public_holidays`  
**Imported by** `core/regulatory/__init__.py`, `core/regulatory/trading_sessions.py`, `core/settlement/obligation.py`, `core/tests/test_calendar.py`, `participants/substrate/account.py`, `simulation/calendar.py`, `synthetic/trading_days.py`, `tests/test_regulatory_accuracy.py`  

#### `core/regulatory/engine.py` {#mod-core-regulatory-engine-py}

FME Regulatory Engine — Central coordinator for FME's trading rules: every simulation component reads the rules through this engine.

**453 LOC** · module `core.regulatory.engine`  
**Classes** `ValidationResult`, `RegulatoryEngine`  
**Imports** `core/regulatory/board_lots.py`, `core/regulatory/era_profile.py`, `core/regulatory/price_limits.py`, `core/regulatory/reference_price.py`, `core/regulatory/tick_sizes.py`, `core/regulatory/timeline.py`, `core/regulatory/trading_sessions.py`  
**Imported by** `core/regulatory/__init__.py`, `core/tests/test_call_over_limit_and_market_orders.py`, `core/tests/test_scenarios.py`, `core/tests/test_stop_activation.py`  

#### `core/regulatory/era_profile.py` {#mod-core-regulatory-era-profile-py}

FME Era Profile Registry — Single source-of-truth data table describing every regulatory era of the Frontier Market Exchange (FME).

**586 LOC** · module `core.regulatory.era_profile`  
**Classes** `MatchingMode`, `EraProfile`  
**Functions** `dated_value`, `settlement_cycle_for_date`, `settlement_is_physical_on`, `foreign_investors_allowed_on`, `normal_board_limit_on`, `dividend_wht_on`, `get_era_profile`, `get_era_profile_by_id`  
**Imported by** 31 modules — `core/orderbook/` (1), `core/regulatory/` (5), `core/tests/` (3), `frictions/` (1), `participants/` (1), `participants/tests/` (2), `simulation/` (4), `simulation/tests/` (3), `synthetic/` (4), `synthetic/intraday/` (4), `tests/` (1), `viz/` (1), `viz/tests/` (1). *(full list in the manifest)*  

#### `core/regulatory/listing_segment.py` {#mod-core-regulatory-listing-segment-py}

FME Listing Segments — Defines the listing segments (market boards) of R2025 Rule 6.2, the trading rules FME follows (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 2.7).

**133 LOC** · module `core.regulatory.listing_segment`  
**Classes** `ListingSegment`, `SecurityListing`  
**Imported by** 9 modules — `core/data/` (1), `core/regulatory/` (1), `core/tests/` (2), `synthetic/` (2), `synthetic/tests/` (2), `tests/` (1). *(full list in the manifest)*  

#### `core/regulatory/price_limits.py` {#mod-core-regulatory-price-limits-py}

Daily price limits by era — Enforces the daily price limits of R2025 Rule 5.10, the trading rules FME follows (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 2.1).

**383 LOC** · module `core.regulatory.price_limits`  
**Classes** `PriceLimitRules`  
**Imports** `core/regulatory/board_lots.py`, `core/regulatory/timeline.py`  
**Imported by** `core/regulatory/__init__.py`, `core/regulatory/engine.py`, `core/tests/test_call_over_limit_and_market_orders.py`, `core/tests/test_microstructure_hardening.py`, `core/tests/test_regulatory_validation.py`, `tests/test_regulatory_accuracy.py`  

#### `core/regulatory/reference_price.py` {#mod-core-regulatory-reference-price-py}

FME Reference Price & VWAP Calculation — Implements FME's reference price under R2025 Rules 7.6.1 to 7.6.6, the trading rules FME follows (sources document, section 2.4).

**413 LOC** · module `core.regulatory.reference_price`  
**Classes** `TradeSummary`, `ReferencePriceEngine`  
**Imports** `core/regulatory/tick_sizes.py`  
**Imported by** `core/regulatory/__init__.py`, `core/regulatory/engine.py`, `core/tests/test_reference_price.py`, `core/tests/test_reference_price_wiring.py`, `tests/test_regulatory_accuracy.py`  

#### `core/regulatory/tick_sizes.py` {#mod-core-regulatory-tick-sizes-py}

Tick sizes by era — Enforces the price increments (bidding advances) by price level: R2023 Rule 5.9's table from 11 September 2006 and the floor's dealing spreads before it (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 2.1).

**282 LOC** · module `core.regulatory.tick_sizes`  
**Classes** `TickSizeRules`, `UniformTickSizeRules`  
**Functions** `tick_table_on`, `get_tick_size`, `round_to_tick`  
**Imports** `core/regulatory/era_profile.py`  
**Imported by** 18 modules — `core/market_making/tests/` (1), `core/regulatory/` (3), `core/tests/` (3), `frictions/` (1), `participants/kits/market_maker/` (1), `participants/kits/market_maker/tests/` (1), `synthetic/` (1), `synthetic/intraday/` (3), `synthetic/intraday/tests/` (2), `synthetic/tests/` (1), `tests/` (1). *(full list in the manifest)*  

#### `core/regulatory/timeline.py` {#mod-core-regulatory-timeline-py}

FME Timeline Definitions — Defines the regulatory eras for FME trading rules.

**244 LOC** · module `core.regulatory.timeline`  
**Classes** `Timeline`  
**Functions** `get_timeline`, `hft_prohibited_for_date`  
**Imports** `core/regulatory/era_profile.py`  
**Imported by** 15 modules — `core/regulatory/` (4), `core/tests/` (3), `synthetic/` (1), `synthetic/intraday/` (3), `synthetic/intraday/tests/` (1), `synthetic/tests/` (2), `tests/` (1). *(full list in the manifest)*  

#### `core/regulatory/trading_sessions.py` {#mod-core-regulatory-trading-sessions-py}

Trading sessions by era — Implements the trading sessions of R2025 Rule 6.1, the trading rules FME follows (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 2.2).

**557 LOC** · module `core.regulatory.trading_sessions`  
**Classes** `TradingSession`, `OrderValidity`, `TradingSessionRules`  
**Functions** `session_hours_on`, `session_times_on`  
**Imports** `core/regulatory/calendar.py`, `core/regulatory/era_profile.py`  
**Imported by** 16 modules — `core/` (3), `core/agents/` (1), `core/orderbook/` (1), `core/regulatory/` (2), `core/tests/` (5), `synthetic/intraday/` (1), `tests/` (1), `viz/` (1), `viz/tests/` (1). *(full list in the manifest)*  

### `core/settlement/` — 4 modules, 895 LOC

#### `core/settlement/__init__.py` {#mod-core-settlement-init-py}

FME Settlement Module — T+3 settlement engine with automatic buy-in process.

**54 LOC** · module `core.settlement`  
**Imports** `core/settlement/buyin.py`, `core/settlement/engine.py`, `core/settlement/obligation.py`  
**Imported by** `core/__init__.py`, `core/simulator.py`, `core/tests/test_core_integration.py`  

#### `core/settlement/buyin.py` {#mod-core-settlement-buyin-py}

Buy-In Processor — Handles automatic forced purchases when sellers fail to deliver.

**299 LOC** · module `core.settlement.buyin`  
**Classes** `BuyInResult`, `BuyInProcessor`  
**Imports** `core/settlement/obligation.py`, `infrastructure/exact_sum.py`  
**Imported by** `core/settlement/__init__.py`, `core/settlement/engine.py`, `core/tests/test_exchange_path_prework.py`, `tests/test_fme_explained_is_current.py`  

#### `core/settlement/engine.py` {#mod-core-settlement-engine-py}

FME Settlement Engine — Settlement coordinator for the dated T+N cycle (`era_profile.SETTLEMENT_CYCLE_SCHEDULE`).

**326 LOC** · module `core.settlement.engine`  
**Classes** `SettlementEngine`  
**Imports** `core/settlement/buyin.py`, `core/settlement/obligation.py`  
**Imported by** `core/settlement/__init__.py`  

#### `core/settlement/obligation.py` {#mod-core-settlement-obligation-py}

Settlement Obligation — Represents a pending settlement obligation from a trade.

**216 LOC** · module `core.settlement.obligation`  
**Classes** `SettlementStatus`, `SettlementObligation`  
**Imports** `core/regulatory/calendar.py`  
**Imported by** `core/settlement/__init__.py`, `core/settlement/buyin.py`, `core/settlement/engine.py`, `core/tests/test_exchange_path_prework.py`, `tests/test_regulatory_accuracy.py`  

### `core/slb/` — 7 modules, 1,417 LOC

#### `core/slb/__init__.py` {#mod-core-slb-init-py}

Securities Lending & Borrowing (SLB) module — Implements the CDR's centrally cleared, screen-based lending model and the regulator's short-selling rules (sources document, section 4).

**40 LOC** · module `core.slb`  
**Imports** `core/slb/collateral.py`, `core/slb/core.py`, `core/slb/fees.py`, `core/slb/market.py`, `core/slb/matching.py`, `core/slb/short_selling.py`  
**Imported by** `core/tests/test_fee_breakdown.py`, `participants/tests/test_participant.py`, `simulation/tests/test_long_short_hedge.py`, `simulation/tests/test_short.py`  

#### `core/slb/collateral.py` {#mod-core-slb-collateral-py}

SLB collateral rules — The two collateral calculations the lending market (`SLBMarket`) uses:.

**53 LOC** · module `core.slb.collateral`  
**Classes** `CollateralManager`  
**Imports** `core/slb/core.py`  
**Imported by** `core/slb/__init__.py`, `core/slb/market.py`  

#### `core/slb/core.py` {#mod-core-slb-core-py}

SLB Core Types — Base data structures for the Securities Lending & Borrowing system.

**159 LOC** · module `core.slb.core`  
**Classes** `SLBRequestSide`, `SLBTransactionStatus`, `SLBRequest`, `SLBTransaction`  
**Imported by** `core/slb/__init__.py`, `core/slb/collateral.py`, `core/slb/market.py`, `core/slb/matching.py`, `core/tests/test_slb_wiring.py`  

#### `core/slb/fees.py` {#mod-core-slb-fees-py}

SLB Fee Structure — Implements the depository's lending fees and its finance model's formulas (sources document, section 4).

**145 LOC** · module `core.slb.fees`  
**Classes** `SLBFeeCalculator`  
**Imports** `core/fee_breakdown.py`  
**Imported by** `core/slb/__init__.py`, `core/slb/market.py`, `core/tests/test_fee_breakdown.py`  

#### `core/slb/market.py` {#mod-core-slb-market-py}

SLB Market — short-selling orchestration — Wires the SLB engine (`SLBMatchingEngine`, `ShortSellingManager`, `CollateralManager`, `SLBFeeCalculator`) into a single service that lets a participant open, carry, and cover **covered short sales** against the participant's `Account`.

**465 LOC** · module `core.slb.market`  
**Classes** `SLBMarket`  
**Imports** `core/slb/collateral.py`, `core/slb/core.py`, `core/slb/fees.py`, `core/slb/matching.py`, `core/slb/short_selling.py`  
**Imported by** `core/slb/__init__.py`, `core/tests/test_slb_market.py`, `core/tests/test_slb_wiring.py`, `simulation/scenario.py`, `tests/test_fme_explained_is_current.py`  

#### `core/slb/matching.py` {#mod-core-slb-matching-py}

SLB Matching Engine — Implements automatic matching.

**322 LOC** · module `core.slb.matching`  
**Classes** `SLBMatchingEngine`  
**Imports** `core/slb/core.py`  
**Imported by** `core/slb/__init__.py`, `core/slb/market.py`, `core/tests/test_slb_wiring.py`  

#### `core/slb/short_selling.py` {#mod-core-slb-short-selling-py}

Covered Short-Selling — Implements FME's covered short-selling rules (in force from 29 December 2017; the sources document, section 4, gives the regulations they follow and where FME differs).

**233 LOC** · module `core.slb.short_selling`  
**Classes** `ShortPosition`, `ShortSellingManager`  
**Imported by** `core/slb/__init__.py`, `core/slb/market.py`, `core/tests/test_scenarios.py`, `core/tests/test_slb_wiring.py`  

### `engine/` — 3 modules, 201 LOC

#### `engine/__init__.py` {#mod-engine-init-py}

FME Simulation Engine - Execution Layer — This module contains execution and operational components: - loader: YAML configuration loading - resolver: Effective date resolution.

**36 LOC** · module `engine`  
**Imports** `engine/loader.py`, `engine/resolver.py`  
**Imported by** `frictions/tests/test_loaded_schedule_levies.py`, `tests/test_engine.py`  

#### `engine/loader.py` {#mod-engine-loader-py}

**102 LOC** · module `engine.loader`  
**Functions** `get_config_root`, `set_config_root`, `load_yaml`, `clear_yaml_cache`  
**Imported by** `engine/__init__.py`, `frictions/fees.py`, `frictions/tests/test_loaded_schedule_levies.py`, `tests/test_engine.py`  

#### `engine/resolver.py` {#mod-engine-resolver-py}

**63 LOC** · module `engine.resolver`  
**Functions** `is_active`, `resolve_effective_item`  
**Imported by** `engine/__init__.py`, `frictions/fees.py`, `tests/test_resolver.py`  

### `frictions/` — 6 modules, 1,806 LOC

#### `frictions/__init__.py` {#mod-frictions-init-py}

FME Frictions — Single, browsable home for every friction that governs trading on the Frontier Market Exchange (FME) — i.e.

**72 LOC** · module `frictions`  
**Imports** `core/fee_breakdown.py`, `frictions/bid_ask_spread.py`, `frictions/fees.py`, `frictions/maker_taker.py`, `frictions/market_impact.py`, `frictions/registry.py`  
**Imported by** `participants/tests/test_participant.py`, `simulation/tests/test_settlement_reachability.py`, `tests/test_engine.py`  

#### `frictions/bid_ask_spread.py` {#mod-frictions-bid-ask-spread-py}

FME Bid-Ask Spread Model — Quotes a bid and an ask around a mid price from: 1.

**362 LOC** · module `frictions.bid_ask_spread`  
**Classes** `LiquidityTier`, `BidAskQuote`, `BidAskSpreadModel`  
**Functions** `rank_into_bands`, `spread_tiers`, `get_spread_model`, `calculate_spread`  
**Imports** `core/regulatory/tick_sizes.py`, `frictions/registry.py`  
**Imported by** 10 modules — `core/tests/` (1), `frictions/` (1), `participants/behaviors/` (1), `participants/tests/` (1), `simulation/` (2), `simulation/tests/` (2), `tests/` (2). *(full list in the manifest)*  

#### `frictions/fees.py` {#mod-frictions-fees-py}

**747 LOC** · module `frictions.fees`  
**Classes** `FeeEngine`  
**Functions** `regulatory_brokerage_max`, `statutory_levy_rates`, `statutory_fee_rate`, `fee_schedule_dates`, `participant_fee_engine`, `fee_engine_factory`  
**Imports** `core/fee_breakdown.py`, `core/regulatory/era_profile.py`, `engine/loader.py`, `engine/resolver.py`, `infrastructure/exact_sum.py`  
**Imported by** 19 modules — `(root)/` (1), `core/tests/` (1), `frictions/` (2), `frictions/tests/` (2), `participants/` (2), `participants/kits/buyback_issuer/` (1), `participants/tests/` (1), `simulation/` (1), `simulation/tests/` (1), `tests/` (5), `viz/` (1), `viz/tests/` (1). *(full list in the manifest)*  

#### `frictions/maker_taker.py` {#mod-frictions-maker-taker-py}

Maker/Taker Fee Policy with a Targeted Retail Micro-Rebate — The exchange-access fee layer: maker and taker fees, and a retail rebate.

**254 LOC** · module `frictions.maker_taker`  
**Classes** `MakerTakerSchedule`, `MakerTakerFeePolicy`  
**Imported by** 11 modules — `frictions/` (1), `participants/behaviors/` (1), `participants/tests/` (2), `simulation/` (1), `simulation/tests/` (5), `tests/` (1). *(full list in the manifest)*  

#### `frictions/market_impact.py` {#mod-frictions-market-impact-py}

FME Market Impact Model - the square-root law.

**274 LOC** · module `frictions.market_impact`  
**Classes** `EnhancedMarketImpactModel`  
**Imports** `core/fee_breakdown.py`, `frictions/fees.py`, `frictions/registry.py`  
**Imported by** `core/tests/test_fee_breakdown.py`, `frictions/__init__.py`, `frictions/tests/test_market_impact_law.py`, `simulation/loop.py`, `simulation/tests/test_liquidity_sizing.py`, `simulation/tests/test_orders.py`, `tests/test_reproducible_defaults.py`  

#### `frictions/registry.py` {#mod-frictions-registry-py}

Friction Registry — Single load-point for the editable friction knobs in `frictions/config/frictions.yaml`.

**97 LOC** · module `frictions.registry`  
**Classes** `FrictionProfile`, `FrictionRegistry`  
**Functions** `get_friction_registry`  
**Imported by** `frictions/__init__.py`, `frictions/bid_ask_spread.py`, `frictions/market_impact.py`, `simulation/loop.py`, `simulation/tests/test_settlement_reachability.py`  

### `infrastructure/` — 4 modules, 1,467 LOC

#### `infrastructure/__init__.py` {#mod-infrastructure-init-py}

frontier_market infrastructure — Generic, domain-agnostic infrastructure the package depends on: event sourcing, settlement risk and exact float sums.

**56 LOC** · module `infrastructure`  
**Imports** `infrastructure/event_store.py`, `infrastructure/exact_sum.py`, `infrastructure/settlement_risk.py`  

#### `infrastructure/event_store.py` {#mod-infrastructure-event-store-py}

Event store — The in-memory event store behind the simulation's `EventLog` (`simulation/events.py`).

**485 LOC** · module `infrastructure.event_store`  
**Classes** `EventType`, `Event`, `EventStore`  
**Imported by** 17 modules — `infrastructure/` (1), `infrastructure/tests/` (2), `risk/` (2), `simulation/` (2), `simulation/tests/` (10). *(full list in the manifest)*  

#### `infrastructure/exact_sum.py` {#mod-infrastructure-exact-sum-py}

Exactly rounded float sums, the same on every supported Python version.

**41 LOC** · module `infrastructure.exact_sum`  
**Functions** `exact_sum`  
**Imported by** 29 modules — `core/` (4), `core/indices/` (3), `core/market_making/` (1), `core/settlement/` (1), `frictions/` (1), `infrastructure/` (2), `infrastructure/tests/` (1), `participants/behaviors/` (3), `participants/kits/buyback_issuer/` (1), `participants/kits/market_maker/` (1), `participants/substrate/` (1), `risk/` (1), `risk/monitors/` (1), `simulation/` (2), `synthetic/` (3), `synthetic/intraday/` (3). *(full list in the manifest)*  

#### `infrastructure/settlement_risk.py` {#mod-infrastructure-settlement-risk-py}

Enhanced Settlement Risk Modeling — Comprehensive settlement risk management for T+3 settlement cycle with counterparty risk assessment, delivery failure modeling, and margin requirements.

**885 LOC** · module `infrastructure.settlement_risk`  
**Classes** `CreditRating`, `SettlementStatus`, `CounterpartyRisk`, `DeliveryFailureModel`, `MarginRequirement`, `SettlementRiskAssessment`, `SettlementRiskModel`  
**Imports** `infrastructure/exact_sum.py`  
**Imported by** `infrastructure/__init__.py`, `infrastructure/tests/test_settlement_risk.py`, `risk/monitors/settlement.py`  

### `participants/` — 4 modules, 1,146 LOC

#### `participants/__init__.py` {#mod-participants-init-py}

FME Participants — Unified, mature participant model for the FME.

**57 LOC** · module `participants`  
**Imports** `participants/archetype.py`, `participants/behaviors/__init__.py`, `participants/participant.py`, `participants/registry.py`, `participants/substrate/__init__.py`  

#### `participants/archetype.py` {#mod-participants-archetype-py}

Investor Archetype — Data-driven description of an FME participant type, parsed from `frontier_market/config/investor_types_comprehensive.yaml`.

**219 LOC** · module `participants.archetype`  
**Classes** `InvestorArchetype`  
**Imports** `frictions/fees.py`, `participants/substrate/constraints.py`, `participants/substrate/lifecycle.py`  
**Imported by** `participants/__init__.py`, `participants/participant.py`, `participants/registry.py`, `risk/tests/test_engine.py`, `risk/tests/test_supervised.py`  

#### `participants/participant.py` {#mod-participants-participant-py}

Participant — A market participant: composes the shared substrate (Account, Portfolio, ConstraintSet, lifecycle) with a bespoke Behavior selected from its archetype's `trading_style`.

**620 LOC** · module `participants.participant`  
**Classes** `Participant`  
**Functions** `build_participant`  
**Imports** 10 modules — `core/orderbook/` (1), `frictions/` (1), `participants/` (1), `participants/behaviors/` (2), `participants/substrate/` (5). *(full list in the manifest)*  
**Imported by** 11 modules — `participants/` (2), `participants/tests/` (2), `risk/tests/` (2), `simulation/` (2), `simulation/tests/` (3). *(full list in the manifest)*  

#### `participants/registry.py` {#mod-participants-registry-py}

Participant Registry — Loads the FME investor taxonomy from `frontier_market/config/investor_types_comprehensive.yaml` and instantiates participants — individually, or as whole scenario rosters / market compositions defined in that file.

**250 LOC** · module `participants.registry`  
**Classes** `ParticipantRegistry`  
**Functions** `get_participant_registry`  
**Imports** `core/regulatory/era_profile.py`, `participants/archetype.py`, `participants/participant.py`, `participants/substrate/account.py`, `synthetic/fx.py`  
**Imported by** 40 modules — `frictions/tests/` (1), `participants/` (1), `participants/behaviors/` (1), `participants/kits/buyback_issuer/tests/` (1), `participants/kits/market_maker/tests/` (1), `participants/tests/` (11), `risk/tests/` (1), `simulation/` (1), `simulation/tests/` (17), `synthetic/tests/` (1), `tests/` (3), `viz/tests/` (1). *(full list in the manifest)*  

### `participants/behaviors/` — 14 modules, 2,142 LOC

#### `participants/behaviors/__init__.py` {#mod-participants-behaviors-init-py}

Bespoke Participant Behaviors — Each archetype has its own behavior module (they are genuinely different).

**85 LOC** · module `participants.behaviors`  
**Functions** `get_behavior`  
**Imports** 11 modules — `participants/behaviors/` (11). *(full list in the manifest)*  
**Imported by** 18 modules — `participants/` (2), `participants/behaviors/` (1), `participants/kits/market_maker/tests/` (1), `participants/tests/` (5), `simulation/` (1), `simulation/tests/` (8). *(full list in the manifest)*  

#### `participants/behaviors/adaptive.py` {#mod-participants-behaviors-adaptive-py}

Adaptive liquidity behavior: post or take under a maker/taker fee schedule — A participant with a simple, transparent liquidity demand (mean reversion toward an equal-weight target, so it buys and sells) that makes one choice per order: Post as a maker or take as a taker, given the fee schedule `schedule`.

**181 LOC** · module `participants.behaviors.adaptive`  
**Classes** `AdaptiveLiquidityBehavior`  
**Imports** `core/orderbook/order.py`, `frictions/bid_ask_spread.py`, `frictions/maker_taker.py`, `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/registry.py`, `participants/tests/test_adaptive.py`, `participants/tests/test_registry.py`, `simulation/tests/test_maker_taker_integration.py`  

#### `participants/behaviors/arbitrage.py` {#mod-participants-behaviors-arbitrage-py}

Arbitrage behavior (proprietary): short-horizon mean reversion, high turnover.

**74 LOC** · module `participants.behaviors.arbitrage`  
**Classes** `ArbitrageBehavior`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`  

#### `participants/behaviors/balanced.py` {#mod-participants-behaviors-balanced-py}

Balanced behavior (HNWI): blend long-term trend with a recent pullback.

**87 LOC** · module `participants.behaviors.balanced`  
**Classes** `BalancedBehavior`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`  

#### `participants/behaviors/base.py` {#mod-participants-behaviors-base-py}

Behavior Base — A participant's bespoke decision logic.

**654 LOC** · module `participants.behaviors.base`  
**Classes** `MarketView`, `Behavior`, `Personality`  
**Functions** `trailing_return`, `approval_capped`, `liquidity_capped`, `sellable_capped`, `target_buy_quantity`, `candidate_universe`, `buy`, `sell`, `matured_exits`, `personality`  
**Imports** `core/orderbook/order.py`, `infrastructure/exact_sum.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** 33 modules — `participants/` (1), `participants/behaviors/` (13), `participants/kits/buyback_issuer/` (1), `participants/kits/buyback_issuer/tests/` (1), `participants/kits/market_maker/` (1), `participants/tests/` (7), `simulation/` (3), `simulation/tests/` (6). *(full list in the manifest)*  

#### `participants/behaviors/buy_hold.py` {#mod-participants-behaviors-buy-hold-py}

Buy-and-hold behavior (crowdfunding): invest once, then hold.

**60 LOC** · module `participants.behaviors.buy_hold`  
**Classes** `BuyHoldBehavior`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`  

#### `participants/behaviors/index_tracking.py` {#mod-participants-behaviors-index-tracking-py}

Index-tracking behavior (passive): hold an equal-weight liquid basket.

**105 LOC** · module `participants.behaviors.index_tracking`  
**Classes** `IndexTrackingBehavior`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`, `participants/tests/test_index_tracking_fidelity.py`  

#### `participants/behaviors/macro.py` {#mod-participants-behaviors-macro-py}

Macro behavior (foreign investor): large-cap tilt, trade on broad trend,.

**126 LOC** · module `participants.behaviors.macro`  
**Classes** `MacroBehavior`  
**Imports** `infrastructure/exact_sum.py`, `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`  

#### `participants/behaviors/market_neutral_long_short.py` {#mod-participants-behaviors-market-neutral-long-short-py}

Market-neutral long/short behavior (the hedging strategy).

**160 LOC** · module `participants.behaviors.market_neutral_long_short`  
**Classes** `MarketNeutralLongShort`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`, `participants/tests/test_market_neutral_long_short.py`, `simulation/tests/test_liquidity_sizing.py`  

#### `participants/behaviors/momentum.py` {#mod-participants-behaviors-momentum-py}

Momentum behavior (retail): chase recent winners, cut recent losers.

**81 LOC** · module `participants.behaviors.momentum`  
**Classes** `MomentumBehavior`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`  

#### `participants/behaviors/param_momentum.py` {#mod-participants-behaviors-param-momentum-py}

Parameterized momentum behavior — the worked example for the strategy registry.

**111 LOC** · module `participants.behaviors.param_momentum`  
**Classes** `ParamMomentum`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/registry.py`, `participants/tests/test_behavior_registry.py`  

#### `participants/behaviors/quantitative.py` {#mod-participants-behaviors-quantitative-py}

Quantitative behavior (fund manager): factor blend, active rebalancing.

**95 LOC** · module `participants.behaviors.quantitative`  
**Classes** `QuantitativeBehavior`  
**Imports** `infrastructure/exact_sum.py`, `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`  

#### `participants/behaviors/registry.py` {#mod-participants-behaviors-registry-py}

Behavior / Strategy Registry — Named, parameterized behavior factories — the thin management layer that makes the `Behavior` protocol usable as a *strategy* system.

**236 LOC** · module `participants.behaviors.registry`  
**Classes** `StrategySpec`  
**Functions** `register_behavior`, `build_behavior`, `list_behaviors`, `load_strategy_specs`, `import_strategy_module`, `build_strategy_participant`  
**Imports** `participants/behaviors/__init__.py`, `participants/behaviors/adaptive.py`, `participants/behaviors/base.py`, `participants/behaviors/param_momentum.py`, `participants/kits/buyback_issuer/kit.py`, `participants/kits/market_maker/kit.py`, `participants/registry.py`  
**Imported by** `participants/behaviors/__init__.py`, `participants/tests/test_behavior_state_contract.py`, `participants/tests/test_registry.py`  

#### `participants/behaviors/value.py` {#mod-participants-behaviors-value-py}

Value behavior (institutional): buy beaten-down names, hold long-term.

**87 LOC** · module `participants.behaviors.value`  
**Classes** `ValueBehavior`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/__init__.py`  

### `participants/kits/` — 1 module, 14 LOC

#### `participants/kits/__init__.py` {#mod-participants-kits-init-py}

Participant Kits — Detailed, per-participant behavior sub-packages.

**14 LOC** · module `participants.kits`  

### `participants/kits/buyback_issuer/` — 2 modules, 172 LOC

#### `participants/kits/buyback_issuer/__init__.py` {#mod-participants-kits-buyback-issuer-init-py}

Buyback Issuer Kit package — `BuybackIssuerKit` — the `issuer` archetype's behavior: a listed company executing its own share-buyback program.

**16 LOC** · module `participants.kits.buyback_issuer`  
**Imports** `participants/kits/buyback_issuer/kit.py`  

#### `participants/kits/buyback_issuer/kit.py` {#mod-participants-kits-buyback-issuer-kit-py}

Buyback Issuer Kit — The `issuer` archetype's behavior: a listed company executing its own share-buyback program under FME's buyback framework (introduced 2021, codified into its listing and disclosure regulations in 2023; the sources document, `docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 6.1, gives the rule's source and where FME dif….

**156 LOC** · module `participants.kits.buyback_issuer.kit`  
**Classes** `BuybackIssuerKit`  
**Imports** `core/corporate_actions/__init__.py`, `frictions/fees.py`, `infrastructure/exact_sum.py`, `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/registry.py`, `participants/kits/buyback_issuer/__init__.py`, `participants/kits/buyback_issuer/tests/test_buyback_issuer_kit.py`, `simulation/scenario.py`, `simulation/tests/test_buybacks.py`, `simulation/tests/test_snapshot_fidelity.py`  

### `participants/kits/market_maker/` — 2 modules, 260 LOC

#### `participants/kits/market_maker/__init__.py` {#mod-participants-kits-market-maker-init-py}

Market Maker Kit package — `MarketMakerKit` — the participant-facing behavior (distilled core; the `market_maker` archetype runs this).

**17 LOC** · module `participants.kits.market_maker`  
**Imports** `participants/kits/market_maker/kit.py`  
**Imported by** `participants/kits/market_maker/tests/test_market_maker_kit.py`  

#### `participants/kits/market_maker/kit.py` {#mod-participants-kits-market-maker-kit-py}

Market Maker Kit — The `market_maker` archetype's behavior: inventory-aware, two-sided quoting that shares its quoting brain with the intraday research MM via `market_making` (one definition of fair value, inventory skew, vol-scaled spread, side suppression).

**243 LOC** · module `participants.kits.market_maker.kit`  
**Classes** `MarketMakerKitConfig`, `MarketMakerKit`  
**Imports** `core/market_making/__init__.py`, `core/regulatory/tick_sizes.py`, `infrastructure/exact_sum.py`, `participants/behaviors/base.py`, `participants/substrate/account.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/behaviors/registry.py`, `participants/kits/market_maker/__init__.py`, `participants/kits/market_maker/tests/test_market_maker_kit.py`, `participants/tests/test_event_risk.py`  

### `participants/substrate/` — 6 modules, 1,505 LOC

#### `participants/substrate/__init__.py` {#mod-participants-substrate-init-py}

Participant Substrate — Shared, heavily-tested market plumbing that every participant composes: ledger, portfolio views, constraints, and lifecycle/risk scaffolding.

**26 LOC** · module `participants.substrate`  
**Imports** `participants/substrate/account.py`, `participants/substrate/constraints.py`, `participants/substrate/lifecycle.py`, `participants/substrate/order_intent.py`, `participants/substrate/portfolio.py`  
**Imported by** `participants/__init__.py`, `simulation/tests/test_settlement_reachability.py`  

#### `participants/substrate/account.py` {#mod-participants-substrate-account-py}

Account — The correctness-critical ledger for a single participant: cash, holdings (long OR short), collateral, T+3 settlement, cost basis, and realized / unrealized PnL.

**935 LOC** · module `participants.substrate.account`  
**Classes** `PendingSettlement`, `PendingCash`, `Account`  
**Functions** `build_funded_account`  
**Imports** `core/regulatory/calendar.py`, `infrastructure/exact_sum.py`  
**Imported by** 35 modules — `core/tests/` (2), `participants/` (2), `participants/behaviors/` (12), `participants/kits/buyback_issuer/` (1), `participants/kits/buyback_issuer/tests/` (1), `participants/kits/market_maker/` (1), `participants/substrate/` (4), `participants/tests/` (7), `simulation/` (3), `simulation/tests/` (2). *(full list in the manifest)*  

#### `participants/substrate/constraints.py` {#mod-participants-substrate-constraints-py}

Constraint Set — Pre-trade constraint checks every participant's orders must pass: position limits, sector and tier exposure and the approval threshold, from its archetype, and the short-selling check, from whether it can short in the run.

**226 LOC** · module `participants.substrate.constraints`  
**Classes** `CheckResult`, `ConstraintSet`  
**Imports** `participants/substrate/account.py`, `participants/substrate/order_intent.py`  
**Imported by** `participants/archetype.py`, `participants/participant.py`, `participants/substrate/__init__.py`, `participants/substrate/lifecycle.py`, `participants/tests/test_constraints.py`, `simulation/tests/test_orders.py`  

#### `participants/substrate/lifecycle.py` {#mod-participants-substrate-lifecycle-py}

Participant Lifecycle — Shared start-of-day / risk-check / drawdown scaffolding, generalized from the mature `FormalMarketMaker` lifecycle (reset daily PnL, track breaches) so every archetype gets the same disciplined risk plumbing.

**148 LOC** · module `participants.substrate.lifecycle`  
**Classes** `RiskLimits`, `LifecycleState`  
**Imports** `participants/substrate/account.py`, `participants/substrate/constraints.py`  
**Imported by** `participants/archetype.py`, `participants/participant.py`, `participants/substrate/__init__.py`, `participants/tests/test_daily_loss_limit.py`, `participants/tests/test_valuation_completeness.py`  

#### `participants/substrate/order_intent.py` {#mod-participants-substrate-order-intent-py}

Order Intent — A participant's *desired* order, produced by its behavior and routed through the exchange.

**67 LOC** · module `participants.substrate.order_intent`  
**Classes** `OrderIntent`, `OrderAction`  
**Imports** `core/orderbook/order.py`  
**Imported by** 29 modules — `participants/` (1), `participants/behaviors/` (12), `participants/kits/buyback_issuer/` (1), `participants/kits/market_maker/` (1), `participants/substrate/` (2), `participants/tests/` (2), `risk/tests/` (1), `simulation/` (2), `simulation/tests/` (7). *(full list in the manifest)*  

#### `participants/substrate/portfolio.py` {#mod-participants-substrate-portfolio-py}

Portfolio — Read-only analytical views over an `Account` given current prices and (optional) sector / liquidity-tier metadata.

**103 LOC** · module `participants.substrate.portfolio`  
**Classes** `Portfolio`  
**Imports** `participants/substrate/account.py`  
**Imported by** 19 modules — `participants/` (1), `participants/behaviors/` (12), `participants/kits/buyback_issuer/` (1), `participants/kits/buyback_issuer/tests/` (1), `participants/kits/market_maker/` (1), `participants/substrate/` (1), `participants/tests/` (2). *(full list in the manifest)*  

### `risk/` — 9 modules, 1,062 LOC

#### `risk/__init__.py` {#mod-risk-init-py}

frontier_market.risk — A driver-agnostic market-risk engine: it identifies risk (monitors), decides mitigations (mode, decision channel and per-participant enforcement policy), and mitigates it.

**71 LOC** · module `risk`  
**Imports** `risk/actions.py`, `risk/config.py`, `risk/control.py`, `risk/engine.py`, `risk/monitors/settlement.py`, `risk/policy.py`, `risk/signals.py`, `risk/state.py`  
**Imported by** `core/tests/test_settlement_risk_integration.py`, `risk/tests/test_engine.py`, `risk/tests/test_supervised.py`, `simulation/tests/test_backtest.py`, `simulation/tests/test_risk_integration.py`  

#### `risk/actions.py` {#mod-risk-actions-py}

Risk Actions — The mitigation half of the engine.

**99 LOC** · module `risk.actions`  
**Classes** `Verdict`, `Decision`, `MitigationKind`, `Mitigation`, `AppliedMitigation`  
**Imported by** `risk/__init__.py`, `risk/control.py`, `risk/engine.py`, `risk/policy.py`, `risk/report.py`, `risk/tests/test_risk_engine_wiring.py`  

#### `risk/config.py` {#mod-risk-config-py}

Risk Engine Configuration — Declarative configuration for the `RiskEngine`.

**95 LOC** · module `risk.config`  
**Classes** `RiskMode`, `EnforcementPolicy`, `RiskConfig`  
**Imported by** `risk/__init__.py`, `risk/engine.py`, `risk/tests/test_monitor_calibration.py`, `risk/tests/test_risk_engine_wiring.py`, `simulation/scenario.py`  

#### `risk/control.py` {#mod-risk-control-py}

Decision Channels — The control surface for running with or without a person deciding.

**186 LOC** · module `risk.control`  
**Classes** `Outcome`, `ChannelResponse`, `DecisionChannel`, `AutonomousChannel`, `CallbackChannel`, `AgentChannel`, `TerminalChannel`, `RecordedChannel`  
**Imports** `risk/actions.py`  
**Imported by** `risk/__init__.py`, `risk/engine.py`  

#### `risk/engine.py` {#mod-risk-engine-py}

Risk Engine — The driver-agnostic orchestrator: identify (monitors) -> decide (mode, channel and per-participant enforcement policy) -> mitigate.

**344 LOC** · module `risk.engine`  
**Classes** `RiskEngine`  
**Imports** 16 modules — `infrastructure/` (2), `risk/` (7), `risk/monitors/` (7). *(full list in the manifest)*  
**Imported by** `risk/__init__.py`, `risk/tests/test_monitor_calibration.py`, `risk/tests/test_risk_engine_wiring.py`, `simulation/scenario.py`  

#### `risk/policy.py` {#mod-risk-policy-py}

Risk Policy — Maps `RiskSignal` to proposed `Mitigation`.

**90 LOC** · module `risk.policy`  
**Classes** `RiskPolicy`  
**Imports** `risk/actions.py`, `risk/signals.py`  
**Imported by** `risk/__init__.py`, `risk/engine.py`  

#### `risk/report.py` {#mod-risk-report-py}

Risk Reporting — Aggregates one assessment's signals + applied mitigations for diagnostics, and (optionally) emits them to the simulation `EventLog` so risk activity is part of the event-sourced, replayable stream.

**60 LOC** · module `risk.report`  
**Classes** `RiskReport`  
**Imports** `infrastructure/event_store.py`, `risk/actions.py`, `risk/signals.py`  
**Imported by** `risk/engine.py`  

#### `risk/signals.py` {#mod-risk-signals-py}

Risk Signals — The identification half of the engine.

**40 LOC** · module `risk.signals`  
**Classes** `Severity`, `RiskSignal`  
**Imported by** 12 modules — `risk/` (4), `risk/monitors/` (7), `risk/tests/` (1). *(full list in the manifest)*  

#### `risk/state.py` {#mod-risk-state-py}

Risk State — The engine's mutable ledger: which participants are frozen, breach counters, and the market-wide halt + index markers.

**77 LOC** · module `risk.state`  
**Classes** `RiskState`  
**Imported by** `risk/__init__.py`, `risk/engine.py`, `risk/monitors/base.py`, `risk/tests/test_net_exposure.py`, `risk/tests/test_risk_engine_wiring.py`  

### `risk/monitors/` — 8 modules, 546 LOC

#### `risk/monitors/__init__.py` {#mod-risk-monitors-init-py}

Risk monitors: the identification units of the risk engine.

**16 LOC** · module `risk.monitors`  
**Imports** `risk/monitors/base.py`, `risk/monitors/concentration.py`, `risk/monitors/drawdown.py`, `risk/monitors/liquidity.py`, `risk/monitors/market_wide.py`  

#### `risk/monitors/base.py` {#mod-risk-monitors-base-py}

Risk Monitor Base — A `RiskMonitor` is the identification unit: a pure function from a `RiskContext` (everything it may inspect) to a list of `RiskSignal`.

**42 LOC** · module `risk.monitors.base`  
**Classes** `RiskContext`, `RiskMonitor`  
**Imports** `risk/signals.py`, `risk/state.py`  
**Imported by** `risk/engine.py`, `risk/monitors/__init__.py`, `risk/monitors/concentration.py`, `risk/monitors/drawdown.py`, `risk/monitors/liquidity.py`, `risk/monitors/market_wide.py`, `risk/tests/test_net_exposure.py`, `risk/tests/test_risk_engine_wiring.py`  

#### `risk/monitors/concentration.py` {#mod-risk-monitors-concentration-py}

Concentration Monitor — Post-trade single-name and sector exposure relative to the participant's archetype `ConstraintSet` limits.

**99 LOC** · module `risk.monitors.concentration`  
**Classes** `ConcentrationMonitor`  
**Imports** `risk/monitors/base.py`, `risk/signals.py`  
**Imported by** `risk/engine.py`, `risk/monitors/__init__.py`, `risk/tests/test_net_exposure.py`  

#### `risk/monitors/drawdown.py` {#mod-risk-monitors-drawdown-py}

Drawdown Monitor — Per-participant daily-loss and max-drawdown breaches.

**43 LOC** · module `risk.monitors.drawdown`  
**Classes** `DrawdownMonitor`  
**Imports** `risk/monitors/base.py`, `risk/signals.py`  
**Imported by** `risk/engine.py`, `risk/monitors/__init__.py`  

#### `risk/monitors/liquidity.py` {#mod-risk-monitors-liquidity-py}

Liquidity Monitor — Liquidation risk of held positions: a position that is large relative to the security's average daily traded value cannot be exited in one day without moving the market.

**66 LOC** · module `risk.monitors.liquidity`  
**Classes** `LiquidityMonitor`  
**Imports** `risk/monitors/base.py`, `risk/signals.py`  
**Imported by** `risk/engine.py`, `risk/monitors/__init__.py`, `risk/tests/test_monitor_calibration.py`  

#### `risk/monitors/market_wide.py` {#mod-risk-monitors-market-wide-py}

Market-Wide Monitor — Market-wide circuit breaker: a session index drop beyond the threshold halts trading (after R2025 Rule 9.4.1(ii): the INDEX-20 falls more than 5 % within a session).

**58 LOC** · module `risk.monitors.market_wide`  
**Classes** `MarketWideMonitor`  
**Imports** `risk/monitors/base.py`, `risk/signals.py`  
**Imported by** `risk/engine.py`, `risk/monitors/__init__.py`, `risk/tests/test_risk_engine_wiring.py`  

#### `risk/monitors/settlement.py` {#mod-risk-monitors-settlement-py}

Settlement / Counterparty Monitor — Counterparty + settlement-failure risk for the order-book path (the core `Simulator`), which is the only driver that records both sides of a trade (`Trade.buyer_trader_id` / `seller_trader_id`).

**141 LOC** · module `risk.monitors.settlement`  
**Classes** `SettlementMonitor`  
**Imports** `infrastructure/settlement_risk.py`, `risk/signals.py`  
**Imported by** `risk/__init__.py`, `risk/engine.py`  

#### `risk/monitors/stress.py` {#mod-risk-monitors-stress-py}

Market-stress monitor for the risk engine.

**81 LOC** · module `risk.monitors.stress`  
**Classes** `StressMonitor`  
**Imports** `infrastructure/exact_sum.py`, `risk/signals.py`  
**Imported by** `risk/engine.py`, `risk/tests/test_monitor_calibration.py`  

### `simulation/` — 15 modules, 6,696 LOC

#### `simulation/__init__.py` {#mod-simulation-init-py}

FME Simulation Loop — The self-driving FME: a daily, friction-aware loop over a price tape and a roster of participants, with runs to a terminal condition, event-sourced + counterfactual replay, snapshots, and fast-forward.

**71 LOC** · module `simulation`  
**Imports** 10 modules — `simulation/` (10). *(full list in the manifest)*  
**Imported by** `simulation/tests/test_maker_taker_integration.py`, `simulation/tests/test_market_health.py`, `simulation/tests/test_provenance.py`, `simulation/tests/test_settlement_reachability.py`, `tests/test_cross_module_guards.py`  

#### `simulation/backtest.py` {#mod-simulation-backtest-py}

Backtest Runner — First-class backtesting on top of the existing simulation primitives: a `PriceTape` + `MarketSimulation` run with per-day equity-curve capture and a standard performance report (`FinancialMetrics` + turnover, fees, and fill statistics harvested from the `EventLog` and `Account`).

**412 LOC** · module `simulation.backtest`  
**Classes** `BacktestConfig`, `BacktestReport`  
**Functions** `run_backtest`, `run_counterfactual_backtest`, `save_report`, `load_report`  
**Imports** `infrastructure/exact_sum.py`, `participants/behaviors/base.py`, `simulation/loop.py`, `simulation/metrics.py`, `simulation/replay.py`, `simulation/tape.py`  
**Imported by** `simulation/__init__.py`, `simulation/tests/test_backtest.py`, `simulation/tests/test_orders.py`, `simulation/tests/test_replay.py`, `simulation/tests/test_risk_integration.py`, `viz/tests/test_plots.py`  

#### `simulation/calendar.py` {#mod-simulation-calendar-py}

Event Calendar — One queryable calendar over everything date-shaped in a synthetic world: Frontier public holidays (from the same `MarketCalendar` settlement uses), corporate-action ex-dates, MPC meeting days, news events, and experimenter-scheduled custom entries.

**308 LOC** · module `simulation.calendar`  
**Classes** `CalendarEntry`, `EventCalendar`  
**Functions** `branch_tape_with_action`  
**Imports** `core/corporate_actions/__init__.py`, `core/regulatory/calendar.py`, `simulation/tape.py`  
**Imported by** `simulation/__init__.py`, `simulation/scenario.py`, `simulation/tests/test_calendar.py`  

#### `simulation/compliance.py` {#mod-simulation-compliance-py}

Loop-Side Compliance Adapter (opt-in, era-gated) — A thin facade that plugs the `core.compliance` AML primitives into the self-driving `MarketSimulation`, so that every order is screened before it reaches the market, a sanctioned or frozen account's open orders are canceled at the next open, and every booked fill is checked after it book….

**218 LOC** · module `simulation.compliance`  
**Classes** `ComplianceMonitor`  
**Imports** `core/compliance/hooks.py`  
**Imported by** `simulation/__init__.py`, `simulation/scenario.py`, `simulation/tests/test_opt_in_integrations.py`  

#### `simulation/corporate_actions.py` {#mod-simulation-corporate-actions-py}

Corporate-Action Effects in the Simulation Loop — The synthetic scheduler bakes corporate actions into the price tape at world generation (`synthetic/corporate_actions.py`): the ex-date bar and all later bars are rescaled.

**155 LOC** · module `simulation.corporate_actions`  
**Functions** `actions_by_step`, `apply_corporate_action`  
**Imports** `core/corporate_actions/__init__.py`, `participants/substrate/account.py`, `simulation/tape.py`  
**Imported by** `simulation/loop.py`, `simulation/tests/test_era_aware.py`, `simulation/tests/test_loop_actions.py`  

#### `simulation/events.py` {#mod-simulation-events-py}

Simulation Event Log — Thin wrapper over the reusable `frontier_market.infrastructure.event_store.EventStore` so a run's event stream is recorded for **event-sourced + counterfactual replay**.

**142 LOC** · module `simulation.events`  
**Classes** `EventLog`  
**Functions** `run_id_for_seed`  
**Imports** `infrastructure/event_store.py`  
**Imported by** `simulation/__init__.py`, `simulation/loop.py`, `simulation/tests/test_replay.py`  

#### `simulation/loop.py` {#mod-simulation-loop-py}

Market Simulation Loop — The FME's self-driving loop.

**2392 LOC** · module `simulation.loop`  
**Classes** `ExecutionConfig`, `EndogenousImpactConfig`, `SimulationCorrupted`, `TerminationConfig`, `RunResult`, `MarketSimulation`  
**Imports** 21 modules — `core/corporate_actions/` (1), `core/orderbook/` (3), `core/regulatory/` (1), `frictions/` (5), `infrastructure/` (2), `participants/` (1), `participants/behaviors/` (1), `participants/substrate/` (1), `simulation/` (6). *(full list in the manifest)*  
**Imported by** 32 modules — `frictions/tests/` (1), `simulation/` (5), `simulation/tests/` (23), `synthetic/tests/` (1), `tests/` (1), `viz/tests/` (1). *(full list in the manifest)*  

#### `simulation/market_health.py` {#mod-simulation-market-health-py}

Market-viability diagnostics for a completed run.

**336 LOC** · module `simulation.market_health`  
**Classes** `MarketHealthAccumulator`, `MarketHealth`  
**Functions** `build_market_health`  
**Imported by** `simulation/loop.py`, `simulation/snapshot.py`, `simulation/tests/test_market_health.py`, `simulation/tests/test_snapshot_carries_every_state.py`, `tests/stress/test_market_survives_stress.py`, `viz/tests/test_plots.py`  

#### `simulation/metrics.py` {#mod-simulation-metrics-py}

Financial Metrics — Comprehensive financial metrics for portfolio analysis beyond basic Sharpe ratio.

**524 LOC** · module `simulation.metrics`  
**Classes** `FinancialMetrics`  
**Imported by** `simulation/__init__.py`, `simulation/backtest.py`, `simulation/tests/test_metrics.py`  

#### `simulation/orders.py` {#mod-simulation-orders-py}

Pending-Order Ledger — Order lifecycle for the tape-driven loop: resting limit orders that can be tracked, amended, and canceled before they fill.

**313 LOC** · module `simulation.orders`  
**Classes** `PendingOrder`, `PendingOrderLedger`  
**Imports** `core/orderbook/order.py`, `participants/substrate/order_intent.py`  
**Imported by** `simulation/__init__.py`, `simulation/loop.py`, `simulation/tests/test_market_health.py`, `simulation/tests/test_snapshot_restores_run_state.py`  

#### `simulation/provenance.py` {#mod-simulation-provenance-py}

Run provenance: which code, and which configuration, produced a result.

**188 LOC** · module `simulation.provenance`  
**Classes** `RunProvenance`  
**Functions** `source_files`, `files_fingerprint`, `source_fingerprint`, `config_hash`  
**Imports** `__init__.py`, `synthetic/calibration.py`  
**Imported by** `simulation/scenario.py`, `simulation/tests/test_provenance.py`  

#### `simulation/replay.py` {#mod-simulation-replay-py}

Replay — Two replay capabilities over the simulation loop:.

**168 LOC** · module `simulation.replay`  
**Functions** `simulate`, `counterfactual`  
**Imports** `core/regulatory/era_profile.py`, `participants/behaviors/base.py`, `participants/participant.py`, `simulation/loop.py`  
**Imported by** `simulation/__init__.py`, `simulation/backtest.py`, `simulation/tests/test_orders.py`, `simulation/tests/test_replay.py`, `simulation/tests/test_risk_integration.py`  

#### `simulation/scenario.py` {#mod-simulation-scenario-py}

Turnkey Synthetic Scenario Bundler — One call that assembles a ready-to-run `MarketSimulation` from the synthetic coupled economy: it generates the tape, builds an era-appropriate participant roster (domestic mix + optional foreign cohort), and wires the loop-side features (FX-by-pair for home-currency participants, listings / delistings….

**914 LOC** · module `simulation.scenario`  
**Classes** `Scenario`  
**Functions** `build_scenario`  
**Imports** 21 modules — `core/indices/` (2), `core/regulatory/` (1), `core/slb/` (1), `frictions/` (1), `participants/` (1), `participants/behaviors/` (1), `participants/kits/buyback_issuer/` (1), `participants/substrate/` (1), `risk/` (2), `simulation/` (5), `synthetic/` (5). *(full list in the manifest)*  
**Imported by** 35 modules — `core/tests/` (2), `frictions/tests/` (1), `participants/tests/` (5), `risk/tests/` (1), `simulation/tests/` (23), `tests/` (2), `tests/stress/` (1). *(full list in the manifest)*  

#### `simulation/snapshot.py` {#mod-simulation-snapshot-py}

Simulation Snapshots — Serialize / restore the run state of a `MarketSimulation` — clock index, the random streams (the run's and each participant's), every participant's ledger, the event log and the component states listed below — so a run can be paused to disk, branched, or have new runs started mid-market.

**347 LOC** · module `simulation.snapshot`  
**Functions** `snapshot`, `restore`  
**Imports** `core/orderbook/dealer_market.py`, `core/regulatory/era_profile.py`, `participants/substrate/account.py`, `simulation/loop.py`, `simulation/market_health.py`  
**Imported by** 12 modules — `simulation/` (2), `simulation/tests/` (10). *(full list in the manifest)*  

#### `simulation/tape.py` {#mod-simulation-tape-py}

Price Tape — A simple, deterministic daily price/volume source the simulation loop drives participants against.

**208 LOC** · module `simulation.tape`  
**Classes** `PriceTape`  
**Imported by** 28 modules — `simulation/` (6), `simulation/tests/` (20), `synthetic/tests/` (1), `tests/` (1). *(full list in the manifest)*  

### `synthetic/` — 20 modules, 8,967 LOC

#### `synthetic/__init__.py` {#mod-synthetic-init-py}

Synthetic Market Generator — Generates a fully synthetic market for FME, the fictional exchange whose rules live in `frontier_market.core`: non-real tickers, companies and prices.

**201 LOC** · module `synthetic`  
**Imports** 12 modules — `synthetic/` (12). *(full list in the manifest)*  
**Imported by** `simulation/tests/test_buybacks.py`, `synthetic/tests/test_turnover_calibration.py`, `synthetic/tests/test_validation_report.py`, `viz/tests/test_plots.py`  

#### `synthetic/bank.py` {#mod-synthetic-bank-py}

Synthetic Central Bank — A minimal abstract central bank for the synthetic emerging-market exchange.

**240 LOC** · module `synthetic.bank`  
**Classes** `RateSnapshot`, `SyntheticCentralBank`  
**Functions** `simulate_policy_path`  
**Imported by** 12 modules — `synthetic/` (5), `synthetic/tests/` (7). *(full list in the manifest)*  

#### `synthetic/batch.py` {#mod-synthetic-batch-py}

Multi-Seed Batch World Generation — Convenience helpers for generating ensembles of synthetic worlds, used when an experiment needs proper out-of-distribution evaluation rather than a single train/test split.

**199 LOC** · module `synthetic.batch`  
**Functions** `generate_multi_seed_universes`, `generate_multi_seed_universes_parallel`, `stack_latest_prices`  
**Imports** `synthetic/world.py`  
**Imported by** `synthetic/__init__.py`, `synthetic/demo.py`, `synthetic/tests/test_batch.py`, `synthetic/tests/test_performance.py`  

#### `synthetic/calibration.py` {#mod-synthetic-calibration-py}

Calibration & Empirical-Moment Validation — Holds literature-sourced moment targets for synthetic FME equities and a validator that checks whether a generated price tape approximates them within tolerance.

**821 LOC** · module `synthetic.calibration`  
**Classes** `StylizedFactTargets`, `MeasuredMoments`, `CalibrationError`, `CalibrationReport`, `CouplingDiagnostics`  
**Functions** `compute_moments`, `validate_market_calibration`, `require_market_calibration`, `measure_couplings`, `validate_couplings`  
**Imports** `synthetic/macro.py`, `synthetic/prices.py`  
**Imported by** 11 modules — `frictions/tests/` (1), `simulation/` (2), `synthetic/` (5), `synthetic/tests/` (3). *(full list in the manifest)*  

#### `synthetic/corporate_actions.py` {#mod-synthetic-corporate-actions-py}

Synthetic Corporate Actions Scheduler — Deterministically schedules cash dividends, stock splits, bonus issues, and rights issues per security across the simulated horizon, and applies them to the synthetic price tape using the existing `corporate_actions` machinery.

**593 LOC** · module `synthetic.corporate_actions`  
**Classes** `CorporateActionsConfig`  
**Functions** `generate_corporate_actions`, `generate_buyback_programs`, `apply_to_daily_prices`  
**Imports** `core/corporate_actions/__init__.py`, `core/regulatory/era_profile.py`, `synthetic/prices.py`, `synthetic/securities.py`  
**Imported by** `simulation/tests/test_buybacks.py`, `synthetic/tests/test_corporate_actions.py`, `synthetic/tests/test_news.py`, `synthetic/tests/test_persistence.py`, `synthetic/tests/test_reproducibility_all.py`, `synthetic/world.py`  

#### `synthetic/demo.py` {#mod-synthetic-demo-py}

End-to-End Synthetic-Market Demo — A runnable script that exercises every public surface of the synthetic market:.

**179 LOC** · module `synthetic.demo`  
**Functions** `run_demo`  
**Imports** `infrastructure/exact_sum.py`, `synthetic/batch.py`, `synthetic/calibration.py`, `synthetic/persistence.py`, `synthetic/world.py`  
**Imported by** `synthetic/tests/test_demo.py`  

#### `synthetic/fx.py` {#mod-synthetic-fx-py}

Synthetic FX Market — A seeded FMU/USD exchange-rate process for the synthetic frontier exchange, mirroring the `SyntheticCentralBank` pattern (pre-generated frozen path, deterministic from seed, persisted with the world).

**305 LOC** · module `synthetic.fx`  
**Classes** `FXSnapshot`, `SyntheticFXMarket`  
**Functions** `pair_for`, `currency_of`, `simulate_fx_common_factor`  
**Imports** `synthetic/bank.py`  
**Imported by** `participants/registry.py`, `simulation/scenario.py`, `simulation/tests/test_loop_news_fx.py`, `simulation/tests/test_orders.py`, `synthetic/persistence.py`, `synthetic/tests/test_fx.py`, `synthetic/tests/test_reproducibility_all.py`, `synthetic/world.py`  

#### `synthetic/indices.py` {#mod-synthetic-indices-py}

Synthetic Index Construction — Builds SYN-20, SYN-25, SYN-10, and SYN-ASI on the synthetic constituent set, using the existing `frontier_market.core.indices` engines (geometric mean for SYN-20, capped free-float for SYN-25, etc.).

**296 LOC** · module `synthetic.indices`  
**Classes** `IndexBuildResult`  
**Functions** `select_top_n_by_market_cap`, `select_diverse_top_n`, `build_syn20`, `build_syn25`, `build_syn10`, `build_syn_asi`, `build_all_indices`, `build_all_reconstituted_series`  
**Imports** `core/indices/all_share.py`, `core/indices/engine.py`, `core/indices/index10.py`, `core/indices/index20.py`, `core/indices/index25.py`, `core/indices/maintenance.py`, `synthetic/securities.py`  
**Imported by** `synthetic/__init__.py`, `synthetic/persistence.py`, `synthetic/tests/test_indices.py`, `synthetic/tests/test_reproducibility_all.py`, `synthetic/tests/test_world.py`, `synthetic/world.py`  

#### `synthetic/lifecycle.py` {#mod-synthetic-lifecycle-py}

Synthetic Security Lifecycle — Deterministic listing (IPO) / delisting schedule + the per-ticker **active/printed mask** that unifies two concerns into one mechanism:.

**188 LOC** · module `synthetic.lifecycle`  
**Classes** `LifecycleConfig`, `LifecycleResult`  
**Functions** `build_lifecycle`  
**Imports** `core/regulatory/era_profile.py`, `synthetic/prices.py`  
**Imported by** `simulation/scenario.py`, `simulation/tests/test_reachability.py`, `synthetic/__init__.py`, `synthetic/tests/test_lifecycle.py`, `synthetic/tests/test_persistence.py`, `synthetic/tests/test_reproducibility_all.py`, `synthetic/world.py`  

#### `synthetic/macro.py` {#mod-synthetic-macro-py}

Synthetic Macro Economy (latent driver) — The deterministic latent backbone of the synthetic coupled economy.

**476 LOC** · module `synthetic.macro`  
**Classes** `MacroState`, `_RegimeParams`, `MacroConfig`, `SyntheticMacroEconomy`, `MacroEquityConfig`, `EquityCoupling`  
**Functions** `build_equity_coupling`, `simulate_foreign_rate`, `simulate_macro`  
**Imports** `infrastructure/exact_sum.py`  
**Imported by** `synthetic/__init__.py`, `synthetic/calibration.py`, `synthetic/persistence.py`, `synthetic/tests/test_calibration.py`, `synthetic/tests/test_macro.py`, `synthetic/tests/test_reproducibility_all.py`, `synthetic/world.py`  

#### `synthetic/microstructure.py` {#mod-synthetic-microstructure-py}

Opt-in intraday microstructure: L2 books and market-maker quote streams.

**162 LOC** · module `synthetic.microstructure`  
**Classes** `MicrostructureConfig`, `MicrostructureStreams`  
**Imports** `synthetic/intraday/market_maker.py`, `synthetic/intraday/order_book.py`  
**Imported by** `synthetic/tests/test_microstructure.py`, `synthetic/world.py`  

#### `synthetic/news.py` {#mod-synthetic-news-py}

Synthetic News Engine — A deterministic, seeded stream of information events for the synthetic exchange: firm earnings surprises, sector shocks, market-wide macro and regulatory headlines, plus narration of the central bank's MPC decisions.

**633 LOC** · module `synthetic.news`  
**Classes** `NewsEvent`, `NewsImpactPath`, `NewsConfig`, `_ExtKind`, `SyntheticNewsEngine`  
**Functions** `compute_news_impacts`, `news_events_by_date`, `earnings_surprises_from_events`  
**Imports** `infrastructure/exact_sum.py`, `synthetic/bank.py`, `synthetic/securities.py`  
**Imported by** 16 modules — `core/tests/` (1), `participants/tests/` (1), `simulation/` (1), `simulation/tests/` (5), `synthetic/` (3), `synthetic/tests/` (5). *(full list in the manifest)*  

#### `synthetic/persistence.py` {#mod-synthetic-persistence-py}

Synthetic-Market Persistence — Two on-disk formats, both versioned:.

**783 LOC** · module `synthetic.persistence`  
**Functions** `market_to_dict`, `market_from_dict`, `save_market`, `load_market`  
**Imports** 12 modules — `core/corporate_actions/` (1), `core/regulatory/` (1), `synthetic/` (8), `synthetic/intraday/` (2). *(full list in the manifest)*  
**Imported by** `simulation/tests/test_buybacks.py`, `synthetic/__init__.py`, `synthetic/demo.py`, `synthetic/tests/test_performance.py`, `synthetic/tests/test_persistence.py`, `synthetic/tests/test_persistence_parquet.py`, `synthetic/tests/test_world_sync.py`  

#### `synthetic/prices.py` {#mod-synthetic-prices-py}

Synthetic Price-Series Generator — Calibrated daily OHLCV simulator for the synthetic market.

**880 LOC** · module `synthetic.prices`  
**Classes** `OHLCVBar`, `PriceSimulator`  
**Functions** `simulate_prices`  
**Imports** `core/regulatory/era_profile.py`, `synthetic/news.py`, `synthetic/securities.py`  
**Imported by** 22 modules — `core/tests/` (1), `synthetic/` (7), `synthetic/intraday/` (1), `synthetic/tests/` (11), `tests/` (1), `viz/tests/` (1). *(full list in the manifest)*  

#### `synthetic/securities.py` {#mod-synthetic-securities-py}

Synthetic Securities Factory — Builds synthetic equity listings deterministically from a seed.

**451 LOC** · module `synthetic.securities`  
**Classes** `SyntheticSecurity`, `SyntheticSecuritiesFactory`  
**Functions** `make_synthetic_isin`, `generate_securities`, `synthetic_registry`  
**Imports** `core/regulatory/listing_segment.py`, `synthetic/tickers.py`  
**Imported by** 30 modules — `core/tests/` (2), `synthetic/` (7), `synthetic/intraday/` (3), `synthetic/intraday/tests/` (5), `synthetic/tests/` (13). *(full list in the manifest)*  

#### `synthetic/stylized_facts.py` {#mod-synthetic-stylized-facts-py}

Stylized-Fact Battery (daily + intraday microstructure) — Extends the daily 6-moment check in `calibration` into a broader, literature-cited battery, so a synthetic market can be shown to reproduce the canonical stylized facts.

**664 LOC** · module `synthetic.stylized_facts`  
**Classes** `StylizedFactThresholds`, `StylizedFact`, `StylizedFactReport`, `StylizedFactError`  
**Functions** `acf`, `validate_stylized_facts`, `daily_acf_curves`, `daily_excess_kurtosis`, `kurtosis_by_block`, `intraday_volume_profile`, `require_stylized_facts`  
**Imports** `synthetic/calibration.py`, `synthetic/prices.py`  
**Imported by** `synthetic/__init__.py`, `synthetic/tests/test_stylized_facts.py`, `synthetic/tests/test_validation_ablation_knobs.py`, `synthetic/validation_report.py`, `synthetic/world.py`, `viz/plots.py`  

#### `synthetic/tickers.py` {#mod-synthetic-tickers-py}

Synthetic Ticker Generator — Deterministic, seeded generator that produces 4-letter pseudo-tickers drawn from a curated vocabulary.

**179 LOC** · module `synthetic.tickers`  
**Classes** `TickerGenerator`  
**Functions** `generate_tickers`  
**Imported by** `synthetic/__init__.py`, `synthetic/securities.py`, `synthetic/tests/test_reproducibility_all.py`, `synthetic/tests/test_tickers.py`  

#### `synthetic/trading_days.py` {#mod-synthetic-trading-days-py}

Unified Trading-Day Axis — One date axis for every synthetic generator.

**49 LOC** · module `synthetic.trading_days`  
**Functions** `trading_days`  
**Imports** `core/regulatory/calendar.py`  
**Imported by** `synthetic/tests/test_fx.py`, `synthetic/tests/test_lifecycle.py`, `synthetic/tests/test_news.py`, `synthetic/tests/test_reproducibility_all.py`, `synthetic/tests/test_world_sync.py`, `synthetic/world.py`  

#### `synthetic/validation_report.py` {#mod-synthetic-validation-report-py}

Reproducible Stylized-Fact Validation Report — Runs the daily + intraday stylized-fact battery (`stylized_facts`) and the 6-moment calibration check (`calibration`) over multiple seeded synthetic worlds and writes a self-contained report: a JSON of per-seed + aggregate results and a markdown table.

**188 LOC** · module `synthetic.validation_report`  
**Functions** `validation_worlds`, `run_validation`  
**Imports** `synthetic/calibration.py`, `synthetic/stylized_facts.py`, `synthetic/world.py`  
**Imported by** `synthetic/tests/shared_worlds.py`, `synthetic/tests/test_validation_report.py`  

#### `synthetic/world.py` {#mod-synthetic-world-py}

Synthetic Market World — Top-level factory that wires together a complete synthetic market: tickers + securities + price series + indices + central bank, all deterministic from a single master seed.

**1480 LOC** · module `synthetic.world`  
**Classes** `SyntheticMarket`  
**Imports** 23 modules — `core/corporate_actions/` (1), `core/regulatory/` (3), `synthetic/` (13), `synthetic/intraday/` (6). *(full list in the manifest)*  
**Imported by** 33 modules — `core/tests/` (1), `simulation/` (1), `simulation/tests/` (5), `synthetic/` (5), `synthetic/intraday/tests/` (1), `synthetic/tests/` (19), `tests/` (1). *(full list in the manifest)*  

### `synthetic/intraday/` — 7 modules, 2,414 LOC

#### `synthetic/intraday/__init__.py` {#mod-synthetic-intraday-init-py}

Synthetic Intraday Generation — Rule-grounded intraday simulator for the synthetic market.

**133 LOC** · module `synthetic.intraday`  
**Imports** `synthetic/intraday/bars.py`, `synthetic/intraday/market_maker.py`, `synthetic/intraday/order_book.py`, `synthetic/intraday/price_path.py`, `synthetic/intraday/sessions.py`, `synthetic/intraday/volume_profile.py`  

#### `synthetic/intraday/bars.py` {#mod-synthetic-intraday-bars-py}

Intraday OHLCV Bars + Auction Prints + Daily Aggregation — Combines a `PricePath` and a `VolumeProfile` into canonical per-bar OHLCV records, computes the opening / closing auction prints, and aggregates per-bar OHLCV up to the daily summary that downstream code (and the daily aggregator in `prices`) consumes.

**460 LOC** · module `synthetic.intraday.bars`  
**Classes** `IntradayBar`, `IntradayBarStream`  
**Functions** `opening_auction_print`, `closing_auction_print`, `build_intraday_bars`, `aggregate_to_daily`, `aggregate_bars`  
**Imports** `core/regulatory/era_profile.py`, `infrastructure/exact_sum.py`, `synthetic/intraday/price_path.py`, `synthetic/intraday/sessions.py`, `synthetic/intraday/volume_profile.py`, `synthetic/prices.py`  
**Imported by** `core/tests/test_call_over_limit_and_market_orders.py`, `synthetic/intraday/__init__.py`, `synthetic/intraday/tests/test_bars.py`, `synthetic/persistence.py`, `synthetic/world.py`  

#### `synthetic/intraday/market_maker.py` {#mod-synthetic-intraday-market-maker-py}

Sophisticated Synthetic Market Maker — Era-aware market maker that quotes two-sided liquidity, manages inventory, tracks adverse selection, and handles auction obligations, modeled on FME's market-making rules and market-maker requirements.

**427 LOC** · module `synthetic.intraday.market_maker`  
**Classes** `MMQuoteSide`, `MarketMakerConfig`, `MMQuote`, `MMQuotePair`, `MMState`, `MMStatus`, `SyntheticMarketMaker`  
**Imports** `core/market_making/__init__.py`, `core/market_making/presence.py`, `core/regulatory/tick_sizes.py`, `core/regulatory/timeline.py`, `synthetic/intraday/sessions.py`, `synthetic/securities.py`  
**Imported by** `core/tests/test_presence_harness.py`, `synthetic/intraday/__init__.py`, `synthetic/intraday/tests/test_market_maker.py`, `synthetic/microstructure.py`, `synthetic/world.py`  

#### `synthetic/intraday/order_book.py` {#mod-synthetic-intraday-order-book-py}

Per-Bar Synthetic L2 Order Book — Generates a full Level-2 order-book snapshot per bar, aligned with `price_path` mids and `volume_profile` sizes.

**360 LOC** · module `synthetic.intraday.order_book`  
**Classes** `OrderBookConfig`, `BookLevel`, `L2Snapshot`, `L2BookStream`  
**Functions** `generate_l2_snapshots`  
**Imports** `core/regulatory/era_profile.py`, `core/regulatory/tick_sizes.py`, `infrastructure/exact_sum.py`, `synthetic/intraday/price_path.py`, `synthetic/intraday/sessions.py`, `synthetic/intraday/volume_profile.py`  
**Imported by** `synthetic/intraday/__init__.py`, `synthetic/intraday/tests/test_order_book.py`, `synthetic/microstructure.py`, `synthetic/world.py`  

#### `synthetic/intraday/price_path.py` {#mod-synthetic-intraday-price-path-py}

Per-Bar True-Price Simulation — Free-running stochastic intraday price path.

**446 LOC** · module `synthetic.intraday.price_path`  
**Classes** `PricePathConfig`, `PathBar`, `PricePath`  
**Functions** `simulate_intraday_path`  
**Imports** `core/regulatory/era_profile.py`, `core/regulatory/tick_sizes.py`, `core/regulatory/timeline.py`, `synthetic/intraday/sessions.py`, `synthetic/securities.py`  
**Imported by** 9 modules — `core/tests/` (1), `synthetic/` (1), `synthetic/intraday/` (3), `synthetic/intraday/tests/` (4). *(full list in the manifest)*  

#### `synthetic/intraday/sessions.py` {#mod-synthetic-intraday-sessions-py}

FME Trading-Day Session Schedule — Encodes the FME equities trading-day session structure.

**273 LOC** · module `synthetic.intraday.sessions`  
**Classes** `SessionPhase`, `SessionWindow`, `TradingDaySchedule`  
**Functions** `schedule_for_date`  
**Imports** `core/regulatory/era_profile.py`, `core/regulatory/timeline.py`, `core/regulatory/trading_sessions.py`  
**Imported by** 15 modules — `core/tests/` (1), `synthetic/` (2), `synthetic/intraday/` (6), `synthetic/intraday/tests/` (6). *(full list in the manifest)*  

#### `synthetic/intraday/volume_profile.py` {#mod-synthetic-intraday-volume-profile-py}

Intraday Volume Profile — Produces a per-bar volume profile across the trading day with the characteristic U-shape (heavy at open and close, light around midday) plus discrete auction concentrations at the open and close.

**315 LOC** · module `synthetic.intraday.volume_profile`  
**Classes** `VolumeProfileConfig`, `VolumeBar`, `VolumeProfile`  
**Functions** `make_volume_profile`  
**Imports** `infrastructure/exact_sum.py`, `synthetic/intraday/sessions.py`, `synthetic/securities.py`  
**Imported by** `core/tests/test_call_over_limit_and_market_orders.py`, `synthetic/intraday/__init__.py`, `synthetic/intraday/bars.py`, `synthetic/intraday/order_book.py`, `synthetic/intraday/tests/test_bars.py`, `synthetic/intraday/tests/test_order_book.py`, `synthetic/intraday/tests/test_volume_profile.py`, `synthetic/world.py`  

### `viz/` — 2 modules, 850 LOC

#### `viz/__init__.py` {#mod-viz-init-py}

FME Plots — Figures of what the package produces: a world's prices, a backtest's equity, a run's market health, the stylized-fact battery's curves, the dated rules and the cost of a trade through the eras.

**45 LOC** · module `viz`  
**Imports** `viz/plots.py`  
**Imported by** `viz/tests/test_plots.py`  

#### `viz/plots.py` {#mod-viz-plots-py}

Plots of a world, a run and the dated rules — Six functions draw what the package produces.

**805 LOC** · module `viz.plots`  
**Functions** `save_figure`, `plot_prices`, `plot_equity`, `plot_market_health`, `plot_stylized_facts`, `rule_steps`, `plot_rules`, `cost_steps`, `plot_trading_cost`  
**Imports** `core/regulatory/era_profile.py`, `core/regulatory/trading_sessions.py`, `frictions/fees.py`, `synthetic/stylized_facts.py`  
**Imported by** `frictions/tests/test_loaded_schedule_levies.py`, `viz/__init__.py`, `viz/tests/test_plots.py`

<!-- END GENERATED: compendium-live -->

## Appendix E --- Module compendium: tests {#appendix-e}

<!-- BEGIN GENERATED: compendium-tests -->

173 test modules, 34,608 lines, grouped by directory. Every entry is generated by AST extraction; the import edges are resolved from the syntax tree, not matched textually.

### `core/market_making/tests/` — 2 modules, 102 LOC

#### `core/market_making/tests/__init__.py` {#mod-core-market-making-tests-init-py}

**0 LOC** · module `core.market_making.tests`  

#### `core/market_making/tests/test_quote_core.py` {#mod-core-market-making-tests-test-quote-core-py}

Unit tests for the shared market-maker quote core.

**102 LOC** · module `core.market_making.tests.test_quote_core`  
**Functions** `test_fair_value_first_observation_initializes`, `test_fair_value_lowpass`, `test_fair_value_bad_smoothing_raises_once_initialized`, `test_toxic_window_not_full_is_false`, `test_toxic_one_sided_flow_is_true`, `test_toxic_balanced_flow_is_false`, `test_quote_symmetric_when_flat`, `test_long_inventory_skews_mid_down`, `test_side_suppression_at_inventory_limits`, `test_half_spread_floored_at_tick_and_capped`, `test_toxic_widens_half_spread`  
**Imports** `core/market_making/__init__.py`, `core/regulatory/tick_sizes.py`  

### `core/tests/` — 35 modules, 8,809 LOC

#### `core/tests/__init__.py` {#mod-core-tests-init-py}

Core tests package.

**1 LOC** · module `core.tests`  

#### `core/tests/test_auction_parking.py` {#mod-core-tests-test-auction-parking-py}

Opening-auction residual handling.

**273 LOC** · module `core.tests.test_auction_parking`  
**Classes** `TestUncrossedInterestBecomesTheOpeningBook`, `TestResidualIsParkedExactlyOnce`, `TestValidityReachesTheBook`, `TestRestingAccessor`, `TestPriceLevelIdIndex`  
**Imports** `core/__init__.py`, `core/boards/__init__.py`, `core/orderbook/__init__.py`, `core/simulator.py`  

#### `core/tests/test_calendar.py` {#mod-core-tests-test-calendar-py}

Tests for FME Holiday Calendar & Business Day Calculator.

**325 LOC** · module `core.tests.test_calendar`  
**Classes** `TestEasterDate`, `TestFrontierPublicHolidays`, `TestFMECalendar`, `TestHolidaysDidNotAlwaysExist`  
**Imports** `core/regulatory/calendar.py`  

#### `core/tests/test_call_over_limit_and_market_orders.py` {#mod-core-tests-test-call-over-limit-and-market-orders-py}

The call-over eras' daily limit, market orders after a session without trades,.

**232 LOC** · module `core.tests.test_call_over_limit_and_market_orders`  
**Classes** `TestTheCallOverErasLimit`, `TestNoMarketOrderAfterASessionWithoutTrades`, `TestTheCallOverDay`  
**Functions** `security`, `test_an_intraday_world_trades_the_daily_paths_days`, `test_an_intraday_worlds_close_takes_the_announcement_exemption`  
**Imports** 15 modules — `core/orderbook/` (2), `core/regulatory/` (5), `synthetic/` (4), `synthetic/intraday/` (4). *(full list in the manifest)*  

#### `core/tests/test_core_integration.py` {#mod-core-tests-test-core-integration-py}

Core Engine Integration Tests — Comprehensive test suite validating all core simulation components.

**672 LOC** · module `core.tests.test_core_integration`  
**Classes** `TestTimeline`, `TestBoardLots`, `TestTickSizes`, `TestPriceLimits`, `TestOrderBook`, `TestBoardSystem`, `TestSettlement`, `TestMarketMakers`, `TestFMESimulator`, `TestIntegrationScenarios`  
**Imports** `core/agents/__init__.py`, `core/boards/__init__.py`, `core/orderbook/__init__.py`, `core/regulatory/__init__.py`, `core/settlement/__init__.py`, `core/simulator.py`  

#### `core/tests/test_corporate_actions.py` {#mod-core-tests-test-corporate-actions-py}

Tests for Corporate Actions (dividends, splits, bonus, rights, buybacks).

**226 LOC** · module `core.tests.test_corporate_actions`  
**Classes** `TestCashDividend`, `TestStockSplit`, `TestBonusIssue`, `TestRightsIssue`, `TestBuybackProgram`  
**Imports** `core/corporate_actions/base.py`, `core/corporate_actions/buybacks.py`, `core/corporate_actions/dividends.py`, `core/corporate_actions/rights.py`, `core/corporate_actions/splits.py`  

#### `core/tests/test_dated_rules.py` {#mod-core-tests-test-dated-rules-py}

Rules that change on their own dates, inside eras.

**139 LOC** · module `core.tests.test_dated_rules`  
**Classes** `TestDividendWithholding`, `TestTickTables`, `TestSessionHours`  
**Imports** `core/regulatory/era_profile.py`, `core/regulatory/tick_sizes.py`, `core/regulatory/trading_sessions.py`, `frictions/bid_ask_spread.py`  

#### `core/tests/test_era_matching.py` {#mod-core-tests-test-era-matching-py}

Tests for era-aware order-book matching in the live `core.Simulator` and the.

**123 LOC** · module `core.tests.test_era_matching`  
**Classes** `TestSimulatorEraMatching`, `TestRunCallOver`, `TestEraSessionReporting`  
**Imports** `core/orderbook/__init__.py`, `core/regulatory/__init__.py`, `core/regulatory/trading_sessions.py`, `core/simulator.py`  

#### `core/tests/test_era_profile.py` {#mod-core-tests-test-era-profile-py}

Tests for the EraProfile registry and the 10-era timeline model.

**197 LOC** · module `core.tests.test_era_profile`  
**Classes** `TestEraBoundaries`, `TestMatchingModes`, `TestSettlementCycles`, `TestPreStatutoryFees`, `TestOrderBookEraSettlement`, `TestEraFrictions`  
**Imports** `core/regulatory/__init__.py`, `core/simulator.py`, `frictions/fees.py`  

#### `core/tests/test_era_profile_consistency.py` {#mod-core-tests-test-era-profile-consistency-py}

Structural invariants of the era table.

**122 LOC** · module `core.tests.test_era_profile_consistency`  
**Classes** `TestFrictionsImproveOverTime`, `TestTheTableTilesTheTimeline`  
**Functions** `eras`, `test_era_ids_name_the_years_of_their_ranges`  
**Imports** `core/regulatory/era_profile.py`  

#### `core/tests/test_exchange_path_prework.py` {#mod-core-tests-test-exchange-path-prework-py}

Order-book exchange path: behaviors only a live order-book path shows.

**901 LOC** · module `core.tests.test_exchange_path_prework`  
**Classes** `TestBlockTradeRouting`, `TestAmendmentPreservesTheOrder`, `TestMissingReferencePriceFailsClosed`, `TestObligationIdentity`, `TestAgeGtcOrders`, `TestBuyInNeedsSellers`, `TestGtdIsSubmittable`, `TestMarketOrdersCannotCarryALimit`, `TestTheExchangePathIsReproducible`  
**Functions** `sim`, `book`, `test_the_daily_loop_does_not_import_the_exchange_path`  
**Imports** `core/boards/__init__.py`, `core/orderbook/book.py`, `core/orderbook/order.py`, `core/regulatory/__init__.py`, `core/regulatory/board_lots.py`, `core/settlement/buyin.py`, `core/settlement/obligation.py`, `core/simulator.py`  

#### `core/tests/test_exchange_session.py` {#mod-core-tests-test-exchange-session-py}

The order-book exchange path, driven end to end.

**487 LOC** · module `core.tests.test_exchange_session`  
**Classes** `TestTheSessionActuallyTrades`, `TestBilateralCounterparties`, `TestTradeCollectionCoversEveryPath`, `TestQuotePresence`, `TestDeterminism`, `TestSettlementAndCloses`, `TestOtcDealerCaveats`, `TestBlockTradeReference`  
**Functions** `test_the_daily_loop_is_untouched_by_this_module`, `test_the_report_totals_and_serializes_its_session`  
**Imports** `core/boards/__init__.py`, `core/exchange_session.py`, `core/orderbook/order.py`, `core/regulatory/__init__.py`, `core/simulator.py`  

#### `core/tests/test_fee_breakdown.py` {#mod-core-tests-test-fee-breakdown-py}

FeeBreakdown, and the fee and levy calculations that return one.

**123 LOC** · module `core.tests.test_fee_breakdown`  
**Classes** `TestFeeBreakdown`, `TestSLBFees`  
**Functions** `test_total_execution_cost_adds_impact_and_transaction_cost`, `test_transaction_cost_raises_for_a_date_the_schedule_does_not_cover`, `test_the_correction_window_is_the_quarter_hour_after_the_close`, `test_repr_shows_the_parts_the_total_and_the_labels`  
**Imports** `core/fee_breakdown.py`, `core/regulatory/trading_sessions.py`, `core/slb/__init__.py`, `core/slb/fees.py`, `frictions/market_impact.py`  

#### `core/tests/test_formal_mm_lifecycle.py` {#mod-core-tests-test-formal-mm-lifecycle-py}

Formal market-maker lifecycle and the quote-compliance boundary.

**253 LOC** · module `core.tests.test_formal_mm_lifecycle`  
**Classes** `TestRegistrySurvivesDayStart`, `TestSpreadBoundaryIsNotDecidedByFloatError`, `TestClockInvariant`, `TestPresenceNowMeasurable`  
**Imports** `core/__init__.py`, `core/agents/formal.py`, `core/orderbook/__init__.py`, `core/simulator.py`  

#### `core/tests/test_index_halt_wiring.py` {#mod-core-tests-test-index-halt-wiring-py}

The order-book path's market-wide halt: an INDEX-20 fall of more than 5 %.

**139 LOC** · module `core.tests.test_index_halt_wiring`  
**Functions** `test_a_fall_beyond_five_percent_halts_for_thirty_minutes`, `test_the_halt_fires_once_per_session`, `test_the_next_session_can_halt_again`, `test_without_an_index_engine_nothing_halts`, `test_a_gap_down_open_halts_against_the_previous_close`, `test_continuous_trading_measures_the_fall_from_the_open`, `test_a_fall_from_a_strong_open_halts`  
**Imports** `core/indices/engine.py`, `core/orderbook/order.py`, `core/simulator.py`  

#### `core/tests/test_index_maintenance.py` {#mod-core-tests-test-index-maintenance-py}

Index maintenance (core/indices/maintenance.py): rankings, reviews,.

**205 LOC** · module `core.tests.test_index_maintenance`  
**Classes** `_Sec`, `TestRankings`, `TestSessions`  
**Functions** `test_no_index_holds_a_delisted_security_in_a_run`, `test_a_special_dividend_is_adjusted_and_an_ordinary_one_is_not`  
**Imports** `core/corporate_actions/base.py`, `core/corporate_actions/dividends.py`, `core/corporate_actions/splits.py`, `core/indices/engine.py`, `core/indices/maintenance.py`, `simulation/scenario.py`  

#### `core/tests/test_indices.py` {#mod-core-tests-test-indices-py}

Tests for Index Engine, INDEX-20, ASI, INDEX-25, INDEX-10.

**154 LOC** · module `core.tests.test_indices`  
**Classes** `TestIndex20`, `TestNASIIndex`, `TestIndexEngine`  
**Functions** `prices`, `shares`, `free_floats`  
**Imports** `core/indices/all_share.py`, `core/indices/engine.py`, `core/indices/index10.py`, `core/indices/index20.py`, `core/indices/index25.py`  

#### `core/tests/test_listing_segment.py` {#mod-core-tests-test-listing-segment-py}

Tests for FME Listing Segments.

**112 LOC** · module `core.tests.test_listing_segment`  
**Classes** `TestListingSegment`, `TestSecurityListing`  
**Imports** `core/regulatory/listing_segment.py`  

#### `core/tests/test_market_maker_fills.py` {#mod-core-tests-test-market-maker-fills-py}

A registered market maker's fills move its inventory and realized profit.

**85 LOC** · module `core.tests.test_market_maker_fills`  
**Functions** `test_average_cost_realized_profit_by_hand`, `test_a_formal_makers_fills_show_in_the_market_state`, `test_a_broker_driven_makers_fills_show_in_the_market_state`, `test_a_trade_between_two_others_books_nothing_for_the_maker`  
**Imports** `core/agents/broker_driven.py`, `core/agents/formal.py`, `core/simulator.py`  

#### `core/tests/test_matching_modes.py` {#mod-core-tests-test-matching-modes-py}

Tests for the pre-electronic matching primitives:.

**118 LOC** · module `core.tests.test_matching_modes`  
**Classes** `TestCallOver`, `TestDealerMarket`  
**Imports** `core/orderbook/call_over.py`, `core/orderbook/dealer_market.py`, `core/regulatory/__init__.py`  

#### `core/tests/test_microstructure_hardening.py` {#mod-core-tests-test-microstructure-hardening-py}

Microstructure hardening invariants — Locks in the order-entry safeguards: market-halt rejection (added), plus self-trade prevention and MARKET-order balance expiry (already present in the matching engine — verified here so they cannot silently regress).

**129 LOC** · module `core.tests.test_microstructure_hardening`  
**Functions** `test_orders_rejected_during_market_halt`, `test_a_security_halt_blocks_entry_for_the_session`, `test_a_halt_purges_pending_orders_and_the_next_session_has_no_limit`, `test_self_trade_prevented_same_trader`, `test_different_traders_do_trade`, `test_market_order_balance_expires_no_resting_order`, `test_an_announcement_or_ex_date_session_trades_without_the_limit`, `test_a_security_untraded_for_over_three_months_trades_without_the_limit`  
**Imports** `core/orderbook/order.py`, `core/regulatory/price_limits.py`, `core/simulator.py`  

#### `core/tests/test_order_enum_coercion.py` {#mod-core-tests-test-order-enum-coercion-py}

Enum-typed order fields are normalized on construction.

**196 LOC** · module `core.tests.test_order_enum_coercion`  
**Classes** `TestConstructionNormalizesEveryEnumField`, `TestSimulatorCoercesValidity`, `TestStringAndEnumBehaveIdentically`, `TestAuctionGuardIsDefenseInDepth`, `TestGuardCannotBeSilentlyDisarmed`  
**Imports** `core/__init__.py`, `core/boards/__init__.py`, `core/orderbook/__init__.py`, `core/orderbook/matching.py`, `core/orderbook/order.py`, `core/simulator.py`  

#### `core/tests/test_order_validity_contract.py` {#mod-core-tests-test-order-validity-contract-py}

Every order validity means what it says.

**264 LOC** · module `core.tests.test_order_validity_contract`  
**Classes** `TestDayOrdersDoNotOutliveTheirDay`, `TestExecuteOrDieNeverRests`, `TestHorizonsLandOnTradingDays`, `TestGtcHorizonIsThirtyCalendarDays`, `TestLongerHorizonsSurviveTheDayEnd`  
**Imports** `core/boards/__init__.py`, `core/regulatory/trading_sessions.py`, `core/simulator.py`  

#### `core/tests/test_orderbook_depth.py` {#mod-core-tests-test-orderbook-depth-py}

Order-book depth and the liquidity checks that read a level's totals.

**146 LOC** · module `core.tests.test_orderbook_depth`  
**Functions** `test_depth_follows_a_partial_fill`, `test_fill_or_kill_does_not_partly_fill_after_a_partial_fill`, `test_depth_shows_an_icebergs_slice_not_its_hidden_part`, `test_the_hidden_part_still_counts_for_fill_or_kill`, `test_mito_is_market_if_touched`, `test_mfmo_fills_its_minimum_and_the_remainder_expires`, `test_an_mfmo_without_its_minimum_available_does_not_trade`, `test_mflo_rests_its_remainder_as_a_limit_order`  
**Imports** `core/boards/__init__.py`, `core/orderbook/order.py`, `core/simulator.py`  

#### `core/tests/test_presence_harness.py` {#mod-core-tests-test-presence-harness-py}

Quote-presence measurement: shared core, session driver, harness.

**509 LOC** · module `core.tests.test_presence_harness`  
**Classes** `TestPresenceAccumulator`, `TestBothModelsShareTheCore`, `_FakeSim`, `_Maker`, `TestPresenceArithmetic`, `TestPhaseGate`, `TestGranularityIndependence`, `TestSpreadViolations`, `TestReportAndPersistence`, `_CountingAgent`, `TestIntradaySession`, `TestAgainstRealSimulator`, `TestPhaseBoundaryAttribution`, `TestUnknownPriceIsNotEvidence`  
**Functions** `test_tick_accrues_the_same_exposure_as_the_session_hooks`  
**Imports** `core/agents/formal.py`, `core/agents/presence_harness.py`, `core/boards/manager.py`, `core/intraday_session.py`, `core/market_making/presence.py`, `core/regulatory/trading_sessions.py`, `core/simulator.py`, `synthetic/intraday/market_maker.py`  

#### `core/tests/test_reference_price.py` {#mod-core-tests-test-reference-price-py}

Tests for FME Reference Price & VWAP Calculation.

**234 LOC** · module `core.tests.test_reference_price`  
**Classes** `TestTradeSummary`, `TestTradeRecording`, `TestVWAP`, `TestReferencePriceRules`, `TestNewlyListed`, `TestETFReference`, `TestDayTransition`, `TestClosingPrice`  
**Functions** `engine`  
**Imports** `core/regulatory/reference_price.py`  

#### `core/tests/test_reference_price_wiring.py` {#mod-core-tests-test-reference-price-wiring-py}

The FME reference-price engine, driven by `Simulator`.

**313 LOC** · module `core.tests.test_reference_price_wiring`  
**Classes** `TestVwapReplacesTheLastTradeClose`, `TestOddLotsAreNotCounted`, `TestStatutoryExceptionsApplyEndToEnd`, `TestSessionBoundaries`, `TestEraCoverage`, `TestDefaultIsUnchanged`  
**Imports** `core/orderbook/book.py`, `core/orderbook/order.py`, `core/regulatory/board_lots.py`, `core/regulatory/reference_price.py`, `core/regulatory/tick_sizes.py`, `core/simulator.py`  

#### `core/tests/test_regulatory_validation.py` {#mod-core-tests-test-regulatory-validation-py}

Unit Tests for FME Regulatory Validation Components — Tests for: - TickSizeRules: the tick grid by price band - BoardLotRules: board routing by order size and era - PriceLimitRules: the daily price bands by board.

**252 LOC** · module `core.tests.test_regulatory_validation`  
**Classes** `TestTickSizeRules`, `TestBoardLotRules`, `TestPriceLimitRules`  
**Imports** `core/regulatory/board_lots.py`, `core/regulatory/price_limits.py`, `core/regulatory/tick_sizes.py`, `core/regulatory/timeline.py`  

#### `core/tests/test_scenarios.py` {#mod-core-tests-test-scenarios-py}

Behavioral Scenario Tests — End-to-end scenarios verifying that FME market components interact correctly under realistic conditions.

**438 LOC** · module `core.tests.test_scenarios`  
**Classes** `TestCircuitBreakerScenarios`, `TestShortSellingScenarios`, `TestCorporateActionScenarios`, `TestBoardRoutingScenarios`, `TestComplianceScenarios`, `TestOrderBookScenarios`  
**Imports** 10 modules — `core/compliance/` (1), `core/corporate_actions/` (3), `core/orderbook/` (2), `core/regulatory/` (3), `core/slb/` (1). *(full list in the manifest)*  

#### `core/tests/test_securities_registry.py` {#mod-core-tests-test-securities-registry-py}

Tests for Securities Registry.

**232 LOC** · module `core.tests.test_securities_registry`  
**Classes** `TestRegistryLoading`, `TestLookup`, `TestCollections`, `TestIndexConstituents`, `TestReferencePrices`, `TestShippedSecuritiesFile`  
**Functions** `registry_yaml`, `registry`  
**Imports** `core/data/securities_registry.py`, `core/indices/index20.py`, `core/indices/index25.py`, `core/regulatory/listing_segment.py`, `synthetic/securities.py`  

#### `core/tests/test_settlement_risk_integration.py` {#mod-core-tests-test-settlement-risk-integration-py}

Settlement / counterparty risk on the core order-book Simulator path.

**90 LOC** · module `core.tests.test_settlement_risk_integration`  
**Functions** `test_forced_delivery_failure_triggers_buyin_and_signal`, `test_default_rate_settles_cleanly`, `test_settlement_is_deterministic`, `test_without_a_risk_engine_both_legs_deliver_and_settle`, `test_monitor_emits_counterparty_signal_on_large_trade`, `test_off_mode_settlement_is_noop`  
**Imports** `core/simulator.py`, `risk/__init__.py`  

#### `core/tests/test_slb_market.py` {#mod-core-tests-test-slb-market-py}

SLBMarket short-selling orchestration tests.

**199 LOC** · module `core.tests.test_slb_market`  
**Functions** `test_open_short_borrows_and_locks_collateral`, `test_gating_archetype_era_eligibility_suspension`, `test_min_quantity_and_participant_cap`, `test_the_cap_is_per_participant`, `test_short_selling_starts_on_29_december_2017`, `test_finite_supply_borrow_can_fail`, `test_a_short_borrow_after_the_supply_check_raises`, `test_an_account_refusal_after_the_borrow_raises`, `test_daily_accrual_borrow_fee_and_mtm_release`, `test_margin_call_on_insufficient_cash`, `test_cover_releases_collateral_and_reconciles`, `test_research_toggle_relaxes_kb`, `test_snapshot_restore_roundtrip`, `test_locate_answers_for_the_rules_and_todays_supply`, `test_can_open_short_names_each_cause`, `test_a_refused_short_leaves_no_loan_behind`  
**Imports** `core/slb/market.py`, `participants/substrate/account.py`  

#### `core/tests/test_slb_wiring.py` {#mod-core-tests-test-slb-wiring-py}

`slb_market`, wired into the daily loop.

**254 LOC** · module `core.tests.test_slb_wiring`  
**Functions** `test_default_run_has_no_slb_market`, `test_opt_in_sources_eligibility_and_issuance_from_the_world`, `test_enabling_slb_actually_unlocks_shorting`, `test_the_matching_engine_never_reads_the_wall_clock`, `test_loan_dates_come_from_the_simulated_calendar`, `test_lender_top_up_ids_follow_the_ticker_order`, `test_a_loan_dated_with_a_non_date_raises`, `test_two_runs_with_one_seed_issue_the_same_lending_ids`, `test_a_sub_minimum_cover_does_not_conjure_inventory`, `test_a_full_size_cover_does_return_inventory`, `test_a_disclosure_check_without_issuance_data_is_counted`, `test_aggregate_short_pct_distinguishes_zero_from_unknown`, `test_a_short_is_still_refused_without_issuance_data`  
**Imports** `core/slb/core.py`, `core/slb/market.py`, `core/slb/matching.py`, `core/slb/short_selling.py`, `participants/substrate/account.py`, `simulation/scenario.py`  

#### `core/tests/test_stop_activation.py` {#mod-core-tests-test-stop-activation-py}

Opt-in stop-order self-activation in the MatchingEngine.

**165 LOC** · module `core.tests.test_stop_activation`  
**Classes** `TestLegacyDefault`, `TestAutoActivation`, `TestStopValidity`  
**Imports** `core/orderbook/matching.py`, `core/orderbook/order.py`, `core/regulatory/engine.py`  

#### `core/tests/validate_regulatory_accuracy.py` {#mod-core-tests-validate-regulatory-accuracy-py}

FME Core Engine Regulatory Validation — Checks the core engine's regulatory rules for internal consistency against the rulebook they are declared in, era by era.

**501 LOC** · module `core.tests.validate_regulatory_accuracy`  
**Classes** `RegulatoryValidator`  
**Functions** `main`  
**Imports** `core/__init__.py`, `core/regulatory/__init__.py`  

### `frictions/tests/` — 4 modules, 630 LOC

#### `frictions/tests/__init__.py` {#mod-frictions-tests-init-py}

Tests for frontier_market.frictions — fees, spreads, market impact.

**1 LOC** · module `frictions.tests`  

#### `frictions/tests/test_fee_engine_wiring.py` {#mod-frictions-tests-test-fee-engine-wiring-py}

`fee_engine_factory`, the era-correct fee engine every run charges through.

**313 LOC** · module `frictions.tests.test_fee_engine_wiring`  
**Functions** `archetypes`, `test_every_run_charges_through_a_fee_engine`, `test_a_custom_factory_replaces_the_era_engine`, `test_archetypes_do_not_collapse_to_one_fee`, `test_a_cheaper_archetype_pays_less_than_a_dearer_one`, `test_multiplier_is_the_configured_rate_over_the_reference_cap`, `test_each_archetype_pays_the_same_share_of_each_cap`, `test_the_documented_50000_buy`, `test_era_specific_statutory_lines_appear`, `test_modern_era_has_neither_stamp_duty_nor_physical_settlement`, `test_brokerage_is_degressive_across_the_sourced_threshold`, `test_minimum_commission_defaults_to_no_change`, `test_minimum_commission_floors_brokerage_not_the_statutory_lines`, `test_total_stays_authoritative_under_the_floor`, `test_the_odd_lot_schedule_is_non_monotonic_and_that_is_faithful`, `test_a_board_lot_trade_pays_the_percentage_at_any_value`, `test_the_odd_lot_commission_follows_the_era`, `test_an_odd_lot_above_the_threshold_pays_the_odd_lot_rate`  
**Imports** `core/fee_breakdown.py`, `frictions/fees.py`, `participants/registry.py`, `simulation/loop.py`, `simulation/scenario.py`  

#### `frictions/tests/test_loaded_schedule_levies.py` {#mod-frictions-tests-test-loaded-schedule-levies-py}

Every levy in a fee schedule is priced, under its own name.

**164 LOC** · module `frictions.tests.test_loaded_schedule_levies`  
**Functions** `load_schedule`, `test_a_levy_outside_the_six_names_is_priced`, `test_the_known_case_moves_by_exactly_the_new_levy`, `test_a_trades_levies_equal_the_schedules_on_every_shipped_date`, `test_a_renamed_levy_keeps_its_amount`, `test_a_levy_under_its_line_name_is_the_same_levy`, `test_a_malformed_levy_is_refused`, `test_the_cost_plot_counts_a_loaded_levy_among_the_levies`  
**Imports** `engine/__init__.py`, `engine/loader.py`, `frictions/fees.py`, `viz/plots.py`  

#### `frictions/tests/test_market_impact_law.py` {#mod-frictions-tests-test-market-impact-law-py}

The square-root impact law: form, sourcing, and one reachable cap.

**152 LOC** · module `frictions.tests.test_market_impact_law`  
**Classes** `TestTheLawHasTheRightForm`, `TestCalibrationAnchors`, `TestTheModelNoLongerCapsItself`, `TestExecutionStyleAdjustmentsSurvive`  
**Functions** `model`  
**Imports** `frictions/market_impact.py`, `synthetic/calibration.py`  

### `infrastructure/tests/` — 5 modules, 503 LOC

#### `infrastructure/tests/__init__.py` {#mod-infrastructure-tests-init-py}

**0 LOC** · module `infrastructure.tests`  

#### `infrastructure/tests/test_event_types_are_recorded.py` {#mod-infrastructure-tests-test-event-types-are-recorded-py}

Every `EventType` member is one the simulation records.

**47 LOC** · module `infrastructure.tests.test_event_types_are_recorded`  
**Functions** `test_every_event_type_is_recorded_by_live_code`  
**Imports** `infrastructure/event_store.py`  

#### `infrastructure/tests/test_exact_sum.py` {#mod-infrastructure-tests-test-exact-sum-py}

`infrastructure.exact_sum`: exactly rounded float sums, version-independent.

**49 LOC** · module `infrastructure.tests.test_exact_sum`  
**Functions** `test_a_float_sum_is_exactly_rounded`, `test_a_generator_is_accepted`, `test_ints_mixed_with_floats_are_summed_exactly`, `test_non_float_sums_keep_the_built_in_result`, `test_numpy_scalars_keep_the_built_in_result`  
**Imports** `infrastructure/exact_sum.py`  

#### `infrastructure/tests/test_infrastructure.py` {#mod-infrastructure-tests-test-infrastructure-py}

Unit tests for `frontier_market.infrastructure`: EventStore.

**133 LOC** · module `infrastructure.tests.test_infrastructure`  
**Classes** `TestEventStore`  
**Functions** `test_a_correlation_id_with_no_events_matches_none`, `test_replace_correlated_touches_only_the_run_it_replaces`, `test_replace_correlated_resets_the_counter_of_a_store_holding_one_run`, `test_replace_correlated_refuses_another_runs_events_or_a_shared_number`  
**Imports** `infrastructure/event_store.py`  

#### `infrastructure/tests/test_settlement_risk.py` {#mod-infrastructure-tests-test-settlement-risk-py}

Tests for common.infrastructure.settlement_risk.

**274 LOC** · module `infrastructure.tests.test_settlement_risk`  
**Classes** `TestCreditRating`, `TestCounterpartyRisk`, `TestDeliveryFailureModel`, `TestSettlementRiskModel`  
**Imports** `infrastructure/settlement_risk.py`  

### `participants/kits/buyback_issuer/tests/` — 2 modules, 112 LOC

#### `participants/kits/buyback_issuer/tests/__init__.py` {#mod-participants-kits-buyback-issuer-tests-init-py}

**0 LOC** · module `participants.kits.buyback_issuer.tests`  

#### `participants/kits/buyback_issuer/tests/test_buyback_issuer_kit.py` {#mod-participants-kits-buyback-issuer-tests-test-buyback-issuer-kit-py}

Unit tests for the BuybackIssuerKit behavior.

**112 LOC** · module `participants.kits.buyback_issuer.tests.test_buyback_issuer_kit`  
**Functions** `test_inert_without_program`, `test_emits_capped_marketable_buy_in_window`, `test_no_buy_in_blackout`, `test_no_buy_outside_window`, `test_no_buy_without_date`, `test_respects_treasury_cap`, `test_affordability_limits_quantity`, `test_deterministic`  
**Imports** `core/corporate_actions/__init__.py`, `participants/behaviors/base.py`, `participants/kits/buyback_issuer/kit.py`, `participants/registry.py`, `participants/substrate/account.py`, `participants/substrate/portfolio.py`  

### `participants/kits/market_maker/tests/` — 2 modules, 198 LOC

#### `participants/kits/market_maker/tests/__init__.py` {#mod-participants-kits-market-maker-tests-init-py}

**0 LOC** · module `participants.kits.market_maker.tests`  

#### `participants/kits/market_maker/tests/test_market_maker_kit.py` {#mod-participants-kits-market-maker-tests-test-market-maker-kit-py}

MarketMakerKit tests.

**198 LOC** · module `participants.kits.market_maker.tests.test_market_maker_kit`  
**Classes** `_Era`, `TestSpreadActuallyTracksVolatility`  
**Functions** `test_market_maker_archetype_uses_kit`, `test_kit_is_per_participant_instance`, `test_two_sided_quotes_with_settled_inventory`, `test_severe_stress_withdraws_the_bid`, `test_decide_is_deterministic`, `test_two_sided_from_t0_without_inventory`, `test_era_self_gating_withdraws_without_formal_mm`, `test_capital_floor_withdraws`, `test_long_inventory_skews_quotes_down`, `test_config_is_overridable`  
**Imports** `core/market_making/__init__.py`, `core/regulatory/tick_sizes.py`, `participants/behaviors/__init__.py`, `participants/kits/market_maker/__init__.py`, `participants/kits/market_maker/kit.py`, `participants/registry.py`  

### `participants/tests/` — 21 modules, 3,309 LOC

#### `participants/tests/__init__.py` {#mod-participants-tests-init-py}

Tests for frontier_market.participants — substrate, archetypes, behaviors, registry.

**1 LOC** · module `participants.tests`  

#### `participants/tests/test_account.py` {#mod-participants-tests-test-account-py}

Unit tests for the Account ledger (cash, T+3 settlement, cost basis, PnL).

**289 LOC** · module `participants.tests.test_account`  
**Functions** `test_buy_reduces_cash_and_adds_unsettled_holdings`, `test_insufficient_cash_buy_rejected`, `test_settlement_makes_shares_sellable`, `test_cannot_sell_unsettled_shares`, `test_roundtrip_pnl_reconciles_with_equity`, `test_unrealized_pnl_and_market_value`, `test_snapshot_roundtrips_keys`, `test_short_open_records_negative_position_and_collateral`, `test_short_roundtrip_pnl_reconciles_with_equity`, `test_unrealized_pnl_sign_for_short`, `test_buy_flips_short_to_long`, `test_short_open_rejected_when_collateral_unaffordable`, `test_borrow_fee_reduces_cash_and_realized`, `test_collateral_in_snapshot_roundtrip`, `test_locked_proceeds_are_equity_but_not_free_cash`, `test_locked_proceeds_release_without_changing_equity`, `test_pending_cash_lists_what_is_due_and_is_a_copy`, `test_hold_leaves_free_balances_and_keeps_equity`, `test_hold_refuses_what_is_not_free`, `test_release_cannot_create_cash_or_shares`, `test_holds_survive_a_snapshot`, `test_split_rescales_free_shares_and_keeps_held_ones`, `test_consolidation_caps_held_shares_at_settled`, `test_held_cash_earns_deposit_interest`, `test_a_dividend_is_paid_on_its_payment_date`  
**Imports** `participants/substrate/account.py`  

#### `participants/tests/test_account_fx.py` {#mod-participants-tests-test-account-fx-py}

Account home-currency (full currency cash accounting) tests.

**96 LOC** · module `participants.tests.test_account_fx`  
**Functions** `test_domestic_account_is_identity`, `test_funding_charges_entry_spread_and_sets_reference`, `test_depreciation_hits_home_value_via_translation`, `test_repatriation_books_realized_fx_pnl`, `test_funding_round_trip_at_flat_rate_only_loses_spreads`, `test_snapshot_round_trip_preserves_home_layer`  
**Imports** `participants/substrate/account.py`  

#### `participants/tests/test_adaptive.py` {#mod-participants-tests-test-adaptive-py}

Unit tests for the adaptive post-vs-take behavior.

**116 LOC** · module `participants.tests.test_adaptive`  
**Classes** `TestPostProb`, `TestDecide`, `TestPassthroughAndTick`  
**Imports** `core/orderbook/order.py`, `frictions/bid_ask_spread.py`, `frictions/maker_taker.py`, `participants/behaviors/adaptive.py`, `participants/behaviors/base.py`, `participants/registry.py`  

#### `participants/tests/test_archetype_economics.py` {#mod-participants-tests-test-archetype-economics-py}

Can each archetype's configuration survive its own fee tier?.

**351 LOC** · module `participants.tests.test_archetype_economics`  
**Classes** `TestConfiguredTurnoverIsAffordable`, `TestTheCalibratedArchetypes`, `TestTheMinimumEconomicTicket`, `TestTheTicketRuleIsMonotoneInFees`, `TestTheFloorUnderTheLiquidityCap`  
**Functions** `registry`, `archetypes`  
**Imports** `core/regulatory/era_profile.py`, `participants/behaviors/base.py`, `participants/registry.py`  

#### `participants/tests/test_behavior_registry.py` {#mod-participants-tests-test-behavior-registry-py}

Tests for the behavior/strategy registry (behaviors/registry.py).

**245 LOC** · module `participants.tests.test_behavior_registry`  
**Classes** `TestRegistration`, `TestParamMomentum`, `TestSpecs`, `TestImportStrategyModule`, `TestParticipantWiring`  
**Functions** `registry`, `clean_registrations`  
**Imports** `participants/behaviors/__init__.py`, `participants/behaviors/param_momentum.py`, `participants/participant.py`, `participants/registry.py`  

#### `participants/tests/test_behavior_state_contract.py` {#mod-participants-tests-test-behavior-state-contract-py}

The behavior statelessness contract, enforced rather than described.

**143 LOC** · module `participants.tests.test_behavior_state_contract`  
**Functions** `test_shared_singletons_do_not_mutate_themselves_during_a_run`, `test_get_behavior_returns_the_same_object_for_stateless_styles`, `test_stateful_behaviors_expose_both_snapshot_halves`, `test_stateful_behaviors_get_a_fresh_instance_per_participant`, `test_registered_but_archetype_less_behaviors_are_exactly_the_known_two`  
**Imports** `participants/behaviors/__init__.py`, `participants/behaviors/registry.py`, `participants/registry.py`, `simulation/scenario.py`  

#### `participants/tests/test_behaviors.py` {#mod-participants-tests-test-behaviors-py}

Tests that each bespoke behavior emits sensible, distinct order intents.

**142 LOC** · module `participants.tests.test_behaviors`  
**Functions** `registry`, `test_all_intents_valid`, `test_momentum_buys_in_uptrend`, `test_momentum_idle_in_downtrend`, `test_market_maker_quotes_two_sided`, `test_buy_hold_holds_after_invested`, `test_index_tracking_builds_basket`, `test_fund_manager_default_capital_passes_approval_gate`, `test_passive_investor_deploys_at_default_capital`, `test_balanced_needs_64_bars_for_63_day_trend`, `test_no_archetype_silently_inert_at_default_capital`  
**Imports** `core/orderbook/order.py`, `participants/behaviors/__init__.py`, `participants/registry.py`, `participants/substrate/portfolio.py`  

#### `participants/tests/test_constraints.py` {#mod-participants-tests-test-constraints-py}

Unit tests for ConstraintSet pre-trade checks.

**194 LOC** · module `participants.tests.test_constraints`  
**Functions** `test_position_limit_rejects_oversized_buy`, `test_short_sell_gate`, `test_approval_threshold`, `test_sector_limit`, `test_tier_exposure_limit`, `test_open_buys_count_toward_the_position_limit`, `test_open_sells_count_toward_a_short_position_limit`, `test_open_buys_count_toward_sector_and_tier_limits`, `test_can_short_false_overrides_the_archetype`, `test_sell_gate_counts_only_free_settled_shares`, `test_gross_counts_both_legs_whichever_is_traded`, `test_a_market_neutral_book_nets_its_legs`, `test_open_short_sells_in_other_names_count`, `test_tier_totals_follow_the_same_rule`  
**Imports** `core/orderbook/order.py`, `participants/substrate/account.py`, `participants/substrate/constraints.py`, `participants/substrate/order_intent.py`  

#### `participants/tests/test_daily_loss_limit.py` {#mod-participants-tests-test-daily-loss-limit-py}

`max_daily_loss_pct` must measure a price move.

**136 LOC** · module `participants.tests.test_daily_loss_limit`  
**Functions** `test_a_price_drop_alone_trips_the_daily_loss_limit`, `test_marking_start_of_day_at_todays_close_sees_nothing`, `test_a_gain_never_breaches`, `test_the_loop_marks_start_of_day_against_the_previous_bar`, `test_first_bar_has_no_previous_close_and_the_limit_is_inert`, `test_marks_carry_forward_for_a_name_that_did_not_print`  
**Imports** `participants/substrate/account.py`, `participants/substrate/lifecycle.py`, `simulation/scenario.py`  

#### `participants/tests/test_era_gating.py` {#mod-participants-tests-test-era-gating-py}

Tests for era-gated participant eligibility (ParticipantRegistry).

**77 LOC** · module `participants.tests.test_era_gating`  
**Classes** `TestEraGating`  
**Imports** `core/regulatory/__init__.py`, `participants/registry.py`  

#### `participants/tests/test_event_risk.py` {#mod-participants-tests-test-event-risk-py}

Consumers of the news and calendar feeds.

**322 LOC** · module `participants.tests.test_event_risk`  
**Classes** `TestEventSeverityScopeMapping`, `TestCalendarContribution`, `TestSeverityMemo`, `TestShapeOrderDamper`, `TestConsumersAreDefensiveOnly`, `TestMarketMakerWidensOnInformation`  
**Functions** `registry`  
**Imports** `core/regulatory/era_profile.py`, `participants/behaviors/base.py`, `participants/kits/market_maker/kit.py`, `participants/participant.py`, `participants/registry.py`, `synthetic/news.py`  

#### `participants/tests/test_heterogeneity.py` {#mod-participants-tests-test-heterogeneity-py}

Background-participant heterogeneity.

**71 LOC** · module `participants.tests.test_heterogeneity`  
**Functions** `test_personality_is_deterministic_per_id`, `test_same_archetype_participants_are_diverse`, `test_risk_tolerance_orders_size`, `test_cadence_warms_up_until_invested_then_gates`, `test_archetype_params_are_actually_used`, `test_real_roster_personalities_resolve`  
**Imports** `participants/behaviors/base.py`, `participants/registry.py`  

#### `participants/tests/test_index_tracking_fidelity.py` {#mod-participants-tests-test-index-tracking-fidelity-py}

A tracker must track.

**182 LOC** · module `participants.tests.test_index_tracking_fidelity`  
**Classes** `TestTheBandHasBothLegs`, `TestEntryIsNotThrottled`, `TestTerminalTrackingError`  
**Imports** `participants/behaviors/index_tracking.py`, `simulation/scenario.py`  

#### `participants/tests/test_market_neutral_long_short.py` {#mod-participants-tests-test-market-neutral-long-short-py}

Market-neutral long/short behavior tests.

**76 LOC** · module `participants.tests.test_market_neutral_long_short`  
**Functions** `registry`, `test_builds_both_legs_when_short_permitted`, `test_long_only_fallback_when_short_not_permitted`, `test_respects_single_name_position_limit`  
**Imports** `core/orderbook/order.py`, `participants/behaviors/base.py`, `participants/behaviors/market_neutral_long_short.py`, `participants/registry.py`  

#### `participants/tests/test_participant.py` {#mod-participants-tests-test-participant-py}

Tests for the Participant orchestration (act filtering, fills, fees, stats).

**201 LOC** · module `participants.tests.test_participant`  
**Functions** `registry`, `test_act_filters_constraint_violations`, `test_on_fill_books_buy_and_sell`, `test_outside_a_simulation_the_trade_date_picks_the_engine`, `test_fee_engine_injection`, `test_every_fill_passes_its_share_quantity_to_the_fee_engine`, `test_real_fee_engine_charges_the_total_once`, `test_risk_limit_breach_detected`, `test_statistics_keys`, `test_permitted_participant_opens_and_covers_short`, `test_non_permitted_participant_cannot_short`, `test_a_sell_whose_short_cannot_open_books_nothing`, `test_a_short_needs_no_long_position_left`, `test_the_borrow_is_checked_when_a_sell_is_placed`  
**Imports** `core/orderbook/order.py`, `core/slb/__init__.py`, `frictions/__init__.py`, `frictions/fees.py`, `participants/behaviors/__init__.py`, `participants/behaviors/base.py`, `participants/registry.py`, `participants/substrate/order_intent.py`  

#### `participants/tests/test_portfolio.py` {#mod-participants-tests-test-portfolio-py}

The Portfolio views a behavior receives: weights, cash, exposures, largest position.

**71 LOC** · module `participants.tests.test_portfolio`  
**Functions** `test_cash_weight_is_free_cash_over_equity`, `test_exposures_are_net_of_shorts`, `test_largest_position_counts_a_short_by_its_size`, `test_largest_position_tie_goes_to_the_first_holding`, `test_no_weight_is_defined_without_positive_equity`  
**Imports** `participants/substrate/account.py`, `participants/substrate/portfolio.py`  

#### `participants/tests/test_registry.py` {#mod-participants-tests-test-registry-py}

Tests for archetype loading + ParticipantRegistry.

**95 LOC** · module `participants.tests.test_registry`  
**Functions** `registry`, `test_all_archetypes_loaded`, `test_archetype_constraints_from_yaml`, `test_long_short_fund_is_market_neutral`, `test_proprietary_risk_limits`, `test_every_archetype_has_a_behavior`, `test_an_unknown_trading_style_raises`, `test_build_participant_defaults_to_typical_capital`, `test_build_full_ecosystem_roster`, `test_the_adaptive_liquidity_behavior_is_registered`  
**Imports** `frictions/maker_taker.py`, `participants/behaviors/__init__.py`, `participants/behaviors/adaptive.py`, `participants/behaviors/registry.py`, `participants/registry.py`  

#### `participants/tests/test_seat_heterogeneity.py` {#mod-participants-tests-test-seat-heterogeneity-py}

Same-archetype seats are independent agents, not one stream replayed.

**156 LOC** · module `participants.tests.test_seat_heterogeneity`  
**Classes** `_Constraints`, `_Archetype`, `TestDrawsAreIndependentPerSeat`, `TestApprovalCapNoLongerPinsTwoSeats`, `TestCadencePeriodVariesNotJustPhase`, `TestEveryBehaviorConsumesPersonality`  
**Imports** `participants/behaviors/base.py`, `participants/substrate/account.py`  

#### `participants/tests/test_tier_map_wiring.py` {#mod-participants-tests-test-tier-map-wiring-py}

`tier_map`, wired into the daily loop.

**173 LOC** · module `participants.tests.test_tier_map_wiring`  
**Functions** `scenario`, `test_default_run_has_no_tier_map`, `test_opt_in_tiers_every_ticker`, `test_terciles_are_balanced`, `test_the_largest_names_land_in_tier_1`, `test_the_ranking_agrees_with_realized_traded_value`, `test_classification_is_deterministic`, `test_a_tiny_universe_still_produces_a_map`, `test_a_world_with_no_securities_yields_an_empty_map`, `test_enabling_tiers_shifts_holdings_out_of_the_illiquid_tercile`  
**Imports** `simulation/scenario.py`  

#### `participants/tests/test_valuation_completeness.py` {#mod-participants-tests-test-valuation-completeness-py}

Equity tells the truth, or says it cannot.

**172 LOC** · module `participants.tests.test_valuation_completeness`  
**Classes** `TestRepatriatedCashIsStillWorthSomething`, `TestUnknownPriceIsNotZeroValue`, `TestRiskGateRefusesAnIncompleteValuation`, `TestCarryForwardAtThePriceSource`  
**Imports** `participants/substrate/account.py`, `participants/substrate/lifecycle.py`, `simulation/scenario.py`  

### `risk/tests/` — 6 modules, 816 LOC

#### `risk/tests/__init__.py` {#mod-risk-tests-init-py}

**0 LOC** · module `risk.tests`  

#### `risk/tests/test_engine.py` {#mod-risk-tests-test-engine-py}

Risk engine unit tests.

**186 LOC** · module `risk.tests.test_engine`  
**Functions** `test_off_mode_is_noop`, `test_drawdown_breach_freezes_enforced_participant`, `test_drawdown_breach_observed_only_for_learner`, `test_set_policy_enforces_one_seat_under_an_observe_default`, `test_frozen_participant_may_only_liquidate`, `test_market_wide_drop_halts`, `test_market_wide_small_drop_does_not_halt`, `test_concentration_emits_soft_signal_not_freeze`, `test_liquidity_flags_illiquid_position`, `test_snapshot_restore_round_trips_frozen_state`  
**Imports** `core/orderbook/order.py`, `participants/archetype.py`, `participants/participant.py`, `participants/substrate/order_intent.py`, `risk/__init__.py`  

#### `risk/tests/test_monitor_calibration.py` {#mod-risk-tests-test-monitor-calibration-py}

The two default-off monitors are worth turning on.

**158 LOC** · module `risk.tests.test_monitor_calibration`  
**Classes** `TestStressMonitorFiresOnStressAndOnlyOnStress`, `TestLiquidityMonitorSignalsRatherThanFloods`  
**Functions** `test_the_warn_threshold_means_a_position_that_cannot_be_exited_in_a_day`  
**Imports** `risk/config.py`, `risk/engine.py`, `risk/monitors/liquidity.py`, `risk/monitors/stress.py`  

#### `risk/tests/test_net_exposure.py` {#mod-risk-tests-test-net-exposure-py}

Net-aware concentration tests.

**57 LOC** · module `risk.tests.test_net_exposure`  
**Functions** `registry`, `test_balanced_hedged_book_not_flagged`, `test_non_hedged_gross_book_still_flagged`, `test_net_directional_hedged_book_still_flagged`  
**Imports** `participants/registry.py`, `risk/monitors/base.py`, `risk/monitors/concentration.py`, `risk/state.py`  

#### `risk/tests/test_risk_engine_wiring.py` {#mod-risk-tests-test-risk-engine-wiring-py}

`risk_engine`, wired into the daily loop.

**279 LOC** · module `risk.tests.test_risk_engine_wiring`  
**Classes** `TestFreezeRecovery`  
**Functions** `test_default_run_has_no_risk_engine`, `test_opt_in_attaches_the_engine`, `test_halt_pct_binds_in_both_directions`, `test_the_default_threshold_is_unchanged_by_the_fix`, `test_a_market_halt_stops_a_step_driven_run`, `test_a_fired_breaker_leaves_a_durable_record`, `test_halt_count_round_trips_through_a_snapshot`, `test_pre_2026_08_12_risk_snapshot_still_restores`, `test_the_monitor_reads_the_real_index_when_one_exists`, `test_every_mitigation_kind_has_a_proposer`, `test_there_is_no_downsize_verdict`  
**Imports** `risk/actions.py`, `risk/config.py`, `risk/engine.py`, `risk/monitors/base.py`, `risk/monitors/market_wide.py`, `risk/signals.py`, `risk/state.py`, `simulation/scenario.py`  

#### `risk/tests/test_supervised.py` {#mod-risk-tests-test-supervised-py}

Supervised-mode unit tests.

**136 LOC** · module `risk.tests.test_supervised`  
**Functions** `test_supervised_without_a_channel_uses_the_autonomous_channel`, `test_supervised_deny_blocks_freeze`, `test_supervised_approve_freezes`, `test_supervised_modify_enacts_modified_mitigation`, `test_autonomous_ignores_channel`, `test_record_and_replay_reproduces_decisions`, `test_replay_safety_matrix`, `test_terminal_channel_parses_input`  
**Imports** `participants/archetype.py`, `participants/participant.py`, `risk/__init__.py`  

### `simulation/tests/` — 38 modules, 8,942 LOC

#### `simulation/tests/__init__.py` {#mod-simulation-tests-init-py}

Tests for frontier_market.simulation — tape, loop, snapshots, replay.

**1 LOC** · module `simulation.tests`  

#### `simulation/tests/conftest.py` {#mod-simulation-tests-conftest-py}

Shared fixtures for simulation tests: a small deterministic tape + roster.

**40 LOC** · module `simulation.tests.conftest`  
**Functions** `tape`, `registry`, `roster_factory`  
**Imports** `participants/participant.py`, `participants/registry.py`, `simulation/tape.py`  

#### `simulation/tests/test_backtest.py` {#mod-simulation-tests-test-backtest-py}

Tests for the backtest runner (simulation/backtest.py).

**151 LOC** · module `simulation.tests.test_backtest`  
**Functions** `test_reports_whole_roster_with_consistent_shapes`, `test_deterministic_same_seed_identical_reports`, `test_buy_hold_on_rising_tape_profits_with_tiny_drawdown`, `test_fill_statistics_harvested`, `test_track_ids_subset_and_unknown_id`, `test_reserved_sim_kwargs_rejected`, `test_counterfactual_background_provably_identical`, `test_counterfactual_unknown_swap_id`, `test_each_counterfactual_run_starts_from_the_objects_passed_in`, `test_counterfactual_backtest_refuses_buyback_programs`, `test_save_report_round_trip_with_spec`, `test_save_report_rejects_bad_spec`  
**Imports** `participants/behaviors/__init__.py`, `risk/__init__.py`, `simulation/backtest.py`  

#### `simulation/tests/test_buybacks.py` {#mod-simulation-tests-test-buybacks-py}

Integration tests for share buybacks: generation, loop accounting,.

**203 LOC** · module `simulation.tests.test_buybacks`  
**Functions** `test_generation_deterministic`, `test_generation_era_gated`, `test_generation_default_off`, `test_generated_programs_respect_caps_structure`, `test_loop_treasury_accumulates_and_float_reduces`, `test_loop_era_hard_guard_blocks_pre_2021`, `test_loop_deterministic_replay`, `test_buyback_persistence_roundtrip_json`, `test_buyback_persistence_roundtrip_parquet`, `test_pre_v4_world_still_loads`, `test_a_company_waits_a_year_after_its_program_expires`  
**Imports** 10 modules — `core/corporate_actions/` (1), `infrastructure/` (1), `participants/` (1), `participants/kits/buyback_issuer/` (1), `simulation/` (2), `synthetic/` (4). *(full list in the manifest)*  

#### `simulation/tests/test_calendar.py` {#mod-simulation-tests-test-calendar-py}

Tests of EventCalendar, pre-generation injection, mid-simulation.

**419 LOC** · module `simulation.tests.test_calendar`  
**Classes** `_AlwaysBuy`, `TestEventCalendar`, `TestPreGenerationInjection`, `TestMidSimInjection`, `TestBranchTape`  
**Functions** `registry`, `rich_world`  
**Imports** 10 modules — `core/corporate_actions/` (1), `infrastructure/` (1), `participants/` (1), `participants/behaviors/` (1), `simulation/` (4), `synthetic/` (2). *(full list in the manifest)*  

#### `simulation/tests/test_call_over_opening_portfolios.py` {#mod-simulation-tests-test-call-over-opening-portfolios-py}

Call-over seats start with opening portfolios (`build_scenario`).

**53 LOC** · module `simulation.tests.test_call_over_opening_portfolios`  
**Functions** `test_call_over_seats_hold_half_their_capital_and_keep_their_equity`, `test_later_eras_start_in_cash`, `test_without_era_aware_rules_no_portfolio_is_endowed`  
**Imports** `simulation/scenario.py`  

#### `simulation/tests/test_era_aware.py` {#mod-simulation-tests-test-era-aware-py}

Tests for the opt-in era-aware frictions in MarketSimulation:.

**207 LOC** · module `simulation.tests.test_era_aware`  
**Classes** `TestEraFrictionScaling`, `TestMatchingModesInLoop`, `TestEraSettlementAndModels`, `TestDelisting`, `TestDividendWHT`  
**Imports** 9 modules — `core/corporate_actions/` (1), `core/orderbook/` (1), `core/regulatory/` (1), `infrastructure/` (1), `participants/` (1), `participants/substrate/` (1), `simulation/` (3). *(full list in the manifest)*  

#### `simulation/tests/test_liquidity_sizing.py` {#mod-simulation-tests-test-liquidity-sizing-py}

Liquidity-aware order sizing + impact-cap observability.

**482 LOC** · module `simulation.tests.test_liquidity_sizing`  
**Classes** `TestParticipationCap`, `TestLiquidityCappedHelper`, `TestCapCoversEveryArchetype`, `TestExitsAreNotTrapped`, `TestImpactCapObservability`, `TestTheOneCapIsReachable`, `TestImpactIsVolatilityAware`, `TestMaturedExitsAreThrottled`  
**Imports** `frictions/market_impact.py`, `infrastructure/event_store.py`, `participants/behaviors/__init__.py`, `participants/behaviors/base.py`, `participants/behaviors/market_neutral_long_short.py`, `participants/registry.py`, `simulation/loop.py`, `simulation/tape.py`  

#### `simulation/tests/test_liquidity_tiers.py` {#mod-simulation-tests-test-liquidity-tiers-py}

Liquidity tiers come from the run's own universe, ranked on pre-trade data.

**76 LOC** · module `simulation.tests.test_liquidity_tiers`  
**Functions** `scenario`, `test_spread_tiers_rank_the_opening_market_cap`, `test_the_tiers_use_no_data_from_the_run`, `test_the_participant_tier_map_uses_terciles_of_the_same_ranking`, `test_a_simulation_without_a_world_ranks_by_its_warmup_history`, `test_a_simulation_without_history_leaves_every_security_moderate`  
**Imports** `frictions/bid_ask_spread.py`, `simulation/loop.py`, `simulation/scenario.py`, `simulation/tape.py`  

#### `simulation/tests/test_long_short_hedge.py` {#mod-simulation-tests-test-long-short-hedge-py}

Integration: the market-neutral long/short hedge reduces drawdown.

**86 LOC** · module `simulation.tests.test_long_short_hedge`  
**Functions** `registry`, `test_long_short_hedge_reduces_drawdown`  
**Imports** `core/slb/__init__.py`, `participants/registry.py`, `simulation/loop.py`, `simulation/tape.py`  

#### `simulation/tests/test_loop.py` {#mod-simulation-tests-test-loop-py}

Tests for the MarketSimulation loop: stepping, termination, settlement.

**111 LOC** · module `simulation.tests.test_loop`  
**Functions** `test_step_advances_index`, `test_run_terminates_at_horizon`, `test_max_steps_caps_run`, `test_settlement_clears_through_loop`, `test_all_bankrupt_termination`, `test_default_window_lets_balanced_style_enter`, `test_a_roster_that_repeats_an_id_is_refused`, `test_events_recorded`  
**Imports** `infrastructure/event_store.py`, `participants/registry.py`, `simulation/loop.py`, `simulation/tape.py`  

#### `simulation/tests/test_loop_actions.py` {#mod-simulation-tests-test-loop-actions-py}

Loop tests: corporate-action holder effects (no wealth leak),.

**276 LOC** · module `simulation.tests.test_loop_actions`  
**Classes** `TestDividendLeak`, `TestDividendPaymentDate`, `TestSplit`, `TestRightsAndBonusAndShorts`, `TestActionsByStep`, `TestCashInterest`, `TestReplaySafety`  
**Functions** `registry`  
**Imports** `core/corporate_actions/__init__.py`, `infrastructure/event_store.py`, `participants/behaviors/__init__.py`, `participants/registry.py`, `simulation/corporate_actions.py`, `simulation/loop.py`, `simulation/snapshot.py`, `simulation/tape.py`  

#### `simulation/tests/test_loop_news_fx.py` {#mod-simulation-tests-test-loop-news-fx-py}

Loop tests: news + FX exposure on the MarketView, and the.

**322 LOC** · module `simulation.tests.test_loop_news_fx`  
**Classes** `_ViewProbe`, `TestViewExposure`, `TestForeignInvestorEndToEnd`, `TestMultiCurrencyForeignParticipants`, `TestBuildScenarioWiresTheBaseSeries`  
**Functions** `registry`  
**Imports** 9 modules — `frictions/` (1), `participants/` (1), `participants/behaviors/` (1), `simulation/` (3), `simulation/tests/` (1), `synthetic/` (2). *(full list in the manifest)*  

#### `simulation/tests/test_maker_taker_integration.py` {#mod-simulation-tests-test-maker-taker-integration-py}

Integration tests: maker/taker fee policy + adaptive agents in the tape-driven loop.

**127 LOC** · module `simulation.tests.test_maker_taker_integration`  
**Functions** `tape_and_tickers`, `test_both_roles_fill`, `test_zero_schedule_equals_no_policy`, `test_determinism_same_schedule`, `test_price_path_identical_across_schedules`, `test_adaptation_raises_maker_fraction`, `test_deficit_detected_for_unfunded_rebate`  
**Imports** `frictions/maker_taker.py`, `participants/behaviors/adaptive.py`, `participants/registry.py`, `simulation/__init__.py`, `synthetic/world.py`  

#### `simulation/tests/test_market_health.py` {#mod-simulation-tests-test-market-health-py}

Tests for the market-viability and realism instruments.

**500 LOC** · module `simulation.tests.test_market_health`  
**Functions** `test_deciles_folds_by_position`, `test_slippage_quantiles_track_the_distribution`, `test_non_positive_reference_counts_as_a_fill_but_not_as_slippage`, `test_cost_share_and_inactive_seats`, `test_cost_share_uses_starting_cash_only_for_a_seat_without_archetype_capital`, `test_a_run_with_no_fills_is_reported_fully_dead`, `test_health_is_attached_to_run_result`, `test_instrumentation_does_not_change_the_simulation`, `test_the_default_market_survives_a_long_horizon`, `test_uncapped_participation_severely_degrades_the_market`, `test_denials_are_bucketed_by_reason_at_constant_memory`, `test_denials_reach_market_health_from_a_real_run`, `test_frozen_out_seats_are_detected`, `test_the_default_configuration_freezes_nobody_out`, `test_capping_participation_rescues_institutions_but_not_retail`, `test_call_over_eras_clear_volume`, `test_characterize_world_fails_its_own_calibration`, `test_the_summary_is_one_line`, `test_each_order_is_counted_once_where_it_reaches_the_market`  
**Imports** `participants/behaviors/base.py`, `participants/registry.py`, `simulation/__init__.py`, `simulation/loop.py`, `simulation/market_health.py`, `simulation/orders.py`, `simulation/scenario.py`  

#### `simulation/tests/test_market_maker_economics.py` {#mod-simulation-tests-test-market-maker-economics-py}

Market-maker execution economics.

**135 LOC** · module `simulation.tests.test_market_maker_economics`  
**Classes** `TestAggressorOnlyPathIsHostileToMakers`, `TestRestingOrdersRestoreMakerEconomics`  
**Imports** `core/orderbook/order.py`, `infrastructure/event_store.py`, `participants/registry.py`, `participants/substrate/order_intent.py`, `simulation/loop.py`, `simulation/scenario.py`, `simulation/tape.py`  

#### `simulation/tests/test_metrics.py` {#mod-simulation-tests-test-metrics-py}

Tests for frontier_market.simulation.metrics (canonical FinancialMetrics home).

**81 LOC** · module `simulation.tests.test_metrics`  
**Classes** `TestFinancialMetrics`, `TestBenchmarkAndNormalityMeasures`  
**Imports** `simulation/metrics.py`  

#### `simulation/tests/test_news_spread.py` {#mod-simulation-tests-test-news-spread-py}

News-day effects reachable from build_scenario: the tape's news settings.

**66 LOC** · module `simulation.tests.test_news_spread`  
**Functions** `test_widening_applies_on_the_news_day_of_that_security_only`, `test_off_by_default_and_identical_tape`, `test_news_config_reaches_the_tape`, `test_invalid_settings_raise`  
**Imports** `core/orderbook/order.py`, `participants/substrate/order_intent.py`, `simulation/scenario.py`, `synthetic/news.py`  

#### `simulation/tests/test_no_inert_flags.py` {#mod-simulation-tests-test-no-inert-flags-py}

Every opt-in flag must demonstrably DO something.

**269 LOC** · module `simulation.tests.test_no_inert_flags`  
**Functions** `baseline`, `test_the_flag_changes_something`, `test_the_valued_flag_changes_something`, `test_the_valued_flags_still_exist`, `test_the_exception_list_is_not_a_dumping_ground`, `test_every_boolean_flag_is_accounted_for`  
**Imports** `simulation/scenario.py`, `simulation/tests/test_run_fingerprint.py`, `synthetic/news.py`  

#### `simulation/tests/test_no_wall_clock_on_the_live_path.py` {#mod-simulation-tests-test-no-wall-clock-on-the-live-path-py}

The live simulation path must never read the wall clock.

**213 LOC** · module `simulation.tests.test_no_wall_clock_on_the_live_path`  
**Classes** `_ClockProxy`  
**Functions** `test_the_instrument_actually_detects_a_clock_read`, `test_a_maximal_run_reads_no_wall_clock`, `test_event_stamps_come_from_the_tape_not_the_wall_clock`  
**Imports** `core/regulatory/__init__.py`, `simulation/scenario.py`  

#### `simulation/tests/test_opt_in_integrations.py` {#mod-simulation-tests-test-opt-in-integrations-py}

Integration tests for the opt-in subsystems:.

**597 LOC** · module `simulation.tests.test_opt_in_integrations`  
**Classes** `TestVolClustering`, `TestIndexEngineInLoop`, `TestComplianceInLoop`, `TestRosterCompleteness`, `TestDefaultOffUnperturbed`, `TestCashInterestTurnkey`, `TestNewsAndCalendarTurnkey`  
**Imports** 10 modules — `core/compliance/` (1), `core/indices/` (1), `infrastructure/` (1), `participants/` (1), `participants/substrate/` (1), `simulation/` (4), `simulation/tests/` (1). *(full list in the manifest)*  

#### `simulation/tests/test_orders.py` {#mod-simulation-tests-test-orders-py}

Tests of the resting-order ledger in the tape-driven loop, and of the.

**807 LOC** · module `simulation.tests.test_orders`  
**Classes** `_OneRestingBuy`, `TestRestingOrders`, `_Idle`, `TestOpenOrderHolds`, `_AlwaysBuyBig`, `TestCalibratedFrictions`, `TestEndogenousImpact`, `TestOrdersThroughACorporateAction`  
**Functions** `registry`, `test_account_holds_equal_the_holds_of_open_orders`, `test_every_refused_fill_says_why_and_borrows_are_checked_at_entry`, `test_a_refused_fill_says_why_on_both_paths`  
**Imports** 18 modules — `core/corporate_actions/` (1), `core/orderbook/` (1), `frictions/` (3), `infrastructure/` (1), `participants/` (1), `participants/behaviors/` (2), `participants/substrate/` (2), `simulation/` (6), `synthetic/` (1). *(full list in the manifest)*  

#### `simulation/tests/test_provenance.py` {#mod-simulation-tests-test-provenance-py}

Run provenance: which code, which configuration, which world.

**190 LOC** · module `simulation.tests.test_provenance`  
**Classes** `TestSourceFingerprint`, `TestConfigHash`, `TestRunProvenanceCapture`, `TestCalibrationIsRecorded`  
**Functions** `test_build_scenario_attaches_provenance`  
**Imports** `simulation/__init__.py`, `simulation/provenance.py`, `simulation/scenario.py`  

#### `simulation/tests/test_public_api_contract.py` {#mod-simulation-tests-test-public-api-contract-py}

The contract every `build_scenario` parameter must honor.

**191 LOC** · module `simulation.tests.test_public_api_contract`  
**Functions** `test_invalid_values_raise_a_named_error`, `test_known_archetype_names_produce_seats`, `test_era_gating_is_honored_not_silent`, `test_n_securities_is_honored_or_rejected`, `test_no_size_given_takes_the_eras_listed_count`, `test_n_securities_is_honored_when_the_era_universe_is_off`, `test_unknown_extra_archetype_is_rejected`, `test_an_extra_archetype_the_default_mix_seats_or_listed_twice_is_rejected`, `test_zero_days_is_rejected_like_negative_days`, `test_dynamic_universe_actually_produces_lifecycle_events`, `test_dynamic_universe_delists_the_regional_cohort`  
**Imports** `core/regulatory/era_profile.py`, `simulation/scenario.py`, `synthetic/world.py`  

#### `simulation/tests/test_reachability.py` {#mod-simulation-tests-test-reachability-py}

The reachability matrix, derived from code.

**310 LOC** · module `simulation.tests.test_reachability`  
**Functions** `reachability`, `test_the_quoted_parameter_counts_are_still_true`, `test_every_ctor_param_maps_to_a_real_attribute`, `test_unreachable_set_is_exactly_as_expected`, `test_reachable_subsystems_stay_reachable`, `test_the_maximal_invocation_sets_every_boolean_flag`, `test_default_scenario_wires_less_than_the_maximal_one`, `test_the_readme_table_names_every_input_as_the_code_wires_it`  
**Imports** `frictions/maker_taker.py`, `simulation/loop.py`, `simulation/scenario.py`, `synthetic/lifecycle.py`, `synthetic/news.py`  

#### `simulation/tests/test_replay.py` {#mod-simulation-tests-test-replay-py}

Tests for deterministic replay, counterfactual replay, and fast-forward.

**291 LOC** · module `simulation.tests.test_replay`  
**Classes** `_CoinBuyer`  
**Functions** `test_deterministic_replay`, `test_snapshot_restore_roundtrip`, `test_a_restore_into_the_same_simulation_replaces_its_event_log`, `test_a_branch_restored_into_a_shared_store_is_refused`, `test_a_restore_from_another_run_replaces_the_log_it_had`, `test_fast_forward_matches_stepping`, `test_fast_forward_idle_participant_does_not_trade`, `test_counterfactual_background_invariance`, `test_counterfactual_refuses_an_era_aware_tape_before_continuous_trading`, `test_a_swap_moves_other_participants_only_before_continuous_trading`, `test_a_swap_leaves_another_participants_draws_unchanged`, `test_a_restored_run_continues_each_participants_stream`, `test_a_rollback_redraws_a_stream_first_drawn_on_the_failed_day`  
**Imports** 11 modules — `core/regulatory/` (1), `infrastructure/` (1), `participants/behaviors/` (2), `simulation/` (7). *(full list in the manifest)*  

#### `simulation/tests/test_resting_order_policy.py` {#mod-simulation-tests-test-resting-order-policy-py}

The resting-order limit-price policy.

**480 LOC** · module `simulation.tests.test_resting_order_policy`  
**Classes** `TestTheFlagAloneRestsNothing`, `TestPassiveLimitPolicy`, `TestFullExitsStayMarketable`, `TestGapAwareRestingFills`, `TestLiquidityProvidersQuotePassively`, `TestGapFillsReachTheRun`  
**Imports** 10 modules — `core/orderbook/` (1), `core/regulatory/` (1), `participants/` (2), `participants/behaviors/` (1), `participants/substrate/` (1), `simulation/` (3), `simulation/tests/` (1). *(full list in the manifest)*  

#### `simulation/tests/test_risk_integration.py` {#mod-simulation-tests-test-risk-integration-py}

Risk engine <-> MarketSimulation integration.

**108 LOC** · module `simulation.tests.test_risk_integration`  
**Functions** `test_off_engine_is_bit_identical`, `test_autonomous_engine_is_deterministic`, `test_market_crash_halts_run`, `test_snapshot_round_trips_risk_state`, `test_counterfactual_refuses_live_supervised_engine`, `test_backtest_counterfactual_refuses_live_supervised_engine`, `test_counterfactual_allows_replay_safe_engine`  
**Imports** `participants/behaviors/__init__.py`, `risk/__init__.py`, `simulation/backtest.py`, `simulation/loop.py`, `simulation/replay.py`, `simulation/snapshot.py`, `simulation/tape.py`  

#### `simulation/tests/test_run_fingerprint.py` {#mod-simulation-tests-test-run-fingerprint-py}

Reproducibility + frozen-baseline regression for the simulation loop.

**422 LOC** · module `simulation.tests.test_run_fingerprint`  
**Functions** `run_fp`, `test_the_buyback_matrix_entry_actually_buys_back`, `test_run_reproducible`, `test_step_by_step_equals_run`, `test_frozen_default_fingerprints`, `test_frozen_fingerprints_hold_under_left_to_right_float_addition`, `print_frozen_defaults`, `test_cross_process_run_identical`, `test_event_identity_is_reproducible`, `test_event_timestamps_are_simulated_not_wall_clock`, `test_snapshot_round_trips_the_event_log`  
**Imports** `simulation/scenario.py`, `simulation/snapshot.py`, `synthetic/tests/test_reproducibility_all.py`  
**Imported by** `simulation/tests/test_loop_news_fx.py`, `simulation/tests/test_no_inert_flags.py`, `simulation/tests/test_opt_in_integrations.py`, `simulation/tests/test_resting_order_policy.py`, `simulation/tests/test_settlement_reachability.py`  

#### `simulation/tests/test_scenario.py` {#mod-simulation-tests-test-scenario-py}

Tests for the turnkey scenario bundler (Deliverable E).

**44 LOC** · module `simulation.tests.test_scenario`  
**Functions** `test_bundles_runnable_sim_with_roster`, `test_old_era_excludes_foreign_cohort`, `test_reproducible`  
**Imports** `simulation/scenario.py`  

#### `simulation/tests/test_settlement_reachability.py` {#mod-simulation-tests-test-settlement-reachability-py}

The settlement lever is reachable, and every knob is live by use.

**230 LOC** · module `simulation.tests.test_settlement_reachability`  
**Functions** `behavioral`, `test_defaults_are_the_shipped_behavior`, `test_account_knobs_reach_every_seat`, `test_cycle_override_reaches_the_simulation`, `test_the_view_carries_the_cycle_only_when_overridden`, `test_an_unknown_day_count_is_rejected`, `test_a_non_bool_lock_is_rejected`, `test_an_invalid_cycle_is_rejected`, `test_the_per_run_override_beats_the_registry`, `test_explicit_t3_equals_the_default_in_a_t3_era`, `test_lock_sale_proceeds_changes_behavior_and_queues_proceeds`, `test_business_days_differ_from_calendar_days_at_t3`, `test_adjacent_cycles_are_behaviorally_distinct`, `test_day_count_is_irrelevant_at_t0`  
**Imports** `frictions/__init__.py`, `frictions/registry.py`, `participants/substrate/__init__.py`, `participants/substrate/account.py`, `simulation/__init__.py`, `simulation/loop.py`, `simulation/scenario.py`, `simulation/tests/test_run_fingerprint.py`  

#### `simulation/tests/test_short.py` {#mod-simulation-tests-test-short-py}

Short-selling through the MarketSimulation loop: carry, accrual, replay.

**75 LOC** · module `simulation.tests.test_short`  
**Functions** `registry`, `test_short_carries_and_accrues_borrow_fee`, `test_snapshot_restore_with_short_state`  
**Imports** `core/orderbook/order.py`, `core/slb/__init__.py`, `participants/registry.py`, `simulation/loop.py`, `simulation/snapshot.py`, `simulation/tape.py`  

#### `simulation/tests/test_snapshot_carries_every_state.py` {#mod-simulation-tests-test-snapshot-carries-every-state-py}

A rollback or a restore puts back every state a run holds, found by walking it.

**306 LOC** · module `simulation.tests.test_snapshot_carries_every_state`  
**Classes** `_Fault`  
**Functions** `test_the_walk_sees_a_changed_value_and_a_new_attribute`, `test_a_rollback_or_restore_puts_back_every_state`  
**Imports** `core/orderbook/order.py`, `frictions/maker_taker.py`, `participants/substrate/order_intent.py`, `simulation/market_health.py`, `simulation/scenario.py`, `simulation/snapshot.py`  

#### `simulation/tests/test_snapshot_fidelity.py` {#mod-simulation-tests-test-snapshot-fidelity-py}

Snapshot fidelity across a fresh-roster restore.

**311 LOC** · module `simulation.tests.test_snapshot_fidelity`  
**Classes** `TestStatefulBehaviorSnapshot`, `TestBuybackProgramSnapshot`, `TestIndexEngineSnapshot`, `TestDealerBookSnapshot`, `TestLifecycleRiskHistory`, `TestMarketHealthSnapshot`, `TestBackwardCompatibility`  
**Imports** `core/corporate_actions/buybacks.py`, `participants/behaviors/base.py`, `participants/kits/buyback_issuer/kit.py`, `participants/registry.py`, `simulation/loop.py`, `simulation/scenario.py`, `simulation/snapshot.py`, `simulation/tape.py`  

#### `simulation/tests/test_snapshot_restores_run_state.py` {#mod-simulation-tests-test-snapshot-restores-run-state-py}

A restore puts every run state back: rollback, same-object and fresh restore.

**364 LOC** · module `simulation.tests.test_snapshot_restores_run_state`  
**Classes** `_Fault`, `TestDealerBook`  
**Functions** `test_the_fixture_changes_every_state_checked`, `test_the_aml_record_comes_back`, `test_the_lending_book_comes_back`, `test_a_mid_day_rollback_drops_the_failed_days_deals`, `test_the_maker_taker_totals_come_back`, `test_the_ledgers_end_where_an_uninterrupted_run_ends`, `test_a_restore_brings_back_the_marks_behind_prices`, `test_the_ledger_comes_back_in_its_own_order_with_each_orders_type`, `test_a_fresh_restore_takes_a_buy_order_before_its_first_step`, `test_a_restore_clears_the_poison_of_a_failed_step`  
**Imports** `core/orderbook/order.py`, `frictions/maker_taker.py`, `participants/substrate/order_intent.py`, `simulation/loop.py`, `simulation/orders.py`, `simulation/scenario.py`, `simulation/snapshot.py`  

#### `simulation/tests/test_step_transaction_boundary.py` {#mod-simulation-tests-test-step-transaction-boundary-py}

A failed trading day must not be silently resumable.

**209 LOC** · module `simulation.tests.test_step_transaction_boundary`  
**Classes** `_Boom`, `TestPoisoningIsTheDefault`, `TestAtomicStepsRollBack`  
**Functions** `test_atomic_steps_are_off_by_default`  
**Imports** `simulation/loop.py`, `simulation/scenario.py`  

#### `simulation/tests/test_tape.py` {#mod-simulation-tests-test-tape-py}

Tests for PriceTape.

**42 LOC** · module `simulation.tests.test_tape`  
**Functions** `test_tape_accessors`, `test_history_window`, `test_mismatched_series_rejected`, `test_from_synthetic_market`  
**Imports** `simulation/tape.py`, `synthetic/world.py`  

#### `simulation/tests/test_warmup.py` {#mod-simulation-tests-test-warmup-py}

History-only warmup prefix.

**147 LOC** · module `simulation.tests.test_warmup`  
**Classes** `TestTapeWarmupMechanics`, `TestHnwiTradesFromDayOne`, `TestScenarioWarmup`  
**Imports** `participants/registry.py`, `simulation/loop.py`, `simulation/scenario.py`, `simulation/tape.py`  

### `synthetic/intraday/tests/` — 8 modules, 1,797 LOC

#### `synthetic/intraday/tests/__init__.py` {#mod-synthetic-intraday-tests-init-py}

**0 LOC** · module `synthetic.intraday.tests`  

#### `synthetic/intraday/tests/test_bars.py` {#mod-synthetic-intraday-tests-test-bars-py}

Tests for the intraday bars + auction prints + aggregation.

**364 LOC** · module `synthetic.intraday.tests.test_bars`  
**Classes** `TestOpeningAuctionPrint`, `TestClosingAuctionPrint`, `TestBuildIntradayBars`, `TestSessionVWAP`, `TestAggregateDaily`, `TestAggregateBars`  
**Functions** `security`, `trading_date`, `streams`  
**Imports** `synthetic/intraday/bars.py`, `synthetic/intraday/price_path.py`, `synthetic/intraday/sessions.py`, `synthetic/intraday/volume_profile.py`, `synthetic/securities.py`  

#### `synthetic/intraday/tests/test_market_maker.py` {#mod-synthetic-intraday-tests-test-market-maker-py}

Tests for the sophisticated synthetic market maker.

**350 LOC** · module `synthetic.intraday.tests.test_market_maker`  
**Classes** `TestEraGating`, `TestCapitalConstraints`, `TestQuoting`, `TestInventoryLimit`, `TestFillBookkeeping`, `TestToxicFlowDetection`, `TestAuctionObligation`, `TestFairValueTracker`, `TestStatus`, `TestConfigValidation`  
**Functions** `security`, `mm_post_2025`, `mm_pre_2014`  
**Imports** `core/regulatory/timeline.py`, `synthetic/intraday/market_maker.py`, `synthetic/intraday/sessions.py`, `synthetic/securities.py`  

#### `synthetic/intraday/tests/test_order_book.py` {#mod-synthetic-intraday-tests-test-order-book-py}

Tests for the per-bar synthetic L2 order book.

**284 LOC** · module `synthetic.intraday.tests.test_order_book`  
**Classes** `TestDeterminism`, `TestAlignment`, `TestPhaseGating`, `TestRulesCompliance`, `TestSnapshotSummaries`, `TestLadderShape`, `TestValidation`  
**Functions** `security`, `trading_date`, `path_and_volume`  
**Imports** `core/regulatory/tick_sizes.py`, `synthetic/intraday/order_book.py`, `synthetic/intraday/price_path.py`, `synthetic/intraday/sessions.py`, `synthetic/intraday/volume_profile.py`, `synthetic/securities.py`  

#### `synthetic/intraday/tests/test_price_path.py` {#mod-synthetic-intraday-tests-test-price-path-py}

Tests for the per-bar price-path simulator.

**234 LOC** · module `synthetic.intraday.tests.test_price_path`  
**Classes** `TestDeterminism`, `TestCircuitBreakerClamp`, `TestTickGrid`, `TestSessionAwareness`, `TestConfigValidation`, `TestStatisticalSanity`  
**Functions** `security`, `trading_date`  
**Imports** `core/regulatory/tick_sizes.py`, `synthetic/intraday/price_path.py`, `synthetic/intraday/sessions.py`, `synthetic/securities.py`  

#### `synthetic/intraday/tests/test_sessions.py` {#mod-synthetic-intraday-tests-test-sessions-py}

Tests for the rule-grounded intraday session schedule.

**230 LOC** · module `synthetic.intraday.tests.test_sessions`  
**Classes** `TestKBBoundaries`, `TestPhaseSemantics`, `TestLocate`, `TestEraEquivalence`, `TestEraAccurateSchedule`, `TestSessionWindowContains`  
**Functions** `test_iter_yields_phases_in_order`, `test_window_for_unknown_phase_raises`  
**Imports** `synthetic/intraday/sessions.py`  

#### `synthetic/intraday/tests/test_volume_profile.py` {#mod-synthetic-intraday-tests-test-volume-profile-py}

Tests for the U-shape + auction-concentration volume profile.

**212 LOC** · module `synthetic.intraday.tests.test_volume_profile`  
**Classes** `TestDeterminism`, `TestVolumeConservation`, `TestAuctionConcentrations`, `TestUShape`, `TestPhaseInvariants`, `TestBarCountParity`, `TestConfigValidation`  
**Functions** `security`, `trading_date`  
**Imports** `synthetic/intraday/price_path.py`, `synthetic/intraday/sessions.py`, `synthetic/intraday/volume_profile.py`, `synthetic/securities.py`  

#### `synthetic/intraday/tests/test_world_integration.py` {#mod-synthetic-intraday-tests-test-world-integration-py}

Integration test: intraday-up path on SyntheticMarket.generate().

**123 LOC** · module `synthetic.intraday.tests.test_world_integration`  
**Classes** `TestDailyOnlyPathPreserved`, `TestIntradayUpPath`, `TestFreeRunning`, `TestValidation`  
**Functions** `world_intraday`, `world_daily`  
**Imports** `synthetic/world.py`  

### `synthetic/tests/` — 29 modules, 5,569 LOC

#### `synthetic/tests/__init__.py` {#mod-synthetic-tests-init-py}

**0 LOC** · module `synthetic.tests`  

#### `synthetic/tests/shared_worlds.py` {#mod-synthetic-tests-shared-worlds-py}

Worlds that more than one test reads, built once per test process.

**20 LOC** · module `synthetic.tests.shared_worlds`  
**Functions** `report_worlds`  
**Imports** `synthetic/validation_report.py`  
**Imported by** `synthetic/tests/test_stylized_facts.py`, `tests/test_figures_are_current.py`  

#### `synthetic/tests/test_announcement_limit_exemption.py` {#mod-synthetic-tests-test-announcement-limit-exemption-py}

Rule 5.10.5(i) in the generator: no daily limit in an issuer's announcement.

**68 LOC** · module `synthetic.tests.test_announcement_limit_exemption`  
**Functions** `test_the_issuers_announcement_day_has_no_limit`, `test_the_same_jump_without_an_announcement_is_clamped`, `test_firm_news_marks_its_issuers_days`  
**Imports** `synthetic/news.py`, `synthetic/prices.py`, `synthetic/securities.py`  

#### `synthetic/tests/test_bank.py` {#mod-synthetic-tests-test-bank-py}

Tests for `frontier_market.synthetic.bank`.

**127 LOC** · module `synthetic.tests.test_bank`  
**Classes** `TestSyntheticCentralBankDeterminism`, `TestSyntheticCentralBankInvariants`, `TestRateSnapshot`, `TestFlightPressure`  
**Imports** `synthetic/bank.py`  

#### `synthetic/tests/test_bank_price_coupling.py` {#mod-synthetic-tests-test-bank-price-coupling-py}

Tests for the bank-equity coupling in `PriceSimulator`.

**157 LOC** · module `synthetic.tests.test_bank_price_coupling`  
**Classes** `TestBankPriceCouplingBackwardsCompat`, `TestBankPriceCouplingPressureDrag`, `TestBankPriceCouplingValidation`, `TestSyntheticMarketCouplingIntegration`  
**Imports** `synthetic/prices.py`, `synthetic/securities.py`, `synthetic/world.py`  

#### `synthetic/tests/test_batch.py` {#mod-synthetic-tests-test-batch-py}

Tests for `frontier_market.synthetic.batch`.

**123 LOC** · module `synthetic.tests.test_batch`  
**Classes** `TestGenerateMultiSeedUniversesSequential`, `TestGenerateMultiSeedUniversesParallel`, `TestStackLatestPrices`  
**Imports** `synthetic/batch.py`  

#### `synthetic/tests/test_calibration.py` {#mod-synthetic-tests-test-calibration-py}

Tests for `frontier_market.synthetic.calibration`.

**339 LOC** · module `synthetic.tests.test_calibration`  
**Classes** `TestCouplingValidation`, `TestComputeMoments`, `TestEmpiricalTargets`, `TestValidateMarketCalibration`, `TestListedLifeOnly`, `TestHowTheGateDecides`  
**Imports** `synthetic/calibration.py`, `synthetic/macro.py`, `synthetic/news.py`, `synthetic/prices.py`, `synthetic/securities.py`, `synthetic/world.py`  

#### `synthetic/tests/test_corporate_actions.py` {#mod-synthetic-tests-test-corporate-actions-py}

Tests for the synthetic corporate-actions scheduler + applier.

**352 LOC** · module `synthetic.tests.test_corporate_actions`  
**Classes** `TestDeterminism`, `TestSchedule`, `TestYieldBiasing`, `TestApplyToDailyPrices`, `TestWorldIntegration`, `TestF4DividendClimate`, `TestDividendTiming`  
**Functions** `universe`  
**Imports** `core/corporate_actions/__init__.py`, `synthetic/corporate_actions.py`, `synthetic/prices.py`, `synthetic/securities.py`, `synthetic/world.py`  

#### `synthetic/tests/test_demo.py` {#mod-synthetic-tests-test-demo-py}

Smoke test for `frontier_market.synthetic.demo`.

**47 LOC** · module `synthetic.tests.test_demo`  
**Classes** `TestDemoSmoke`  
**Imports** `synthetic/calibration.py`, `synthetic/demo.py`, `synthetic/world.py`  

#### `synthetic/tests/test_era_universe.py` {#mod-synthetic-tests-test-era-universe-py}

Tests for the opt-in era-aware synthetic universe (SyntheticMarket.generate).

**140 LOC** · module `synthetic.tests.test_era_universe`  
**Classes** `TestEraUniverse`, `TestEraDynamics`  
**Functions** `test_the_default_universe_is_the_eras_mean_listed_count`  
**Imports** `synthetic/world.py`  

#### `synthetic/tests/test_fx.py` {#mod-synthetic-tests-test-fx-py}

Tests for the synthetic FX market (fx.py) and its equity coupling.

**160 LOC** · module `synthetic.tests.test_fx`  
**Classes** `TestF2Enrichment`, `TestProcess`, `TestWorldWiring`  
**Imports** `synthetic/bank.py`, `synthetic/fx.py`, `synthetic/trading_days.py`, `synthetic/world.py`  

#### `synthetic/tests/test_indices.py` {#mod-synthetic-tests-test-indices-py}

Tests for `frontier_market.synthetic.indices`.

**207 LOC** · module `synthetic.tests.test_indices`  
**Classes** `TestSelectTopN`, `TestSelectDiverseTopN`, `TestBuildSYN20`, `TestBuildSYN25`, `TestBuildSYN10`, `TestBuildSYNASI`, `TestBuildAllIndices`  
**Functions** `universe`  
**Imports** `core/indices/all_share.py`, `core/indices/index10.py`, `core/indices/index20.py`, `core/indices/index25.py`, `synthetic/indices.py`, `synthetic/securities.py`  

#### `synthetic/tests/test_lifecycle.py` {#mod-synthetic-tests-test-lifecycle-py}

Tests for the synthetic security lifecycle: IPO/delisting + active mask.

**178 LOC** · module `synthetic.tests.test_lifecycle`  
**Classes** `TestLifecycleModule`, `TestWorldDynamicUniverse`, `TestLoopLifecycle`, `TestF5NewsDrivenLifecycle`  
**Imports** `participants/registry.py`, `simulation/loop.py`, `simulation/tape.py`, `synthetic/lifecycle.py`, `synthetic/news.py`, `synthetic/securities.py`, `synthetic/trading_days.py`, `synthetic/world.py`  

#### `synthetic/tests/test_macro.py` {#mod-synthetic-tests-test-macro-py}

Unit tests for the synthetic macro driver (F0 backbone).

**169 LOC** · module `synthetic.tests.test_macro`  
**Functions** `test_same_seed_produces_identical_path`, `test_different_seeds_diverge`, `test_regime_mode_reproducible_and_valid_labels`, `test_structural_labels_are_valid`, `test_state_bounds_and_baseline_target`, `test_taylor_target_rises_with_inflation`, `test_dates_axis_alignment`, `test_empty_and_validation`, `test_convenience_matches_class`, `test_sector_beta_keys_match_fme_sectors`, `test_build_equity_coupling_reproducible_and_demeaned`, `test_equity_coupling_sign_sanity`, `test_bank_policy_targets_track_and_default_unchanged`, `test_fx_sector_tilt_demeaned_and_signed`, `test_foreign_rate_reproducible_and_nonnegative`, `test_macro_couple_subsumes_flight_pressure_no_double_count`  
**Imports** `synthetic/bank.py`, `synthetic/macro.py`, `synthetic/securities.py`, `synthetic/world.py`  

#### `synthetic/tests/test_microstructure.py` {#mod-synthetic-tests-test-microstructure-py}

Opt-in intraday L2 books + market-maker streams.

**212 LOC** · module `synthetic.tests.test_microstructure`  
**Classes** `TestTapeNeutrality`, `TestStreamsAreActuallyProduced`, `TestTheBudgetGuard`, `TestItRefusesTheWrongPath`, `TestDeterminism`  
**Functions** `baseline`, `scoped`, `test_the_world_docstring_no_longer_claims_l2_unconditionally`  
**Imports** `synthetic/microstructure.py`, `synthetic/world.py`  

#### `synthetic/tests/test_news.py` {#mod-synthetic-tests-test-news-py}

Tests for the synthetic news engine (news.py) and its price coupling.

**274 LOC** · module `synthetic.tests.test_news`  
**Classes** `TestEngine`, `TestImpacts`, `TestPriceCoupling`, `TestEarningsDividendLink`, `TestHelpers`, `TestF3ExtendedTaxonomy`  
**Functions** `securities`  
**Imports** `synthetic/bank.py`, `synthetic/corporate_actions.py`, `synthetic/news.py`, `synthetic/prices.py`, `synthetic/securities.py`, `synthetic/trading_days.py`, `synthetic/world.py`  

#### `synthetic/tests/test_performance.py` {#mod-synthetic-tests-test-performance-py}

Performance regression tests for synthetic-world generation + persistence.

**141 LOC** · module `synthetic.tests.test_performance`  
**Classes** `TestGenerationBudgets`, `TestPersistenceBudgets`  
**Functions** `world`, `test_print_timings_for_diagnosis`  
**Imports** `synthetic/batch.py`, `synthetic/persistence.py`, `synthetic/world.py`  

#### `synthetic/tests/test_persistence.py` {#mod-synthetic-tests-test-persistence-py}

Tests for `frontier_market.synthetic.persistence`.

**272 LOC** · module `synthetic.tests.test_persistence`  
**Classes** `TestMarketDictRoundTrip`, `TestMarketDictErrors`, `TestSaveLoadFile`, `TestRoundTripWithoutBank`, `TestLifecycleAndMacroFields`, `TestNewsAndFxRoundTrip`  
**Functions** `small_world`, `test_a_buyback_programs_resolution_price_round_trips`, `test_dividend_payment_date_and_special_flag_round_trip`, `news_fx_world`  
**Imports** `core/corporate_actions/__init__.py`, `synthetic/corporate_actions.py`, `synthetic/lifecycle.py`, `synthetic/persistence.py`, `synthetic/world.py`  

#### `synthetic/tests/test_persistence_parquet.py` {#mod-synthetic-tests-test-persistence-parquet-py}

Tests for parquet-format persistence + round-trip parity with JSON.

**204 LOC** · module `synthetic.tests.test_persistence_parquet`  
**Classes** `TestDailyOnlyParquet`, `TestIntradayParquet`, `TestSubMinuteAutoForce`, `TestValidation`  
**Functions** `world_daily_only`, `world_intraday`  
**Imports** `synthetic/persistence.py`, `synthetic/world.py`  

#### `synthetic/tests/test_prices.py` {#mod-synthetic-tests-test-prices-py}

Tests for `frontier_market.synthetic.prices`.

**241 LOC** · module `synthetic.tests.test_prices`  
**Classes** `TestPriceSimulatorDeterminism`, `TestPriceSimulatorEdgeCases`, `TestPriceSimulatorCount`, `TestOHLCVBarInvariants`, `TestNormalBoardLimitClamp`, `TestTradingDayAdvancement`, `TestVolumeScaling`  
**Imports** `core/regulatory/listing_segment.py`, `synthetic/prices.py`, `synthetic/securities.py`  

#### `synthetic/tests/test_reproducibility_all.py` {#mod-synthetic-tests-test-reproducibility-all-py}

Comprehensive reproducibility regression test for `frontier_market.synthetic`.

**362 LOC** · module `synthetic.tests.test_reproducibility_all`  
**Functions** `canon`, `fp`, `world_fp`, `test_generator_reproducible`, `test_world_reproducible`, `test_world_macro_groundtruth_reproducible`, `test_legacy_snapshot_defaults`, `test_cross_process_world_identical`  
**Imports** 12 modules — `synthetic/` (12). *(full list in the manifest)*  
**Imported by** `simulation/tests/test_run_fingerprint.py`  

#### `synthetic/tests/test_securities.py` {#mod-synthetic-tests-test-securities-py}

Tests for `frontier_market.synthetic.securities`.

**280 LOC** · module `synthetic.tests.test_securities`  
**Classes** `TestSyntheticSecuritiesDeterminism`, `TestSyntheticSecuritiesCount`, `TestISINFormat`, `TestSyntheticSecuritiesUniqueness`, `TestSyntheticSecuritiesSectors`, `TestSyntheticSecuritiesNumerics`, `TestSyntheticSecuritiesListingSegment`, `TestSyntheticSecurityToSecurityListing`, `TestSyntheticSecuritiesPassFrontierMarketRules`  
**Imports** `core/regulatory/board_lots.py`, `core/regulatory/listing_segment.py`, `core/regulatory/timeline.py`, `synthetic/securities.py`  

#### `synthetic/tests/test_stylized_facts.py` {#mod-synthetic-tests-test-stylized-facts-py}

Tests for `frontier_market.synthetic.stylized_facts`.

**526 LOC** · module `synthetic.tests.test_stylized_facts`  
**Classes** `TestEstimators`, `TestDailyBattery`, `TestIntradayBattery`, `TestDailyClusteringPropagation`, `TestReportSemantics`, `TestTheBatteryGate`, `TestW4PropagationAtPower`, `TestTheBatteryCurves`, `TestUntradedDays`  
**Functions** `daily_clustered_world`, `daily_gaussian_world`, `intraday_world`, `report_worlds_seed0`, `intraday_up_clustered_world`, `intraday_up_baseline_world`  
**Imports** `synthetic/calibration.py`, `synthetic/stylized_facts.py`, `synthetic/tests/shared_worlds.py`, `synthetic/world.py`  

#### `synthetic/tests/test_tickers.py` {#mod-synthetic-tests-test-tickers-py}

Tests for `frontier_market.synthetic.tickers`.

**138 LOC** · module `synthetic.tests.test_tickers`  
**Classes** `TestTickerGeneratorDeterminism`, `TestTickerGeneratorCorrectness`, `TestTickerGeneratorFallback`, `TestTickerGeneratorReset`, `TestTickerGeneratorErrors`, `TestTickerGeneratorCrossSeed`  
**Imports** `synthetic/tickers.py`  

#### `synthetic/tests/test_turnover_calibration.py` {#mod-synthetic-tests-test-turnover-calibration-py}

`turnover_ratio` sets the median, not the mean.

**106 LOC** · module `synthetic.tests.test_turnover_calibration`  
**Functions** `daily_turnover`, `test_median_daily_turnover_matches_the_configured_ratio`, `test_mean_daily_turnover_is_inflated_by_the_predicted_factor`, `test_annualized_turnover_brackets_the_documented_figures`  
**Imports** `synthetic/__init__.py`, `synthetic/prices.py`, `synthetic/world.py`  

#### `synthetic/tests/test_validation_ablation_knobs.py` {#mod-synthetic-tests-test-validation-ablation-knobs-py}

The validation-ablation knobs: `market_return_ar1`, `garch_leverage_inverted`.

**203 LOC** · module `synthetic.tests.test_validation_ablation_knobs`  
**Functions** `test_defaults_are_bit_identical_to_not_passing_the_knobs`, `test_ar1_zero_is_bit_identical_even_with_clustering_off`, `test_inverted_leverage_is_inert_without_vol_clustering`, `test_ar1_raises_linear_autocorrelation_and_can_violate_the_fact`, `test_inverted_leverage_flips_the_sign_of_the_leverage_correlation`, `test_ar1_also_moves_the_clustering_statistic_and_that_is_expected`, `test_market_return_ar1_rejects_nonstationary_values`, `test_inverted_leverage_keeps_the_variance_process_valid`, `test_uniform_tick_rules_override_BOTH_methods`, `test_uniform_tick_size_is_inert_by_default_and_bites_when_set`, `test_uniform_tick_size_has_no_effect_on_a_daily_only_world`  
**Imports** `core/regulatory/tick_sizes.py`, `synthetic/prices.py`, `synthetic/stylized_facts.py`, `synthetic/world.py`  

#### `synthetic/tests/test_validation_report.py` {#mod-synthetic-tests-test-validation-report-py}

The stylized-fact validation report runs end to end from its command line.

**32 LOC** · module `synthetic.tests.test_validation_report`  
**Functions** `test_the_command_line_writes_only_json_and_markdown`  
**Imports** `synthetic/__init__.py`, `synthetic/validation_report.py`  

#### `synthetic/tests/test_world.py` {#mod-synthetic-tests-test-world-py}

Tests for `frontier_market.synthetic.world`.

**283 LOC** · module `synthetic.tests.test_world`  
**Classes** `TestSyntheticMarketGenerate`, `TestSyntheticMarketDeterminism`, `TestSyntheticMarketEdgeCases`, `TestSyntheticMarketIntegration`, `TestSimulatorCadenceNotice`  
**Imports** `core/regulatory/board_lots.py`, `core/regulatory/timeline.py`, `synthetic/bank.py`, `synthetic/indices.py`, `synthetic/prices.py`, `synthetic/securities.py`, `synthetic/world.py`  

#### `synthetic/tests/test_world_sync.py` {#mod-synthetic-tests-test-world-sync-py}

Synchronization tests: golden bit-identity, unified date axis, intraday.

**208 LOC** · module `synthetic.tests.test_world_sync`  
**Classes** `TestGoldenBitIdentity`, `TestTradingDays`, `TestUnifiedAxis`, `TestIntradayCoupling`, `TestVolumeReturnCoupling`, `TestRealismPreset`, `TestMpcDates`  
**Imports** `synthetic/bank.py`, `synthetic/persistence.py`, `synthetic/prices.py`, `synthetic/securities.py`, `synthetic/trading_days.py`, `synthetic/world.py`  

### `tests/` — 16 modules, 3,084 LOC

#### `tests/__init__.py` {#mod-tests-init-py}

Tests for the frontier_market package (core, engine, config).

**1 LOC** · module `tests`  
**Imported by** `tests/test_document_pdfs_are_current.py`, `tests/test_market_design_is_current.py`  

#### `tests/test_bid_ask_spread.py` {#mod-tests-test-bid-ask-spread-py}

Tests for frictions/bid_ask_spread.py (the bid-ask spread model).

**198 LOC** · module `tests.test_bid_ask_spread`  
**Classes** `TestTickSize`, `TestRoundToTick`, `TestBidAskQuote`, `TestFMEBidAskSpreadModel`, `TestExecutionPrice`, `TestEffectiveCost`, `TestModuleLevelConvenience`, `TestTierRanking`  
**Imports** `frictions/bid_ask_spread.py`  

#### `tests/test_cross_module_guards.py` {#mod-tests-test-cross-module-guards-py}

Guards that do not belong to one leaf module's own test file:.

**169 LOC** · module `tests.test_cross_module_guards`  
**Classes** `TestSyntheticLiquidityKnobs`, `TestEraAwareIndexEngine`, `TestReportRoundTrip`, `TestMiscAccessors`  
**Imports** `participants/registry.py`, `simulation/__init__.py`, `simulation/loop.py`, `simulation/scenario.py`, `simulation/tape.py`, `synthetic/prices.py`, `synthetic/world.py`  

#### `tests/test_dated_fee_schedule.py` {#mod-tests-test-dated-fee-schedule-py}

The dated fee schedule and the era rosters resolve to the values in the configuration.

**279 LOC** · module `tests.test_dated_fee_schedule`  
**Functions** `test_an_equity_trade_costs_something`, `test_statutory_fees_follow_the_schedule_in_force`, `test_day_trading_pays_the_rebated_exchange_fee`, `test_day_trading_starts_on_22_november_2021`, `test_day_trading_without_standard_brokerage_rates_raises`, `test_era_rosters_follow_the_era_profile`, `test_the_exchange_scales_charge_by_share_price`, `test_the_1995_scale_is_marginal_with_a_minimum`, `test_compensation_levies_start_in_july_1995`, `test_the_regulators_transaction_fee_starts_in_july_1997`, `test_the_commission_cap_follows_each_statutory_schedule`, `test_the_2012_amendment_only_renames_a_fund`, `test_vat_on_brokerage_follows_its_dated_table`, `test_each_side_pays_the_contract_note_duty`, `test_the_contract_note_duty_reads_the_value_to_the_cent`, `test_transfer_duty_and_contract_note_amounts_rise_on_the_same_day`, `test_the_2025_schedule_keeps_the_2016_values`, `test_every_day_a_charge_changes_is_a_schedule_date`  
**Imports** `core/regulatory/__init__.py`, `frictions/fees.py`, `participants/registry.py`  

#### `tests/test_docstring_examples.py` {#mod-tests-test-docstring-examples-py}

Every docstring example in the package runs and prints what it says.

**58 LOC** · module `tests.test_docstring_examples`  
**Functions** `test_the_walk_finds_the_examples`, `test_docstring_examples_run_as_documented`  

#### `tests/test_document_pdfs_are_current.py` {#mod-tests-test-document-pdfs-are-current-py}

The PDFs of the sources, design and plain-language documents match their Markdown.

**69 LOC** · module `tests.test_document_pdfs_are_current`  
**Functions** `builder`, `test_the_pdf_is_built_from_this_markdown`, `test_each_build_sets_the_pdfs_file_identifier_from_its_content`, `test_every_document_built_to_pdf_is_tested`  
**Imports** `tests/__init__.py`, `tests/test_technical_reference_is_current.py`  

#### `tests/test_engine.py` {#mod-tests-test-engine-py}

Unit tests for the fee engine, the bid-ask spread model and the YAML loader.

**152 LOC** · module `tests.test_engine`  
**Classes** `TestFeeEngine`, `TestBidAskSpread`, `TestConfigLoader`  
**Imports** `engine/__init__.py`, `engine/loader.py`, `frictions/__init__.py`, `frictions/bid_ask_spread.py`, `frictions/fees.py`  

#### `tests/test_figures_are_current.py` {#mod-tests-test-figures-are-current-py}

The documentation's figures and their tables are current.

**111 LOC** · module `tests.test_figures_are_current`  
**Functions** `builder`, `report_worlds_seed0`, `png_chunks`, `test_every_table_matches_the_package`, `test_every_figure_is_drawn_linked_and_present`, `test_each_diagram_is_the_export_of_its_current_page`, `test_no_figure_carries_a_text_chunk`  
**Imports** `synthetic/tests/shared_worlds.py`  

#### `tests/test_fme_explained_is_current.py` {#mod-tests-test-fme-explained-is-current-py}

`docs/FME_EXPLAINED.md` and its diagrams state what the code does.

**296 LOC** · module `tests.test_fme_explained_is_current`  
**Functions** `long_date`, `year_of_first_day`, `plain`, `tokens`, `guide_text`, `page_labels`, `facts`, `default_run`, `expected`, `test_the_diagram_file_has_the_three_pages`, `test_every_date_and_number_is_computed_from_the_code`, `test_the_guide_states_every_fact`, `test_each_page_states_its_facts`, `test_who_may_trade_from_when`, `test_a_default_run_seats_the_kinds_the_guide_names`, `test_the_first_year_is_the_first_a_run_can_use`, `test_the_market_the_rules_follow_points_to_the_sources_document`  
**Imports** `__init__.py`, `core/regulatory/__init__.py`, `core/regulatory/era_profile.py`, `core/settlement/buyin.py`, `core/slb/market.py`, `frictions/fees.py`, `participants/registry.py`, `simulation/scenario.py`  

#### `tests/test_maker_taker.py` {#mod-tests-test-maker-taker-py}

Unit tests for the maker/taker exchange-access fee policy.

**192 LOC** · module `tests.test_maker_taker`  
**Classes** `TestSchedule`, `TestPerFillArithmetic`, `TestBudgetAccounting`, `TestQuote`, `TestTwoSidedBudget`  
**Imports** `frictions/maker_taker.py`  

#### `tests/test_market_design_is_current.py` {#mod-tests-test-market-design-is-current-py}

`docs/MARKET_DESIGN.md` must agree with the code and with the documents it cites.

**114 LOC** · module `tests.test_market_design_is_current`  
**Functions** `design_text`, `test_every_cited_path_and_symbol_exists`, `test_academic_citations_link_to_their_references`, `test_the_sources_documents_citations_link_to_their_references`, `test_every_section_pointer_resolves`  
**Imports** `tests/__init__.py`, `tests/test_technical_reference_is_current.py`  

#### `tests/test_regulatory_accuracy.py` {#mod-tests-test-regulatory-accuracy-py}

Comprehensive Regulatory Accuracy Tests — Tests each rule implementation against the rule it follows.

**555 LOC** · module `tests.test_regulatory_accuracy`  
**Classes** `TestReferencePriceEngine`, `TestTradingSessions`, `TestBlockTrade`, `TestListingSegments`, `TestOrderTypes`, `TestNewlyListed`, `TestPriceLimits`, `TestCalendarAndSettlement`, `TestTimelineEras`, `TestSecuritiesRegistry`, `TestEndToEnd`  
**Imports** 14 modules — `core/` (2), `core/data/` (1), `core/orderbook/` (1), `core/regulatory/` (8), `core/settlement/` (1), `frictions/` (1). *(full list in the manifest)*  

#### `tests/test_reproducible_defaults.py` {#mod-tests-test-reproducible-defaults-py}

Default-constructed components must not read the wall clock.

**93 LOC** · module `tests.test_reproducible_defaults`  
**Classes** `TestFeeEngineDefaultDate`, `TestMarketImpactDefaultDate`  
**Imports** `frictions/fees.py`, `frictions/market_impact.py`  

#### `tests/test_resolver.py` {#mod-tests-test-resolver-py}

Tests for engine/resolver.py (effective-date resolution).

**98 LOC** · module `tests.test_resolver`  
**Classes** `TestParse`, `TestIsActive`, `TestResolveEffectiveItem`  
**Imports** `engine/resolver.py`  

#### `tests/test_standalone.py` {#mod-tests-test-standalone-py}

Standalone / single-import-tree guard for frontier_market.

**105 LOC** · module `tests.test_standalone`  
**Functions** `test_frontier_market_source_has_no_external_imports`, `test_the_own_name_follows_the_layout`, `test_guard_detects_a_forbidden_import`, `test_vendored_infrastructure_present`  

#### `tests/test_technical_reference_is_current.py` {#mod-tests-test-technical-reference-is-current-py}

`docs/FRONTIER_MARKET_TECHNICAL_REFERENCE.md` must agree with the code.

**594 LOC** · module `tests.test_technical_reference_is_current`  
**Functions** `load_builder`, `builder`, `manifest`, `md_text`, `test_front_matter_counts_match_the_code`, `test_front_matter_version_matches_the_package`, `test_the_builder_syncs_every_version_line`, `test_document_control_fingerprint_matches_the_tree`, `test_manifest_is_byte_identical_to_a_fresh_generation`, `test_generated_regions_are_current`, `test_every_generator_has_a_region`, `test_prose_arities_match_the_entry_point_tables`, `test_every_cited_path_exists`, `test_bare_filename_citations_are_unambiguous`, `test_every_cited_symbol_is_defined_by_the_file_it_is_cited_from`, `test_compendium_covers_every_live_and_test_module`, `test_compendium_entry_count_matches_the_counts_table`, `test_academic_citations_link_to_their_references`, `citation_problems`, `test_docs_is_not_an_importable_package`, `test_the_pdf_is_built_from_this_markdown`, `test_the_builder_check_mode_reports_current`  
**Imported by** `tests/test_document_pdfs_are_current.py`, `tests/test_market_design_is_current.py`  

### `tests/stress/` — 2 modules, 212 LOC

#### `tests/stress/__init__.py` {#mod-tests-stress-init-py}

Stress-scenario harness.

**1 LOC** · module `tests.stress`  

#### `tests/stress/test_market_survives_stress.py` {#mod-tests-stress-test-market-survives-stress-py}

Stress harness: does the market survive adverse conditions?.

**211 LOC** · module `tests.stress.test_market_survives_stress`  
**Classes** `TestAHealthyConfigurationStaysHealthy`, `TestKnownStressorsDegradeInTheRightDirection`, `TestTheDeadMarketDetectorIsNotVacuous`  
**Functions** `healthy`  
**Imports** `simulation/market_health.py`, `simulation/scenario.py`  

### `viz/tests/` — 3 modules, 525 LOC

#### `viz/tests/__init__.py` {#mod-viz-tests-init-py}

**0 LOC** · module `viz.tests`  

#### `viz/tests/test_plots.py` {#mod-viz-tests-test-plots-py}

The figures of `frontier_market.viz`: their structure and their numbers.

**465 LOC** · module `viz.tests.test_plots`  
**Functions** `test_prices_are_rebased_to_100_above_volume`, `test_a_day_a_name_does_not_trade_breaks_its_line`, `test_price_arguments_are_checked`, `test_a_mask_of_the_wrong_length_or_a_name_that_never_trades_raises`, `test_equity_is_indexed_to_the_pre_run_value_and_drawdown_runs_from_the_peak`, `test_equity_takes_one_report_or_a_sequence_labeled_by_seat`, `test_an_equity_curve_without_its_pre_run_value_or_base_raises`, `test_market_health_draws_the_deciles_and_ranks_the_seats`, `test_market_health_needs_a_report`, `daily_world`, `intraday_world`, `test_a_daily_world_draws_the_autocorrelation_panel_from_the_battery`, `test_an_intraday_world_adds_kurtosis_and_the_session_profile`, `test_a_world_without_enough_daily_bars_raises`, `test_the_rule_steps_are_the_schedules`, `test_the_rules_figure_draws_each_rule_on_one_date_axis`, `test_a_range_before_1954_shows_the_dealer_market`, `test_rule_arguments_are_checked`, `test_the_cost_steps_equal_a_scan_of_every_day`, `test_every_fee_component_falls_in_one_cost_group`, `test_an_unknown_fee_component_raises`, `test_the_cost_figure_stacks_the_groups_for_a_buy_and_a_sell`, `test_cost_arguments_are_checked`, `test_the_palette_is_the_checked_one`, `test_a_callers_settings_change_neither_the_figure_nor_its_file`, `test_no_function_loads_pyplot`, `test_save_figure_writes_the_same_bytes_with_no_stamp`, `test_save_figure_refuses_a_format_it_cannot_clean`  
**Imports** 12 modules — `(root)/` (1), `core/regulatory/` (2), `frictions/` (1), `participants/` (1), `simulation/` (3), `synthetic/` (2), `viz/` (2). *(full list in the manifest)*  

#### `viz/tests/test_viz_imports.py` {#mod-viz-tests-test-viz-imports-py}

`frontier_market.viz` imports without matplotlib, and a plot then names the extra.

**60 LOC** · module `viz.tests.test_viz_imports`  
**Functions** `test_the_package_imports_without_matplotlib_and_a_plot_names_the_extra`, `test_the_step_functions_need_no_matplotlib`  
**Imports** `__init__.py`

<!-- END GENERATED: compendium-tests -->

## Appendix F --- Machine-readable manifest {#appendix-f}

`docs/frontier_market.capabilities.json` is the machine-readable companion to
this document, generated from the same extraction. Top-level keys:

| Key | Contents |
| :--------------------- | :------------------------------------------------------------------- |
| `schema_version` | manifest schema version (currently `1`) |
| `package`, `package_version` | package identity |
| `source_fingerprint` | SHA-256 provenance handle (Section 1.5) |
| `counts` | every count in Section 2.1 |
| `eras` | all fields of all `EraProfile` records |
| `archetypes` | all archetype records including constraints and risk limits |
| `behaviors`, `scenarios` | registered names |
| `public_api` | `__all__` per subpackage |
| `enums` | members of every indexed enumeration |
| `entry_points` | parameter name, annotation, default and requiredness |
| `frozen_baselines` | the committed run fingerprints |
| `config_inventory` | YAML and JSON data files |
| `modules` | per-module path, dotted name, kind, LOC, summary, classes, functions, imports, importers |

It is canonical JSON --- sorted keys, fixed separators --- so it is byte-stable
across runs and diffs cleanly. The counts echoed as a machine-readable block:

<!-- BEGIN GENERATED: frontmatter-counts -->

```json
{
  "archetypes": 11,
  "behaviors": 13,
  "eras": 10,
  "loc_live": 45014,
  "loc_test": 34608,
  "modules_live": 167,
  "modules_live_excluding_dunder_init": 138,
  "modules_test": 173,
  "modules_total": 340,
  "package_version": "0.1.1",
  "public_api_names": 355,
  "roster_presets": 4,
  "source_fingerprint": "70ae3eedbec753eb802ff417c34e3649c863f837ced00fcd310f7c02d2676777",
  "subpackages_documented": 26
}
```

<!-- END GENERATED: frontmatter-counts -->

## Appendix G --- Rebuilding this document {#appendix-g}

From the folder that contains `frontier_market/`, with the dependencies
installed. The PDF also needs `pandoc`, `tectonic` and the fonts Liberation Serif
and DejaVu Sans Mono; a PDF that must match another build byte for byte needs the
same versions of each.

```bash
# Regenerate the Markdown's generated regions and the JSON manifest.
python frontier_market/docs/build_reference.py

# ...and build this PDF and those of the sources, design and plain-language
# documents (pandoc + tectonic).
python frontier_market/docs/build_reference.py --pdf --docs-pdf

# Check without writing; exit code 1 means the artifacts are stale.
python frontier_market/docs/build_reference.py --check

# The currency guard.
python -m pytest frontier_market/tests/test_technical_reference_is_current.py -q
```

Prose outside the `<!-- BEGIN GENERATED: … -->` / `<!-- END GENERATED: … -->`
markers is hand-authored and is never touched by the generator. Editing inside a
marked region is pointless --- the next build overwrites it.

**Toolchain.** `pandoc` (3.9 verified) and `tectonic` are required for the PDFs;
neither is a package dependency, because the simulator does not need them.

**Each PDF names what it was built from.** The line under the title, and the PDF's
Subject field, read `Version X · SHA-256` and the first 12 hex digits of a SHA-256 over
the document's Markdown, then its images. The currency guard recomputes the value and
fails on a PDF built from an older Markdown. This document's Markdown carries the source
fingerprint and the module counts, so any change to the code changes it: rebuild the PDF
with `--pdf` before running the suite.

---

*End of document.*
