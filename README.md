# frontier_market

A deterministic, era-aware simulator of a fictional frontier stock exchange, the
Frontier Market Exchange (FME). It generates its own securities, prices, macroeconomy,
news and corporate actions. It runs a population of heterogeneous participants against
them under regulatory and cost frictions, and it enforces exchange rules across ten
regulatory eras, from an over-the-counter dealer market to a continuous limit order book.

## What FME is, and what it is not

- **It is fictional.** FME, its currency (the Frontier Market Unit, FMU), and its
  securities, companies, indices, participants, regulator and depository are invented.
  No real or licensed market data is used anywhere; every value is generated from a
  seed.
- **It is not a trading system.** It connects to no market, routes no orders and cannot
  execute a real trade. Nothing in it or its output is investment, financial, trading,
  legal or tax advice, and no output is a statement about any real market.
- **Its institutional design is not invented.** The rulebook, and the dates on which its
  rules change, follow the rules of Kenya's capital markets.
  `frontier_market/docs/INSTITUTIONAL_DESIGN_SOURCES.md` gives the source of every
  institutional rule and parameter, how FME's version differs where it does, and which
  values are FME's own design.

## Install

Python 3.11 or newer. From PyPI:

```bash
python -m pip install frontier-market                    # the simulator
python -m pip install "frontier-market[visualization]"   # plus matplotlib, for the plots
```

Or from a copy of this repository, which also holds the tests and the examples:

```bash
python -m pip install .                    # the simulator
python -m pip install ".[parquet]"         # plus pyarrow, to save and load worlds as Parquet
python -m pip install ".[visualization]"   # plus matplotlib, for the plots in frontier_market.viz
python -m pip install ".[dev]"             # plus pytest, pyarrow and matplotlib, to run the tests
```

The simulator needs no GPU, no deep-learning stack, no network access and no input
data.

## First run

```python
# 1. A configured daily-loop study, world and roster included.
from frontier_market.simulation.scenario import build_scenario
scenario = build_scenario(seed=7, n_days=252, n_securities=60, era_aware=True)
result = scenario.simulation.run()

# 2. A single exchange-grade order-book session on a given date.
from datetime import date
from frontier_market.core import build_exchange_session
report = build_exchange_session(
    session_date=date(2024, 6, 19),
    securities={"MZIM": 100.0, "KIBE": 50.0},
    seed=7,
).run()

# 3. A synthetic world on its own, with no trading at all.
from frontier_market.synthetic import SyntheticMarket
world = SyntheticMarket.generate(seed=7, n_securities=25, n_days=60, daily_only=True)
```

The two execution models are kept parallel on purpose. In the daily tape-driven loop,
from 11 September 2006 (and on any run with the era off), participants do not move each
other's prices, which is what makes counterfactual replay exact; before that date a call
or a dealer links them, and the counterfactual functions refuse such a run. In the
exchange-grade order book, agents interact and move prices. Sections 5 and 8 of the
technical reference explain when to use which.

## Examples

`examples/` holds three short scripts, each a question about one rule: what a shorter
settlement cycle, a securities lending market and a lower exchange fee change in a
simulated year. Each runs the same year more than once with only that rule changed,
prints what moved, and ends with what it cannot show. Run one from this folder after
installing the package:

```bash
python examples/settlement_cycle.py
```

`examples/README.md` describes all three. The test suite runs them and checks what their
text says. A notebook built from them runs all three in Google Colab, after a cell that
installs this version:
[open the notebook in Colab](https://colab.research.google.com/github/olivernjeru/frontier-market/blob/v0.1.1/examples/frontier_market_examples.ipynb).

## Tests

```bash
python -m pip install ".[dev]"
python -m pytest                    # the full suite
python -m pytest -m "not slow"      # without the end-to-end runs
```

## Documentation

- `frontier_market/docs/FME_EXPLAINED.md`: a short guide for readers who do not write
  code: what FME is, what it is for, FME through time, the life of a trade and a
  simulation run (three diagrams), and what the simulator cannot tell you. A test checks
  its dates and numbers against the code.
- `frontier_market/docs/FRONTIER_MARKET_TECHNICAL_REFERENCE.md`, with a PDF build beside
  it: the complete reference. Its counts, public API, parameters and module tables are
  generated from the code, and a test fails when they stop matching it.
- `frontier_market/docs/MARKET_DESIGN.md`: why the market's rules are what they are, what
  each one trades off, and what follows from it in a run, with charts of a run and of the
  stylized facts.
- `frontier_market/docs/INSTITUTIONAL_DESIGN_SOURCES.md`: the source of every
  institutional rule and parameter, with charts of the dated rules and of the cost of a
  trade through the eras.
- Each chart in those two documents is followed by a table of its numbers; tests check
  the tables against the code (`frontier_market/docs/build_figures.py`).
- Each of the four documents above has a PDF beside it, built from its Markdown. Its
  title page names the version and a hash of the text and figures it was built from,
  and a test fails when a PDF no longer matches them.
- `frontier_market/README.md`, and the README or DOCUMENTATION file in each subpackage.
- `ARCHITECTURE.drawio`: seven pages: the package architecture, the data flow from
  seed to outputs, one trading day, a trade's journey on each path, settlement and
  buy-in, securities lending, and the era timeline. Which inputs a run can reach is the
  table in `frontier_market/simulation/README.md`.
- `CHANGELOG.md`: what changed in each version. `CONTRIBUTING.md`: how to report a
  problem.

## Known limits

Read these before relying on a result.

- **Participation does not respond to cost.** Whether an order goes ahead depends on
  the era's board lot and the participant's limits, not on what the trade costs. A levy
  reaches trading only through wealth: participants size orders as a share of their
  equity, so a seat that pays less sends slightly larger orders, and a few of its trades
  grow by a board lot (`examples/fee_change.py` shows it). (A minimum-ticket rule
  exists, but no shipped archetype carries the minimum commission it needs, so it never
  applies.)
- **Participants follow fixed rules.** None responds strategically to another or to a
  change of rules, and nothing computes an equilibrium. A rule change therefore shows its
  mechanical effect, not the response a strategic trader would make
  (`frontier_market/docs/MARKET_DESIGN.md`, Part IV).
- **The maker/taker budget of a tape-driven run is one-sided.**
  `MakerTakerFeePolicy.exchange_budget` counts only the modeled side of each fill,
  because the tape counterparty pays nothing. A claim about exchange revenue needs
  `exchange_budget_two_sided` (`frontier_market/frictions/maker_taker.py`).
- **Some checks in the stylized-fact battery are weak** (`synthetic/stylized_facts.py`).
  Compare a result against a matched null, a world with the mechanism behind the fact
  switched off, before relying on a pass.
  - The aggregational-Gaussianity check has a floor of zero
    (`aggregational_gaussianity_drop_min = 0.0`). A world that lacks the mechanisms
    behind the fact can also pass it.
  - The linear-autocorrelation ceiling is fixed (`return_acf_abs_mean_max = 0.10`),
    while the statistic's sampling noise shrinks as a run gets longer. The longer the
    run, the easier the check is to pass.
  - The leverage fact measures a small correlation next to its sampling noise, so at
    practical run lengths a matched null can score as high as the reference world.
  - The daily volatility-clustering statistic is inflated by the tiered tick grid: a
    price that crosses a tier changes its rounding floor. The matched ablation is
    `SyntheticMarket.generate(uniform_tick_size=...)`.
  - A matched null for intraday volatility clustering must also switch off the daily
    volatility regime (`vol_clustering=False`), because that regime scales every bar of a
    day.
- **The two execution models answer different questions.** The order-book path is not
  exact-counterfactual, nor is the daily loop before 11 September 2006, and the daily
  loop's one bar per day is coarse for execution research.

## Citing

Cite the software with `CITATION.cff`. To record which code a run used, cite the version
together with the source fingerprint, the seed, every non-default parameter, the
execution model, the opt-in subsystems enabled and the run fingerprint.
`frontier_market/simulation/provenance.py` records the version, the source fingerprint
(a SHA-256 over the package's source and configuration files) and the resolved
configuration, seed included, with a hash of it.

## Responsible use

A request from me, the author. The license lets anyone use this software for any
purpose, and I cannot enforce what follows, but I ask it all the same: use
frontier_market, and anything you build from it, ethically and for the good of people.
Use it to learn, to teach and to make markets fairer and safer; never to deceive, to
manipulate a market, to evade the rules that protect investors, or to harm anyone.
-- Oliver Njeru

The request adds no condition to the license; `NOTICE` says so in full.

## License

Apache License 2.0 (`LICENSE`). `NOTICE` carries the copyright and the
simulated-environment notice; section 4(d) of the license asks that it travel with any
redistribution.

Copyright 2026 Oliver Njeru.
