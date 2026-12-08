# core/regulatory — Timeline-aware regulatory rules

The timeline-aware rules engine of the Frontier Market Exchange (FME):
board lots, tick sizes, price limits, trading sessions, settlement, fees-relevant
flags, and the historical-era model.

## Era model: `EraProfile` registry (the data structure)

Per-era parameters live in a single data table, [era_profile.py](era_profile.py):

- `EraProfile` (frozen dataclass) — one immutable record per regulatory era,
  holding every era-varying parameter that a run reads as a field (board lot,
  matching mode, settlement cycle, formal market makers, foreign access, dividend
  WHT, synthetic-listing regime, etc.). Commission, statutory levies, stamp
  duties and VAT on brokerage come from the dated fee schedule
  (`frictions/fees.py`), not the profile.
- `ERA_PROFILES: list[EraProfile]` — the ordered registry (oldest first), keyed
  by `era_id` (a string equal to the matching `Timeline` enum *value*).
- `get_era_profile(date)` — one linear scan over each profile's `[start, end]`
  window; returns the active profile for a date.

[timeline.py](timeline.py) defines the `Timeline` enum (stable identifiers / dict
keys). Every `@property` on `Timeline` is a one-line delegation to the active
profile (`self.profile.<field>`), and `get_timeline(date)` returns
`Timeline(get_era_profile(date).era_id)`.

### Why a registry (algorithm/data-structure rationale)

The previous design encoded each era-varying attribute as a `@property` containing
an `if self in (...)` branch. With ~25 attributes, adding an era meant editing ~25
branches (O(eras x attributes) edit cost) and the per-era matrix could not be read
in one place. The registry makes adding an era "append one `EraProfile` literal"
(O(1) edit cost) and renders the full matrix auditable side-by-side — which is
exactly what historical-accuracy review needs. Date resolution is a single scan
over sorted `[start, end]` bounds, replacing a hand-maintained `if/elif` ladder.

Import direction is one-way: `timeline.py` imports `era_profile.py`, never the
reverse (the registry is keyed by string `era_id`, so it never imports the
`Timeline` enum). This avoids a cycle with `core/agents` (which imports `Timeline`).

## Eras (10)

Ten eras span the open past to the present, each bounded by the date of the
stage that defines it (the sources document, section 1.1, gives each source): the
exchange in 1954, the regional bloc's collapse (1 January 1975), the statutory
regulator (15 December 1989), automated trading (11 September 2006), formal
market makers (2014, stylized), buybacks (7 October 2021), the block-trade board
(2023) and the one-share lot (8 August 2025). An era id names the years its range
spans. The normal board's daily limit is an era field (`normal_board_limit_pct`):
15 % in the four call-over eras, the floor's limit, and 10 % otherwise;
`normal_board_limit_on(date)` reads it for the generators and the run loop.

| Era | Span | Matching | Board lot | Regulator | Formal MM | AML gate |
|---|---|---|---|---|---|---|
| `PRE_1954` | -1953 | OTC dealer | 1 | none | no | no |
| `ERA_1954_1974` | 1954-1974 | call-over | 100 | none | no | no |
| `ERA_1975_1989` | 1975-14 Dec 1989 | call-over | 100 | none | no | no |
| `ERA_1989_2001` | 15 Dec 1989-2001 | call-over | 100 | CMR | no | no |
| `ERA_2002_2006` | 2002-10 Sep 2006 | call-over | 100 | CMR | no | no |
| `ERA_2006_2013` | 11 Sep 2006-2013 | continuous LOB | 100 | CMR | no | from 28 Jun 2010 |
| `ERA_2014_2021` | 2014-6 Oct 2021 | continuous LOB | 100 | CMR | yes | yes |
| `ERA_2021_2022` | 7 Oct 2021-2022 | continuous LOB | 100 | CMR | yes | yes |
| `ERA_2023_2025` | 2023-7 Aug 2025 | continuous LOB | 100 | CMR | yes | yes |
| `POST_JULY_2025` | 8 Aug 2025- | continuous LOB | 1 | CMR | yes | yes |

Fees are not era fields: commission, stamp duty and VAT on brokerage follow the
dated fee schedule (`config/market_data/fees.yaml`, read by `frictions/fees.py`).
Nor are the rules that change inside an era; see "Dated rules" below.

`MatchingMode` (`OTC_DEALER` / `CALL_OVER` / `CONTINUOUS_LOB`), era-relative
friction multipliers (`spread_multiplier`, `impact_multiplier` — worse going back
in time) and `no_trade_probability` are on each profile and are **consumed by the
simulation loop when `era_aware=True`** — see `simulation/README.md`:

- `CONTINUOUS_LOB` (from 11 September 2006): per-intent fill at the tape price,
  spread/impact scaled by the era multipliers (early automated eras carry > 1.0
  multipliers).
- `CALL_OVER` (1954 to 10 September 2006): the day's intents cross once at a
  single max-volume clearing price (`core/orderbook/call_over.py`).
- `OTC_DEALER` (pre-1954): bilateral negotiation against an inventory-aware
  dealer with search + bargaining (`core/orderbook/dealer_market.py`); the
  dealer's contact probability derives from `no_trade_probability`.

Known simplifications (documented, not bugs): FME models no foreign ownership
cap, so foreign access is gated by its date alone. The source
capped foreign holdings at 75 % of a company from 2002 and lifted the cap in
2015, but such a cap could never bind here: with 20 foreign seats the largest
share of any company they held together was 0.15 % (measured), and FME keeps no
register of the holders outside its seats. Odd-lot board presence is modeled for
the call-over exchange eras (the formal Odd Lots Board was a 2012 construct).

Not modeled, so the profile carries no flag for them: capital-gains tax, an HFT or
DMA ban, a bond quotations board, the July 2025 merger of listing segments, and
an era gate on the recovery board (a security can join it in any era).

## Dated rules (intra-era boundaries)

Some rules change on their own dates, inside eras, so they are dated schedules
read by date (`era_profile.py`, a tuple of `(effective_from, value)` per rule and
`dated_value` to read one), never era fields:

- the settlement cycle (`settlement_cycle_for_date`): T+14 before 1954, T+7 from
  1954, T+5 from 1 August 2000, T+4 from 10 November 2004, T+3 from 4 July 2011.
  The era-aware loop and the order-book `Simulator` (each trading day) read it;
- physical settlement (`settlement_is_physical_on`): before 10 November 2004;
- foreign investors (`foreign_investors_allowed_on`): from 1 January 1995;
- dividend withholding (`dividend_wht_on`): resident 15 %, then 10 % from 1 June
  1992, 7.5 % from 1 June 1995, 5 % from 1 June 1996; non-resident 15 %, then 10 %
  from 1989, 15 % from 25 April 2020. The resident dates follow the source's dated
  table; its text gives 5 % for residents and 7.5 % for non-residents from the
  1992/93 fiscal year instead (sources document, section 5.3);
- session hours (`trading_sessions.session_hours_on`): 10:00-12:00 from 1954,
  10:00-13:00 from 11 September 2006, 09:00-15:00 from 1 February 2008; the five
  phase boundaries sit at fixed offsets from each day's open and close
  (`session_times_on`), and `TradingSessionRules.for_date` / `set_date` take them;
- the tick table (`tick_sizes.tick_table_on`): the floor's before 11 September 2006.

`hft_prohibited_for_date` (from 2019-10-01) only feeds a log notice: the world
builder logs one when a sub-minute bar cadence is chosen on or after that date. No
run enforces an HFT ban.

## Tick sizes — canonical source

[tick_sizes.py](tick_sizes.py) is the single source of truth for FME tick sizes
(`TICK_TABLE` from 11 September 2006, `FLOOR_TICK_TABLE` before it,
module-level `get_tick_size` / `round_to_tick` with an optional date, and the
`TickSizeRules` dataclass, whose `on` selects the table). `frictions/bid_ask_spread.py`
and `frictions/market_impact.py` import these helpers rather than redefining their
own tables; a caller that does not pass a date gets Rule 5.9's table. The
`RegulatoryEngine` built for a date, the synthetic intraday path and book (by
their trading date), the synthetic market maker (its first day) and, in era-aware
runs, the loop's spread model and the adaptive behavior use the dated table. The
market-maker kit uses Rule 5.9's table: formal market makers exist only from 2014.

## `validate_order` validates the board the order lands on

`RegulatoryEngine.validate_order` takes an optional `board`; `None` derives one
from the routing rules. `BoardManager.submit_order` accepts `force_board`, so
the board an order lands on can differ from the one routing would pick, and only
the board it lands on gives an honest check: validated on a re-derived board, a
5-share order forced onto the Block Trade Board would pass as an odd lot.

The board is resolved **before** the price check, because the band is
board-specific (Block Trade ±30 % off the 1-month VWAP, Recovery ±5 %, Normal
±10 %); `check_price` receives the board, so every board's own band applies.

`pct_of_shares` is also forwarded to `validate_order_for_board` — see
`core/boards/README.md` for the full block-trade story.

## A missing reference price fails closed

`PriceLimitRules.get_limits` returns `(0.0, inf)` when a ticker has no previous
close. That is an honest answer to *"what is the band"* and a dangerous one to
*"may this price trade"*: taken at face value, a price of **1,000,000** on an
unknown ticker would pass — a fail-open default in the component whose whole
job is refusing prices.

`check_price` therefore returns `(False, price, "no_reference_price")`, and
`validate_order` surfaces it as an error. Nothing is clamped, because there is
no band to clamp to — folding this into the `below_lower`/`above_upper` branch
would mean clamping to an unknown edge, which would turn `(0.0, inf)` into a
pass.

This can fail closed **because the legitimate no-reference case already has an
exemption**: `is_newly_listed` is checked first and returns
`newly_listed_exempt_rule_7_7`. Reaching the band check without a reference
therefore means the ticker is unknown to the rules, not that it is exempt.

`_has_reference` mirrors `get_limits`'s own lookup exactly, including the block
board's 1-month-VWAP-then-previous-close fallback, so the two can never
disagree about whether a band exists.

**Not merged with `ReferencePriceEngine.newly_listed`**, which is a third
vocabulary for the same idea. Blind merging of near-duplicate status
vocabularies can disable the rules that read one of them — see the
`tier_map` row of the reachability table in `simulation/README.md`.

## Other modules

- `board_lots.py` — board routing (Normal / Odd Lots / Block / Buy-In / Bulletin /
  Recovery), block-trade two-path test; reads `Timeline.min_board_lot` etc.
  Board managers route through the engine's copy, so recovery membership is
  known to both: `core/boards/README.md`, "The recovery board".
  The 24.99 % cap is checked **before** the two-path test, or its branch is
  unreachable (`is_block_trade` already returns False above the cap) and an
  over-cap order is misreported as failing the size thresholds.
- `price_limits.py` — daily price limits (Normal +/-10%, +/-15% in the call-over
  eras, Recovery +/-5%, Block +/-30% off the one-month VWAP), the exemptions of
  Rule 5.10.5
  (`exempt_from_limits`; a security untraded for over three calendar months, from
  the trade dates `record_trade` keeps, at `start_new_session`), security halts
  (the rest of the session; the next session without the limit, Rules
  6.10.4-6.10.6; `Simulator.halt_security` also purges the orders), the securities
  that traded in the previous session (`market_orders_refused`: with none, the
  engine's `validate_order` refuses every market-type order on the trading system,
  Rules 5.10.3 and 5.10.7) and the market-wide halt (`trigger_market_halt`, `is_market_halted`). It does not decide
  when the market halts: on the order-book path `IndexEngine.check_circuit_breaker`
  calls `trigger_market_halt(30)` when INDEX-20 falls more than 5 % from the
  previous close at the opening, or from the session's opening value during
  continuous trading, if an index engine is attached (`Simulator.attach_index_engine`;
  see `core/indices/README.md`).
- `trading_sessions.py::age_gtc_orders` is a helper over a caller-supplied
  list; the live mechanism is `OrderBook.expire_orders`, which sweeps on every
  clock advance and is era-aware. Prefer it. The helper reads
  `Order.expiry_time` and agrees with it (`current_time >= expiry_time`), and
  despite the name it ages any order carrying an expiry, not only GTC.
- `trading_sessions.py` — era-aware intraday session schedule. `TradingSessionRules.is_trading_day`
  says whether the exchange trades on a date (the calendar that also dates every
  order's expiry); `Simulator.start_trading_day` refuses any other date. `TradingSessionRules`
  carries the era `matching_mode` and the date's session hours (`for_date(date)`
  resolves both; `set_date` moves to another day's hours): `CONTINUOUS_LOB` is the
  5-phase schedule; `CALL_OVER` reports two `OPENING_AUCTION` calls around a
  non-continuous `CALL_TRADING` window (`call_times()` = morning + closing, at the
  floor's 10:00 open and 12:00 close) and never the continuous `REGULAR` phase;
  `OTC_DEALER` reports `CALL_TRADING` across the open session. `effective_matching_mode`
  overlays the era mode on the phase. A GTC order expires at the close of the last
  trading day within 30 calendar days of its input (Rule 5.2).
- `engine.py` — `RegulatoryEngine.for_date` / `for_timeline` coordinator; builds the
  date's tick table and session hours, and syncs the session rules'
  `matching_mode` to the timeline in `__post_init__`.
- `reference_price.py` — the reference price is the session's VWAP (Rules
  7.6.1-7.6.4), the previous reference in a session without trades (7.6.5) or under
  100 shares (7.6.6); an ETF's is its last trade, else the market makers' firm
  quotes (7.8.1-7.8.2). The buy-in price is `core/settlement/buyin.py`'s alone
  (`BuyInProcessor.get_buyin_price`).
- `calendar.py` — weekends, the public holidays, and from 1984 the Sunday rule: a
  Part I holiday on a Sunday moves to the first following day that is not a
  public holiday (Christmas on a Sunday to Tuesday 27 December), the Sunday ceasing
  to be one.
- `listing_segment.py`.
