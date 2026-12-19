# `frontier_market.synthetic.intraday` — Intraday Generator

Bottom-up intraday simulator for the synthetic market.
Produces per-tick true prices, L2 order books, rule-grounded auction
prints, and 1-min OHLCV bars; daily OHLCV is the aggregate of those
bars (intraday-up).

## Why this exists

The daily OHLCV simulator in [`prices.py`](../prices.py) is the fast
path for tests and quick prototyping; it ignores microstructure. This
module is the canonical path: the FME trading rules that operate at
intraday timescale are encoded here.

## Rule cross-references

| Rule | What this module honors |
|---|---|
| Trading sessions | At the current hours (from 1 February 2008): Pre-Trading 08:45–08:59:59, Opening Auction 09:00–09:30:59, Continuous 09:31–15:00, Closing 15:00, Post-Close Corrections 15:00 + 15 min. The phases sit at the same offsets from each day's open and close at its dated hours: 10:00-13:00 from 11 September 2006, and the floor's 10:00-12:00 call-over day (two calls, no continuous block) before it ([`sessions.py`](sessions.py), `schedule_for_date`). On a call-over day the price moves at the calls: each draws one return, the day's drift and variance split between them (stylized) |
| Matching | Price-time priority |
| VWAP | Min 100 shares cumulative for VWAP to update; previous-session VWAP carries forward otherwise |
| Price limits | Normal Board ±10% (15 % in the call-over eras, `normal_board_limit_on`), recovery board ±5%, lifted on an issuer's announcement days in the path and the auction prints (Rule 5.10.5(i)); market-wide circuit breaker on 20-share index >5% drop = 30-min halt |
| Tick sizes | All quoted/traded prices snapped to the tick grid |
| Board lots | Era-aware (1 share from 8 August 2025; 100 shares before) via `Timeline.min_board_lot` |
| Block trades | Off-market prints, do not affect VWAP |
| Day trading | Not identified here: no module pairs a day's trades. The fee engine prices a trade its caller flags (`frictions.fees.FeeEngine(is_day_trading=True)`, from 22 November 2021; sources document, section 5.4) |
| Market making | Era-aware availability; an inventory-aware maker whose maximum spread and minimum quantity are FME's own values (stylized); presence is measured, no minimum is enforced (see [`market_maker.py`](market_maker.py)) |
| Direct market access | From 1 October 2019 the exchange's guidelines bar high-frequency and algorithmic trading through the direct market access facility (sources document, section 2.8); bars under 60 seconds from that date log a notice, and both cadences run |
| Opening auction algorithm | Maximum Volume Algorithm — equilibrium price = price at which greatest number of securities matched, constrained to the day's limit of the previous VWAP |

## Module map

| File | Responsibility |
|---|---|
| [`sessions.py`](sessions.py) | Session schedule, phase enum, `TradingDaySchedule.locate(t)` |
| [`price_path.py`](price_path.py) | Per-tick true-price simulation with vol clustering and mean reversion |
| [`volume_profile.py`](volume_profile.py) | U-shape volume + auction concentration |
| [`order_book.py`](order_book.py) | L2 snapshot per tick (top-N levels each side). **Opt-in** — see below |
| [`market_maker.py`](market_maker.py) | Sophisticated era-aware MM. **Opt-in** — see below |
| [`bars.py`](bars.py) | 1-min canonical bars; opening/closing auction prints; aggregation to 5-min and daily |

## Time-step parameter

`bar_interval_seconds: float` — continuous parameter chosen at the
call site:

| Value | Mode | Notes |
|---|---|---|
| `60.0` | Human-trader timescale | Default. 333 bars per trading day at the current hours (329 of them continuous); 153 (149 continuous) at the 10:00-13:00 hours of 11 September 2006 to 31 January 2008, whose per-bar volatility is scaled so the day carries the same variance. |
| above `0`, below `60.0` | High-frequency | From 1 October 2019 the generator logs a notice, since the exchange's direct market access guidelines bar high-frequency and algorithmic trading through that facility (sources document, section 2.8); the cadence still runs. |

The interval must be positive: `SyntheticMarket.generate` refuses `0` or
less, and there is no event-driven (one record per trade) mode.

Storage is forced to parquet (one intraday file per ticker) at any sub-minute
interval — see [`../persistence.py`](../persistence.py).

## Era awareness

Every component reads
[`Timeline`](../../core/regulatory/timeline.py) at each simulated
date so historical accuracy is preserved:

- Pre-2014: no formal market makers; broker-driven informal liquidity.
- From 2014: formal market makers (FME's stylized date).
- From 1 October 2019: bars under 60 seconds log a notice (the direct market
  access guidelines; sources document, section 2.8).
- Pre-Jan 2023: no Block Trade Board.
- Jan 2023 onward: Block Trade Board.
- 8 August 2025 onward: 1-share board lot, recovery board.

## Out of policy / research overrides

When a configuration departs from a default tied to a rule (for example
`bar_interval_seconds < 60` from 1 October 2019, the month of the exchange's
direct market access guidelines), an informational notice names the rule, so
the departure is on record. The override must be asked for explicitly.

## L2 books and the MM are opt-in

`order_book.py` and `market_maker.py` feed world generation only when asked,
through `SyntheticMarket.generate(microstructure=MicrostructureConfig(...))`.

```python
from frontier_market.synthetic.microstructure import MicrostructureConfig

world = SyntheticMarket.generate(
    seed=3, n_securities=25, n_days=3,
    microstructure=MicrostructureConfig(tickers=["ABCD", "EFGH"], max_days=2),
)
world.microstructure.l2["ABCD"][0].snapshots      # per-bar L2
world.microstructure.mm_quotes["ABCD"][0]         # per-bar MMQuotePair | None
world.microstructure.mm_status["ABCD"][0]         # end-of-day MM status
```

### Why opt-in, and why scoping is enforced

L2 is **enormous**: measured **773.8 KB resident per ticker-day** at
`n_levels=5` with 60-second bars (333 snapshots), an estimated **~11,400 MB**
for a default 60-name × 252-day world. A request over `max_megabytes` (512 MB
by default) is **refused**, with the estimate and the three ways to scope it in
the message: an exception is a better failure than a generator that exhausts
memory.

### Tape-neutral by construction

`generate_l2_snapshots` and `SyntheticMarketMaker.quote_for` are pure functions
of an already-simulated `PricePath` + `VolumeProfile`, so enabling this **cannot
move a price**. Asserted on full tape hashes by
`synthetic/tests/test_microstructure.py`.

The MM's quotes do not set each bar's high and low: `bars.py` derives the
range with the `_RANGE_TO_SIGMA` heuristic. Quote-driven ranges would be more
realistic and would move the tape.

### Gotchas

- **Not persisted.** `synthetic.persistence` stores the aggregated
  `IntradayBarStream`, not the `PricePath` / `VolumeProfile` these generators
  consume — so an L2 book cannot be rebuilt from a saved world and must be
  regenerated with it.
- **`daily_only` is refused, not silently ignored.** The daily path produces
  neither input, so there is nothing to build a book from.
- **The MM quotes only in `CONTINUOUS`.** `quote_for` returns `None` in the
  auctions (it is not obligated to maintain executable quotes there), so a
  day's quote list is legitimately sparse.
- **The date axis.** Intraday worlds trade on the daily path's days: weekdays
  from the start date, holidays ignored, unless `holiday_aware_dates=True` gives
  every series the market calendar's axis.
