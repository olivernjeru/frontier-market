# `core/settlement/` — Settlement & Buy-In

| Module | Type | What it does |
| --- | --- | --- |
| `engine.py` | `SettlementEngine` | Records trades, ages obligations to their due date, settles or fails them, and triggers buy-ins |
| `obligation.py` | `SettlementObligation`, `SettlementStatus` | One deliverable leg: counterparties, quantity, price, trade and due dates |
| `buyin.py` | `BuyInProcessor`, `BuyInResult`, `BUYIN_TRIGGER_TIME` | Executes the buy-in against a failed delivery |

## The dated cycle

The cycle is **not** a constant T+3. It follows one dated schedule
(`era_profile.SETTLEMENT_CYCLE_SCHEDULE`, read by `settlement_cycle_for_date`):
T+14 before 1954, T+7 from 1954, T+5 from 1 August 2000, T+4 from 10 November
2004, T+3 from 4 July 2011. The `Simulator` sets `settlement_days` from it at
construction and at each trading day's start; the daily tape loop applies the
same schedule per bar.

**Precedence.** An explicit `FrictionProfile.settlement_cycle_days` (from
`frictions/config/frictions.yaml`) overrides the schedule for every participant
in the run; the schedule otherwise wins; failing both, the account keeps its
constructed lag. The override is `null` by default and exists for
settlement-cycle studies. Note the schedule stops at **T+3** — T+2, T+1 and T+0
do not exist in it.

## One day-count convention

This package computes settlement in **business** days (`obligation.py` via
`MarketCalendar.settlement_date`), and so does the participant ledger the daily
research loop uses (`participants/substrate/account.py`) by default.
`Account.settlement_day_count="calendar"` counts calendar days instead, for a study
that needs them: over the 365 trade dates of 2024 the two disagree on 227 of them
(62.2 %), by up to 2 days (T+3 calendar from a Friday is Monday, T+3 business is
Wednesday).

## Both legs settle at T+N

Bought shares lock for T+N, and long-sale proceeds do too:
`Account.lock_sale_proceeds` (on by default) queues them in `_pending_cash` for
release by `process_settlements` on the same schedule, so unsettled proceeds are
not spendable (the free-riding constraint). With the flag off, proceeds are
credited on the fill and shortening T+N relaxes only half the capital lockup.
Covers long sales only — shorts route through `core/slb` and post collateral on
their own schedule.

## Buy-in price

`BuyInProcessor.get_buyin_price` prices a buy-in 2 % above the previous average
price or the prevailing market price, whichever is higher (Rule 6.4.1.4); for a
security trading without the daily limit, the prevailing best bid on the normal
board takes the market price's place (Rule 6.4.1.5). The `Simulator` supplies
the prices at the buy-in (`_buyin_market_prices`: the main-board price, else the
reference).

## Obligation identity

`obligation_id` is `OBL-<trade_id>-<party_type>`, so **obligation identity is
exactly as good as trade identity**. Every board of every security has its own
book, so a trade id scoped to one book would repeat across boards: on one
ticker, a 1,000-share Normal-board trade and a 50-share Odd-Lots trade in the
same session would overwrite each other's obligations, and walking
`obligations_by_date` would yield the smaller obligation twice and the larger
one never — a settlement run would process one trade twice and lose the other
without a trace. Every security before July 2025 has both a Normal and an Odd
Lots board, so this would be the ordinary case.

Two rules prevent it:

- `OrderBook._next_trade_id` includes `book_id` (`"<TICKER>:<BOARD>"`, set by
  `BoardManager._create_board`), giving `T-MZIM:NORMAL-00000001`. It stays
  **counter-derived**: a unique id must not cost reproducibility.
- `SettlementEngine._store_obligation` **raises** on a duplicate id instead of
  last-write-wins, which is what makes `total_obligations == len(obligations)`
  a real invariant rather than a coincidence.

`OrderBook.clear()` does not reset `_trade_counter`: resetting it would make
the book re-issue ids it has already handed to the settlement engine, which
`clear_all` does not clear.

## Buy-in requires sellers

`buyin.py`'s module docstring states rule 4 of the buy-in procedure: if no
sellers are available the buy-in is not executed, and the depository rescinds
the transaction (Rule 6.4.1.6). `execute_buyin` reads `available_sellers` to
apply it.

**`None` versus `[]` is the whole contract:**

| `available_sellers` | meaning | outcome |
| --- | --- | --- |
| `None` (default) | the seller pool is not modeled | executes |
| `[]` | nobody can sell | fails; the obligation is rescinded (`RESCINDED`, terminal) |
| `["P1", ...]` | sellers exist | executes at the 2 % premium |

A failing absent case would turn every caller that does not model sellers into
a stream of failed buy-ins. `SettlementEngine.execute_buyins` takes the pool as
`{ticker: [party_id, ...]}` and cannot derive it itself — it holds obligations,
not inventories — so the driver that owns the roster supplies it.

`SettlementObligation.rescind` sets the terminal `RESCINDED` status: a rescinded
obligation is not PENDING, so `is_buyin_eligible` never retries it. The
disciplinary measures the rule adds against the defaulting participant are not
modeled.

## Gotcha

Probabilistic delivery failure is **opt-in and off**: it runs only when a
`risk.RiskEngine` with `enable_settlement` is attached to the `Simulator`.
Without one, `Simulator.process_settlements` delivers every obligation due in
full and settles it on its date, so a run reports zero fails and zero buy-ins by
construction rather than by measurement
(`core/tests/test_core_integration.py::TestIntegrationScenarios::test_settlement_flow`). The
daily loop records no buyer and seller for a trade, so it creates no obligation
and never drives this path — see `simulation/README.md`, "Known caveats", item 2.

**Statuses.** An obligation is `PENDING` until it settles (`SETTLED`), is bought
in (`BUYIN`) or is rescinded (`RESCINDED`); a failed delivery stays `PENDING`
until the buy-in.

`execute_buyins` iterates obligations in **sorted-id order**, so a buy-in run
does not depend on dict insertion history.

## Timestamps are simulated

`created_at` and `settled_at` are simulated times, so a 1935 run produces
obligations dated 1935 and two identical runs agree on them:

- `created_at` derives from **`trade_date`** (midnight). The obligation is
  created *by* the trade, so the trade's own date is the only defensible stamp
  — and unlike a clock it needs nothing plumbed in.
- `settled_at` takes an optional `at`, falling back to the obligation's own
  **settlement date**. `deliver_cash` / `deliver_securities` receive no clock,
  so the fallback has to be derivable from the obligation itself.

The rest of the exchange path's identity (order ids, order update times, the
regulatory engine's clock) follows the same rule — see
`core/orderbook/DOCUMENTATION.md`.
