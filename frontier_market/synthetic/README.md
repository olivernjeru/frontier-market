# `frontier_market.synthetic` — Synthetic Market Generator

Generates a fully synthetic market for FME, the fictional exchange whose rules live
in `frontier_market.core`: non-real tickers, companies and prices.

## Why this exists

- **Eliminates real-market data dependence** in research outputs. Models
  trained on real market data can leak ticker-specific patterns into results;
  papers must clear licensing for redistributing the data; reviewers can't
  reproduce without it.
- **Enables stress / regime-shift scenarios** a single historical record
  doesn't contain: a 2008-style crash, a 1997 EM run, listing waves, central-bank
  policy shocks.
- **Multiple independent seeded worlds** for proper out-of-distribution
  evaluation — not just train/test splits within one history.
- **Preserves every regulatory friction** (T+3, ticks, halts, fees, etc.), so
  results are drawn under the full rulebook — only entities are synthetic.

## Module map

| Module | Responsibility |
| --- | --- |
| [`tickers.py`](tickers.py) | Deterministic 4-letter pseudo-tickers; reserved-codes blacklist (empty in synthetic-only repo). |
| [`securities.py`](securities.py) | Synthetic company factory: name, sector, ISIN, outstanding shares, listing segment. |
| [`prices.py`](prices.py) | Daily-only OHLCV multi-factor simulator (fast path; the day's limit clamp, ±10 % and 15 % in the call-over eras). Opt-in `vol_clustering=True` adds a GARCH(1,1) conditional-volatility mode (clustering + GJR leverage; default-off bit-identical). |
| [`intraday/`](intraday/) | **Canonical intraday-up path**: rule-grounded session schedule, per-bar GBM + GARCH, U-shape volume, full L2 order book, sophisticated era-aware market-maker, opening / closing auctions, 1-min canonical bars + aggregation. Free-running daily prices emerge as the aggregate of intraday bars. See [`intraday/README.md`](intraday/README.md). |
| [`indices.py`](indices.py) | SYN-20 / 25 / 10 / ASI built on the canonical `frontier_market.core.indices` engines. `build_all_reconstituted_series` gives the index level series of a dynamic universe, maintained by the live index's rules (`core/indices/maintenance.py`: reviews, delistings, listings, capital changes; no jump on a listing or delisting). |
| [`bank.py`](bank.py) | Synthetic central bank: mean-reverting rate + MPC jumps (`is_mpc_date` flagged) + capital-flight pressure. |
| [`macro.py`](macro.py) | **Latent macro driver** (opt-in `simulate_macro=True`), an exogenous driver shared by the generators: deterministic growth/inflation/risk-appetite + a Taylor-rule policy target, `structural` (default) or `regime`-switching. Exposed as `world.macro_states` ground truth for factor/regime/OOD research. Also owns the sector-beta tables + `build_equity_coupling`. **`macro_couple=True` wires it into the tape**: the bank reverts to the Taylor target, and equity gets separable, attributable channels — market-level discount + risk-appetite drift/vol, plus a **de-meaned** sector rate-duration tilt. |
| [`news.py`](news.py) | Seeded news stream (earnings surprises, sector/macro/regulatory headlines, MPC narration) with price impacts (jump/drift/vol decay) coupled into both price paths via zero extra RNG draws. **Enrichment** (opt-in `NewsConfig`): extended firm-event taxonomy (`extended_events_per_year` — M&A, fraud, profit warning, rating change, index incl/excl, ...) with template-grammar headlines (no LLM), Hawkes-lite `stress_clustering_beta`, and `sentiment`/`severity` event properties. Default config bit-identical. |
| [`fx.py`](fx.py) | FMU/USD exchange-rate process: OU around a drifting PPP trend, pressure-coupled depreciation, regime-switching vol. N-pair (keyed by pair symbol). **Enrichment** (opt-in): cross-pair correlation via a shared "global dollar" factor (`fx_correlation`), rate-differential **carry** (foreign-rate path + `carry_beta`), and sector-signed FX->equity tilt (`SECTOR_FX_EXPORT_BETA`, de-meaned, via `macro.build_equity_coupling`). |
| [`corporate_actions.py`](corporate_actions.py) | Deterministic dividends / splits / bonus / rights schedule + ex-date tape adjustment; earnings-linked dividends. **Dividend climate** (opt-in `dividend_climate`): rate/regime-sensitive dividend scaling, stress **suspension**, and windfall **special** dividends (auto-wired under `macro_couple`). **Buybacks (opt-in `buybacks=True`):** `generate_buyback_programs` schedules rare (~1%/yr) `BuybackProgram`s, era-gated to `buybacks_permitted` (2021+). Not baked into the tape (no ex-date jump) — executed at runtime by the `issuer` participant + the loop. |
| [`lifecycle.py`](lifecycle.py) | **Security lifecycle** (opt-in `dynamic_universe`): seeded IPO (`listing_date`) / delisting schedule + the per-ticker **active/printed mask** (also folds in no-trade days, when `era_aware_dynamics=True` or a `lifecycle_config` sets a probability). Masked tape bars carry the prior close forward with zero volume (uniform length). Without a `lifecycle_config` the probabilities come from the eras' listing and delisting rates over the run (`LifecycleConfig.era_default`, from `EraProfile.listing_rate` and `delisting_rate`). Exposed via `world.listings()` / `world.delistings()` / `world.active_mask`; the sim loop forbids trading outside the active window. RNG namespace `list\|`. |
| [`trading_days.py`](trading_days.py) | Unified weekday- + holiday-aware date axis (MarketCalendar-based) shared by all generators under `holiday_aware_dates=True`. |
| [`world.py`](world.py) | Top-level `SyntheticMarket.generate(seed=...)` factory. The canonical intraday-up path is the default (`intraday_bar_interval_seconds=60.0`); pass `daily_only=True` for the daily-only fast path. Opt-in realism flags (all default-off, bit-identical): `vol_clustering` (GARCH daily volatility clustering; also via `realism_preset="clustered"`), `simulate_macro`/`macro_couple` (the macro driver and its equity coupling), `simulate_fx`/`fx_correlation` (FX correlation and carry), `news`+`NewsConfig` (incl. `news_volume_beta` / `news_spread_beta`; from `build_scenario` as `news=True, news_config=...`), `era_aware_dynamics` (era vol/turnover scaling), `dynamic_universe`+`LifecycleConfig` (IPO/delisting + no-trade mask, exposes `world.index_series`, maintained index levels), and `news_driven_lifecycle` (fraud/sanction -> delisting, an endogenous event feedback). Intraday microstructure is era-correct by date (via `intraday/sessions.schedule_for_date` — call-over batch auctions before 11 September 2006, the dated session hours, and the dated tick table). The daily and intraday clamps to the 10 % limit lift on an issuer's announcement days (its firm-scope news; Rule 5.10.5(i)). Turnkey assembly: [`simulation/scenario.py`](../simulation/scenario.py) `build_scenario`. |
| [`calibration.py`](calibration.py) | Literature-sourced moment targets + validator. Also `measure_couplings` / `validate_couplings` — sign-aligned validation of the macro, FX and news couplings (rate-duration / FX-export sector tilts conditioned on the realized driver direction, vol clustering, news-day excess vol). |
| [`stylized_facts.py`](stylized_facts.py) | The full stylized-fact battery (seven literature-cited facts, daily + intraday): `validate_stylized_facts`, `require_stylized_facts`. |
| [`validation_report.py`](validation_report.py) | Runs the battery across seeds and writes JSON and a Markdown table; `validation_worlds` builds the two worlds it measures for one seed. |
| [`microstructure.py`](microstructure.py) | Opt-in L2 books and market-maker quote streams for the intraday-up path (`generate(microstructure=...)`). |
| [`batch.py`](batch.py) | Multi-seed ensemble generation (sequential & parallel). |
| [`persistence.py`](persistence.py) | JSON + parquet save/load with versioned schema (version 7, the only one that loads): securities with their listing dates, prices, rates, corporate actions (a cash dividend's `payment_date` and `special` flag included), `buyback_programs` (each with its `resolution_price`), news, FX, the macro driver's `macro_states` ground truth and the per-ticker `active_mask`. |
| [`demo.py`](demo.py) | Runnable end-to-end usage example. |

## Quick start

```python
from frontier_market.synthetic import SyntheticMarket

# Generate one deterministic world.
world = SyntheticMarket.generate(seed=42, n_securities=80, n_days=252)
world.ticker_list()[:5]
# ['MARA', 'KIVU', ...]

world.indices["SYN-20"].tickers
# 20 ticker codes

world.policy_rates[-1].rate
# e.g. 0.0987 — last simulated policy rate
```

### With bank-equity coupling

```python
# Easing surprises depress synthetic equity returns — on BOTH paths
# (daily-only and the default intraday-up canonical path; the intraday
# generator receives the same annualized drag per day, applied uniformly
# since it has no per-asset market beta).
world = SyntheticMarket.generate(
    seed=42, n_securities=80, n_days=252,
    flight_pressure_beta=0.10,  # 10% drag per unit pressure
)
```

### With news + FX

```python
# Deterministic news stream + FMU/USD path. News price impacts consume ZERO
# extra RNG draws, so this world shares its stochastic shocks with the
# no-news world — the difference IS the news (event-study property). FY
# earnings surprises also scale the following dividend.
world = SyntheticMarket.generate(
    seed=42, n_securities=80, n_days=252,
    news=True,
    simulate_fx=True, fx_equity_beta=0.5,   # FX depreciation drags equities
)
world.news_events[0].headline
world.fx_rates["FMUUSD"][-1].rate

# Feed them to the simulation loop:
#   MarketSimulation(tape, traders,
#       news_by_date=news_events_by_date(world.news_events),
#       fx_rates=world.fx_rates["FMUUSD"])
```

### Multi-currency FX (diverse foreign investors)

`fx_currencies` simulates one `FMU<ccy>` pair per requested currency (the engine
is keyed by pair symbol; `world.fx_rates` is `{pair: [FXSnapshot, ...]}`). The
first currency is the primary pair (drives `fx_equity_beta`). Default (no
`fx_currencies`) keeps the single `FMUUSD` pair, bit-identical.

```python
world = SyntheticMarket.generate(
    seed=42, n_securities=80, n_days=252,
    simulate_fx=True, fx_currencies=["USD", "EUR", "GBP", "ZAR"],
)
sorted(world.fx_rates)            # ["FMUEUR", "FMUGBP", "FMUUSD", "FMUZAR"]

# Diverse foreign cohort + per-participant FX series:
#   from ..participants import get_participant_registry
#   cohort = get_participant_registry().build_foreign_cohort(
#       8, currencies=["USD", "EUR", "GBP", "ZAR"])
#   MarketSimulation(tape, cohort, fx_rates_by_pair=world.fx_rates)
# Each foreign participant sees its OWN home-currency series (account.home_currency
# -> "FMU<ccy>"); full currency cash accounting funds/repatriates at the boundary.
```

### One-switch realism

```python
# Turns on every coupling left at its default: flight_pressure_beta=0.10,
# holiday_aware_dates=True (one MarketCalendar-aligned axis for prices,
# policy rates, and intraday), volume_return_coupling=0.5 (volume rises
# with |return|). Explicit non-default arguments win over the preset.
world = SyntheticMarket.generate(seed=42, realism_preset="coupled")
```

### Multi-seed batch

```python
from frontier_market.synthetic.batch import generate_multi_seed_universes

worlds = generate_multi_seed_universes(
    seeds=[1, 2, 3, 4, 5],
    n_securities=80, n_days=252,
    flight_pressure_beta=0.10,
)
```

For large ensembles use `generate_multi_seed_universes_parallel(...,
use_processes=True)`. Determinism holds across the process boundary — the
process pool, the thread pool and the sequential path all produce identical
worlds, and output order always follows `seeds`.

Two things worth knowing:

- The process path submits a module-level function, because
  `ProcessPoolExecutor` cannot pickle a closure; both the thread and the
  process paths are tested.
- The pool does not use `fork` by default. It uses `forkserver` (else `spawn`),
  which costs ~1.9 s of one-time pool startup against `fork`'s 0.05 s but
  avoids the deadlock hazard of forking a multi-threaded parent — the same
  reason CPython 3.14 changes the Linux default. Pass
  `mp_start_method="fork"` to opt back in.

### The stylized-fact battery, and how it differs from the calibration check

There are two validators, and they are kept separate by design:

| | `calibration.py` | `stylized_facts.py` |
| :-- | :-- | :-- |
| Owns | measurement primitives + the cheap default gate | the full battery |
| Checks | 6 daily moments | 7 literature-cited facts, daily + intraday |
| Cost | cheap enough to run on every world claiming realism | needs an intraday-up world |
| Gate | `require_market_calibration`, called by `generate` automatically | `require_stylized_facts`, opt-in via `generate(require_stylized_facts=True)` |
| Raises | `CalibrationError` | `StylizedFactError` |

The battery imports the primitives rather than reimplementing them, so the two
can never disagree about what an autocorrelation is, and both remove each
corporate action's ex-date price effect before measuring daily returns
(`_corporate_action_log_shifts`), so a dividend's accounting gap is not read as
a market move, and both keep only the returns between two days a name traded
(the world's `active_mask`): before a name lists, after it delists and on an
era's no-trade day the world carries its last close flat. The error types are
separate: a world can pass the six-moment gate and still fail an intraday fact
the gate cannot see.

```python
from frontier_market.synthetic import validate_stylized_facts
report = validate_stylized_facts(world)
if not report.is_valid:
    print(report.failures())
```

`synthetic/validation_report.py` runs the battery across seeds and writes JSON
and a markdown table. `validation_worlds(seed)` builds the two worlds it measures
for a seed, a daily-only world and an intraday one; the design document's
stylized-fact figure is drawn on seed 0's. It generates with
`require_calibration=False`: its job is to measure and record outcomes including failures, and
letting the generate-time gate raise would turn a reportable result into a crash
and lose every other seed.

The battery's curves are public: `daily_acf_curves`, `daily_excess_kurtosis`,
`kurtosis_by_block` and `intraday_volume_profile` measure with the battery's own
returns and estimators (daily returns with each corporate action's ex-date effect
removed, between two traded days; the pooled intraday kurtosis), so a figure drawn from them shows what the
battery tests. `frontier_market.viz.plot_stylized_facts(world, daily_world)` draws
them (the `visualization` extra).

#### The clustering statistic

The daily GARCH regime is threaded into the intraday generator, so
`vol_clustering` reaches the intraday-up path as well as the daily-only one; a
positive test at a powered configuration (`TestW4PropagationAtPower`) covers it.

**The battery's clustering statistic is ACF(1) of absolute returns**, not mean
ACF(1..5) of squared returns. Measured at the canonical config (30 securities,
160 days, 60 s bars, seeds 0-7) against a `vol_clustering=False` control at the
same seeds; Cohen's d uses population standard deviations, and "pass" counts
clustered worlds at or above 0.021:

| statistic | mean | min | Cohen's d | pass |
| :--- | ---: | ---: | ---: | ---: |
| mean ACF(1..5) of r^2 | 0.0437 | 0.0158 | 3.64 | 7/8 |
| ACF(1) of r^2 | 0.0531 | 0.0224 | 3.52 | 8/8 |
| mean ACF(1..5) of \|r\| | 0.0681 | 0.0303 | 4.18 | 8/8 |
| **ACF(1) of \|r\|** *(gated)* | **0.0814** | **0.0473** | **4.86** | **8/8** |

Cont (2001) states the fact for absolute as well as squared returns and notes
\|r\| has larger and more slowly decaying autocorrelation (the Taylor effect);
r^2's sampling variance depends on the fourth moment, unstable at intraday
kurtosis ~10. On the daily-only path, where the +/-10 % clamp truncates the
tails, the ordering differs (same seeds, 160 days: d = 2.91 for mean ACF(1..5)
of \|r\|, 2.78 for mean ACF(1..5) of r^2, 2.59 for ACF(1) of \|r\|, 2.23 for
ACF(1) of r^2): the best statistic depends on the frequency.

**The threshold is derived from the control arm.** The floor, **0.021**, is the
max-margin midpoint between the control's maximum and the clustered minimum of an
earlier draw of these worlds (+0.0167 and +0.0257). On the current draw, pooled
over 160 and 252 days and seeds 0-7, the control's maximum is +0.0228 (seed 6 at
252 days) and the clustered minimum +0.0473: the floor admits that one control
world of 16, and the max-margin midpoint would be 0.035. The floor is kept: the
statistic, not the exact floor, makes the fact discriminate.

**Result, at 160 and 252 days in the canonical mode:** six facts pass 8/8 and
aggregational Gaussianity 7/8. The control arm fails volatility clustering on
8/8 worlds at 160 days and 7/8 at 252 days, and aggregational Gaussianity on the
same seed as the clustered arm. The squared-return statistics are still computed
and reported in `report.summary` as robustness diagnostics; they are not gated
on.

**A tension remains.** Scaling each day's base volatility by the GARCH regime
makes pooled intraday returns a scale mixture, which keeps kurtosis up at longer
aggregation blocks -- so the mechanism producing daily clustering pushes against
aggregational Gaussianity, which requires kurtosis to fall. At the canonical
config the two arms' kurtosis drops are close (mean +1.488 with clustering and
+1.383 without at 160 days; +1.731 and +1.561 at 252), so the tension shows in
small samples: a 6-security, 20-day world fails the fact with clustering (-4.223)
and passes without (+4.020); its test is `xfail(strict=True)`. A study that
requires both facts at once must state this design trade-off.

**Tick discreteness can fail aggregational Gaussianity.** Seed 4 fails it in
both arms (-3.414 and -3.454 at 160 days): some of its names trade just above
50, where the tick steps from 0.05 to 0.25, so their 60-second returns are almost
all zero with rare one-tick jumps, and their kurtosis rises from 5- to 20-bar
blocks (one name: 636 to 1,353). The cause is the tick table, not clustering.

### Calibration check

```python
from frontier_market.synthetic.calibration import (
    StylizedFactTargets, validate_market_calibration,
)

report = validate_market_calibration(world, StylizedFactTargets())
print(report.is_calibrated, report.summary)
```

### Persistence

```python
from frontier_market.synthetic.persistence import save_market, load_market

save_market(world, "world_seed42.json")
reloaded = load_market("world_seed42.json")
```

## Architectural invariants

1. **Unique tickers.** A generation never repeats a ticker: it drains the curated
   pool first, then the procedural fallback (`XS` plus two letters).
2. **Non-Frontier ISINs.** Default ISO-reserved `ZZ` prefix; `KE` rejected
   at factory construction. `ZZ` names no country but is not kept free for
   synthetic data: a few real register entries carry it, so the prefix alone
   does not mark a code as synthetic. The check-digit test uses two published
   ISINs (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 7.4).
3. **Deterministic from seed.** Every component (tickers, securities,
   prices, rates, news, FX, corporate actions, intraday bars/books, indices)
   reproduces exactly across runs and platforms. Proven end-to-end by
   [`tests/test_reproducibility_all.py`](tests/test_reproducibility_all.py):
   every generator + the full `SyntheticMarket.generate` matrix is byte-identical
   when run twice, in-process and across separate processes with randomized
   `PYTHONHASHSEED` (catches global-state / hash-ordering leaks); a
   snapshot guard freezes default-config hashes so opt-in realism or lifecycle
   options cannot change default output without a test failing.
4. **Regulatory-rule compliance.** Synthetic securities pass through
   `BoardLotRules`; simulated prices respect the day's limit (±10 %, 15 % in the call-over eras); indices use
   the canonical `frontier_market.core.indices` engines without
   modification.
5. **OHLCV invariants.** `low ≤ open ≤ high`, `low ≤ close ≤ high`,
   `volume ≥ 0` enforced at bar construction.
6. **No silent expected failures.** The three known small-world failures of the
   stylized-fact battery are `xfail(strict=True)`, so they fail the suite if they
   start passing: two are underpowered fixtures and one is the aggregational
   Gaussianity tension; see "The clustering statistic" above.

## Data flow

```text
seed                                  trading_days() axis (opt-in, shared)
  |                                            |
  +-- TickerGenerator --> tickers              |
  |                                            |
  +-- SyntheticSecuritiesFactory --> securities|
  |                                            |
  +-- SyntheticCentralBank --> policy_rates ---+--> flight_pressure_path
  |                                                     |
  +-- PriceSimulator <--- (daily-path coupling) --------+
  |        |                                            |
  |        +--> {ticker: [OHLCVBar]} (volumes reused)   |
  |                                                     |
  +-- intraday-up path <-- drift_add drag per day ------+
  |        |                  (default canonical prices)
  |        +--> daily OHLCV (overwrites daily-path prices)
  |
  +-- generate_corporate_actions --> apply_to_daily_prices (ex-date rescale)
  |
  +-- build_all_indices(securities) --> SYN-20/25/10/ASI
  |
  +-- SyntheticMarket (assembles all of the above)
```

## How the generators are coupled

Every coupling below is behind a flag that defaults to the uncoupled behavior;
golden bit-identity tests in `tests/test_world_sync.py` enforce the defaults:

1. **Bank-equity coupling reaches the default (intraday-up) path.**
   `_generate_intraday` threads the per-day annualized drag
   (`-flight_pressure_beta * pressure`) into `simulate_intraday_path`'s
   `drift_add`. Applied uniformly across securities (the intraday model has
   no per-asset market beta — the daily path's `beta_market` re-scaling is
   approximated at 1.0). Intraday mids are tick-snapped, so realistic betas
   need accumulated pressure (MPC surprises / longer horizons) before the drag
   is visible through tick granularity.
2. **Free-running intraday anchor (by design).** The intraday-up path carries
   forward its own aggregated close as each day's anchor; the daily baseline
   contributes volume targets only. Intraday-up closes diverge from daily-only
   closes for the same seed.
3. **Unified date axis (opt-in).** `generate(holiday_aware_dates=True)` builds
   one weekday- + holiday-aware axis (`trading_days.py`, on the same
   `MarketCalendar` settlement uses) consumed by prices, the bank, and the
   intraday path. With the default `False`, those axes are built separately
   and can disagree on holidays.
4. **Volume-volatility coupling (opt-in).** `volume_return_coupling=k`
   multiplies the drawn volume by `1 + k * min(|r|/sigma_asset, 5)` —
   deterministic arithmetic on the existing draw (no extra RNG; prices
   unchanged). `realism_preset="coupled"` uses k=0.5 (2-sigma day -> ~2x).
5. **Daily vol clustering (opt-in).** `vol_clustering=True` (or
   `realism_preset="clustered"`) drives the daily market-factor variance with a
   GARCH(1,1) recursion (shared with the intraday path), and its regime
   multiplier scales the sector + idiosyncratic shocks too — yielding persistent
   vol regimes (squared-return ACF ~0.10-0.26 vs ~0 baseline; see
   `simulation/tests/test_opt_in_integrations.py`). Default off is bit-identical.
   Note (a real modeling tension, not a bug): the FME ±10% board clamp truncates
   extreme daily moves, so daily excess kurtosis stays near zero regardless of
   the DGP — fat tails are an intraday property (or appear with the clamp off).
   The discriminating daily stylized fact is therefore clustering, which the
   clamp does not erase. Event-driven vol (news `vol_mult`) still composes on top.

> **Realism scope (synthetic-only, no real-data calibration — by design).** The
> default daily tape is a conditionally-Gaussian multi-factor model: it has ~0
> excess kurtosis and ~0 volatility clustering and is reported *uncalibrated* by
> `validate_market_calibration`, as intended. Turn on `vol_clustering` (and
> optionally `news`/`simulate_macro`) for the canonical stylized facts. Targets
> are literature-sourced (Cont 2001; Bollerslev 1986; Bekaert & Harvey 1997),
> not fitted to any proprietary real-exchange dataset — worlds stay shareable and
> reproducible. Opt-in knobs let a study ablate each stylized fact on/off.

Holder-side corporate-action effects (a holder's dividend and its price drop
on the ex-date) are handled in the simulation loop, not here — see
`simulation/README.md`.

## Validation against `frontier_market.core`

The synthetic exchange is a *consumer* of the canonical rule engines.
Tests in `synthetic/tests/test_world.py` confirm:

- Synthetic securities route through `BoardLotRules.get_board_for_order`
  without error.
- Simulated prices respect the Normal-Board clamp (±10 %; 15 % in the call-over eras) regardless of
  factor vol.
- All four indices compute finite values from synthetic prices.
- Listing segments classify correctly into MAIN / SME under the
  POST_JULY_2025 trading-board taxonomy.

## Calibration targets

`StylizedFactTargets` defaults are literature-sourced stylized facts (see the
class docstring for citations), not fitted to real data:

| Moment | Target | Default tolerance | Notes |
| --- | --- | --- | --- |
| Annualized vol (mean) | 0.30 | ±0.10 (σ_xs) | |
| Annualized drift | 0.05 | ±0.10 | |
| Daily skew | -0.20 | ±1.50 | high-variance from short windows |
| Daily excess kurtosis (daily-only path) | 0.0 | ±2.0 | near 0 under the ±10% board clamp (fat tails truncated; non-discriminating) |
| Daily excess kurtosis (intraday-up path) | [0, 50] | bounds | a wide artifact detector, not a tight target |
| Return ACF lag-1 | 0.05 | ±0.20 | |
| Squared-return ACF lag-1 | [0.030, 0.20] | bounds | **discriminating**: Gaussian baseline (~0) fails; `vol_clustering` world passes |

Override per-experiment when calibrating to a specific regime
(e.g., 2008-2010 vs 2020-2022).

### The gate: claiming realism means demonstrating it

`generate()` calls `require_market_calibration` for any configuration that
claims realism — `vol_clustering=True`, hence also
`realism_preset='clustered'` — and raises `CalibrationError` if it fails.
`'coupled'` is **not** gated: it turns on the macro/flight/volume channels and
leaves the return distribution Gaussian by design. Pass
`require_calibration=True` to gate anything, or `False` to opt out entirely.

**Three states, not two.** A lag-1 autocorrelation from `n` observations has
standard error ~`1/sqrt(n)`, so resolving a 0.10 clustering effect from 0.0 at
two standard errors needs **more than 400 observations per ticker**:

| state | `is_calibrated` | `is_decidable` | gate raises? |
| --- | --- | --- | --- |
| calibrated | True | True | no |
| uncalibrated | False | True | **yes** |
| undecidable (short world) | False | False | no |

Widening the band on short samples instead is not an option: a band that wide
lets a 252-day **Gaussian** world pass as calibrated, destroying the only
guarantee this check provides. Passing requires evidence; so does failing.

The **drift** band is `max(configured, 2 s.e.)` for the same reason —
annualized drift has standard error `vol/sqrt(years)`, which is 0.137 over
1,200 bars and therefore already wider than the ±0.10 tolerance. Getting the
configured tolerance to bind honestly would need roughly 36 years of daily data.

### Returns are corporate-action adjusted before any moment is taken

The generator emits **raw** closes, so a split simply halves the printed price
on its ex-date. Measuring stylized facts on that series treats a scrip event as
a market move, and the effect on a fourth moment is not subtle: the default
world reported a cross-sectional mean excess kurtosis of **24.03** against a
median of **0.327**, with every outlier (MOLO 313.5, KAJA 270.4) traceable to a
split or bonus issue. Adjusted, the same world measures **-0.008** with 100 %
of tickers inside the ±2 band — no generator change.

Two things make the adjustment correct rather than approximately correct:

- each action supplies its own price effect via
  `CorporateAction.adjusted_reference_price`, the method the loop already uses
  to reprice a holding, so there is one definition and new subclasses need no
  calibrator change;
- an action is bound to the first bar **on or after** its ex-date, because
  a generated action can fall on a non-trading date (ex-dates
  are scheduled on a calendar day). Exact-date matching would miss them
  without an error.

### Liquidity level (`turnover_ratio`) — read this before running institutions

`generate(turnover_ratio=...)` sets daily volume as a fraction of shares
outstanding. The default (`DEFAULT_TURNOVER_RATIO = 4e-4`) yields ~0.04% daily,
i.e. **~10% annualized turnover** — a frontier-realistic level. Real frontier
exchanges run roughly **5-15% annualized** (~2e-4 to 6e-4 daily); developed
markets exceed 100%.

A much thinner tape (`1e-4`, ~2.7% annualized) is several times thinner than
the market whose taxonomy this package models: `fund_manager` alone starts at
5B FMU, thousands of times one name's daily traded value at that turnover, so
orders sized from capital could not be absorbed by the tape. Set
`turnover_ratio=1e-4` explicitly for a thin tape.

When running an institutional roster you should still cap order size with
`MarketSimulation(max_participation=...)` — the two controls are complementary
(turnover sets how much liquidity exists; the cap sets how much of it one order
may take). `market_vol`, `sector_vol` and `per_asset_idio_vol_mean` are exposed
alongside it (all annualized; they combine in quadrature, so changing one alone
moves realized vol less than its magnitude suggests). The three volatility
knobs default to `None` = their hardcoded constants; `turnover_ratio` defaults
to `DEFAULT_TURNOVER_RATIO`.

### Two things worth knowing about the battery

1. **Switching off the intraday GARCH does not remove intraday volatility
   clustering.** With `vol_clustering=True`, the daily regime multiplier
   (`vol_regime_path`) scales every intraday bar of a day (`world.py`,
   `_generate_intraday`). Consecutive bars therefore share their day's variance, and
   the per-bar squared-return autocorrelation stays positive in a world with
   `PricePathConfig(garch_alpha=0, garch_beta=0)`. A matched null for
   `intraday_volatility_clustering` must therefore also switch off the daily
   regime (`vol_clustering=False`).
2. **The tiered tick grid suppresses that statistic; it does not inflate it.**
   Rounding adds noise that carries no dependence, which lowers the measured
   autocorrelation.

## Persistence format

JSON with a versioned schema. The on-disk record contains:

- `schema_version` — **7**, the only version the loader accepts; a file of
  any other version raises `ValueError`.
  (`vol_clustering` needs no schema change — it alters the generated prices,
  which are already persisted as-is.)
- `seed`, `intraday_bar_interval_seconds`, `securities`, `prices`,
  `indices_constituents`, `policy_rates`,
  `corporate_actions`, `buyback_programs`, `news_events`, `fx_rates`,
  `macro_states`, `active_mask`.
- Rate snapshots carry `is_mpc_date`.
- Parquet adds `news_events.parquet` (payload column is a JSON string) and
  `fx_rates.parquet` (all pairs, keyed by the `pair` column).

Indices are not persisted as live engine state — only their constituent
ticker lists. `load_market` rebuilds the engines from these constituents
using the canonical `build_*` factories.

## Testing

From the repository root:

```bash
python -m pytest frontier_market/synthetic/tests/ -q
```

The test suite covers ticker uniqueness and determinism, securities
generation, price simulation, index construction, bank dynamics,
the end-to-end world, calibration, the stylized-fact battery, batch generation,
and persistence round-trip.

## Demo

A runnable end-to-end demo lives at [`demo.py`](demo.py):

```bash
PYTHONPATH=.. .venv/bin/python3 -m frontier_market.synthetic.demo
```

It generates a primary world, validates calibration, persists & reloads,
generates a 5-seed batch, and reports cross-seed terminal-return stats.

## Era-aware universe (opt-in)

`SyntheticMarket.generate(start_date=..., era_aware_universe=True)` sizes the
universe from the `start_date`'s era (`EraProfile.typical_listed_count`) when
`n_securities` is not given (`None`, the default); a number given is used as it is:

- **Universe size** = the era's mean listed count (company-years over years, for
  the source period of its listing rates): 3 names in the pre-1954 OTC era
  (stylized), 58 in the 1954-1974 regional market, 57 for 1975-1989, 58 for
  1989-2001, 50 for 2002-2006, 56 for 2006-2013 and 66 from 2014. When the count is
  below the 25-name index minimum, the full index suite is auto-disabled.
- **Regional listings + delisting** — for the 1954-1974 regional-market era
  (`EraProfile.regional_listings`), two of every 64 listings, and at least one,
  are tagged as non-domestic neighbors (`SyntheticSecurity.region` ∈
  {`MASHARIKI`, `KUSINI`}) with `delisting_date = 1975-01-01`
  (`era_profile.REGIONAL_DELISTING_DATE`, the regional bloc dissolving): two of
  the 64 listed in 1970 left at the break-up (the sources document, "The regional
  delistings"). `world.delistings()`
  returns `{ticker: date}`; pass it to `MarketSimulation(delistings=...)` and the
  loop stops trading those names on/after their delisting date. Domestic listings
  (`FRONTIER`, never delisted) are the default for all other eras.

Default `era_aware_universe=False` is bit-identical (fixed 60-name universe,
single-country, current ruleset). Combine with `MarketSimulation(era_aware=True,
delistings=world.delistings())` for a fully era-consistent run (era universe +
era matching mode + era frictions + regional delisting).
