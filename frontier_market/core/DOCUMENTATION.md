# frontier_market/core — Core Market Simulation Engine

The `core/` package implements FME's equity exchange: its trading rules, market
microstructure and compliance checks. The rules follow R2025 and R2023, the trading rules
the sources document cites (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`); everything else in
the package reads them from here.

## Architecture

```
exchange_session ──→ simulator + intraday_session (THE turnkey entry point)
simulator.py ──→ regulatory, orderbook, boards, settlement, agents
intraday_session ──→ simulator (drives it through a session; see below)
boards       ──→ regulatory, orderbook
orderbook    ──→ regulatory.trading_sessions (OrderValidity)
settlement   ──→ regulatory.calendar
agents       ──→ regulatory, orderbook
data         ──→ regulatory.listing_segment
corp_actions ──→ indices.engine (TYPE_CHECKING)
indices      ──→ regulatory (TYPE_CHECKING)
slb          ──→ (self-contained)
regulatory   ──→ (self-contained, foundational)
```

## Entry Point

**`build_exchange_session`** (`exchange_session.py`) — the turnkey driver, and
what you almost certainly want. It stands to `Simulator` as
`simulation.build_scenario` stands to `MarketSimulation`: assemble a configured
exchange for a date, seat agents that actually trade, drive a session, return a
report.

```python
from frontier_market.core import build_exchange_session

report = build_exchange_session(
    session_date=date(2024, 6, 19),
    securities={"MZIM": 100.0, "KIBE": 50.0},
    seed=7,
).run()

report.n_trades, report.volume, report.closes
report.counterparties()   # [(buyer, seller), ...] -- see below
report.presence           # quote-obligation presence (2014+ only)
```

**`Simulator`** (`simulator.py`) — the exchange itself; the coordinator that
composes all sub-packages. Factory: `Simulator.for_date(date_str)`. Methods:
`submit_order()`, `run_opening_auction()`, `get_market_state()`,
`add_security()`. Drive it directly when you need control the turnkey builder
does not expose.

### What the exchange path provides

It provides two things the daily tape loop **cannot**:

- **Bilateral counterparties.** Only a matched book yields a real
  (buyer, seller) pair. The topology differs by era:

  | era | counterparty topology |
  |---|---|
  | 2024 `CONTINUOUS_LOB` | takers vs the maker |
  | 1985 `CALL_OVER` | includes taker-to-taker crosses |
  | 1940 `OTC_DEALER` | **a star** — every trade against `DEALER` |

  Any counterparty-network analysis has exactly one honest source, and this is
  it (FME models no ring detection).
- **Quote-presence measurement.** `QuoteObligation` needs a clock and a book.
  `report.presence` is `None` before 2014 — a modeled absence (no formal
  makers existed to bear an obligation), not a gap.

**It must never be wired into `MarketSimulation`.** The daily loop's
exact-counterfactual property (from 11 September 2006, or with the era off)
depends on participants not moving each other's prices; an order-book session
is the opposite by construction. The two models
answer different questions and are kept side by side;
`test_exchange_session.py::test_the_daily_loop_is_untouched_by_this_module`
enforces the separation.

### Gotchas

- **`Simulator.trades` is the only complete trade log.** Walking
  `board.trades` misses the OTC dealer path entirely, because
  `_submit_dealer` has no book to append to: a pre-1954 session read that way
  reports **no trades while its reference prices visibly move**.
  `_record_trade` is the single funnel for all three matching modes; use it.
- **`_submit_dealer` never reads the order's limit price.** A limit order in a
  pre-1954 era fills at the dealer's price whatever limit the caller set, with
  no error and no warning.
- **The OTC reference price is unbounded.** No price limit is applied on the
  dealer path and each fill re-anchors the reference, so the reference follows
  a random walk with wide OTC steps (not a ratchet, and not an artifact of
  one-sided flow). `Timeline.normal_board_limit_pct` reports 0.10 for
  pre-1954, a stylized value with no source (the call-over eras' 15 % is the
  floor's), so it is not a modeled fact about a gentleman's-agreement market
  with no exchange to impose a band, and the dealer path does not apply it.
- **No takers means no trades.** `build_exchange_session` raises rather than
  returning a session whose makers quote into a vacuum.
- **A session starts only on a trading day.** `Simulator.start_trading_day`
  raises on a weekend or a public holiday in FME's calendar
  (`TradingSessionRules.is_trading_day`, the calendar that dates every order's
  expiry). A DAY order entered on a holiday would otherwise expire at the next
  trading day's close and carry into that session. The tests and examples use
  19 June 2024 (17 June 2024 is a public holiday, Eid al-Adha).

## Two closing prices, and they disagree

`Simulator` can compute the session close two different ways. **Which one you
get changes the next day's price limits**, because the close is what
`regulatory_engine.set_previous_close()` receives.

| | `reference_price_engine=None` (default) | `reference_price_engine=ReferencePriceEngine()` |
| --- | --- | --- |
| Source | `BoardManager.get_main_board_price()` — the **last trade**, else the mid, on the board the security trades on (the recovery board while it is on it) | **VWAP** of the session |
| Tick rounding | no | yes |
| Clamped to daily price limits | no | yes |
| 100-share closing threshold | no | yes |
| Odd-lot, block-trade and buy-in prints | **excluded** | **excluded** (`BoardType.sets_average_price`) |

The default satisfies **none** of the rules that `reference_price.py`
implements (R2025 Rules 7.6.1 to 7.6.6); the rule-faithful engine is opt-in. The daily tape-driven
loop (`simulation.MarketSimulation`) never touches `Simulator`, so neither
setting affects it.

Measured on identical flow (`reference_price=100.0`, then 92.0 x 300 on NORMAL
and 108.0 x 100 on NORMAL): default close **108.0**, engine close **96.0**. With
the second leg at 50 shares instead, it routes to `ODD_LOTS` and neither close
counts it: default **92.0**; the engine's VWAP of its one trade is also
**92.0** (no rule keeps the previous reference after a single trade). Pinned by
`core/tests/test_reference_price_wiring.py`.

### The era trap

VWAP contribution is gated by `Simulator._contributes_to_reference_price()`,
which is **era-aware by design**. `TradingSession.allows_execution` is
`self == REGULAR`, and `REGULAR` exists only in `CONTINUOUS_LOB` eras: it is
`False` in **every** phase of the call-over and OTC eras. Gating on it would
record no trades before 11 September 2006, with no test failing and no error. The gate is therefore
`is_continuous_trading()` under `CONTINUOUS_LOB` (so the opening auction does
not contribute, per the cited rule) and `effective_matching_mode() != "NONE"`
otherwise (the call, or the dealer window, is the market in those eras).

### Assumptions

- **Which trades set the average price.** Normal and recovery-board trades do;
  odd lots, buy-ins and block trades do not (`BoardType.sets_average_price`,
  read by `Simulator._record_trade` for the engine close and the block-trade
  reference). The source rulebook keeps odd-lot and buy-in prices out of the
  average price and reports block trades off market, outside the market
  statistics; a recovery security is banded on its own average price (the
  sources document, `docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 2.6).
  The default close reads the board the security trades on, so a recovery
  security's close follows its trades (trades at 103 and 104 move it from 100.0
  to 104.0). Pinned by `TestOddLotsAreNotCounted` and the recovery tests in
  `core/tests/test_core_integration.py`.
- **Newly-listed status is tracked in two places.** `PriceLimitRules.
  is_newly_listed` / `add_newly_listed` and `ReferencePriceEngine.newly_listed`
  are separate vocabularies over the same concept. They are **not** merged: a
  blind merge across two vocabularies of this kind can disable every rule that
  reads one of them.
- **The block-trade reference is a rolling one-month VWAP.**
  `PriceLimitRules.get_limits()` reads `block_trade_reference_prices` for
  `BoardType.BLOCK_TRADE`; `Simulator.end_trading_day` publishes a rolling
  21-session VWAP of the trades that set the average price. The rules say
  "average price ... for the last one month" without saying how it is
  weighted; volume weighting is a modeling choice.

## `intraday_session.py` — Session Driver (top-level module)

Advances the exchange-grade `Simulator` through a trading day: owns the clock,
detects phase transitions, ticks registered agents, and collects trades. It is
the driver for two capabilities:

- **Quote presence** — `QuoteObligation.tick_presence` is datetime-driven, so
  presence needs a session clock. See `agents/presence_harness.py`.
- **Bilateral counterparties** — only the order book yields a genuine
  buyer/seller pair (`Trade.buyer_trader_id` / `seller_trader_id`). The daily
  tape-driven `MarketSimulation` cannot supply one in any era.

**Scope — do not wire this into `MarketSimulation`.** The daily loop's defining
property is that, from 11 September 2006 (or with the era off), participants do
not move each other's prices, which is what makes counterfactual replay exact.
An order-book session is the opposite by construction (agents interact). The two
execution models are kept side by side.

## Clock invariant (`Simulator.set_time` is the only clock)

`Simulator.set_time()` — and therefore `advance_time()` — is the single source
of simulated time. It drives three things, and all three must stay in step:

1. `self.current_time`
2. `RegulatoryEngine.set_simulation_time()` — halt expiry, session lookup,
   order validation, MM registration/compliance dates
3. every `BoardManager.set_time()` — which propagates to each `OrderBook` and
   `MatchingEngine`, and is what stamps `Order.submit_time`

Each propagation carries a guarantee:

- **The regulatory clock** → market halts expire (`is_market_halted` compares
  the current time with `halt_until`), and session rules apply: an order
  entered during `PRE_TRADING` does not execute. Quote presence is measured
  against it.
- **The book clocks** → `Order.submit_time` is simulated time, so identical
  runs produce identical timestamps. Matching does not depend on them: price
  levels are FIFO by insertion order (a deque), not sorted on `submit_time`.

**If you add a component that holds its own clock, wire it into `set_time`.**
Anything reading time from elsewhere will desynchronize without an error.

Note `start_trading_day()` opens the day at **08:45 = PRE_TRADING**. Advance
into the continuous open before submitting orders; pre-trading orders are
correctly rejected.

## Sub-Packages

### regulatory/ — Timeline-Aware Rules Engine (10 modules)

FME's trading rules across 10 eras (PRE_1954 through POST_JULY_2025), driven by
the `EraProfile` registry. See
[regulatory/DOCUMENTATION.md](regulatory/DOCUMENTATION.md).

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `era_profile.py` | `EraProfile` (dataclass), `MatchingMode`, `ERA_PROFILES`, `get_era_profile()` | Single per-era parameter table (registry); date-to-profile resolution |
| `timeline.py` | `Timeline` (Enum, 10 eras), `get_timeline()` | Stable era identifiers; properties delegate to the active `EraProfile` |
| `engine.py` | `RegulatoryEngine`, `ValidationResult` | Central coordinator composing all regulatory modules. Factory: `.for_date()` |
| `board_lots.py` | `BoardType` (7 types), `BoardLotRules` | Order routing to Normal/Odd/Block/Recovery boards. Block trade two-path test |
| `tick_sizes.py` | `TickSizeRules` | 6-tier bidding advance table (0.01–5.00 FMU). `get_tick_size()`, `round_to_tick()` |
| `price_limits.py` | `PriceLimitRules` | Daily limits: ±10% Normal, ±5% Recovery, ±30% Block Trade. Holds security and market-wide halts; `IndexEngine` decides the market-wide one |
| `trading_sessions.py` | `TradingSession` (7 phases), `OrderValidity` (5 types), `TradingSessionRules` | Session boundaries, order entry/execution permissions |
| `reference_price.py` | `ReferencePriceEngine`, `TradeSummary` | VWAP. Handles newly listed, ETF NAV. **Opt-in on `Simulator` — read "Two closing prices" above before using either.** |
| `listing_segment.py` | `ListingSegment` (4 segments), `SecurityListing` | main/growth restricted/unrestricted |
| `calendar.py` | `MarketCalendar` | Frontier public holidays (12 incl. movable Eid/Easter), `add_business_days()` for T+3 |

### orderbook/ — Limit Order Book Engine (6 modules)

Full LOB with price/time priority, iceberg orders, self-trade prevention.

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `order.py` | `OrderSide`, `OrderType` (9 types), `OrderStatus`, `Order` | Order specification with uuid, price, qty, visible_qty, trader_id |
| `price_level.py` | `PriceLevel` | FIFO deque at a single price with cached `total_quantity`, `visible_quantity` (what depth shows) and `order_count`, kept right after each fill (`record_fill`) |
| `book.py` | `SortedPriceLevels`, `OrderBook`, `Trade` | Per-security book with bid/ask sides, O(log n) sorted price ladder |
| `matching.py` | `AuctionResult`, `MatchingEngine` | Continuous matching, opening/closing auction (max-volume algorithm), stop activation |
| `call_over.py` | `CallOverIntent`, `CallOverFill`, `CallOverResult`, `clear_call_over` | Single-price call auction for the call-over eras (maximum matched volume within a band around the reference price) |
| `dealer_market.py` | `DealerMarketConfig`, `DealerMarket`, `DealerBook`, `dealer_config_for_era` | Inventory-skewed dealer quotes for the OTC eras (Ho-Stoll family) |

### boards/ — Parallel Trading Board System (1 module)

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `manager.py` | `BoardManager` | Per-security manager routing orders to Normal/Odd Lots/Block Trade/Recovery boards |

### settlement/ — T+3 Settlement Engine (3 modules)

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `engine.py` | `SettlementEngine` | Obligation tracking by date/party/ticker. `record_trade()`, `process_settlement()` |
| `obligation.py` | `SettlementStatus` (6 states), `SettlementObligation` | Per-trade settlement record with T+3 date computation via `MarketCalendar` |
| `buyin.py` | `BuyInProcessor`, `BuyInResult` | Buy-in at 11:30 AM on T+3, price = 2% above previous average |

### agents/ — Market Maker Agents (5 modules)

Timeline-aware market maker simulation (informal pre-2014 vs formal post-2014).

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `mode.py` | `MarketMakerMode` (BROKER_DRIVEN, FORMAL) | Which regime is in force: broker-driven before 2014, formal after |
| `broker_driven.py` | `BrokerDrivenMM` | Pre-2014 informal MM; inventory and realized profit booked from its fills |
| `formal.py` | `FormalMarketMaker`, `QuoteObligation`, `QuoteStatus` | Post-2014 with 100M FMU capital, 5% max spread, min presence (FME's own stylized values, with no cited source); the obligation is measured (presence), not enforced |
| `engine.py` | `MarketMakerEngine` | Coordinator: auto-selects mode based on timeline. Manages all MMs per security and books each registered maker's fill (`update_inventory`: inventory, realized profit on an average-cost basis) |
| `presence_harness.py` | `PresenceHarness`, `SessionPresenceReport`, `MakerPresence` | Drives presence measurement across a session (`QuoteObligation.tick_presence` needs a session clock to accrue `presence_pct`). Event-driven (session observer) + sampled fallback; phase gate = REGULAR + CALL_TRADING only |

### data/ — Securities registry (1 module)

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `securities_registry.py` | `SecuritiesRegistry` | Look-up by ticker, sector, segment, index constituency from `securities.yaml` |

### corporate_actions/ — Corporate Action Processing (5 modules)

Reference price and index divisor adjustments.

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `base.py` | `CorporateActionType` (5 types), `CorporateAction` (ABC) | Base with `adjusted_reference_price()` |
| `dividends.py` | `CashDividend` | Adjusted price = cum − dividend; no index adjustment |
| `splits.py` | `StockSplit`, `BonusIssue` | Price factor, divisor adjustment for shares outstanding changes |
| `rights.py` | `RightsIssue` | Subscription price, ratio, nil-paid period. Adjusted price = theoretical ex-rights price |
| `buybacks.py` | `BuybackProgram` | FME buyback constraints: max 10%/FY, 25% avg daily volume (the sources document, section 6.1, gives the regulations and where FME differs). Wired end-to-end via the `issuer` participant and the loop; see `participants/kits/buyback_issuer`. |

### market_making/ — Shared MM Quote + Presence Core (2 modules)

Framework-agnostic market-maker quoting math shared by both MM implementations
(the participant `MarketMakerKit` and the intraday `SyntheticMarketMaker`), so
there is one definition of the quoting brain. Lives in `core` — the lowest layer
both `participants` and `synthetic` depend on — to avoid a circular dependency. See
[market_making/README.md](market_making/README.md).

| Module | Key Symbols | Purpose |
|--------|-------------|---------|
| `quote_core.py` | `QuoteParams`, `QuoteResult`, `compute_quote`, `update_fair_value`, `is_toxic` | Pure functions: low-pass fair value, inventory-skewed mid, vol-scaled tick-floored/capped half-spread, toxic-flow widening, inventory-limit side suppression (Ho-Stoll / Avellaneda-Stoikov family). |
| `presence.py` | `PresenceAccumulator`, `presence_ratio` | One definition of quote-presence arithmetic. Both presence measures (`QuoteObligation` in seconds, `SyntheticMarketMaker` in bars) delegate here, so they cannot drift. Unit-agnostic and exposure-weighted, so presence is independent of sampling cadence. |

### slb/ — Securities Lending & Borrowing (6 modules)

CDR centrally-cleared SLB system. Eligible: Index 20 constituents only.

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `core.py` | `SLBRequest`, `SLBTransaction` | Core types, constants (MIN_QTY=100, MAX_DAYS=365, COLLATERAL_RATIO=1.10) |
| `collateral.py` | `CollateralManager` | The 110% requirement and the margin-call penalty, 1% (min FMU 10,000); `SLBMarket` marks collateral to market daily on the `Account` |
| `matching.py` | `SLBMatchingEngine` | Borrowers → highest rate, lenders → lowest rate. 6 matching criteria Proc 9.1.1 |
| `market.py` | `SLBMarket` | The lending market the simulation uses: borrow, collateral, daily fee and mark-to-market, cover. Recalls, buy-ins and loan penalties are not modeled |
| `short_selling.py` | `ShortSellingManager`, `ShortPosition` | Covered-only, under the 2017 short-selling regulations. Thresholds: 5% disclosure, 10% max aggregate |
| `fees.py` | `SLBFeeCalculator` | Borrower 0.55% total, lender 16% of lending fee. Gross: S×P×R×D/365 |

### indices/ — FME Index Calculations (6 modules)

The four FME equity indices and INDEX-20's circuit breaker. The daily loop steps
them at each close; on the order-book path `Simulator.attach_index_engine` steps
them at every clock step, and a session's first INDEX-20 fall of more than 5 %
halts trading for 30 minutes. See [indices/README.md](indices/README.md).

| Module | Key Classes | Purpose |
|--------|-------------|---------|
| `index20.py` | `Index20` | Geometric equal-weighted mean of 20 blue-chips. Circuit breaker: >5% drop → 30-min halt |
| `all_share.py` | `AllShareIndex` | Market-cap weighted all-equities index. Base: 24 Dec 2007 |
| `index25.py` | `Index25` | Free-float cap-weighted with 10% individual cap. 25 constituents |
| `index10.py` | `Index10` | Float-adjusted market-cap, top 10 liquid stocks. Base: 30 Aug 2023 |
| `engine.py` | `IndexEngine` | Coordinator for all 4 indices. `update()` (intraday), `end_of_day()`, `check_circuit_breaker()` (halts through its `regulatory_engine` link) |
| `maintenance.py` | `IndexMaintenance`, `rank_by_market_cap`, `rank_by_mix` | Index maintenance by the ground rules: reviews, reserve-list replacements, listings, capital changes |

## Public API

The package exports 35 symbols via `__init__.py`:

| Category | Exports |
|----------|---------|
| Main | `Simulator`, `ExchangeSession`, `ExchangeSessionReport`, `build_exchange_session` |
| Regulatory | `Timeline`, `get_timeline`, `EraProfile`, `MatchingMode`, `get_era_profile`, `RegulatoryEngine`, `BoardLotRules`, `TickSizeRules`, `PriceLimitRules`, `TradingSessionRules`, `TradingSession`, `ReferencePriceEngine` |
| OrderBook | `Order`, `OrderSide`, `OrderType`, `OrderStatus`, `PriceLevel`, `OrderBook`, `MatchingEngine` |
| Boards | `BoardType`, `BoardManager` |
| Settlement | `SettlementEngine`, `SettlementObligation`, `SettlementStatus`, `BuyInProcessor`, `BuyInResult` |
| Agents | `MarketMakerMode`, `BrokerDrivenMM`, `FormalMarketMaker`, `QuoteObligation`, `MarketMakerEngine` |

Sub-packages `corporate_actions`, `slb`, `indices`, and `compliance` are importable directly but not re-exported from the core `__init__.py`.
