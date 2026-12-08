# Coupled economy and dynamic universe — design

The synthetic market's opt-in couplings make rates, exchange rates, equity prices,
news, dividends and the listed universe move together, and this document sets out
the rules that keep them reproducible and attributable. Every coupling is off by
default, and a default world is unchanged by all of it: the frozen fingerprints in
[`tests/test_reproducibility_all.py`](tests/test_reproducibility_all.py) and
[`tests/test_world_sync.py`](tests/test_world_sync.py) pin the default output.

## Switches

| Switch (`SyntheticMarket.generate`) | What it turns on |
|---|---|
| `simulate_macro=True` | the macro state path, stored on `world.macro_states` as ground truth; on its own it moves no price |
| `macro_couple=True` (needs `simulate_macro` and `simulate_bank`) | the bank's Taylor-rule target, the macro equity channels, FX carry against a foreign rate (with `simulate_fx`), the sector FX tilt, and the dividend climate |
| `simulate_fx=True`, `fx_correlation` | the FMU exchange-rate process(es), with a shared common factor |
| `news=True`, `NewsConfig` | the news stream and its price, volume and range effects |
| `era_aware_dynamics=True` | era scaling of volatility and turnover (`EraProfile`); with `dynamic_universe`, the era's no-trade days |
| `dynamic_universe=True`, `LifecycleConfig` | listings, delistings, the no-trade days a config sets, and the active mask |
| `news_driven_lifecycle=True` | fraud or sanction news delists the security |
| `buybacks=True` | the share-buyback schedule |

`realism_preset` does not turn on the macro driver: `"coupled"` and `"clustered"`
set the flight-pressure, date-axis and volume couplings (and, for `"clustered"`,
volatility clustering).

## Invariant model

- **Exogenous shared driver.** The macro state is a pure function of the seed,
  computed once. The bank, the equity channels, FX carry and the dividend climate
  read it; nothing in the tape feeds back into it, so the news-impact
  counterfactual (a world with and without news shares every stochastic shock)
  stays isolated.
- **Endogenous event feedback, opt-in.** An event in the tape changes the tape or
  the universe: news days trade heavier and wider (`news_volume_beta`,
  `news_spread_beta`), and `news_driven_lifecycle` delists a security after fraud
  or sanction news.
- **Reproducibility.** Both kinds are pure functions of seed and parameters.

## Design principles

- **Separable, attributable channels.** Each coupling is an additive component.
  Cross-sectional effects (sector rate duration, sector FX exposure) are de-meaned
  over the actual universe, so they reallocate return across sectors without moving
  the market level and cannot double-count the market-level channels. A daily
  return decomposes into discount / risk appetite / sector duration / FX / news /
  idiosyncratic parts.
- **Latent ground truth exposed.** `world.macro_states` holds each day's growth,
  inflation, risk appetite, regime label and policy-rate target.
- **Measured.** `calibration.measure_couplings` / `validate_couplings` check the
  sign of each coupling: sector returns aligned with rate duration and FX exposure
  given the realized move, news days more volatile than other days, and volatility
  clustering.
- **Configurable for sensitivity analysis.** Every coefficient is a parameter with
  a default (`MacroConfig`, `MacroEquityConfig`, `NewsConfig`,
  `CorporateActionsConfig`, `LifecycleConfig`).

## RNG namespace registry

Every stochastic stream is a seeded `random.Random`. A new generator takes a new
SHA-256 string namespace, never a new integer offset: FX already spans
`seed+900 .. seed+1000+65535` through its per-pair hash, so integer offsets collide
easily.

### Integer offsets

| Offset | Generator | File |
|---|---|---|
| `+0`, `+0xCAFE` | `TickerGenerator` (pool shuffle / fallback) | `tickers.py` |
| `+1..+6` | securities: sector, outstanding shares, price, segment, name, region | `securities.py` |
| `+100..+600` | prices: market, sector, idiosyncratic, range, gap, volume | `prices.py` |
| `+700`, `+800` | bank: diffusion, MPC decisions | `bank.py` |
| `+900+off`, `+1000+off` (`off` = 0..65535) | FX diffusion and regime, per pair | `fx.py` |

No two of these offsets coincide within a world. FX's per-pair offsets span
`seed+900 .. seed+1000+65535`, so a pair whose hash offset lands on another stream's
offset would share it; none of USD, EUR, ZAR, GBP, JPY, CNY, UGX, TZS, INR and CHF
does. The per-asset parameters, the ISINs and the run loop take SHA-256 namespaces
(below), so they share no seed with the offsets, except by a chance of 2^-63, about
one in 10^19, per pair: a 63-bit hash of the key would have to equal the offset.

### SHA-256 namespaces

| Key | Generator |
|---|---|
| `ca\|{seed}\|{ticker}\|{year}\|{action}` | corporate actions (`corporate_actions.py`) |
| `news\|{seed}\|...` | news; the extended firm events use `news\|{seed}\|ext\|{ticker}\|{year}` (`news.py`) |
| `book\|{seed}\|{ticker}\|{timestamp}` | L2 snapshots (`intraday/order_book.py`) |
| `vol\|{seed}\|{ticker}\|{date}` | intraday volume profile (`intraday/volume_profile.py`) |
| `fx\|{pair}` | FX per-pair offset (`fx.py`) |
| `fx\|common\|{seed}` | FX common factor (`fx.py`) |
| `{seed}\|{ticker}\|{date}` | intraday price path, without a prefix (`intraday/price_path.py`) |
| `{seed}\|jump\|{ticker}\|{date}` | intraday announcement bar of a news jump (`intraday/price_path.py`) |
| `macro\|{seed}\|...` | macro state path (`macro.py`) |
| `frate\|{seed}` | foreign policy-rate path for FX carry (`macro.py`) |
| `list\|{seed}\|...` | listing / delisting schedule and no-trade days (`lifecycle.py`) |
| `prices\|{seed}\|per_asset` | per-asset drift, idiosyncratic volatility and betas (`prices.py`) |
| `securities\|{seed}\|isin\|{i}` | ISIN of security `i` (`securities.py`) |
| `loop\|{seed}` | the run loop's stream: the OTC dealer's negotiation (`simulation/loop.py`) |
| `loop\|{seed}\|seat\|{participant_id}` | each participant's own stream, `MarketView.rng` (`simulation/loop.py`) |

## Active mask

One per-ticker boolean mask, aligned to the world's date axis, unifies era no-trade
days and listing / delisting.

- **Representation.** `world.active_mask[ticker]` is a list of `n_days` booleans;
  `True` means the security printed that day. The tape stays uniform-length: every
  ticker keeps `n_days` bars, and `world._apply_active_mask` turns a masked day into
  a flat bar at the prior close with zero volume. Every index-by-day consumer works
  with one added lookup, and `simulation.tape.PriceTape` keeps its length
  invariant.
- **Sources.** Lifecycle sets `False` before `listing_date` and on or after
  `delisting_date`; era no-trade days set a seed-derived `False` with probability
  `LifecycleConfig.no_trade_probability`.
- **Consumers.**
  - The simulation loop takes `world.listings()`, `world.delistings()` and the
    full `active_mask`; intents on a masked day are dropped.
  - The indices start from the securities listed at the first session, and
    `core/indices/maintenance.py` keeps them current (reviews, delistings,
    listings, capital changes; each change resets the divisor so the level does
    not jump), in the loop and in `world.index_series` alike.
  - The news and FX impact builders do not read the mask: it is applied after the
    impacts, so a masked day's impact is overwritten by the flat bar.
- **Reproducibility.** The mask is a pure function of seed and parameters (`list|`),
  covered by `test_reproducibility_all.py` (`daily_dynamic_universe`).

## Tape versus loop

Each effect has exactly one owner, so nothing is counted twice at the seam.

| Effect | Owner | Rule |
|---|---|---|
| Price level's response to rates, FX, news, macro | tape | built into the OHLCV at generation |
| Execution friction (spread, impact, fees on a fill) | loop | applied per trade; the tape is the mid |
| Interest on idle cash (`cash_interest_rates`) | loop | reads the same rate path |
| Dividend withholding tax | loop | applied at distribution |
| Endogenous price impact of participant flow (`endogenous_impact`) | loop | the tape is exogenous |
| FX feedback from net foreign flow (`EndogenousImpactConfig.fx_feedback_gamma`) | loop | not the tape |
| FX effect on equity price levels (`fx_equity_beta`, sector FX tilt) | tape | |
| Era friction scaling (spread and impact multipliers) | loop | the tape only emits the mask and the era's volatility shape |
| No-print / no-trade days | tape (mask) | the loop consumes the mask and does not redraw it |

Nothing stops a run from enabling both the loop's FX feedback and a tape-side FX
coupling; they then add. Whether that counts one foreign-flow channel twice is a
choice for the experiment.

## Macro model

`SyntheticMacroEconomy(seed, mode=...).simulate(n_days)` returns a deterministic
daily state path (`macro|`). Two modes share one transmission layer, so the
downstream generators do not depend on the mode.

### Latent state

Three Ornstein-Uhlenbeck factors: growth `g_t` reverting to its trend, inflation
`pi_t` reverting to its target, and a latent risk factor `u_t` reverting to 0,
reported as `risk_appetite = tanh(u_t)` in (-1, 1), negative in risk-off stress.
Each steps as `x_t = x_{t-1} + kappa*(target - x_{t-1})/252 + sigma/sqrt(252)*z`.

- **`"structural"`** (default): the three factors are independent; a coarse regime
  label is derived from growth and risk appetite for analysis.
- **`"regime"`** (opt-in): a regime `s_t` in {expansion, slowdown, recession,
  crisis} follows a seeded first-order Markov chain, and each regime sets the
  factors' targets and volatilities. Heavier tails, clustered stress (Hamilton
  1989).

### Transmission (no further random draws, both modes)

- **Policy rate.** Taylor-rule target (Taylor 1993)
  `i*_t = r_neutral_real + pi_t + phi_pi*(pi_t - pi*) + phi_g*(g_t - g*)`, clamped
  to `[rate_floor, rate_ceiling]`. Under `macro_couple` the bank's mean-reverting
  rate reverts toward `i*_t`, and its flight-pressure surprise is measured against
  it; the bank keeps its own diffusion and MPC streams (`+700`, `+800`).
- **Foreign rate and FX carry.** `simulate_foreign_rate` gives a low foreign
  policy rate (`frate|`); with `simulate_fx` the FMU appreciates by
  `carry_beta * (local - foreign)` per year.
- **Equity, as separate labeled channels** (`build_equity_coupling`):
  - market drift `discount_beta*(i_t - rate_baseline) + erp_appetite*a_t`
    (annualized, the same for every security);
  - market volatility multiplier `1 + vol_appetite*max(0, -a_t)`;
  - de-meaned sector rate-duration repricing
    `(beta[s] - mean_beta) * (change in i_t / 100 bp) * rate_duration_scale` per day;
  - de-meaned sector FX repricing `(fx_beta[s] - mean_fx_beta) * depreciation_t *
    fx_exposure_scale` per day, when an FX path exists.

  Under `macro_couple` the risk-appetite term replaces the uncoupled
  `flight_pressure_beta` drag rather than adding to it.
- **Dividend climate.** The yearly average of risk appetite scales each dividend
  (`dividend_climate_sensitivity`), suspends it in deep stress and adds a special
  dividend in strong years (`corporate_actions.py`).

The macro state does not drive news intensity, turnover or the listing and
delisting rates, and FX does not respond to risk appetite.

## Sector betas

One beta per sector (`macro.SECTOR_RATE_DURATION_BETA`,
`macro.SECTOR_FX_EXPORT_BETA`). The signs are economically anchored; the
magnitudes are relative weights, and the scale coefficients in
`MacroEquityConfig` set the absolute effect. A positive FX beta means the sector
gains when the FMU depreciates.

| Sector | rate duration | FX export |
|---|---|---|
| Banking | +0.30 | -0.10 |
| Insurance | +0.20 | -0.10 |
| Investment | +0.10 | -0.10 |
| Investment Services | +0.10 | 0.00 |
| Agricultural | -0.05 | +0.50 |
| Energy & Petroleum | -0.10 | -0.20 |
| Manufacturing & Allied | -0.20 | -0.10 |
| Commercial & Services | -0.20 | -0.20 |
| Construction & Allied | -0.40 | -0.20 |
| Automobiles & Accessories | -0.30 | -0.40 |
| Telecommunication & Technology | -0.30 | -0.30 |
| Real Estate Investment Trust | -0.60 | -0.10 |
| Exchange Traded Funds | 0.00 | 0.00 |

Rationale: financials gain on higher rates (net interest margin, investment
income); long-duration sectors (REITs, construction, telecom and technology) and
discretionary ones (autos, commercial) lose. Agricultural exporters gain on
depreciation; importers of fuel, vehicles, equipment and inputs lose. The economy is
modeled as a net commodity and fuel importer, typical of a frontier economy.
Every security in a sector carries the sector's beta: there is no per-security
dispersion.

## News taxonomy

The default `NewsConfig` gives firm earnings surprises, sector, macro and
regulatory headlines, and MPC narration. Two opt-in knobs, both 0 by default, add
more:

- `extended_events_per_year > 0`: Poisson draws per security and year from a
  firm-event catalog, each with a sign tendency, a jump / drift / volatility /
  decay signature and headline templates: `m_and_a`, `profit_warning`, `fraud`,
  `dividend_cut`, `special_dividend`, `rating_upgrade`, `rating_downgrade`,
  `ceo_change`, `strike`, `sanction`, `index_inclusion`, `index_exclusion`.
- `stress_clustering_beta > 0`: scales the extended-event intensity by
  `1 + beta * year-average flight pressure`, so adverse news clusters in stressed
  years (a Hawkes-like proxy through the bank's signal; needs `policy_rates`).

Headlines are deterministic templates, slot-filled with the ticker, a magnitude and
a numbered counterparty or agency ("Ratings Agency 2"); no language model is involved. Every `NewsEvent`
exposes `sentiment` (signed) and `severity` (magnitude) as derived properties, with
no new stored fields. Extended events are firm-scope, so they flow through
`compute_news_impacts` and `EventCalendar.from_world` unchanged. News-day volume and
range (`news_volume_beta`, `news_spread_beta`) act on the tape and are reachable
through `build_scenario(news_config=...)`; the loop's half-spread widens through
`build_scenario(news_spread_widening=...)`. News and lifecycle events carry no tag
for what caused them.

## Methodology and sources

- Taylor rule: J. B. Taylor (1993), "Discretion versus policy rules in practice",
  *Carnegie-Rochester Conference Series on Public Policy* 39, 195-214.
- Regime switching: J. D. Hamilton (1989), "A new approach to the economic analysis
  of nonstationary time series and the business cycle", *Econometrica* 57(2),
  357-384.
- Ornstein-Uhlenbeck mean reversion for the latent factors, the short rate and the
  FX deviation from its trend: G. E. Uhlenbeck and L. S. Ornstein (1930), "On the
  theory of the Brownian motion", *Physical Review* 36(5), 823-841; as a short-rate
  model, O. Vasicek (1977), "An equilibrium characterization of the term
  structure", *Journal of Financial Economics* 5(2), 177-188. Uncovered and
  covered interest parity for the carry term.
