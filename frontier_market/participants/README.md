# FME Participants

The **unified participant model** for the FME. Every actor in the market —
retail, institutional, market maker, or a strategy under study — is the *same*
`Participant`, composing one shared, tested substrate. What differs is the
**bespoke behavior**. Composition over inheritance: no fat base class.

## Layout

```text
participants/
  substrate/            shared, heavily-tested plumbing (composed by everyone)
    account.py            cash, holdings, T+N settlement (both legs; see below), cost basis, PnL,
                          deposit interest, corporate-action primitives (cash distribution, share ratio),
                          home-currency layer (foreign): fund_from_home / repatriate / equity_home + FX PnL
                          [settlement: two day-count conventions and a cash leg -- see below]
                          open-order holds: hold / release, held_cash, held_shares -- see below
    portfolio.py          weights, sector/tier exposure (read-only views)
    constraints.py        position/sector/tier limits (counting open orders), short-sell,
                          approval thresholds, market_neutral flag
    lifecycle.py          start-of-day, drawdown, daily-loss risk checks
                          (snapshot_state/restore_state -- see "Risk limits" below)
    order_intent.py       OrderIntent (reuses core OrderSide/OrderType) + OrderAction
                          (cancel/amend of resting orders, dispatched by the loop)
  behaviors/            bespoke per-archetype decision logic (edit these)
    momentum.py  value.py  balanced.py  quantitative.py
    market_neutral_long_short.py  (the long/short HEDGE strategy)
    macro.py  buy_hold.py  arbitrage.py  index_tracking.py
    param_momentum.py     parameterized example for the strategy registry
    registry.py           strategy registry: named/parameterized behavior factories
  archetype.py          InvestorArchetype: typed view of one investor type (from YAML)
  participant.py        Participant: substrate + behavior + fees + lifecycle
  registry.py           ParticipantRegistry: build participants / scenarios / composition
```

## The 11 archetypes (data-driven)

Loaded from [`config/investor_types_comprehensive.yaml`](../config/investor_types_comprehensive.yaml).
Each maps to a bespoke behavior by its `trading_style`:

| Archetype | trading_style | behavior file |
| --- | --- | --- |
| retail | momentum | `behaviors/momentum.py` |
| hnwi | balanced | `behaviors/balanced.py` |
| institutional | value | `behaviors/value.py` |
| fund_manager | quantitative | `behaviors/quantitative.py` |
| market_maker | market_maker | `kits/market_maker/kit.py` (`MarketMakerKit`) |
| foreign_investor | macro | `behaviors/macro.py` |
| crowdfunding_investor | buy_hold | `behaviors/buy_hold.py` |
| proprietary_trader | arbitrage | `behaviors/arbitrage.py` |
| passive_investor | index_tracking | `behaviors/index_tracking.py` |
| long_short_fund | long_short | `behaviors/market_neutral_long_short.py` |
| issuer | buyback_issuer | `kits/buyback_issuer/kit.py` (`BuybackIssuerKit`) |

No archetype intermediates the call-over eras: the exchange had no jobbers or
specialists, so its investors trade with each other at the call, starting from
opening portfolios (see "The call-over has no intermediary" below).

`issuer` is a listed company executing its own share buyback (era-gated from
7 October 2021 via `buybacks_permitted`); it trades only its own ticker into treasury. See
[`kits/buyback_issuer/README.md`](kits/buyback_issuer/README.md).

`long_short_fund` is the market-neutral **hedge** archetype: it goes long
top-ranked names and short bottom-ranked names in equal notional (covered
shorts via the SLB market, so the short leg is gated from 29 December 2017 —
earlier dates run long-only). It carries `market_neutral: true`, which makes its sector
and tier limits and the risk engine's concentration monitor measure its exposure
net (offsetting legs cancel) rather than gross. Era availability: continuous-LOB eras (from 11 September 2006), like
`proprietary_trader` / `passive_investor`.

## Usage

```python
from frontier_market.participants import get_participant_registry, MarketView

reg = get_participant_registry()
traders = reg.build_roster("full_ecosystem")   # background market roster

view = MarketView(prices=..., tickers=..., history=...)
for p in traders:
    p.start_trading_day(view.prices)
    for intent in p.act(view):       # behavior + constraint filtering
        ...                          # route to the exchange; then p.on_fill(...)
```

## Order shaping — `_shape_order`, the one choke point

Four steps, all in `Participant._shape_order`, which every intent from every
behavior and every kit passes through:

1. **Board lots** — round down to the era's `min_board_lot`.
2. **Minimum economic ticket** — refuse a ticket a minimum commission makes
   uneconomic. Where the liquidity ceiling allows less than the threshold, the
   threshold falls to the minimum commission itself, so a seat never buys a
   position it could not sell for more than the commission on the sale. Measured
   against a reference rate fixed when the archetype is built. **Inactive by
   default:** the statutory schedule sets maximum rates and no minimum for
   secondary trades (the sources document cites it), so no shipped archetype
   carries a minimum commission; a study can set
   `fee_tier.minimum_commission_fmu`. Pinned by
   `tests/test_archetype_economics.py::TestTheFloorUnderTheLiquidityCap`.
3. **Event risk** — size an entry down by
   `MarketView.event_severity`, refuse above 0.60. **Buys only.**
4. **Passive limit policy** — re-price by
   `MarketView.passive_limit_bps` so the order rests. **Full exits exempt.**

**The minimum-ticket step's reference rate.** The minimum economic ticket is
`minimum_commission_fmu / minimum_ticket_reference_rate`
(`InvestorArchetype.minimum_economic_trade_value`). The reference is the configured
`brokerage_rate`, fixed when the archetype is built (`InvestorArchetype.__post_init__`);
the minimum commission is a floor on brokerage plus VAT, and brokerage carries VAT only from
25 April 2020 to 15 December 2021. With a 100 FMU minimum, retail's threshold is
5,682 FMU (the figures here assume that minimum; no shipped archetype carries one).
A threshold computed on the live rates instead would move the wrong way under a fee
cut: lowering the brokerage rate or VAT would raise it and refuse orders that had
just become cheaper. Three properties:

- **Monotone in every fee.** The threshold depends on the minimum commission alone. A
  cut to it admits smaller tickets and a rise refuses more. A change to the brokerage
  rate, VAT, a levy, an access fee or the FX spread moves the fee charged, never the
  threshold. A cheaper trade is never refused, and a dearer one is never newly
  admitted. Pinned through `_shape_order` by
  `tests/test_archetype_economics.py::TestTheTicketRuleIsMonotoneInFees` for
  brokerage and minimum-commission cuts and hikes.
- **Exact at the configured rate.** The reference is the configured brokerage rate
  itself, so the threshold is `minimum_commission_fmu / brokerage_rate` (asserted with
  `==`).
- **Not an all-in cost test.** Testing the all-in cost rate, `max(m, a q) / q + s`,
  against a ceiling either equals this rule or blocks exits. At the one ceiling that
  leaves default runs unchanged, the configured rate, `s` cancels, and on every cut the
  test is exactly the rule above; on any hike it refuses every order, sells included,
  so a seat could not exit. A ceiling with headroom is a tuned input and moves the
  defaults.

Two gotchas for a study that varies fees:

- **Vary a built archetype, not the YAML.** `dataclasses.replace(archetype,
  brokerage_rate=...)` and in-place changes keep the reference. Editing the YAML
  moves the configured baseline itself, reference included.
- **Archetypes are shared.** `ParticipantRegistry` holds one archetype object per type
  and `get_participant_registry` is cached process-wide, so every seat of a type
  shares it. Mutating it in place changes every seat in the process; give a seat its
  own copy with `dataclasses.replace`.

Statutory levies, the tick and the price-limit band enter none of the rules here and no
behavior's sizing formula (behaviors pass `archetype.brokerage_rate` to
`target_buy_quantity`). A levy still reaches order sizes through equity: every behavior
sizes an order as a share of the seat's equity, which the levies it pays lower. A cut
leaves a seat more equity, so it sends slightly larger orders; after rounding to whole
board lots, most trades stay the same and a few grow by a board lot (the repository's
`examples/fee_change.py` shows it). FME's scripted
participants have no cost-elastic participation, and any study that varies fee levels
inherits that.

The event-risk and passive-limit steps (3 and 4) share a principle worth stating
once: *a policy knob may shrink or delay exposure, it may never stand between a
seat and the door.* Step 3 is buys-only; step 4 exempts a sell that disposes of
the whole remaining holding (a partial trim is not an exit and is made
passive). Both mirror the odd-lot
liquidation carve-out in this method.

Step 4 exists because the *directional* behaviors quote at the tape price,
which is marketable by construction: without it, `enable_resting_orders` would
rest nothing for them. Only `market_maker` quotes away from the mid.
See `simulation/README.md` for the offset / fill-rate table.

It sits here rather than in each behavior because *where* an order sits
relative to the touch is an execution decision; behaviors decide what and how
much.

**It only re-prices an order that would otherwise aggress**.
A behavior already quoting away from the touch keeps its own price. Without
that test the step would overwrite such quotes: a market maker's
inventory-skewed bid of **97.00** against a mid of 100.00 would become
**99.75** at 25 bp, discarding the whole output of `compute_quote`.

**Per-archetype override** (`InvestorArchetype.passive_limit_bps`, YAML
`behavior.passive_limit_bps`). Three semantics worth knowing:

| value | meaning |
| --- | --- |
| `None` (default) | no opinion — fall through to the run-wide knob |
| `0.0` | **always take liquidity** (e.g. an index tracker that must track) |
| `> 0` | this archetype's own offset, overriding the run-wide one |

The run-wide knob is the **master switch**: an archetype value alone does not
enable passive quoting, or declaring one in YAML would move every default run
*and* bypass the `enable_resting_orders` validation. And `0.0` is distinct from
`None` — the consumer tests `is not None`, because a falsy-or would silently
discard an intended zero. No archetype declares one, so it changes no default
run.

## The call-over has no intermediary

The exchange's call-over had "no additional trading intermediaries such as jobbers"
(sources document, section 10.1): brokers matched their clients' orders at the call.
The call clears a batch cross among the seats, and nobody may short before the
lending market exists, so seats that all started in cash could only bid and nothing
would trade. In an era-aware call-over run, `build_scenario` therefore gives every
seat an opening portfolio: half its capital (stylized) spread evenly over the names
it trades (`candidate_universe`, first `max_stocks`), booked as settled at the
opening price, with cash reduced so its equity is unchanged
(`_load_opening_portfolios`). Later eras start in cash, since orders there fill
against the tape.

**The call-over market is thin.** A call clears a security only when one seat's
sale meets another's purchase in it, and a few seats spread over 30 names rarely
meet at the same call. Four 250-day runs from 4 March 1985 (seeds 0-3, 30 names)
send 2,651 orders, 48 % of them sales, to 2,451 calls of a security; 48 of those
calls hold both a buyer and a seller, and each of the 48 clears, for 96 fills:
retail sells 48 times, institutions buy 45 times and high-net-worth seats 3. The
count is the same at opening fractions from 5 % to 50 %; the fraction sets the
seats' market exposure, not the turnover.

## Settlement: two conventions, two legs

`Account` enforces T+N genuinely — `can_sell` requires *settled* shares and
`substrate/constraints.py` refuses any sell beyond them. Two things about it are
easy to get wrong.

**1. Day count.** The ledger computes T+N in **business** days, as the trading
rules have it and as `core/settlement/obligation.py` counts them with
`MarketCalendar`. `Account.settlement_day_count` selects the convention:

| Value | Behavior |
|---|---|
| `"business"` | Default: T+N trading days. |
| `"calendar"` | Calendar days. Over the 365 trade dates of 2024 the two disagree on 227 (62.2 %), by up to 2 days, the calendar count settling earlier. |

**2. The cash leg.** Bought shares lock, and so do long-sale proceeds:
`Account.lock_sale_proceeds` (default `True`) queues them in `_pending_cash` for
release by `process_settlements` on the same schedule, exposed as `pending_cash` /
`unsettled_cash`, so a seller cannot spend them before settlement (the
free-riding constraint). Locked proceeds are equity but not free cash (like
collateral). With the flag off, proceeds are credited on the fill and a shortened
cycle relaxes only half the capital lockup. In the default runs measured (from 1935,
2008 and 2024; seeds 0-3, 250 days, 30 names) the lock changes no fill and no return:
no seat there spends a sale's proceeds before they settle. The day count does move
them (from 1935: 2,250 fills with calendar days, 2,154 with business days).

Scope: long sales only. Shorts route through `core/slb` and post collateral on
their own schedule.

## Open-order holds

With resting orders on, an order that rests puts what it commits on hold:
`Account.hold` moves a buy's limit value plus its fee into `held_cash`, and a
sell's settled shares into `held_shares`. Held amounts stay in equity but leave
free `cash` and `settled_holdings`, so every behavior that sizes from those
fields, every check and every fill sees only what is free; `Account.release`
returns them when the order fills, is canceled or expires. Deposit interest
accrues on free and held cash alike. On a split the held shares stay held and
the free settled shares rescale; a consolidation that leaves fewer settled
shares than are held caps the held count (`apply_share_ratio`).

`ConstraintSet.check_order` counts the participant's open orders against its
position, sector and tier limits (`open_intents`), and takes `can_short`: a
participant can short only if its archetype allows it and the run has a
securities-lending market (`Participant.can_short`). Without one, a sell must
be covered by free settled shares. In the sector and tier totals every other
name counts at the position its open orders could take it to (all its buys or
all its sells filled), so an unfilled order never counts as reducing exposure.
The totals are gross, each position at its absolute value, except for a
`market_neutral` book, where longs and shorts offset; for a book with no short
position the two agree. The loop's side of the hold is described in
`simulation/README.md`, "Holds and limits at order entry".

## Known caveats

- **Order sizing is liquidity-blind by default.** A per-name target derived from
  equity, chunked only by the archetype's approval threshold, can reach many times
  a name's daily traded value, and the tape-driven loop fills such an order in
  full, with impact truncated at `ExecutionConfig.max_impact` (10%).
  `MarketView` carries `volumes` / `volume_history` / `adv_value()`, and
  `behaviors/base.py::liquidity_capped` caps a single order at
  `MarketSimulation(max_participation=...)` x trailing ADV value (0.15 = 15%;
  industry practice 10-20%). It is **opt-in and off by default**; enabling it is
  what makes fills plausible, and it makes large books deploy over days rather
  than instantly. The complementary liquidity knob is the generator's
  `turnover_ratio` (see `synthetic/README.md`; the default is ~10% annualized
  turnover); the participation cap and a frontier-realistic turnover together
  are what make institutional fills plausible. The cap does not drive
  `impact_saturation_count` to zero and is not meant to: some fills still exceed
  that day's volume, because the cap is a share of trailing ADV while saturation
  is measured against the day's actual (lognormal, dispersed) volume. Sizing on
  the day's own volume instead would be lookahead bias. The calibrated
  per-archetype baseline is tabulated in `simulation/README.md`.
- **`retail` can deploy at most 75% of its capital (by construction).**
  `max_position_pct` 0.05 x `max_stocks` 15 = 0.75, so a quarter of a retail
  book is permanently uninvested cash. This is a taxonomy characteristic
  (retail holds cash and does not run a fully-invested mandate), and it
  means retail's returns are structurally
  diluted versus a fully-invested archetype. Every other archetype's
  `max_position_pct x max_stocks` >= 1.0.
- **Gate-rejected intents are dropped without a log entry.** `Participant.act`
  drops an intent the constraint gate rejects, so an archetype whose every order
  fails a gate trades nothing and nothing says so. Three guards keep the default
  roster live, and `tests/test_behaviors.py::test_no_archetype_silently_inert_at_default_capital`
  pins the result: `approval_capped(...)` in `behaviors/base.py` chunks every
  behavior's per-name target to a per-seat fraction (`headroom`, 0.80-0.98) of
  the archetype's approval threshold, so a large book (`fund_manager` at its 5B
  default) deploys across names and days; the loop/backtest `history_window`
  default is 64 (longest signal + 1), so the balanced style's 63-day return is
  defined; and the index tracker always buys unheld index names toward target
  (the drift band only gates rebalancing of established positions). Gotcha for
  test authors: behavior tests that call `decide()` directly bypass the
  constraint gate — assert through `act()` at default capital to catch
  sizing/threshold conflicts.
- **`hnwi` needs 64 bars of history before it can trade — use `warmup_bars`.**
  The balanced style gates entry on a 63-day trailing return, which needs 64
  observations, and the loop accumulates history from the run's first bar — so
  without warm-up the first possible hnwi fill lands on step index 64, and in any
  study shorter than ~3 months hnwi trades nothing. Pass
  `build_scenario(warmup_bars=64)` (or `PriceTape.with_warmup(64)` /
  `from_synthetic_market(..., warmup_bars=64)`): it generates that many extra
  leading bars and makes them visible as history but not tradeable, so
  long-lookback signals are live from step 1 and the study window is not
  shortened. Default 0 (no warm-up). Rule of thumb: set `warmup_bars` to at
  least your longest signal window + 1 (64 for the stock behaviors).
- **Fees are charged once.** `Participant.compute_fee` charges
  `FeeEngine.equity_trade_cost(...).total`. The breakdown's values are its
  components and the total is kept apart (`core/fee_breakdown.py`), so summing it
  cannot count the charge twice. The tests' fake engines return the same type.
- **`currency_conversion_spread_pct` is charged.**
  `InvestorArchetype.from_config` parses it and `Participant.compute_fee`
  adds `notional * spread` on every fill, on top of the fee engine's charge
  (it is a broker-side currency cost, not an exchange fee). Only
  `foreign_investor` carries a non-zero value (50 bps).
- **Behaviors are the strategy layer.** Custom strategies are `Behavior`
  implementations (see `behaviors/base.py`). The market maker is the
  per-participant `kits/market_maker` (the distilled `MarketMakerKit`,
  registered as a class factory so each market maker gets its own state).
- **The macro behavior is FX-aware.** With `fx_history` on the
  `MarketView` it gates entries on the home-currency-adjusted trend and exits
  everything when 21-day FMU depreciation exceeds ~3% (repatriation).
  Without an FX series it ignores FX.
- **Multi-currency foreign participants.** Diverse foreign
  investors can each carry a different home currency with full currency cash
  accounting. Build them with `registry.build_foreign_cohort(count,
  currencies=[...])`: each gets a home-currency-funded `Account`
  (`build_funded_account`) that converts home->FMU at entry (charging the
  archetype's `currency_conversion_spread_pct` at the boundary, not per trade —
  `compute_fee` skips the per-trade spread when `account.is_foreign`). The loop
  injects each participant's own FX series (selected by `account.home_currency`
  -> `FMU<ccy>`) when constructed with `fx_rates_by_pair=world.fx_rates`
  (generate the world with `simulate_fx=True, fx_currencies=[...]`). On
  repatriation risk-off the macro behavior sets `account.repatriating`; the
  loop converts idle FMU cash back to home at end of day, realizing currency
  P&L (`account.realized_fx_pnl`). Report performance in home terms via
  `equity_home` / `total_return_home`. A single USD series (`fx_rates=...`)
  still serves a `foreign_investor` built by the roster. The macro behavior
  chunks per-name targets to just under `approval_threshold_fmu`, so a large
  foreign book deploys rather than having every over-threshold order rejected
  by the approval gate.
  Simplification: FX P&L is referenced to a single entry rate (`opening_fx_rate`,
  not reset on re-entry funding).
- **`long_short_fund` is the market-neutral hedge.** See the archetype table
  above. `behaviors/market_neutral_long_short.py` builds equal-notional
  long/short legs; `ConstraintSet.market_neutral` makes its sector and tier
  limits and the concentration monitor measure its exposure net, so a balanced
  book is neither refused by the limits nor flagged by the monitor.

## Strategy registry (create / use / manage strategies)

A strategy is a `Behavior`; there is no separate Strategy class.
`behaviors/registry.py` adds the management layer: named, parameterized
behavior factories, YAML specs, and script loading.

```python
from frontier_market.participants.behaviors import (
    register_behavior, build_behavior, list_behaviors,
    load_strategy_specs, build_strategy_participant, import_strategy_module,
)

list_behaviors()                  # 13: 9 built-in styles, 2 kits, "param_momentum",
                                  # "adaptive_liquidity", plus user registrations
b = build_behavior("param_momentum", lookback=10, top_k=5)

# YAML-defined strategies (config/strategies.yaml):
specs = load_strategy_specs(".../config/strategies.yaml")
p = build_strategy_participant(specs["fast_momentum"], "strat_1")

# A script that defines + registers a Behavior:
import_strategy_module("my_strategy.py")   # script body calls @register_behavior("...")
```

Evaluation runs through `simulation.backtest` (`run_backtest`,
`run_counterfactual_backtest`) — see `simulation/README.md`. The
`build_participant(..., behavior=...)` override runs any registered behavior
on any archetype's substrate (fees, constraints, capital).

Determinism contract: a registered behavior draws randomness only from
`view.rng`, its participant's own seeded stream, and mutates no shared state.
Then a run replays exactly from its seed, and a counterfactual swap of one
participant leaves every other participant's draws unchanged. Every built-in
behavior follows it, and none draws. Re-registering a name raises unless
`@register_behavior(name, override=True)`.

## How experiments plug in

An agent under study is a `Participant` whose behavior makes its decisions. It
runs under the same `ConstraintSet` and `Account` as every scripted archetype,
so it can only follow rule-compliant strategies, and its result is its account
equity change net of frictions. Custom participants subclass nothing — supply a
custom behavior and reuse the substrate.

## Per-participant heterogeneity

Same-archetype background traders are made diverse (not identical) by a
deterministic per-participant `personality` (`behaviors/base.py`): it derives a
position-size multiplier and a rebalance cadence from the participant id +
archetype params (`risk_tolerance`, `avg_holding_period_days`,
`rebalancing_frequency_days`). It draws no randomness (pure function of id +
archetype), so it is replay- and counterfactual-safe. The six rebalancing
behaviors warm up (act every step until invested) then rebalance on their own
cadence; `buy_hold` and `index_tracking` are unchanged.

## The market maker

The `market_maker` archetype runs `kits/market_maker` (`MarketMakerKit`) — the
distilled, per-participant (stateful) market maker, inventory-aware and
stress-responsive. The `core/agents`
`FormalMarketMaker` (regulatory obligations) remains the separate
regulatory-obligation model.

**Run it with `enable_resting_orders=True` or its result is meaningless.** The
kit quotes bid-below / ask-above mid, but the tape-driven loop prices every
fill as an aggressor (`_execution_price` = tape ± half-spread ± impact) unless
those non-marketable quotes are allowed to rest in the `PendingOrderLedger`.
Without the flag the maker pays the spread on both legs — the inverse of market
making — and loses more the more liquidity it is permitted to quote.
`build_scenario(..., enable_resting_orders=True)` lets its quotes rest, which
narrows the loss; `simulation/README.md` ("Resting orders") gives the measured
returns with and without it.

## Covered short-selling (functional)

Participants whose archetype permits it (`can_short_sell` — fund_manager,
market_maker, proprietary_trader, long_short_fund) can open, carry, and cover **covered short
positions** end-to-end, via the
`frontier_market.core.slb` `SLBMarket`:

- **Account** holds signed positions: `holdings` may be negative; cost basis and
  realized/unrealized PnL are correct across sign flips; `equity = cash +
  held_cash + unsettled_cash + collateral_posted + marked holdings` (plus idle
  home cash for foreign seats; `unsettled_cash` holds locked sale proceeds
  under `lock_sale_proceeds` and dividends between their ex-date and payment
  date, and `held_cash` is 0 unless orders rest).
- **Without an SLB market** no participant can short: a sell beyond free
  settled shares is refused when it is placed, whatever the archetype allows
  (`Participant.can_short`).
- **With an SLB market**, a short-capable seat's sell beyond its free settled
  shares is refused when it is placed unless the lending market can lend the
  short part that day (its rules and supply: `SLBMarket.locate`, called from
  `Participant._borrow_refusal`; the detail reads `no borrow: ...`).
- **A fill books in full or not at all** (`Participant.on_fill`). Before
  anything is booked, the long part's fee must not exceed its proceeds, and the
  short part must be able to open (`SLBMarket.can_open_short`: lending rules,
  supply, collateral, and no long position left in the name after the long
  part). A refused fill books nothing and records why in
  `Participant.last_fill_refusal`, which the loop logs as the `cause` of a
  `refused_at_fill` event.
- **Borrow** uses full two-sided matching (`SLBMatchingEngine`) against synthetic
  lender inventory with finite, replenished supply — a short can fail to borrow
  when supply is exhausted.
- **110% collateral** is locked from the participant's own cash, marked
  to market daily with margin calls/penalties; a **daily borrow fee** accrues
  into PnL.
- **Regulatory rules** (gated by `enforce_rules`, with a research toggle to relax): Index-20
  eligibility only, from 29 December 2017 (the 2017 short-selling regulations), a 10% short
  position cap per participant, 5% disclosure, CMR suspension.

`Participant.on_fill` routes a sell beyond settled holdings to the short path
(`SLBMarket.open_short`) and a buy covers it (releasing collateral). The
`MarketSimulation` loop owns an `SLBMarket` and drives the daily seed and
borrow-fee/MTM accrual. See `core/slb/market.py`.

## Era gating (which archetypes exist in which era)

`ParticipantRegistry.eligible_archetypes(era)` returns the archetypes available
in a given era (a `Timeline` or `EraProfile`), so a roster matches the era's
institutions. Gating is driven by `EraProfile` capabilities — there is **no
per-archetype date table**; the era's flags are the single source of truth (DRY):

- retail / hnwi / institutional — all eras.
- `foreign_investor` — from 1 January 1995, by date (`era_profile.foreign_investors_allowed_on`;
  `eligible_archetypes(era, on=...)`; without a date, the era's first day).
- `market_maker` (formal) — only when `has_formal_market_makers` (2014+).
- `fund_manager` — once a statutory regulator exists (`has_statutory_regulator`, from 15 December 1989).
- `proprietary_trader` / `passive_investor` — electronic era only (CONTINUOUS_LOB, from 11 September 2006).
- `crowdfunding_investor` — recent only (era starting 2023+).
- `long_short_fund` — electronic era only (CONTINUOUS_LOB, from 11 September 2006);
  its short leg needs the SLB market (from 29 December 2017), so before that it runs long-only.
- `issuer` — only when `buybacks_permitted` (from 7 October 2021).

`build_scenario(name, era=...)` filters agent groups by this eligibility, so a
scenario can be replayed across eras with a historically-appropriate mix (a thin
retail/hnwi/institutional broker-club in the earliest eras; the full ecosystem
today). The OTC era trades against the dealer book (`core/orderbook/dealer_market.py`),
the call-over era has no intermediary (its seats trade with each other, from opening
portfolios), and the continuous era has the formal `market_maker` (2014+), with the
broker-driven MM mode before it.

## Seat heterogeneity: why two seats of one archetype differ

`personality(account, archetype)` derives a per-seat `Personality` from the
participant id (md5, independent 8-hex slices) and the archetype's own
parameters. No live RNG draw, so it is replay-safe and counterfactual-safe:
swapping one agent leaves every other agent's personality unchanged.

| field | band | applied |
|---|---|---|
| `size_mult` | <= 1.0 | pre-cap, on the per-name target |
| `rebalance_every` | archetype +/- 25% | cadence period |
| `phase` | 0..period-1 | cadence offset |
| `headroom` | 0.80-0.98 | fraction of the approval threshold used |
| `conviction` | 0.85-1.15 | per-name concentration / threshold tilt |
| `appetite` | 0.82-1.00 | **post-cap**, in `liquidity_capped` |

**The ordering is the whole point.** Heterogeneity applied
*before* a cap is destroyed by that cap whenever it binds, because a cap is a
value the two seats share. Two caps need it:

- `approval_capped` caps at a fraction of the archetype's approval threshold.
  With one shared fraction, two seats whose `size_mult` differs would ask for
  the same amount to the cent; hence the per-seat `headroom`.
- `liquidity_capped` caps at a fraction of the name's ADV — a per-ticker
  constant — so a difference that survives the approval cap dies at this one;
  hence `appetite`, applied after the ADV ceiling. It is bounded at 1.0 so the
  ceiling still holds.

**Pass `pers` to both cap helpers.** With `pers=None` they fall back to shared
values (a 0.95 headroom, no appetite), which clones the seats at the cap. Any
new sizing path must thread it.

**`phase` is a weak differentiator by construction.** `(day_index + phase) %
rebalance_every == 0` fires on the same number of days regardless of phase, and
`acts_today` short-circuits with `if not invested: return True`, so an
uninvested seat ignores phase entirely. Do not rely on it alone — vary the
period, the size, or a threshold.

**Every behavior must consume `personality`.** A behavior that ignores it gives
identical seats by construction, cap or no cap. `test_seat_heterogeneity.py`
asserts every behavior module references it, and that two seats of one
archetype produce different intents.


## Index tracking: the 5/25 band, and why entry is not gated

`IndexTrackingBehavior` rebalances on **Swedroe "5/25" bands**: a holding is
off-target when it deviates by the lesser of an absolute 5 percentage points
(`_DRIFT_ABS`) or a relative 25% of its target weight (`_DRIFT_REL`).

*Source:* Larry Swedroe's 5/25 rule, as described in the
[Bogleheads rebalancing wiki](https://www.bogleheads.org/wiki/Rebalancing) and
[A Wealth of Common Sense](https://awealthofcommonsense.com/2014/03/larry-swedroe-525-rebalancing-rule/);
the same relative-25% band at sub-asset-class level is used by
[Brown Brothers Harriman](https://www.bbh.com/us/en/insights/capital-partners-insights/our-approach-to-portfolio-rebalancing-for-taxable-investors.html).

**Why both legs are required.** The absolute leg alone binds only for target
weights above 20% — a basket of five names or fewer. For anything resembling a
real index it is *wider than the target itself*: at `max_stocks: 25` the target
weight is 4%, so `target_w - 0.05` is negative and the top-up test
`weight < target_w - drift` could never be true. The relative leg scales the band
with the target.

**Why the cadence gate is per-branch.** `acts_today` gates the trim branch only.
Gating the whole behavior throttles entry, and a tracker that may only invest
one day in ~30 never completes its basket — the band and the approval/liquidity
caps each limit how much one acting day can buy, so the residual sits in cash
while the index compounds. Real index funds
invest inflows continuously and rebalance weights on review dates; only the
latter is periodic.

**Deployment is liquidity-limited by design.** `liquidity_capped` holds each
order to a fraction of the name's ADV, so a large book ramps in over months.
`tests/test_index_tracking_fidelity.py` asserts more than 60% invested after 120
days on its 64-name universe; in a smaller universe a fund of the same size
deploys more slowly, because each per-name target sits further above the name's
ADV. A test asserting "fully invested" on a short horizon would fail a healthy
tracker.

## Risk limits: what they measure, and when they run

`RiskLimits` (`substrate/lifecycle.py`) carries `max_daily_loss_pct` and
`max_drawdown_pct`. Two facts about them are easy to get wrong.

**`max_daily_loss_pct` measures the move since the previous close.**
`LifecycleState.start_trading_day` must be handed the previous session's marks,
not the current bar's: a daily bar carries one mark per name, so with the current
bar's marks start-of-day and end-of-day equity would differ only by the day's own
fees and realized P&L, and a -10 % session would register as a 0 % loss. The loop
carries the previous closes forward in `MarketSimulation._sod_marks` (carried
forward, not replaced, so a name that did not print keeps its last mark). On the
first bar there is no previous close and the limit is inert.

**Neither limit runs on the default path.** `Participant.risk_check` has exactly
one production caller — `risk/monitors/drawdown.py` — inside the risk engine,
which `build_scenario` builds only with `risk_engine=True` (default off). In a
default run both limits are **latent**: correct and tested, but never checked.
Do not read a run's clean risk record as evidence that a limit held.

**Lifecycle state is snapshotted.** Peak equity, running max drawdown,
start-of-day equity and the breach counters round-trip through
`simulation/snapshot.py` via `snapshot_state`/`restore_state`. Without them a
restore would reset every participant's risk history, and since `check_risk`
guards on `peak_equity > 0`, a restored drawdown limit could never bind.

## Behaviors: the statelessness contract

`get_behavior` returns a **shared singleton** for the nine built-in styles and a
**fresh instance** for stateful kits registered as class factories. A shared
singleton that accumulated per-participant state would make seat N's decision
depend on seat N-1's, silently and only at scale.

The invariant is about **mutation, not attributes**: values set once in
`__init__` are configuration and are safe to share (`long_short` carries
`lookback`, `top_k`, `gross_exposure` and is fine). A behavior that mutates
itself during a run must instead be registered as a class factory and expose
`snapshot_state`/`restore_state`, or a restored run diverges.

Enforced by `tests/test_behavior_state_contract.py`.

**`param_momentum` and `adaptive_liquidity` have no archetype by design.** Both are
strategies dispatched by name for scripted callers:
`build_behavior("param_momentum", lookback=10)`, and `adaptive_liquidity` for the
post-or-take participants of `build_scenario(maker_taker_policy=...)`. A test pins
the set at exactly these two, so an orphaned third is caught when it is added.
