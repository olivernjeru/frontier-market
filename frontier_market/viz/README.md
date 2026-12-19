# `viz/`: plots

Six functions draw what the package produces. Each returns a matplotlib `Figure` and
neither shows nor saves it; `save_figure` writes one. Two more return the numbers that
`plot_rules` and `plot_trading_cost` draw, so a table can give a chart's values; they need
no matplotlib. The documentation's figures and their tables are drawn with these functions
(`docs/build_figures.py`).

| Function | Draws | Reads |
| :--- | :--- | :--- |
| `plot_prices(world, tickers)` | Closes rebased to 100 on each name's first trading day (log scale), above daily volume; at most four names | `world.prices`, `world.active_mask` |
| `plot_equity(reports)` | Equity indexed to 100 before the first trading day, above the drawdown from the running peak; at most four reports | `BacktestReport.dates`, `.equity_curve` |
| `plot_market_health(result)` | Trades in each tenth of the run (columns) beside each seat's trading cost (ranked bars) | `RunResult.health` or a `MarketHealth` |
| `plot_stylized_facts(world, daily_world=None)` | Daily autocorrelation of returns and squared returns; with intraday bars, kurtosis by aggregation and volume through the session | `synthetic.stylized_facts` curves |
| `plot_rules(start, end, rules)` | One step chart per dated rule on one date axis, the matching mechanism shaded | the era and schedule lookups |
| `plot_trading_cost(start, end, value, archetype)` | The cost of a buy and a sell as a percentage of the trade, stacked by component | `FeeEngine.equity_trade_cost` |
| `rule_steps(start, end, rules)` | Nothing: returns each rule's value on `start` and at every change, and the matching mechanism's | as `plot_rules` |
| `cost_steps(start, end, value, archetype)` | Nothing: returns the cost of a buy and a sell per component on `start` and at every change | as `plot_trading_cost` |
| `save_figure(fig, path)` | Writes PNG, PDF or SVG with no software or date stamp | |

```python
from frontier_market.viz import plot_rules, plot_trading_cost, save_figure
save_figure(plot_rules(), "rules.png")
save_figure(plot_trading_cost("1954-01-01", "2025-12-31"), "cost.pdf")
```

## Installing

matplotlib is optional: install the `visualization` extra. `frontier_market.viz` imports
without it; a function called without it raises an `ImportError` that names the extra.

## What each figure shows, and how it is computed

**`plot_prices`.** A world carries a bar for every name on every day of its date axis. On a
day a name does not trade (before it lists, after it delists, or an era's no-trade day, as
`world.active_mask` records) the bar repeats the last close with no volume. The figure puts a
gap there, so a line never joins across days the name did not trade. Each name is rebased to
100 at its first traded close.

**`plot_equity`.** `equity_curve` starts with the value before the first trading day, so it
holds one more value than `dates`. That value is the base of the index; the drawdown at each
day is the equity over its running maximum, base included, minus one. `reports` is
`run_backtest`'s dict, any dict of label to report (to tell a baseline and a counterfactual
of the same seat apart), a sequence of reports, or one report.

**`plot_market_health`.** The columns are `trades_by_decile`. A trailing zero means the
market stopped trading, and the panel says so. The bars rank the seats by `cost_share`:
fees plus slippage over starting capital.

**`plot_stylized_facts`.** The curves come from `synthetic.stylized_facts`
(`daily_acf_curves`, `daily_excess_kurtosis`, `kurtosis_by_block`,
`intraday_volume_profile`), which measure with the battery's own returns and estimators:
daily returns with each corporate action's ex-date effect removed and only the returns between
two traded days kept, the battery's minimum of
daily bars per name, and its pooled kurtosis estimator over intraday returns within each
day's continuous session. The figure therefore shows what `validate_stylized_facts` tests.
The autocorrelation runs to lag 20 (the battery tests lags 1 to 10). `daily_world` supplies
the daily kurtosis line: the validation report compares an intraday world with a daily-only
world from the same seed.

**`plot_rules`.** Each rule is read for every calendar day from `start` to `end` with the
lookup a run uses, and kept where its value changes: `normal_board_limit_on`,
`settlement_cycle_for_date`, the era's `min_board_lot`, `dividend_wht_on` for residents and
non-residents, and `session_hours_on`. A scan of every day is simple and cannot miss a change
that a list of dates would: 1954 to 2025 is 26,298 days, and the scan takes well under a
second. The data structure is a list of `(first day, value)` change points per rule, drawn
as a step series. The dealer market and the call-over are shaded and every span is labeled.

**`plot_trading_cost`.** The fee engine prices the trade on `start` and on every date its
charges can change (`frictions.fees.fee_schedule_dates`: each row of the fee schedule
starting or ending, the central depository's start, each era's start); between two such dates
every charge is constant, so those prices are the whole step function. The engine's
components fall into five groups, stacked bottom to top: brokerage (with a broker's minimum
commission, when one is set), VAT on brokerage, stamp duties (transfer and contract note),
statutory levies, and certificate handling (the physical-settlement cost before the central
depository). `FeeBreakdown` names components and does not group them, so `COMPONENT_GROUPS`
maps each name to its group. A levy the schedule names that the map lacks, as in a schedule
loaded through the config override, counts among the statutory levies
(`frictions.fees.statutory_levy_rates`); any other component missing from the map raises
instead of vanishing from the chart. The trade is priced by value alone: a board-lot trade, and an exchange scale
that charges by the share price charges its rate for prices above its bands.
`archetype=None` prices at the schedule's maximum brokerage (what a retail seat pays); an
`InvestorArchetype` prices at its negotiated rate.

## Design

- **No global state.** The object-oriented API only: no `pyplot`, no backend switch. Each
  figure is built on matplotlib's default settings plus this package's style
  (`matplotlib.style.context(["default", style])`), not on the caller's settings: a style
  applied on top of the caller's would still let every setting it does not name (line
  antialiasing, for example) reach the figure. The caller's settings are the same after a
  call as before it.
- **Reproducible files.** `save_figure` writes on matplotlib's default save settings, so a
  caller's `savefig.bbox`, PDF font type or SVG text mode cannot change the file. It removes
  what matplotlib stamps into each format (PNG `Software`; PDF `Creator`, `Producer`,
  `CreationDate`; SVG `Creator`, `Date`) and fixes the SVG id salt, so one figure writes the
  same bytes every time with one matplotlib version. The font is DejaVu Sans, which ships
  with matplotlib.
- **Color.** Series take five categorical slots in a fixed order (blue `#2a78d6`, orange
  `#eb6834`, aqua `#1baf7a`, yellow `#eda100`, magenta `#e87ba4`) on a `#fcfcfb` surface.
  Checked for lightness, chroma and the distance between neighboring slots, with and without
  simulated color-vision deficiency: the worst neighboring pair is 9.1 apart under simulated
  color blindness and 19.6 with normal vision (OKLab distance times 100; 8 and 15 are the
  usual floors). Aqua, yellow and magenta have less than 3:1 contrast with the surface, so
  every figure with two or more series has a legend. A series keeps its slot by position in
  the arguments; a cost group keeps its slot whatever the date range.
- **At most four series** per price or equity figure: more lines cannot be told apart.

## Limitations

- A figure is a static image: no hover, no table view. The numbers behind each chart come
  from the public functions it reads (the world, the report, the lookups, the fee engine).
- Day-trading fees are not drawn; `plot_trading_cost` prices standard trades.
- The trading-cost chart prices one trade value; the fee schedules are tiered by value, so
  another value can give another picture.

## Tests

`viz/tests/test_plots.py` checks each figure's structure (panels, series, labels) and its
numbers: the rule steps against the schedules they come from, the cost steps against a scan
of every day, each stylized-fact curve against the battery's own statistics, the price and
equity lines against their inputs. It also checks that the package imports without
matplotlib, that no function loads `pyplot` or changes a caller's settings, and that
`save_figure` writes the same bytes twice with no stamp.
