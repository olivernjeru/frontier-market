# FME Frictions

This package is the **single browsable home for every friction that governs
trading on the Frontier Market Exchange (FME)** — everything that makes
trading cost something or constrains how it can be done. Come here to see
what the FME charges and how it impacts prices, and to edit those knobs.

## What lives here

| Module | Friction | What it models |
|---|---|---|
| [`fees.py`](fees.py) | Transaction costs | Brokerage, statutory levies, VAT, day-trading rebates — timeline-aware (`FeeEngine`); `equity_trade_cost(value, side, quantity)` returns a `FeeBreakdown`: the components, the amount charged in `.total`, the brokerage tier in `.info["tier"]`; `statutory_levy_rates(on)` gives each levy's rate on a date |
| [`bid_ask_spread.py`](bid_ask_spread.py) | Spreads | Liquidity-tier bid/ask spreads, tick-aligned quotes (`BidAskSpreadModel`), over five `LiquidityTier` bands, `TIER_1_HIGHLY_LIQUID` to `TIER_5_HIGHLY_ILLIQUID` |
| [`market_impact.py`](market_impact.py) | Impact & slippage | Square-root-law price impact, tier-aware; no parameter is fitted to market data (`EnhancedMarketImpactModel`) |
| [`registry.py`](registry.py) | Knob loader | Loads the editable tier tables from `config/frictions.yaml` (`FrictionRegistry`) |
| [`config/frictions.yaml`](config/frictions.yaml) | The knobs | Spread + impact tier tables, settlement cycle — **edit here** |

## Where every friction's knob lives

| Friction | Engine | Edit the knob in |
|---|---|---|
| Brokerage / levies / VAT / rebates | `frictions/fees.py` (`FeeEngine`) | `frontier_market/config/market_data/fees.yaml` (timeline-aware) |
| Bid-ask spread width (per tier) | `frictions/bid_ask_spread.py` | `frictions/config/frictions.yaml` → `spread.tick_multipliers` |
| Market-impact **ceiling** | `simulation/loop.py` (`ExecutionConfig.max_impact`) | in code — see "One cap, one owner" below |
| Market-impact per-tier ceiling | `simulation/loop.py` (`_impact_cap_for`) | `frictions/config/frictions.yaml` → `market_impact.max_impact_caps` |
| Tick sizes (price-band ladder) | `core/regulatory/tick_sizes.py` (`TickSizeRules`) | in code: the floor's table before 11 September 2006, Rule 5.9's from then (`tick_table_on`); the spread model takes the trading date in era-aware runs |
| Price limits / circuit breakers | `core/regulatory/price_limits.py` (`PriceLimitRules`, which also holds halts); the INDEX-20 breaker in `core/indices/` | in code (±10% normal, ±5% recovery, ±30% block; an INDEX-20 fall beyond 5% halts for 30 minutes) |
| Board lots (per era) | `core/regulatory/board_lots.py` (`BoardLotRules`) | in code (era thresholds) |
| Settlement cycle (era-dated T+N) + buy-ins | `core/settlement/`, `participants/substrate/account.py`, `simulation/loop.py` | `frictions/config/frictions.yaml` → `settlement.cycle_days` — a **live override**, `null` = use the era table |
| Trading sessions / auction windows | `core/regulatory/trading_sessions.py` | in code |
| Market-maker obligations (max spread, presence) | `core/agents/formal.py` (`QuoteObligation`) | in code |

## Which liquidity tier a security is in

Every era-aware run ranks its own securities by opening market capitalization
(shares outstanding times initial price, both fixed before trading starts) and
cuts the ranking into four equal bands, `tier_1` (largest) to `tier_4`
(`bid_ask_spread.spread_tiers`, called by `simulation/scenario.py`). The synthetic
volume of a security is its shares outstanding times a turnover ratio common to
all securities, times noise, so the ranking is also the ranking of expected
traded value, with no data from the run itself. A `MarketSimulation` built
directly, without a world, ranks by the average traded value of its tape's warmup
bars, and with no warmup leaves every security at `tier_3`. Callers can pass
their own tiers with `BidAskSpreadModel(liquidity_tiers=...)`.

## Why some frictions live in `core/regulatory` (not here)

Tick sizes, price limits, board lots, and halts are **timeline-aware regulatory
rules** tightly coupled to the `RegulatoryEngine` (they change by date/era), so
they remain in `core/regulatory`. They are cataloged above so this README stays
the one place to discover every friction.

## Editing knobs

`config/frictions.yaml` is the editable surface for spread/impact tiers. The
values there equal the historically calibrated constants, so the simulator
behaves identically until you change them. Engines read these via
`get_friction_registry()`, so an edit takes effect on next run — no code change.


## Methodology: the square-root law of market impact

`market_impact.py` implements the square-root impact law (Tóth et al. 2011),
scaled by daily volatility as in Almgren et al. (2005). For a metaorder of value
`Q` in a name whose daily traded value is `V` and whose daily volatility is
`sigma`:

```text
dP / P  =  Y * sigma * sqrt(Q / V)
```

| Element | Value here | Source |
|---|---|---|
| Exponent `1/2` | fixed | Tóth, Lempérière, Deremble, de Lataillade, Kockelkoren, Bouchaud (2011), "Anomalous price impact and the critical nature of liquidity in financial markets", *Phys. Rev. X* 1(2):021006: published exponents between 0.4 and 0.7, their own futures data 0.5 (small tick) and 0.6 (large tick), and a latent-order-book explanation of the square root. Review: Bouchaud, Bonart, Donier, Gould (2018), *Trades, Quotes and Prices*, ch. 12 |
| Prefactor `Y` | `IMPACT_SQRT_LAW_PREFACTOR = 0.7` | "Of order unity" (Tóth et al. 2011); 0.7 is this package's value inside that range |
| `sigma * f(Q/V)` factorization | per-name trailing sigma | Almgren, Thum, Hauptmann, Li (2005), "Direct estimation of equity market impact", *Risk* 18(7) 57–62. Their fitted temporary-impact exponent is 3/5, not 1/2 |
| Fallback `sigma` | `DEFAULT_IMPACT_DAILY_VOL = 0.0214` (34 % annualized) | The volatility this package's own default world exhibits; kept inside `synthetic.calibration.StylizedFactTargets.annual_vol_mean ± 2σ` by an asserted test |

**Assumptions.** Impact is instantaneous and permanent within the bar (the daily
loop has no intra-bar decay); it is symmetric in sign; and `sigma` is the
trailing *realized* volatility of the close series, not an implied or
forward-looking estimate.

`sigma` is supplied by `MarketSimulation._daily_volatility_for`, which uses the
**median absolute deviation** of log returns (× 1.4826 for Gaussian
consistency; Hampel 1974, Rousseeuw & Croux 1993) rather than a sample standard
deviation. The tape carries **unadjusted corporate-action ex-date drops** — a
stock split prints as a single −69.7 % return — and a plain sigma would carry
one such print as inflated volatility for the whole 64-bar window, charging a
name more to trade because it paid a scrip dividend.

### One cap, one owner

The model returns its estimate **uncapped**. The ceiling belongs to whoever
prices the fill: `simulation/loop.py` applies `ExecutionConfig.max_impact`,
narrowed per liquidity tier by `_impact_cap_for` when a `tier_map` is
populated.

The model applies no cap of its own, so the caller's ceiling binds in both
directions; `frictions/tests/test_market_impact_law.py::TestTheModelNoLongerCapsItself`
fails if the model caps itself.

A zero-volume name returns `NO_LIQUIDITY_IMPACT = 1.0`. Participation against
no volume is undefined, not small; the sentinel is above any plausible ceiling,
so the truncation is recorded as a saturation instead of passing as a cheap
fill.

## Odd lots and the minimum commission

The fee engine applies the statutory schedule's odd-lot rule (the sources document
cites and quotes it).

- An **odd lot** is a trade of fewer shares than one board lot. Under every
  statutory schedule, from 19 July 2002, an odd lot worth up to
  `odd_lots.value_threshold_fmu` (3,000 FMU) pays `odd_lots.max_commission_fmu`
  (100 FMU), the most the schedule allows, with the statutory levies, the
  contract-note duty (and VAT where it applies) on top.
  FME charges this maximum, as it charges each schedule's maximum percentage, and the
  negotiated discount does not scale it. An odd lot worth more pays the schedule's
  odd-lot rate (`odd_lots.rate_above_threshold`) on its whole value, at the negotiated
  discount: 1.8 % before 26 February 2016, against 1.80 % and then 1.78 % for a small
  board-lot trade, and 1.76 % from that date at any value, where a board lot above
  100,000 FMU pays at most 1.36 %. The exchange's commission scales before 19 July
  2002 have no odd-lot rule.
- A **board-lot trade** pays the tiered percentage at any value.
- The engine knows a trade is an odd lot only from its share quantity
  (`FeeEngine.equity_trade_cost(value, side, quantity=...)`); `Participant.on_fill`
  passes the fill's quantity. A trade priced by value alone is priced as a board-lot
  trade. Where the board lot is one share (before 1954 and from 8 August 2025 in the era
  table), nothing is an odd lot.

Measured on the 2016 schedule at the default fee date (12 August 2022), when
brokerage carries no VAT:

| Trade | Total fee (FMU) |
| --- | ---: |
| 30 shares worth 3,000 (odd lot) | 112.20 |
| 31 shares worth 3,100 (odd lot) | 67.10 |
| 100 shares worth 3,000 (board lot) | 65.00 |

The first two rows are the schedule's own cliff: an odd lot pays less when it is
worth more. It is pinned by
`frictions/tests/test_fee_engine_wiring.py::test_the_odd_lot_schedule_is_non_monotonic_and_that_is_faithful`,
so a change to marginal tiering needs a source.

**No minimum commission.** The statutory schedule sets maximum rates and no minimum
for secondary trades, so no shipped archetype carries one. `FeeEngine(minimum_commission=...)`
and `fee_tier.minimum_commission_fmu` let a study set a broker minimum. It is floored
on brokerage plus VAT only, never on the statutory levies, and the shortfall appears as
a `minimum_commission_topup` component.

## The fee engine in every run

Every run charges through `fees.fee_engine_factory`, which `MarketSimulation` builds
unless it is given another factory. At the start of each session the loop calls the
hook `fee_engine_factory(trading_date, participant)` and gives **each participant
its own** engine (`fees.participant_fee_engine`). A participant used outside a
simulation is priced by the same engine for the fill's date
(`Participant.compute_fee(..., on=date)`, which `on_fill` passes).

**Why per participant, not one shared engine.** The statutory schedule is
archetype-blind: on a 50,000 buy at the default fee date its maximum is 1,060.00 for
every archetype. Brokerage is negotiated, so each engine carries its archetype's own
terms:

| Engine parameter | Source |
| --- | --- |
| `brokerage_rate_multiplier` | `archetype.brokerage_rate` / the small-trade cap of the schedule the rates are set against (1.76 %, `fees.ARCHETYPE_RATE_REFERENCE_DATE`) |
| `minimum_commission` | `archetype.minimum_commission_fmu` (0 for every shipped archetype) |

The multiplier is a *derived* discount, not an invention: the YAML rates are
expressed against that cap. Retail and crowdfunding sit exactly AT 1.76 %, and every
other archetype below it (market_maker 0.455, fund_manager 0.568,
institutional 0.682). A participant pays the same share of whichever cap is in
force: on a small trade, retail pays 1.80 % from 19 July 2002, 1.78 % from 29 October
2004 and 1.76 % from 26 February 2016, and the market maker 45.5 % of each. On the
50,000 buy at the default fee date, retail pays 1,060.00 and the market maker
580.00. The exchange's scales before 19 July 2002 charge every seat alike.

VAT on brokerage is not an archetype term: every engine takes the rate in force
on its date from the schedule's dated table (`vat_on_brokerage` in `fees.yaml`).

**What each engine charges.** The era's own commission: the exchange's fixed scales
before 19 July 2002 (the same for every seat), then the **degressive** statutory
schedule (from 2016: 1.76 % up to 100,000 FMU and at most 1.36 % above). The era's
statutory levies, on each side: two 0.01 % compensation levies from July 1995; the
regulator's transaction fee from July 1997 (0.14 %, a stylized rate before 19 July
2002); the exchange's transaction fee from 19 July 2002; the depository's from 29
October 2004 (`fees.yaml` and the sources document give every period). And the
era's other lines: a 1980 buy pays transfer duty (stamp duty on the transfer,
charged to the buyer until 6 June 1990) and physical-settlement cost (before the
depository dematerialized settlement on 10 November 2004), a 2003 trade physical
settlement, a 2022 trade neither; from 1958 each side pays stamp duty on
its contract note (1 or 2 FMU, then 2 FMU per further 10,000 FMU or part, the value
read to the cent, so that a value stored a hair above a band edge in binary pays
that band); and brokerage carries VAT only from 25 April 2020 to 15 December 2021.
A fee the schedule takes out of the broker's commission (the two 0.01 % fund fees of
the 2002 schedule) is not charged to the investor.

**Every levy a schedule names is charged.** One reader, `fees._levy_rates`, turns a
schedule row's `statutory_fees` into rates, and both a trade's breakdown
(`equity_trade_cost`) and `statutory_levy_rates` / `statutory_fee_rate` use it, so a
trade's levies always equal the schedule's. FME's six levies keep their line names
(`cmr_investor_fee`, `icf_broker_contribution`, `fme_fee`,
`fme_compensation_fund_fee`, `cdr_fee`, `cdr_guarantee_fund_fee`), whichever of their
two names the schedule uses. Any other numeric levy, as in a schedule loaded through
the config override (`engine.loader.set_config_root` or `FME_SIM_CONFIG_PATH`), is
charged under its own name, after the six, and the cost plot counts it among the
statutory levies. A levy of zero takes no line; an entry that is not a number is
skipped. The reader refuses (`ValueError`) a levy given under both of its names, a
true/false value, and a name another line uses (`brokerage`, `stamp_duty`, ...),
which would overwrite that line. It makes one pass over the row and keys its result
by line name in a fixed order, the six first. The shipped schedule uses the six names
on every row. A 0.05 % levy added to its 2016 row under another name raises a
100,000 FMU buy on 12 August 2022 from 2,120.00 to 2,170.00
(`tests/test_loaded_schedule_levies.py`).

**Minimum commission is floored on brokerage + VAT only**, never on the
statutory levies, which are owed in full at any ticket size. The shortfall is
added as a `minimum_commission_topup` component, so the breakdown shows it and
`.total` includes it.

**`is_day_trading` is left off.** Day-trading rebates exist only from 22 November 2021,
when the exchange launched day trading (sources document, section 5.4). The caller flags
a trade that offsets a position opened the same day: FME pairs no trades. On
any earlier date `FeeEngine` raises `ValueError` from `_get_rule`.

## Reproducibility: no default reads the wall clock

`FeeEngine(on=None)` and
`EnhancedMarketImpactModel.calculate_transaction_cost(trade_date=None)` fall
back to **`DEFAULT_FEE_DATE = 2022-08-12`**, a fixed date inside the 2016
schedule (`config/market_data/fees.yaml`). The date selects the fee schedule
**and** the physical-settlement date (see `era_profile.settlement_is_physical_on`), so a default read from the wall
clock would price the same script differently in different years, and the
impact model's cache would be keyed on a moving date.

**It is a fallback, not a recommendation.** Pass `on` / `trade_date` whenever
the simulated date is known; the default cannot know which era you are
simulating.

Note `self.on = on if on is not None else DEFAULT_FEE_DATE`, not `or`: `or`
would discard a falsy-but-valid value.
