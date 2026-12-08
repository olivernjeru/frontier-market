# FME Simulation Loop

The self-driving FME. Given a price tape and a roster of participants, the loop
advances the market day-by-day under frictions, until terminal. Each participant
needs its own id: the loop keys its state by id and refuses a roster that
repeats one.

## What a step does

```text
before the session:  era rules -> injected events -> corporate actions
  -> ex-date cancels -> index maintenance -> cash interest
  -> settle T+N and set each seat's fee engine -> risk engine, AML monitor
     and lending pool open the day
resting orders:      expire, then fill the limits the day's range crossed (maker)
trading round, seat by seat:  market view -> decide -> order entry -> limits
  and borrow -> halt and listing checks -> AML vet -> risk vet
  -> rest, collect for the call or the dealer, or fill now (taker)
after the session:   call or dealer round -> lending accrual -> foreign FX
  -> mark to market -> indices and risk assessment -> index close and halt
  -> impact carried to the next day -> close the day
```

The order is `MarketSimulation._step_body`'s. Page 3 of `ARCHITECTURE.drawio` (next to
`frontier_market/`) draws it, with the opt-in steps dashed; page 4 follows one order on
this path and on the exchange engine's.

Execution is **tape-driven with frictions**: from 11 September 2006, and on
every day with `era_aware=False`, a fill prints at the tape price moved
adversely by a half-spread plus a participation-rate market impact
(`ExecutionConfig`). A key consequence: on those days participants do not move
each other's prices, which makes counterfactual replay exact. Before that date
an era-aware run clears each day's orders in a call, or before 1954 with a
dealer, where the participants' orders meet ("Participants interact only
through endogenous impact, or before 11 September 2006", below).

**Opt-in risk engine** (`risk_engine=...`, default `None` = bit-identical): a
`frontier_market.risk.RiskEngine` vets each intent pre-trade and assesses /
mitigates at end-of-day (freeze, market halt). It is snapshot-safe; an
AUTONOMOUS engine preserves determinism, while a SUPERVISED engine with a live
channel makes `counterfactual()` refuse (see `risk/README.md`). The per-step
`day_index` is also surfaced on the `MarketView` so behaviors can run a
per-participant rebalance cadence.

**Opt-in live market indices** (`index_engine=...`, `index_halt_on_breaker=...`,
default off): a `core.indices.IndexEngine` is stepped each EOD from the day's
effective closes (`update()` then `end_of_day()`), recording per-day values in
`MarketSimulation.index_history`. With `index_halt_on_breaker=True`, a >5%
INDEX-20 day-over-day drop halts the run. (The order-book path has its own
opt-in breaker, intraday and for 30 minutes: `core/indices/README.md`, "On the
order-book path".) The engine's
constituents must be configured to the simulated universe — `build_scenario(...,
compute_indices=True)` does this from the world's SYN-20/25/10 baskets, starts the
all-share index with the securities listed at the first session, and attaches an
`IndexMaintenance`. The loop calls it before each session (capital changes going
ex, delisted members replaced, six-monthly reviews) and after each close (activity
for the next review, new listings joining the all-share index), and counts each
booked fill as a deal for the INDEX-10 ranking. Membership changes are listed in
`index_engine.maintenance.changes`; the rules, sources and assumptions are in
`core/indices/README.md`.
(NB: `MarketSimulation.current_index` is the tape day cursor, not an index
value — the live index values live in `index_history`.)

**Opt-in AML compliance** (`compliance=...`, default `None` = bit-identical): an
era-gated `simulation.compliance.ComplianceMonitor` gates each intent pre-trade
(sanctioned / frozen accounts cannot trade: their intents are refused, and a seat
sanctioned or frozen during a run has its open orders canceled at the next open,
their holds released) and checks every booked fill
post-trade, on the taker, maker and batch paths: a fill at or above the
cash-reporting threshold is filed as a cash-transaction report, and a trader's
total for the day reaching the threshold raises a daily-total flag, at most once
per trader per day. `ComplianceMonitor.filings` holds both, each with its
`kind`. Inactive (pass-through) before the statutory AML regime starts on
28 June 2010; the threshold steps up on 6 October 2023, when the regulations
that set the lower amount were replaced (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`,
section 8). `build_scenario(..., compliance=True)` attaches it, and it re-checks
both dates at the open of every trading day, so a run that crosses either date
switches on that day. It sits in the loop's decision path next to the risk
gate. AML surveillance beyond these two checks is not modeled.

## Lifecycle

- **Start / end**: starts at tape day 0; `run()` advances until **terminal** —
  horizon exhausted, all participants bankrupt, or a terminal `halt()`.
- **Pause / resume**: state is explicit; just stop calling `step()`.
- **Snapshot / restore** (`snapshot.py`): serialize clock + the random streams
  (the run's and each participant's) + every ledger + the event log — plus the
  state of every component that changes during a run (behaviors, buyback
  programs, indices and the day's deal counts, the dealer book, the AML monitor,
  the lending market, the maker/taker policy's totals, resting orders) —
  to pause-to-disk, branch, or start new runs mid-market. A restored run
  continues bit-identically, whether into the same simulation (an `atomic_steps`
  rollback is one) or into a freshly-rebuilt roster (the real persistence path).
  A restore makes the event log the snapshot's, so a restore into the same
  simulation, or an `atomic_steps` rollback, keeps no event of the days it
  undoes. It also gives each seat the fee engine of the last day that opened,
  and lifts the poison a failed step leaves. Only per-day scratch that the next
  day sets before reading it is not carried (the snapshot module's docstring
  names it).
- **Fast-forward** (`loop.fast_forward`): advance with designated participants
  idle (background-only) while **all money-affecting events still fire**
  (settlement, mark-to-market). The determinism guard test asserts a
  fast-forward with no idle set is identical to stepping.
- **Replay** (`replay.py`): deterministic re-run (same seed + roster + tape →
  identical, in every era) and **counterfactual** (swap one participant's
  behavior against the same seeded background: when every day fills from the
  price series, every other participant's results are unchanged). Each
  participant draws from its own random stream (`view.rng`, seeded from the run
  seed and its id), so a swapped behavior's draws change no other participant's.
  `counterfactual()` and `run_counterfactual_backtest()` share one guard that
  refuses the configurations that void this: `endogenous_impact`, an era-aware
  tape with a day before 11 September 2006, and a risk engine that is not
  replay-safe. The guarantee covers the participants: the recorded 10-name
  index can differ, because its review ranks names partly by deals, which count
  every participant's fills (no participant reads an index; both circuit
  breakers read the 20-name index, ranked by market capitalization).
- **Event sourcing** (`events.py`): every open/fill/close is appended to a
  reusable `EventStore` under one run id, tagged with the loop mode. One run id
  is one log: two simulations recording under one run id in one store read, and
  restore, each other's events, so give each its own (the default log has its
  own store and a run id from the seed). Restoring a snapshot into a simulation
  whose store another log already records the snapshot's run in is refused.

## Files

| File | Role |
| --- | --- |
| `tape.py` | `PriceTape` — daily closes/volumes/highs/lows/opens (`opens` feeds gap-aware resting fills); `from_synthetic_market()`; `with_warmup(n)` / `warmup_bars` — a history-only prefix that behaviors see but nobody trades, so long-lookback signals (the 63-day trend needs 64 bars) are live from step 1 instead of idling that archetype. Sits outside `len(tape)`, so trading indices stay 0-based. |
| `loop.py` | `MarketSimulation` — `step()`, `run()`, `fast_forward()`, execution + termination |
| `events.py` | `EventLog` over `frontier_market.infrastructure.event_store` |
| `snapshot.py` | `snapshot()` / `restore()` — clock, the random streams (the run's and each participant's), account ledgers, the event log, the lending market with its requests and loans, resting orders, impact/FX offsets, risk ledger, the AML monitor, the maker/taker policy's totals, the day's deal counts, the marks behind `prices()`, plus stateful-behavior state (duck-typed `snapshot_state`/`restore_state`) and buyback-program counters, so a restore reproduces the run; and the market-health counts, so its `RunResult.health` covers the whole run. |
| `replay.py` | `simulate()` (deterministic), `counterfactual()` |
| `corporate_actions.py` | Holder-side corporate-action effects in the loop: dividend / sold-rights cash (signed — shorts pay), split/bonus share+basis rescales. Fires on exactly the bar the tape adjuster rescaled. Dispatches on the action-type **name** (not `isinstance`), a defensive boundary so a `CorporateAction` from any import path is handled correctly. |
| `loop.py` (buybacks) | share-buyback execution accounting: after an `issuer` participant's buy fills, `_record_buyback_fill` updates the `BuybackProgram` treasury / public float and emits `BUYBACK_EXECUTED`, gated by the era's `buybacks_permitted`. Buybacks have no ex-date price jump; the price effect comes from the issuer's flow via the endogenous-impact overlay. |
| `calendar.py` | `EventCalendar` — one queryable calendar over holidays + corporate actions + MPC days + news + custom entries (`from_world`, `events_on/between`, `next_event`, `upcoming`, `schedule_event`); `branch_tape_with_action` for price-affecting mid-sim events (never mutates a tape in place). |
| `orders.py` | `PendingOrderLedger` — resting limit orders for the tape-driven loop: track / amend / cancel before fill; fills when the day's range crosses the limit, priced at the limit or at the session open if the market gapped through it (`loop._resting_fill_price`). Deterministic ids, snapshot-safe. **Nothing rests without `passive_limit_bps` unless a liquidity provider is seated.** |
| `metrics.py` | `FinancialMetrics` — Sharpe/Sortino/Calmar/Omega, VaR/CVaR, max drawdown, ulcer, distribution + benchmark-relative metrics. |
| `market_health.py` | `MarketHealth` / `MarketHealthAccumulator` — market-Viability diagnostics attached to `RunResult.health`: orders that reached the market (`total_orders`, and per seat on the accumulator), trades per decile, slippage mean/median/p90 (fixed-bin histogram, O(1) per fill), impact saturations, per-seat `(fees + slippage) / capital`, seats that never filled. Pure observation — it moves no number. **Read `health.market_died` before trusting any other figure**: a run whose market stopped trading half way through still reports a plausible `final_equity`. |
| `backtest.py` | `run_backtest()` / `run_counterfactual_backtest()` — per-day equity-curve capture over the loop, `BacktestReport` (metrics + turnover + fees + fill stats), `save_report()` / `load_report()` JSON with strategy-spec provenance |

## Reachability matrix (what a run exercises)

`MarketSimulation` takes 40 constructor parameters, and `build_scenario`, the turnkey
entry point, exposes 40. `simulation/tests/test_reachability.py` rebuilds the matrix
below from the live objects under a maximal invocation (every option `build_scenario`
exposes, turned on): every simulation input is in use. Three are structural (`tape`,
`participants`, `seed`); of the other 37, `build_scenario` sets 29, and eight keep
`MarketSimulation`'s own defaults on that path, marked "default" below: build
`MarketSimulation` directly to change them. Most options are off by default, so a
default run exercises far less than a maximal one; the table says what each input
does. The two parameter counts are pinned by
`test_the_quoted_parameter_counts_are_still_true`, and the table itself by
`test_the_readme_table_names_every_input_as_the_code_wires_it`.

**Participants interact only through endogenous impact, or before 11 September 2006.**
On the daily loop, fills come from the shared price series, so in a `CONTINUOUS_LOB` era
one participant's trades do not move the prices another trades at: with
`endogenous_impact` off (the default), participants do not interact.
`endogenous_impact=True` lets order flow move prices; it voids the counterfactual
guarantee (a participant's background no longer stays fixed when its own actions
change), so `replay.counterfactual` refuses to run. In `MatchingMode.CALL_OVER` eras,
`_clear_call_over_round` crosses the day's intents, so marketable orders meet each
other there; passive orders rest in the ledger and resolve against the price series.
In the `MatchingMode.OTC_DEALER` era (before 1954), `_clear_otc_round` negotiates each
order with one dealer per security, whose quotes move with its inventory and whose
search draws on the loop's own random stream, so one participant's trades change the
terms another gets. For both, `counterfactual()` and `run_counterfactual_backtest()`
refuse an era-aware run with a day before 11 September 2006. Measured with
`build_scenario(seed=0, n_days=60, n_securities=30)` and `retail_1` swapped to
`buy_hold`: 3 of 5 other participants ended with different equity from 4 March 1935,
1 of 5 from 4 March 1985, and none of 9 from 4 March 2008.

**Settlement options.** `settlement_day_count` (`"business"`, the default, or
`"calendar"`) sets how T+N is counted; `lock_sale_proceeds` (on by default) holds
long-sale proceeds until T+N (off, only the share leg locks); and
`settlement_cycle_days` sets T+N for the run, taking precedence over the
`frictions.yaml` registry, then the dated settlement schedule
(`era_profile.SETTLEMENT_CYCLE_SCHEDULE`: T+14 before 1954, T+7 from 1954, T+5 from 1
August 2000, T+4 from 10 November 2004, T+3 from 4 July 2011), then the account's
constructed lag. Each cycle from T+0 to T+5 gives a
distinct result (`simulation/tests/test_settlement_reachability.py`). While a per-run
or registry override is active, `MarketView.settlement_cycle_days` publishes the
cycle in force; otherwise it is `None`.

| Option (constructor parameter) | Reachable? | What it does |
| --- | --- | --- |
| `risk_engine` | **Yes** (`build_scenario(risk_engine=True)`) | Off by default. Enabled, the `risk/` package runs: drawdown, concentration and market-wide monitors -> policy -> freeze / market-halt mitigation. This is also what makes `max_daily_loss_pct` / `max_drawdown_pct` live, via `DrawdownMonitor` -> `Participant.risk_check`. |
| `slb_market` | **Yes** (`build_scenario(slb_market=True)`) | Off by default, so `Participant.can_short` is `False` and `long_short_fund` runs long-only. Enabled, shorting works. Eligible tickers come from the SYN-20 index and issued shares from the securities registry, so the Index-20 eligibility rule and the 10 % short position cap per participant both have real data. |
| `fee_engine_factory` | **Yes**, default (always: `MarketSimulation` builds `frictions.fees.fee_engine_factory()` unless given another) | Every run charges each participant through its own era-correct engine: the exchange's fixed commission scales before 19 July 2002; from then the statutory schedules, with negotiated brokerage (the same share of the cap in force as `archetype.brokerage_rate` is of 1.76 %) under the era's degressive tiering (from 2016: 1.76 % up to 100,000 FMU, at most 1.36 % above); the statutory levies, stamp duties and VAT on brokerage where they applied; and physical-settlement cost. No shipped archetype carries a minimum commission. `frictions/README.md` describes the engine. |
| `tier_map` | **Yes** (`build_scenario(tier_map=True)`) | Off by default. Enabled, tickers are tiered by opening market capitalization (terciles; shares outstanding times initial price, known before trading), which activates two consumers: `candidate_universe` universe filtering by `tier_preference` (read by 10 behaviors) and `ConstraintSet.max_tier_exposure` (from `max_tier3_exposure`, set for 10 of the 11 archetypes). `BidAskSpreadModel` ranks the same measure into its own four `LiquidityTier` bands on every era-aware run. |
| `cash_interest_rates` | **Yes** (`build_scenario(cash_interest=True)`) | Off by default, so idle cash earns nothing in a default run. Enabled, each seat accrues deposit interest at the policy rate from `world.policy_rates`. **A large effect, not a rounding one**: idle cash earns the policy rate, around 10 % a year in the default world. Four declarable caveats: it **rewards inertness** (seats sit on ~100 % cash and no behavior models the cash-vs-equity tradeoff), interest is **untaxed** while dividends model withholding, `periods_per_year` is hardcoded 252 against era-specific calendars, and `home_cash`/collateral do not accrue. See the `build_scenario` docstring. |
| `news_by_date`, `calendar` | **Yes** (`build_scenario(news=True)` / `event_calendar=True`) | Both off by default. Two consumers read them, both through `MarketView.event_severity(ticker)`: the `_shape_order` event-risk damper (entries sized by `1 - severity`, refused above 0.60, **buys only**) and the market maker's adverse-selection widener (`compute_quote(toxic=...)`). Neither acts on a default run. **`news=True` also changes the tape** (news impacts are priced into the generated path), which is the other reason it is opt-in. `event_calendar=True` is tape-neutral. |
| `fx_rates` (global series) | **Yes** | `scenario._primary_fx_series` passes the generator's primary pair, so `MarketView.fx_rate` / `fx_history` reach participants without a home currency too. It moves no number (`test_loop_news_fx.py::TestBuildScenarioWiresTheBaseSeries`): `macro` is the only FX-reading behavior, only `foreign_investor` uses it, and foreign seats read `fx_rates_by_pair`. Populated when foreign seats are requested **or** `simulate_fx=True`. |
| `endogenous_impact` | **Yes** (`build_scenario(endogenous_impact=True)`) | Off by default. On, participant order flow moves prices, so participants interact; it voids the counterfactual guarantee, and `replay.counterfactual` refuses to run. |
| `injected_events` | **Yes** (`build_scenario(injected_events=[...])`) | None by default. Scheduled shocks: a cash dividend, a trading halt, a market closure or a terminal halt (`MarketSimulation.INJECTABLE_KINDS`). |
| `listings`, `delistings` | **Yes** (`build_scenario(dynamic_universe=True, lifecycle_config=...)`) | Empty by default. With `dynamic_universe=True`, securities list and delist during the run at the eras' listing and delisting rates (`LifecycleConfig.era_default`), or at the probabilities a `lifecycle_config` sets; calibration measures each one over its listed life only. |
| `maker_taker_policy` | **Yes** (`build_scenario(maker_taker_policy=...)`) | None by default, so every fee is unchanged. On, passive fills earn the maker side of the schedule and aggressive fills pay the taker side; the `adaptive_liquidity` behavior adapts to the same schedule. |
| `spread_multipliers` | **Yes** (`build_scenario(news=True, news_spread_widening=...)`) | Off by default. Per-session, per-security multipliers on the half-spread an aggressing fill pays; `build_scenario` sets them to `1 + news_spread_widening * (m - 1)` on a security's news days, `m` being that day's news volatility multiplier from the tape's own news impact path. Resting (maker) fills pay no half-spread, so they are unaffected. `news_config` (the tape's news-day volume surge and range widening, `NewsConfig.news_volume_beta` / `news_spread_beta`) is passed to the world. Both require `news=True`. Sources and why it is off by default: the `build_scenario` docstring. |
| `order_tif_days` | **Yes** (`build_scenario(order_tif_days=...)`) | How many trading days a resting order lives (5 by default; `None` keeps it until canceled). |
| `passive_limit_bps` | **Yes** (`build_scenario(passive_limit_bps=...)`) | None by default. Re-prices a directional order that many basis points behind the touch, so that it rests (below). |
| `ex_date_order_policy` | **Yes** (`build_scenario(ex_date_order_policy="cancel")`) | `"stand"` by default: open orders stand through a corporate action. `"cancel"` cancels a security's open orders before its ex-date session, and their holds return. |
| `settlement_cycle_days` | **Yes** (`build_scenario(settlement_cycle_days=...)`) | None by default. Sets T+N for the run, over the registry and the dated schedule (settlement options, above). |
| `index_halt_on_breaker` | **Yes** (`build_scenario(compute_indices=True, index_halt_on_breaker=True)`) | Off by default. Ends the run on a day the INDEX-20 falls more than 5 %, after R2025 Rule 9.4.1(ii). |
| `impact_model`, `event_log` | **Yes**, default (built by `MarketSimulation`) | On an era-aware run, the square-root impact model; the event log, with a run id derived from the seed. |
| `history_window`, `execution`, `termination`, `record_events`, `atomic_steps` | **Yes**, default (not `build_scenario` parameters) | The market view's 64 sessions of history; `ExecutionConfig()`, whose impact is capped at 10 %; `TerminationConfig()`, which ends a run when every seat is below 5 % of its starting cash; every event recorded; and a step that raises refuses further steps rather than rolling back. |
| `compliance`, `index_engine`, `spread_model`, `buyback_programs`, `active_mask`, `corporate_actions`, `sector_map`, `fx_rates_by_pair`, `max_participation`, `enable_resting_orders`, `era_aware` | yes | — |

Two caveats that reachability alone does not capture:

- **Resting orders are inert for the directional behaviors.** Every
  *directional* built-in quotes at the tape price, so nothing is non-marketable
  and the ledger stays empty. The *liquidity-provider* archetype
  (`market_maker`) does rest, because it is the only one that quotes away from
  the mid. Use `passive_limit_bps` (below) to make the directional
  roster rest, or `submit_order` for scripted callers.
- **The universe size is the one asked for.** On an era-aware run any
  `n_securities` given is used; left at `None` (the default), the start date's era
  sets it (`EraProfile.typical_listed_count`). An unknown name in `extra_archetypes` raises,
  as does one the default mix already seats or one listed twice (either would seat a
  second participant under one id; `domestic_per_archetype` sets the seats per
  archetype) (`simulation/tests/test_public_api_contract.py`).

## Usage

```python
from frontier_market.synthetic.world import SyntheticMarket
from frontier_market.participants import get_participant_registry
from frontier_market.simulation import PriceTape, MarketSimulation

world = SyntheticMarket.generate(seed=7, n_securities=25, n_days=60, daily_only=True)
tape = PriceTape.from_synthetic_market(world)
traders = get_participant_registry().build_roster("full_ecosystem")
result = MarketSimulation(tape, traders, seed=7).run()
```

## Backtesting

```python
from frontier_market.participants.behaviors import build_behavior
from frontier_market.simulation import (
    run_backtest, run_counterfactual_backtest, save_report,
)

factory = lambda: get_participant_registry().build_roster("full_ecosystem")

# Per-participant reports: equity curve, Sharpe/Sortino/Calmar/VaR/CVaR/maxDD,
# turnover, fees, fill stats (n_fills, avg execution cost in bps vs tape close).
reports = run_backtest(tape, factory)

# Evaluate one strategy against an identical background:
base, cf = run_counterfactual_backtest(
    tape, factory, "retail_1", build_behavior("param_momentum", lookback=10),
)
save_report(cf, "results/param_momentum_seed7.json")
```

Same seed + factory + tape = identical report (asserted in tests). The
counterfactual pair isolates the behavior change exactly: every other
participant's equity curve is bit-identical across the two runs. That holds here
because this loop runs with `era_aware=False`, so every day fills from the price
series; the function refuses an era-aware tape with a day before 11 September
2006, and the other configurations listed under "Replay" above. Each of the two
runs gets its own deep copy of the objects passed in, both taken before the
first run, so a risk engine or a lending market starts each run from the state
passed in, and the objects passed in are left as they were. `buyback_programs`
are refused there: the issuers the factory builds hold their own programs, which
a copy would split from the loop's. `counterfactual()` runs one side only, so
the objects passed to it must be built afresh, as for the baseline.

## Corporate actions + cash interest (opt-in)

```python
world = SyntheticMarket.generate(seed=7, n_securities=25, n_days=300, daily_only=True)
sim = MarketSimulation(
    tape, traders, seed=7,
    corporate_actions=world.corporate_actions,            # holders get dividends
    cash_interest_rates={r.date: r.rate for r in world.policy_rates},  # idle cash earns
)
```

- **Corporate actions**: on the same bar the tape adjuster rescaled, holders
  are entitled to the dividend (signed by position — shorts owe the manufactured
  dividend; entitlement follows trade date, so unsettled T+3 buys count) and
  are paid on its payment date: until then the amount sits in
  `Account.unsettled_cash`, which counts in equity. A dividend without a payment
  date (a hand-built action, or a world saved under schema version 4 or earlier)
  is paid on the ex-date. Splits/bonus rescale holdings + settled + pending lots +
  (inversely) cost basis, and rights are sold for their theoretical value on the
  ex-date. The record date is not modeled.
  Each application is event-logged (`CORPORATE_ACTION_APPLIED`); everything
  is a pure function of (tape, actions), so snapshot/restore and replay are
  unaffected. Default `None`: no holder effects.
- **Cash interest**: each day, the cash balance (free cash plus cash held for
  open orders) accrues `rate/252` using the latest
  policy rate on/before the day (carry-forward lookup, so the rate axis need
  not match the tape axis). Tracked in `Account.cumulative_interest`.
  Reachable from the turnkey path via `build_scenario(cash_interest=True)` —
  **opt-in and off by default, because it is a large effect**: about +1.6 % on
  idle cash over 40 trading days at ~10 % a year. Read the four caveats in the reachability
  table above (chiefly: it rewards inertness, and no behavior models the
  cash-versus-equity tradeoff) before citing a run with it enabled.
  Only FMU cash accrues (`cash` and `held_cash`); `home_cash` and posted
  collateral do not.
- **Share buybacks (opt-in)**: `MarketSimulation(buyback_programs=
  {ticker: BuybackProgram})` plus an `issuer` participant (see
  `participants/kits/buyback_issuer`). The issuer posts capped marketable buys;
  after each fill the loop records treasury / public-float against the program
  and emits `BUYBACK_EXECUTED`, gated by the era's `buybacks_permitted` (2021+).
  Unlike dividends/splits a buyback is not baked into the tape — the price effect
  emerges from the issuer's demand via the endogenous-impact overlay.
- **Turnkey**: `scenario.build_scenario(...)` wires
  `corporate_actions=world.corporate_actions` (so holders receive their
  dividends) and, with `buybacks=True` in a permitted era, generates buyback
  programs + adds funded `issuer` participants automatically. Additional opt-in
  knobs (all default-off): `vol_clustering` (GARCH daily clustering tape),
  `compute_indices` / `index_halt_on_breaker` (live INDEX-20 + circuit breaker),
  `compliance` (era-gated AML gate), and roster completeness
  `with_market_makers=N` / `extra_archetypes=[...]` (the registry builds all 11
  archetypes; the default domestic mix is a subset, so market makers and the
  `long_short_fund` / `passive_investor` / `crowdfunding_investor` archetypes are
  added on request, era-gated).

## News + FX exposure (opt-in)

```python
from frontier_market.synthetic.news import news_events_by_date

sim = MarketSimulation(
    tape, traders, seed=7,
    news_by_date=news_events_by_date(world.news_events),
    fx_rates=world.fx_rates["FMUUSD"],
)
```

Behaviors then see, on every `MarketView`: `news_today` / `news_recent`
(the trailing history window of `NewsEvent`s) and `fx_rate` / `fx_history`
(FMU/USD level + trailing series, carry-forward by date). Without these kwargs
every view field is empty/None and no behavior reacts to news or FX.

Of the built-in behaviors only the foreign investor's `macro` reads FX:
[`behaviors/macro.py`](../participants/behaviors/macro.py) reads `fx_history`
(its trend gate is home-currency-adjusted — local trend minus FMU depreciation)
and `fx_rate` (re-entry funding), and 21-day depreciation beyond ~3 % triggers a
full repatriation exit. No built-in behavior reads `news_today` / `news_recent`
directly; the consumers below read them through `event_severity`.

**Turnkey news + calendar.** `build_scenario(news=True)` generates
the stream and wires `news_by_date`; `event_calendar=True` attaches an
`EventCalendar`. Both off by default. `news=True` **changes the tape** (impacts
are priced into the generated path); `event_calendar=True` does not. The two
consumers read one shared signal, `MarketView.event_severity(ticker)` —
worst-severity in `[0, 1]`, firm/sector/macro scope mapping, scheduled calendar
events contributing a lower floor (`SCHEDULED_EVENT_SEVERITY = 0.25`) because a
dated event is anticipated rather than surprise information.

**Methodology, and it constrains what these flags may be used for:**
`NewsEvent.drift_shift` decays forward, so reading today's news is genuinely
predictive. Every consumer is therefore **defensive** — entries sized down or
refused, spreads widened — and none is directional, so no seat gains a free
alpha edge from the wiring. `TestConsumersAreDefensiveOnly` asserts news can
never *increase* an order. An alpha-extracting news trader is out of scope.

**Turnkey.** `build_scenario` passes the global/base series as
`fx_rates` (see `scenario._primary_fx_series` for which pair is "the" base: the
first key of `world.fx_rates`, which is the generator's own primary pair — the
one driving `fx_equity_beta` — rather than a hardcoded `"FMUUSD"` second
opinion). `simulate_fx=True` generates that series even with **no** foreign
seats, so a domestic-only study can carry an exchange rate; it is tape-neutral
(`fx_equity_beta` defaults to 0.0).

## Event calendar + injection

```python
from frontier_market.simulation import EventCalendar

cal = EventCalendar.from_world(world)         # holidays + CAs + MPC + news
cal.upcoming(some_date, 30, kind="corporate_action")
cal.schedule_event(some_date, "custom", payload={"note": "experiment marker"})

sim = MarketSimulation(tape, traders, seed=7, calendar=cal)  # behaviors see view.calendar
```

Three injection tiers for experimenter events (a script uses the same APIs):

1. **Pre-generation (primary)** — `SyntheticMarket.generate(
   extra_corporate_actions=[...], extra_news_events=[...])`: injected events
   are first-class (priced into the tape, persisted, on the calendar), and
   are honored even with `corporate_actions=False` / `news=False`.
   Regenerate-and-run is the deterministic, replay-safe default.
2. **Mid-simulation (constrained)** — `sim.inject_event(date, kind, ...)`
   for non-tape-rewriting effects: `cash_dividend` (credits/debits signed
   holdings), `trading_halt` (a ticker's intents dropped N bars),
   `market_closure` (trading round skipped; settlement/interest/MTM still
   fire), `halt` (terminal). Effects land on the first bar with
   `date >= injected date`, are event-logged, and the pending queue +
   active halts are snapshot/restore-safe. Counterfactual contract: a
   comparison run must receive the same injection list (pass it via the
   `injected_events=` constructor argument).
3. **Price-affecting mid-simulation** — `branch_tape_with_action(tape,
   action, from_index)` returns a NEW adjusted tape to resume on from a
   snapshot; comparisons with the un-branched run beyond the branch point
   are invalid by design.

## Resting orders (opt-in)

```python
sim = MarketSimulation(tape, traders, seed=7, enable_resting_orders=True, order_tif_days=5)
```

Non-marketable limits (buy below / sell above the current price) rest in a
`PendingOrderLedger` instead of filling instantly, and fill at the limit
price (or the open, if the session gapped through it) when the tape's daily
high/low crosses it (close-only fallback when
the tape has no range; matching starts the bar after submission). Track /
manage between steps via `sim.open_orders(pid)`, `sim.cancel_order(...)`,
`sim.amend_order(...)`, and rest new scripted orders via
`sim.submit_order(pid, intent)`; behaviors see their own orders on
`view.open_orders` and may return `OrderAction("cancel"|"amend", ...)`
items from `decide()`. The directional built-in behaviors (momentum, value,
balanced, quantitative, ...) quote at the tape price, so the flag alone leaves
their execution unchanged (tested).

### Making the directional roster rest: `passive_limit_bps`

```python
sim = MarketSimulation(tape, traders, seed=7, enable_resting_orders=True,
                       passive_limit_bps=25)   # quote 25bp behind the touch
```

`enable_resting_orders` alone rests nothing for a directional roster (see the
caveat above). `passive_limit_bps` is the other half: `Participant._shape_order`
re-prices an order to sit that many basis points **behind** the tape price
(buy below / sell above), making it non-marketable so it rests.

It is a **policy** knob rather than a per-behavior decision, and lives in
`_shape_order` alongside the other three execution rules, because *where* an
order sits relative to the touch is an execution choice, not an alpha one. It
requires `enable_resting_orders=True` and **raises** rather than silently doing
nothing if you forget — a non-marketable limit with no ledger simply never
trades.

Measured with `build_scenario(seed=5, n_days=120, n_securities=30,
enable_resting_orders=True, passive_limit_bps=...)` (orders rested are
`ORDER_ACCEPTED` events, fills are resting fills):

| `passive_limit_bps` | orders rested | filled | expired | fill rate |
| --- | --- | --- | --- | --- |
| off | 0 | 0 | 0 | — |
| 10 | 1,050 | 874 | 162 | 83.2 % |
| 25 | 1,092 | 872 | 205 | 79.9 % |
| 50 | 1,143 | 876 | 249 | 76.6 % |
| 100 | 1,276 | 895 | 354 | 70.1 % |
| 250 | 1,788 | 839 | 891 | 46.9 % |

Monotone in both directions, which is what makes it a model rather than a
switch: quoting further from the touch rests more orders and fills a smaller
share of them. The effect on returns at 25 bp is a size/liquidity tradeoff
rather than a free lunch — small seats save the spread and still get filled
(mean return against the same run without the knob: `retail` **+0.57**
percentage points, `hnwi` **+0.68**), while the largest seat misses trades
(`fund_manager` **-0.03**).

**A full exit is exempt** and stays marketable, on the same principle as the
odd-lot liquidation carve-out and the buys-only event damper: a policy knob may
delay or shrink exposure, never stand between a seat and the door. A partial
trim is not an exit and is made passive.

The run-wide knob can be refined per archetype (`InvestorArchetype.passive_limit_bps`,
YAML `behavior.passive_limit_bps`; see `participants/README.md`), for example
retail working limits while an index tracker takes the print. No shipped
archetype declares one.

### Resting fills are gap-aware

A resting order fills at its limit **unless the session opened beyond it**, in
which case it fills at the open — an order cannot execute at a price the market
never printed. `PriceTape.opens` carries the opens; a tape without them fills at
the limit.

Filling at the limit through a gap would not flatter passive strategies; it
would penalize them, on both sides: a buy limit at 95 on a day opening at 88
would be booked at 95, and a sell limit at 105 on a day gapping to 112 at 105.
Only seats that rest orders are affected.

(The famous gap-related backtest bias — claiming fills the market never offered
— lives in the *crossing* test, not the price, and that test is correct here: a
resting buy requires `low <= limit`.)

Resting fills pay **no half-spread and no impact**: those frictions model
aggressing flow, and a resting order is the passive side.

**The market maker is the exception, and it matters.** `MarketMakerKit` quotes
bid below / ask above mid, so its orders are non-marketable by construction and
do rest under this flag — which is the only way it can earn its spread rather
than pay it. With the flag off, every fill (its own included) is priced as an
aggressor by `_execution_price` (tape ± half-spread ± impact), so a two-sided
quoter pays the spread on both legs: the opposite of market making, and a loss
that grows with the size it is permitted to quote. Measured over 400 days with
one market maker at a 15 % participation cap, seeds 0 to 4
(`build_scenario(n_days=400, with_market_makers=1, max_participation=0.15,
seed=s)`): the seat returns **-23.8 %** on average without resting orders
(-38.7 % to -15.0 %) and **-6.3 %** with them (-14.2 % to +0.5 %). Resting
orders narrow the maker's loss; they do not make it profitable on every seed.
Enable them — `build_scenario(enable_resting_orders=True)` — for any study
whose conclusions involve the `market_maker` archetype; otherwise that seat's
result is an artifact of the execution model, not a finding about market
making.

### Holds and limits at order entry

A resting order puts what it commits on hold in its participant's account
when it is placed, as a broker's order-entry check does
(`Account.hold` / `Account.release`, called by `MarketSimulation._rest` and
`_release`):

- a **buy** holds its limit value plus its fee as a maker
  (`Account.held_cash`);
- a **sell** holds the free settled shares it delivers
  (`Account.held_shares`). A participant that cannot short in the run (its
  archetype forbids it, or no securities-lending market is attached) must
  cover the whole sell; one that can holds what is free, and the rest opens a
  short at fill.

Held amounts stay in equity but leave free `cash` and the sellable
`settled_holdings`, so later orders, instant fills, short openings and
repatriation see only what is free, and two orders cannot spend the same cash
or sell the same shares. An order the account cannot cover is refused when it
is placed (`ORDER_REJECTED`, reason `insufficient_free_cash` or
`insufficient_free_shares`). The holds return when the order fills, is
canceled (`cancel_order`, or a repatriating seat withdrawing its open buys)
or expires; `amend_order` swaps them for the amended order's.

The archetype's position, sector and tier limits count the participant's
open orders as if they fill: `Participant.act`, `submit_order` and
`amend_order` pass them to `ConstraintSet.check_order` (`open_intents`),
together with the intents already accepted on the same bar. The sector and
tier totals are gross, net for a `market_neutral` book (`participants/README.md`,
"Open-order holds"). Limits are checked at the prices of the bar on which an
order is placed, not again at fill.

A short sale is also checked when it is placed: the lending market must be
able to lend the short part today (its rules and supply, `SLBMarket.locate`),
or the sell is refused with the detail `no borrow: ...`. Collateral is checked
when the short opens, at fill.

A fill books in full or not at all: every condition of both parts of a sell is
checked before anything is booked (`Participant.on_fill`,
`SLBMarket.can_open_short`). Free cash can go negative through costs that are
not orders (borrow fees, margin-call penalties, manufactured dividends), so a
released hold may no longer cover its fill; a fee can change between entry and
fill or exceed a small sale's proceeds; and a short opens only if the seat
holds nothing long in the name after the long part. A resting fill that is
refused cancels the order (`ORDER_CANCELED`, reason `refused_at_fill`, with
its `side` and `cause`); a refused instant or batch fill is logged as
`ORDER_REJECTED` with the same reason and cause. `sim.order_ledger.submit` checks and
holds nothing, so an order placed there meets only the fill-time check.

By default an open order stands through its security's corporate action, as
the trading rules FME follows have it (they neither adjust nor cancel open
orders at an ex-date; the sources document cites them): after a split it keeps
its quantity and limit, and its held shares stay held while the free settled
shares rescale (`Account.apply_share_ratio`); an order placed before a dividend
can fill after the price falls by it. `build_scenario(ex_date_order_policy="cancel")`
instead cancels a security's open orders before its ex-date session
(`ORDER_CANCELED`, reason `corporate_action`), releasing their holds; seats can
place new orders the same day.

With the AML gate on (`compliance=...`), a seat sanctioned or frozen while its
orders rest has them canceled at the next open, before the resting-order pass
(`ORDER_CANCELED`, reason `compliance_block`), releasing their holds; the gate
refuses its new orders, so it books no fill from that open on.

Resting fills pay no half-spread or impact, because those model aggressing
flow and a resting order is the passive side. The order book in
`core.orderbook` is not used on this path: at daily cadence it would be empty
or one-sided, and participant orders moving a shared execution price would
break the counterfactual guarantee.

## Endogenous impact (opt-in)

```python
sim = MarketSimulation(tape, traders, seed=7, endogenous_impact=True)  # or EndogenousImpactConfig(...)
```

Participant flow moves the market: each day's aggregate net signed
notional per ticker imprints a persistent square-root-impact offset
(decaying, capped) and every exposed price becomes `tape * (1 + offset)`.
Optionally, net foreign flow drives a runtime FX offset
(`fx_feedback_gamma`; scales `view.fx_rate` only — `fx_history` stays
exogenous). The tradeoff, stated plainly: one agent's trades change
everyone's prices — the phenomenon being modeled — so the counterfactual
background-invariance guarantee is void; `counterfactual()` and
`run_counterfactual_backtest()` refuse to run with it and you compare
paired full re-runs instead. Determinism given (seed, roster, tape) still
holds and the offsets are snapshot-safe. You choose per experiment: clean
attribution (tape-driven) or market feedback (this overlay) — both at once
is mathematically impossible.

## Era-aware microstructure + frictions (opt-in)

```python
sim = MarketSimulation(tape, traders, seed=7, era_aware=True)
```

Methodology: frontier/emerging markets are defined by their *microstructure* and
*illiquidity*, both of which change dramatically across history. When
`era_aware=True`, the loop resolves the active `EraProfile` per bar (via
`get_era_profile(date)`) and clears the day's flow using that era's
**matching mode**, plus era-relative frictions — all sourced from the profile.
Default `era_aware=False` runs the era-agnostic baseline (no collection, no
scaling, no WHT), mirroring the opt-in discipline of
`impact_model` / `endogenous_impact` / `risk_engine`.

### Matching mode (`EraProfile.matching_mode`)

- **`CONTINUOUS_LOB`** (automated trading, from 11 September 2006) — the current path: each intent fills at
  the tape price via `_execution_price`, with the effective half-spread scaled by
  `EraProfile.spread_multiplier` and impact by `impact_multiplier` (1.0 today,
  rising for the thinner early-ATS eras, e.g. ~1.5x in 2006-2013). Composes on top
  of any injected `spread_model` / `impact_model`.
- **`CALL_OVER`** (1954 to 10 September 2006, the call-over and floor decades) —
  the day's intents are collected and, per ticker, **crossed once at a single
  maximum-volume clearing price** (`core/orderbook/call_over.py`, the same auction
  algorithm as the electronic opening cross). Only matched volume trades;
  one-sided days clear nothing — realistic for a thin call market. No archetype
  intermediates it: every seat starts the run holding an opening portfolio
  (`build_scenario`; see `participants/README.md`, "The call-over has no
  intermediary").
- **`OTC_DEALER`** (pre-1954 gentleman's agreement) — each intent is negotiated
  against an inventory-aware broker-dealer (`core/orderbook/dealer_market.py`):
  Ho-Stoll inventory pricing + Duffie-Garleanu-Pedersen search (a failed search =
  no trade today, `reason="no_dealer_counterparty_otc"`) + Nash bargaining.
  Deterministic via the seeded `self.rng`; dealer config derives from the era's
  `spread_multiplier` / `no_trade_probability`.

### Holding friction (all eras)

- **Dividend withholding tax** — cash dividends are credited net of the rate in
  force on the day (`era_profile.dividend_wht_on`: the resident rate, or the
  non-resident rate for `foreign_investor` participants). See
  `simulation/corporate_actions.py`.

The per-era values and the dated schedules live in
[`core/regulatory/era_profile.py`](../core/regulatory/era_profile.py); the
matching-mode primitives live in `core/orderbook/{call_over,dealer_market}.py`
(both carry full methodology docstrings with citations).

## Known caveats

1. **Corporate-action effects are opt-in.** Without `corporate_actions=...`
   the tape drops on ex-dates but holders receive nothing (a wealth leak).
   Direct `MarketSimulation` rosters should pass `world.corporate_actions`;
   `build_scenario` does.
2. **Two order-lifecycle implementations, kept separate.** The
   exchange-grade book (`core.orderbook` behind `core.simulator.Simulator`)
   has continuous matching, auctions, and time priority; this loop's
   opt-in `PendingOrderLedger` (above) gives tape-driven participants
   track/amend/cancel with daily-range matching. They are not unified: fills
   from the price series are what make counterfactual replay exact (from 11
   September 2006, or with `era_aware=False`). Default
   (`enable_resting_orders=False`) is instant fills.
3. **Fills are not liquidity-limited; sizing is (opt-in).** The loop fills
   `intent.quantity` in full regardless of the day's volume — volume enters
   only as a price concession via `_execution_price`, and that impact is
   capped at `ExecutionConfig.max_impact` (10%). An order at 5,000% of daily
   volume therefore fills completely at a 10% concession. Two controls exist:
   `MarketSimulation(max_participation=0.15)` caps behavior order size at a
   share of trailing ADV (see `participants/README.md`), and every capped
   impact emits `EventType.IMPACT_CAP_SATURATED` and increments
   `MarketSimulation.impact_saturation_count`, so the truncation is auditable.
   The cap is off by default, and the event never changes a result.
   Detection has two triggers: the model's raw estimate above the cap, and
   participation above 100% of the day's traded value, which is
   model-independent; the payload's `impact_model_capped` flag records
   whether an impact model was injected.

   **A non-zero saturation count is expected — do not "fix" it.** At
   `max_participation=0.15` a fully compliant at-cap order exceeds the day's
   volume whenever that day traded under 15 % of its trailing ADV, and that is
   arithmetic, not a defect: the cap is a share of *trailing ADV*, while
   saturation is measured against *that day's* volume. Synthetic daily volume is
   lognormal and dispersed (a 5th-percentile day is ~0.13x ADV), and the volume
   distribution alone predicts a saturation rate of about 6.3 % of at-cap fills.

   **Sizing on the day's own volume would remove these — and would be lookahead
   bias.** A trader does not know today's volume when placing the order; ADV is
   the correct basis. The residual is inherent to honest sizing.

   `long_short_fund` runs above that rate because its flattening/exit leg is
   not liquidity-capped — throttling exits would trap a participant in a
   position it has decided to leave. The same exemption applies to the
   `index_tracking` trim and the `quantitative` drop-out sell.

   Beware small samples here: a thinly trading archetype's counts in a single
   scenario are noisy; pool seeds before drawing conclusions.
4. **Stop orders are exchange-book functionality, not loop functionality.** The
   tape-driven `MarketSimulation` loop uses `PendingOrderLedger`, which has NO
   stop handling — a stop intent routed through the loop is treated as its
   underlying limit/market order. Stops live in the exchange-grade
   `core.orderbook.MatchingEngine` / `core.simulator.Simulator` path. There,
   `MatchingEngine(auto_activate_stops=True)` makes a crossing print fire and
   route the stop (cascading, depth-guarded); with the default `False` a stop
   is checked only at submission, so a later print crossing the trigger does
   not fire it.
   A strategy study assuming price-triggered exits must enable the flag (or
   drive activation itself).
5. **Pre-electronic eras clear only participant-vs-participant flow.** In
   `CALL_OVER` eras `_clear_call_over_round` crosses the day's collected
   intents against each other at one clearing price — there is no tape-side
   counterparty. A thin roster (or a one-sided one) therefore gets few or no
   fills, unlike the `CONTINUOUS_LOB` path where the tape always fills. This
   is faithful to a call-over market, but it means roster composition matters
   far more in pre-1990s eras.
6. **`snapshot()` captures behavior + program state, but only for state it
   is told about.** Beyond account ledgers it captures a stateful behavior's
   own accumulators (via optional `snapshot_state()`/`restore_state()` — the
   market maker's fair values), buyback-program counters, the live-index
   engine roll-forward and maintenance state + `index_history` and the day's
   deal counts, the OTC `dealer_book` (only the dealers it held; none if it was
   not built yet), the AML monitor, the lending market's requests and loans, and
   the maker/taker policy's totals — so a restore, into the same simulation or a
   fresh roster, reproduces the run across every era and opt-in feature
   (verified bit-identical in 2022, 1985 and 1935 runs with every
   `build_scenario` input on, for a rollback, a same-object restore and a fresh
   restore). It also carries the market-health counts, which move no result:
   without them a restored run's `RunResult.health` covers only the days after
   the restore. A new stateful behavior that does not implement
   `snapshot_state`/`restore_state` diverges silently on restore; add them (see
   the `Behavior` protocol note). A new stateful engine component wired into the
   loop needs the same treatment in `snapshot.py`; a custom AML monitor or
   maker/taker policy is carried only if it has the two methods.
7. **The refusal tally can grow without bound.**
   `MarketHealthAccumulator.denials_by_participant` keys refusals by their reason
   text. The constraint check writes numbers and tickers into that text ("position
   10000 exceeds limit 7894", "short-sell not permitted for EWAS"), so the number of
   distinct keys grows with the run instead of staying at a handful.
   - It is diagnostics only and moves no result.
   - To count by kind, normalize the text first: replace the numbers and the
     ticker in each reason with placeholders, then count.
   - The raw text is kept: regrouping by kind at record time would break any
     exact cross-check against the raw tally.

## Returns by archetype in default runs

Measured with `build_scenario(seed=s, n_days=250, n_securities=30)` for seeds 0
to 3: two seats per archetype, eight per archetype in all. The parts below add up
to the return exactly. Each fill is split at the day's tape price into its price
move and its execution cost (spread and impact); fees, dividends and rights cash
count as charged and paid.

| Retail, mean of eight seats | % of starting equity |
| :--- | ---: |
| Fees (commission, statutory levies, contract-note duty) | -11.24 |
| Spread | -3.12 |
| Price impact | -1.01 |
| Price moves while holding | +0.57 |
| Dividends after withholding tax | +0.78 |
| Rights sold for cash | +0.05 |
| **Return** | **-13.97** |

- **Retail's loss is the cost of its turnover.** Its configured holding period
  (`avg_holding_period_days`, 101 days) implies 2.5 round trips a year, a fee
  drag of 10.5 % a year at its brokerage rate and the schedule's statutory levies
  (`InvestorArchetype.implied_annual_cost_drag`). Its momentum behavior makes 2.6
  round trips, and each costs about 4.3 % in fees and 1.6 % in spread and impact.
  Across the eight seats the return runs from -20.1 % to -9.5 %, with the
  market's own move (the 30 names' mean price change is +7.0, +24.6, -3.3 and
  -0.0 % on the four seeds).
- **The other seats sit near zero because most of their money is idle cash.** On
  average they hold 0.3 % (`fund_manager`), 0.5 % (`proprietary_trader`), 2.3 %
  (`institutional`) and 10.5 % (`hnwi`) of their equity in shares, against 20 %
  for `retail`. Every buy of the three largest is cut to the participation cap,
  10 % of a name's traded value, which is small next to capital of one to five
  billion FMU. Their mean returns are -0.08 %, -0.29 %, -0.03 % and +0.14 %.
  Compare returns across archetypes with the invested share in view.
- **The fees are the era's statutory stack.** On these dates retail pays 1.76 %
  brokerage and 0.34 % in statutory levies on each side, with the stamp duty on
  its contract note: 2.13 % of the value it trades. Brokerage carries no VAT on
  these dates.
- **No sale is refused for its fee in these runs**, because no shipped archetype
  carries a minimum commission (see `participants/README.md`, the minimum-ticket
  step of order shaping).

## Scope note

The loop runs at **daily resolution** (the canonical, calibration-faithful
granularity for these participants). Era-aware execution frictions
(`spread_model=BidAskSpreadModel()`, tick- and tier-aware spreads;
`impact_model=EnhancedMarketImpactModel()`, the square-root impact law) replace
`ExecutionConfig`'s fixed half-spread / linear participation impact in
`_execution_price`: the era-aware path uses them unless the caller injects
others, and elsewhere they are injected. `max_impact` caps either model.
Intraday session/auction matching through the core order book is out of
scope here by design. An agent under study enters as a `Participant`; its
result is its equity change.


## Valuation completeness: unknown is not zero

`MarketSimulation.prices()` **carries the last observed mark forward**. A ticker
absent from the tape on a bar (suspended, delisted, not yet listed, or simply
not printed) keeps its last mark. Consumers read the mapping as
`prices.get(t, 0.0)`, so without the carry a held name with no print would be
valued at **zero**: not a stale mark, a claim the asset became worthless.

Fixing it at the source rather than at the call sites covers every consumer at
once: the pattern reaches `substrate/constraints.py` (a position limit that
should block would silently pass), the concentration and liquidity risk
monitors, all four index engines, and the drawdown check.

Names that have never been priced stay absent — genuinely unknown, not
invented. `Account.unpriced_holdings(prices)` surfaces them.

### Why it matters most

`LifecycleState.check_risk` computes drawdown from `account.equity(prices)` and
**gates the participant out of the run on breach**. A missing mark valued at
zero would drive equity toward zero, `dd -> 1.0`, and shut the participant down
— terminated by a data gap rather than by its own trading, silently and
seed-dependently. `check_risk` and `update` refuse to act on an incomplete
valuation and count it in `unpriced_marks`.

### Foreign seats: `equity` vs `equity_exchange`

- `equity_exchange(prices)` — FMU value held ON the exchange (cash +
  collateral + holdings). This is the quantity exposed to FX translation.
- `equity(prices)` — the above **plus** idle `home_cash` translated at
  `last_fx_rate`, refreshed each bar by the loop.

Without `home_cash` in `equity`, a foreign seat that had repatriated
(`_settle_foreign_fx` converts its whole FMU balance to home currency) would
report exactly **0.00 FMU** while holding its full value abroad, recovering the
instant it re-entered: an impossible **-100%** max drawdown. The home-currency
accessors
(`equity_home`, `unrealized_fx_pnl`) use `equity_exchange` so `home_cash` is
counted exactly once.


## Run provenance

`build_scenario` attaches a `RunProvenance` to both the `Scenario` and the
`MarketSimulation` (`simulation/provenance.py`):

| field | meaning |
|---|---|
| `version` | `frontier_market.__version__` |
| `source_fingerprint` | SHA-256 over the package's source and configuration files (`.py`, `.yaml`, `.yml`, `.json`; tests and the documentation tooling excluded): the exact code a run used, even between two releases that share a version number |
| `config_hash` | stable 16-hex digest of the resolved scenario arguments |
| `config` | the resolved arguments themselves |
| `calibration` | the realism verdict of the world the run used (`calibrated`, `uncalibrated` or `undecidable`), or `None` when not measured |

Cite the version and the source fingerprint. `config_hash` is order-independent
(keys sorted) and covers the arguments a scenario was built from, not the world it
produced. Two runs sharing a source fingerprint and a `config_hash` are expected to
be identical, which is a testable claim rather than a filename convention:
`simulation/tests/test_run_fingerprint.py` checks it on the default scenarios.

Provenance capture never raises: a source tree that cannot be read records the
fingerprint as `"unknown"` rather than stopping a simulation.
