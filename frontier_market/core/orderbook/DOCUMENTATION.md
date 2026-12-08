# core/orderbook — order book + the three historical matching modes

This package holds the matching machinery. The exchange's *matching mode* has
changed across history, so three mechanisms coexist, selected per era by
`EraProfile.matching_mode` (see `core/regulatory/era_profile.py`) and dispatched
by the simulation loop when `MarketSimulation(era_aware=True)`.

## Files

| File | Purpose |
|------|---------|
| `order.py` | `Order`, `OrderSide`, `OrderType`, `OrderStatus`, `OrderValidity` |
| `price_level.py` | `PriceLevel` (FIFO orders at one price) |
| `book.py` | `OrderBook`, `Trade` — a single-security limit order book |
| `matching.py` | `MatchingEngine` — continuous matching, `run_auction` (opening cross), `run_call_over`, opt-in stop self-activation (`auto_activate_stops`) |
| `call_over.py` | `clear_call_over` — single-price max-volume batch auction over plain intents |
| `dealer_market.py` | `DealerMarket` / `DealerBook` — OTC inventory + search + bargaining |

## The three matching modes (methodology)

1. **`CONTINUOUS_LOB`** (automated trading, from 11 September 2006). Continuous price/time-priority matching in
   `OrderBook` / `MatchingEngine`, plus a single-price opening auction
   (`run_auction`, maximum-volume algorithm). In the daily tape loop
   this is the arithmetic `_execution_price` path scaled by the era's friction
   multipliers.

2. **`CALL_OVER`** (1954 to 10 September 2006, the call-over and the open-outcry floor). Securities are called sequentially
   and each crosses once at a single maximum-volume clearing price. `matching.py::
   run_call_over` reuses `run_auction` per ticker for the order-book/intraday
   path; `call_over.py::clear_call_over` is the lightweight equivalent over the
   daily loop's plain (side, qty, price) intents (heavy side rationed by price
   priority; only matched volume trades). Methodology: uniform-price call auction
   / maximum-matched-volume clearing.

3. **`OTC_DEALER`** (pre-1954 gentleman's agreement). No exchange or book: an
   investor finds a broker-dealer who quotes around their inventory and the two
   bargain. `dealer_market.py` combines three classical frameworks (full
   citations in the module docstring):
   - Ho & Stoll (1981) — inventory-aware reservation pricing (quotes shift away
     from inventory; in their model the spread is a revenue-maximizing part plus a
     risk premium, here a fixed stylized half-spread).
   - Duffie, Garleanu & Pedersen (2005) — OTC search: a Bernoulli contact
     (probability `contact_probability`) per attempt; a failed search = no trade.
   - Nash (1950) — the executed price splits the quote-to-mid surplus by the
     agent's `bargaining_power`.
   It is a stylization of the historical microstructure (each agent chooses a
   side and a size), not a tick-faithful reconstruction.

## Live order-book `Simulator` dispatch (era-aware)

The order-book path (`core.Simulator`) dispatches matching by the active era's
`MatchingMode`, like the daily tape loop. `Simulator.__post_init__` reads
`self.timeline.matching_mode`:

- **`CONTINUOUS_LOB`** — submit-time continuous matching (and opening auction).
- **`CALL_OVER`** — boards are armed in auction-accumulation (`add_security` ->
  `start_auction`); `submit_order` queues orders without matching; `Simulator.run_call(label)`
  clears every security once at a single price and re-arms, so a trading day runs
  it at the morning and closing call times (`TradingSessionRules.call_times`).
- **`OTC_DEALER`** — `submit_order` routes to `Simulator._submit_dealer`, which
  negotiates against a per-ticker `DealerBook` (no order book); fills are sparse
  (search) and priced by the dealer quote + bargaining.

The session machinery is era-correct to match: `TradingSessionRules` takes the
era's `matching_mode` (`for_date` / synced in `RegulatoryEngine.__post_init__`),
so `get_current_session`
never returns the continuous `REGULAR` phase before 2006 — call-over eras report
`OPENING_AUCTION` (the two calls) bracketing a non-continuous `CALL_TRADING`
window, and the OTC era reports `CALL_TRADING` across the open session.

See `simulation/README.md` ("Era-aware microstructure + frictions") for how the
loop selects and drives these per era.

## The opening auction parks what does not cross

`run_auction` has three exits, and **all three** park leftover interest into
the continuous book:

| Exit | Condition |
|------|-----------|
| no bids or no asks | one-sided pre-open |
| no equilibrium price | two-sided, but the bid is below the ask |
| a cross occurred | the unfilled residual |

Pre-open entry exists so that non-crossing interest becomes the opening book;
an order dropped at the open would stay `PENDING`, full size and in
`get_active_orders()`, yet sit in no price level and never trade.

**Gotchas:**

- **`get_active_orders()` is not "what is in the book".** It reports the
  submission registry: every order the book has *seen* that is still active.
  Use **`get_resting_orders()`** for what is actually in the market, and
  `is_resting(order)` for a single order.
- **`end_auction` invokes `run_auction` a second time** for every ticker still
  in the auction queue. Anything the auction does must therefore be idempotent.
  `_add_to_book` enforces this itself rather than trusting call sites; inserting
  a residual twice would report 1,600 shares of depth for an 800-share order.
- **IOC/FOK residual must never rest.** Those validities mean "execute now or
  not at all", so `_park_uncrossed` cancels them instead of parking them.
  `Simulator.submit_order` forwards `validity` to the book, so the guard sees
  what the caller asked for.
- **`bids`/`asks` are not dicts.** They are a sorted-price container; iterating
  one directly does not yield prices. Use `.items()`, which already yields
  levels in book order (bids descending, asks ascending).

### Enum-typed fields are normalized at construction

`Order.__post_init__` coerces `side`, `order_type` and `validity` via
`_coerce_enum`, accepting a member's **name or value** (so both `STOP_LMT` and
`STOP_LIMIT` resolve) and raising `ValueError` on anything else.

*Why here:* `Simulator.submit_order` types all three as `Union[str, Enum]`. An
uncoerced string would compare unequal to every `OrderValidity` member, which
would disarm the IOC/FOK guard above without an error and break
`Order.to_dict()`. Normalizing in the dataclass makes the invariant hold for
every construction path.

*Corollary:* `_NO_REST_VALIDITY` holds enum **members**, not names. Matching on
`.name` returns `None` for a string and degrades to "no match" — the guard would
disarm itself exactly when it is most needed. Member matching cannot degrade,
because construction has already normalized or raised. `engine/DOCUMENTATION.md`
records the same failure mode for duplicate enums: a value that looks right,
compares wrong, and is never rejected.

### Market-type orders take no price

`MITO` is *Market If Touched* (Rule 5.8): it parks with the stop orders until
the last traded price touches its trigger (`stop_price`; a buy when the price
falls to it, a sell when it rises to it), then enters the book as a market order.
Like a stop, it fires on its own only with `MatchingEngine.auto_activate_stops`;
otherwise the driving loop runs the activation. A market order has no limit, so
filling at the best available price is correct even when that is far from any
price the caller had in mind. A `price` supplied to `MARKET` or `MITO` would read
as a limit that does not bind, so `Order.__post_init__` rejects it.

The rule is narrow, because the family is not uniform:

| type | `price` means |
|---|---|
| `MARKET`, `MITO` | nothing — **rejected** if supplied |
| `MFLO` | **required**: where the unfilled remainder rests |
| `MARKET_TO_LIMIT` | read in the no-execution fallback |
| `MFMO` | unused: the remainder expires |

"Market type" therefore does *not* uniformly mean "price is ignored", which is
why the check names two members instead of testing `is_market_order`.

`MFMO` and `MFLO` carry a stated minimum (`Order.min_quantity`, one share when
unset) that must fill on entry or nothing does (Rules 5.6.1 and 5.7.2). Both
execute as market orders, so the pre-check counts **total book depth**, unlike
FOK's, which counts `_marketable_quantity`. That difference is correct: a market
order can reach every level, a limit order cannot reach past its own price. After
the minimum fills, an MFMO's remainder expires (5.6.2) and an MFLO's rests as a
limit order at its price (5.7.2), without the minimum.

### Trade identity is venue-unique

`trade_id` is `T-<TICKER>:<BOARD>-<00000001>`, allocated by
`OrderBook._next_trade_id` and shared by the continuous and auction paths.
Every board of every security has its own book, and `SettlementObligation` keys
off the trade id, so an id scoped to one book would collide across boards (see
`core/settlement/README.md`).

Two properties to preserve:

- **Counter-derived, not `uuid4`/timestamp.** Trade identity is reproducible
  across identical runs, and must stay so.
- **The counter never resets.** `clear()` leaves it running, because the
  settlement engine keeps obligations keyed off the ids already issued.

### Amendments

`Order.amend` re-prices what is **left**: it defaults to `remaining_quantity`,
not `quantity`, so a 1,000-share order with 400 filled amends to 600, not to a
fresh 1,000 that would put 400 already-bought shares back into the market.

It also carries every *descriptive* field, including `is_omnibus` (dropping it
would put the order back under self-trade prevention) and `min_visible_pct`
(resetting it would change an iceberg's disclosure).
`test_amend_carries_every_descriptive_field` partitions `Order`'s fields into
descriptive versus execution/identity state and asserts the partition is
exhaustive, so a *new* field cannot be forgotten.

`OrderBook.amend_order` re-submits through `submit_order` rather than
re-inserting the amended object, so `submit_order` takes `min_visible_pct` and
`is_omnibus` parameters; otherwise the flags would be lost one layer above.

### Identity and clocks are reproducible

Nothing downstream of a fill can be diffed against another run unless ids and
timestamps are derived, not random: the ids propagate into
`Trade.buyer_order_id` / `seller_order_id`. The rule, as for `EventLog`'s
`run_id` / `event_id`: **derive, do not randomize.**

| field | value |
|---|---|
| `order_id` | `O-<TICKER>:<BOARD>-00000001`, from `OrderBook._next_order_id` |
| `last_update_time` | the book's simulated clock, via `at=` on `fill`/`cancel`/`reject`/`expire` |
| `SettlementObligation.created_at` | midnight on its own `trade_date` |
| `settled_at` | the obligation's settlement date, or an explicit `at=` |
| `RegulatoryEngine.for_date(d)` | seeds `current_datetime` from `d` at 10:00 |

Three `Order` constructions sit outside a book — the OTC dealer path, the
market-halt rejection in `BoardManager`, and `Order.amend` — and each is given
the simulated clock explicitly, because the dataclass default is still
`datetime.now()` for a bare construction with no date to work from. The
`order_id` default is a **uuid5 over the order's own content**, so even that
path is reproducible; the book overrides it immediately, which is what
guarantees uniqueness.

`test_no_wall_clock_remains_in_the_orderbook_package` is the general guard: one
`datetime.now()` in the package would be invisible until someone diffed two
runs.

### Data structure: the price-level id index

`PriceLevel` carries `_ids`, a `set` of the order ids resting at that level,
maintained exactly where the cached aggregates (`_order_count`, `_total_quantity`)
are: incrementally at the four incremental mutation sites, rebuilt wherever
`_recalculate_aggregates` runs. Every mutation of `PriceLevel.orders` happens
inside the class, so the index cannot desync.

*Why:* `is_resting` — and therefore idempotent insertion — would otherwise scan
the level, making insertion O(n^2) in level depth. Measured at one price:
4,000 orders took **833ms** scanning versus **92ms** indexed. A thin frontier
market stacking at a round number or a limit-band edge reaches that depth for
real, so this is not a pathological case. The index also gives `get_order` and
`remove_order` an O(1) miss.

### Cached totals follow fills; depth shows the displayed quantity

`PriceLevel` caches its total and displayed quantities, but the book fills a
resting order directly (`Order.fill` in `OrderBook._match_with_level`), outside
the class, so `_match_with_level` calls `PriceLevel.record_fill` after each
passive fill. Without it, every partial fill against a level of several orders
would leave the level's total too high: depth and the best quote size would
overstate what remains, and a fill-or-kill order could pass the liquidity check
and then fill only partly.

Depth (`get_depth`, `get_l1`, `best_bid_quantity`, `best_ask_quantity`) shows
each level's displayed quantity (`visible_quantity`), as an exchange's depth
does. The liquidity checks for fill-or-kill and minimum-fill orders keep the full total,
because the hidden part of an iceberg trades.

**The iceberg model.** An iceberg order (`is_iceberg=True`) shows a fixed slice,
its quantity times `min_visible_pct` (at least 25 %, the rules' minimum
disclosed quantity), or its remainder when that is smaller. A fill can take the
hidden part at the same price, and a refilled slice keeps the order's place in
the queue (many exchanges give it new time priority; FME does not). Measured: an
iceberg sell of 1,000 showing 25 % displays 250 before and after a buy of 300,
with 700 remaining. Pinned by `core/tests/test_orderbook_depth.py`.

## Stop orders (`auto_activate_stops`)

A stop (`OrderType.STOP` / `STOP_LIMIT`) parks in `MatchingEngine.stop_orders`
until its `stop_price` is crossed, at which point `Order.activate_stop()`
converts it to a MARKET (from STOP) or LIMIT (from STOP_LIMIT) order.

By default (`auto_activate_stops=False`) the engine checks a stop for activation
only at submission time (`_submit_stop_order`); a later print that crosses the
trigger does not re-check, and an activated stop is returned to the caller, not
matched — so a driving loop must run the activation itself.

`MatchingEngine(auto_activate_stops=True)` closes that gap: after any continuous
submission that produces trades, `_drain_triggered_stops` re-checks at the new
last-trade price, routes each triggered stop as a fresh market/limit order, and
iterates for cascades (a stop fill can move the price into another stop) under a
depth guard (20). Stops that activate on submission execute the same way. The
original stop record stays `STOPPED` (meaning "triggered and routed"); the fill
is carried by the routed order. The tape-driven `MarketSimulation` loop does not
use this engine (its `PendingOrderLedger` has no stop handling); this is for the
`core.Simulator` order-book path.

**A stop expires like any order of its validity.** `_submit_stop_order` passes
the caller's validity to the order and gives it the expiry the book gives any
order (`calculate_order_expiry`), and `MatchingEngine.expire_orders`, which the
simulator calls at the close, also sweeps the stop queue, so an untriggered DAY
stop cannot fire in the next session. A DAY order entered on a non-trading day
belongs to the next session and expires at its close.


## Order validity: what binds it, and where

| validity | horizon | enforced by |
|---|---|---|
| `DAY` | the era's session close on the entry date | expiry sweep |
| `GTC` | the close of the last trading day within 30 calendar days of input (Rule 5.2) | expiry sweep |
| `GTD` | session close on `gtd_date`, rolled to a trading day | expiry sweep |
| `IOC` | never rests; residual canceled at submission | `OrderBook.submit_order` |
| `FOK` | never rests; all-or-nothing pre-check | `OrderBook.submit_order` |

### GTD orders carry their target

`Order.gtd_date` is threaded `Simulator.submit_order` ->
`BoardManager.submit_order` -> `MatchingEngine.submit_order` ->
`OrderBook.submit_order` -> `calculate_order_expiry`, because
`TradingSessionRules.calculate_expiry` raises `ValueError("GTD orders require a
target date")` without one. A GTD without a target is a **REJECTED order**
carrying the reason, like every other invalid order on this path, rather than an
exception escaping the book.

Two behaviors worth knowing:

- **A non-trading target rolls forward.** A Saturday target expires at the next
  session's close, so the order lives at least as long as the caller asked.
- **Amendments keep the target.** `OrderBook.amend_order` re-submits through
  `submit_order`, which recomputes `expiry_time` from the regulatory engine and
  discards whatever `Order.amend` carried, so `gtd_date` travels with the
  amendment.

**Sweeping happens on every clock advance**, not only at end-of-day, so every
intraday horizon binds: an IOC residual cannot trade after its moment, and a
1-second expiry fires. `Simulator.set_time` is the single authority for time, so
an expiry binds the moment it passes. `OrderBook._next_expiry` makes the common
case — a clock move with nothing due — O(1).

**`end_trading_day()` sweeps against the session close, not `current_time`.**
Ending the day before the close must still retire DAY orders, or they would
fill in the next session. `expire_orders(as_of=...)` exists for exactly this:
the default is the book's own clock, which is what every intraday sweep wants.

**Gotchas:**

- **"Execute now or die" is enforced where resting happens**, not at the entry
  point. A guard on `Simulator.submit_order` and the auction alone would leave
  the continuous path open; a validity guard that works through one entry point
  is not an invariant.
- **FOK must pre-check marketable quantity, not book depth.** A limit order can
  only cross levels at or better than its price, so total depth overstates what
  it can reach and an all-or-nothing check against depth would let a FOK
  partially fill.
- **Horizons are counted in trading days.** A calendar-day horizon lands on a
  weekend or holiday for a large share of submission dates, and an order
  expiring on a non-trading day dies at the previous close rather than when its
  contract says.
- **The daily tape loop shares none of this.** It expires on `expiry_index`
  (a bar count) with no clock at all, and a bar is a trading day, so it is
  trading-day correct by construction. It has no DAY/GTC/GTD/IOC/FOK concept —
  only `tif_days`, with `None` meaning good-till-canceled. Do not "align" the
  two: they are different models by design.
