# `core/agents/` — Market-Maker Agents (order-book path)

The maker implementations that quote into the exchange-grade `Simulator`.
**Distinct from `participants/kits/market_maker`**, which is the daily
tape-driven archetype; the two share quoting math via `core/market_making`.

| Module | Types | What it does |
| --- | --- | --- |
| `engine.py` | `MarketMakerEngine` | Registry + daily lifecycle for all makers; `start_trading_day()`, `get_quotes()`, and `update_inventory()`, which books each fill of a registered maker |
| `formal.py` | `FormalMarketMaker`, `QuoteObligation`, `QuoteStatus` | The post-2014 licensed maker with a statutory two-sided quoting obligation |
| `broker_driven.py` | `BrokerDrivenMM` | The pre-2014 informal maker: a broker quoting around a reference price |
| `mode.py` | `MarketMakerMode` | Which regime is in force for a date |
| `presence_harness.py` | `PresenceHarness`, `MakerPresence`, `SessionPresenceReport` | Measures quote presence over a driven session |

## Presence measurement

`QuoteObligation.tick_presence` is datetime-driven and needs a clock, which is
what `core/intraday_session.IntradaySession` provides; without a session
clock `presence_pct` stays 0.0.

## Inventory and profit follow the fills

`Simulator._record_trade`, the funnel every trade passes through, calls
`MarketMakerEngine.update_inventory` for each side that is a registered maker
(registration uses the trading agent's own id, so the exchange session's `MM_1`
is both). The engine moves the maker's inventory and books **realized profit on
an average-cost basis**: a fill that reduces or flips a position realizes the
shares closed times the fill price's distance from the position's average cost;
a fill that adds to it moves the average cost. Open inventory is not marked to
market, because this engine keeps no current prices. `get_statistics` reports it:
`positions` and `current_daily_pnl` (reset each trading day) for a formal maker,
`positions`, `inventory_shares` (a count, not a value) and `total_pnl` for a
broker-driven one, through `Simulator.get_market_state()`.

Measured on an exchange session, `MM_1` ends holding -1,500 MZIM and +2,500
KIBE with 32,250 realized, and the inventory skew in these makers' own quotes
(`get_quotes`) follows the position. The exchange session's quoting comes from
its `MakerAgent`s, which keep their own state, so booking the makers' fills
does not change any session's trades.

`get_quotes` returns prices on the era's tick: the bid rounds up and the ask
down from the computed quote, so a formal maker's quote stays inside the spread
it computed, just inside its maximum (rounding outward could break that cap);
a quote that collapses keeps a one-tick spread. The `MakerAgent`s that place
orders round through `market_making.quote_core.compute_quote` instead.

## Obligations are measured, not enforced

A formal maker's quoting obligation is measured (quote presence, through
`PresenceHarness`); nothing enforces it and no consequence is modeled: there is
no daily compliance check, monthly assessment or risk-limit check on makers.

## Gotcha

`MarketMakerEngine.start_trading_day()` resets each formal maker's daily
counters and **leaves the registry intact**, which `Simulator.start_trading_day`
relies on: register-then-start is the natural ordering, and clearing the
registry at the open would make a maker registered before it vanish without an
exception (an empty `get_mm_quotes()`, and 0 % presence).
