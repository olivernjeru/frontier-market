# `frontier_market`

A deterministic, era-aware simulator of a fictional frontier stock exchange.

## What this is, and what it is not

**The Frontier Market Exchange (FME) is fictional.** It is a simulated research
environment. It is **not** a real exchange and **not** a replica of one. Its
currency (FMU), securities, companies, indices, participants, regulator and
depository are all invented. **No real market data is used anywhere in this package.**

**It is not a trading system.** It routes no orders to any venue, is connected
to nothing, and produces no investment, legal or financial advice. No output of
this simulator is a statement about any real market.

**Its institutional design, however, is not invented.** The rulebook follows the
rules of Kenya's capital markets. `docs/INSTITUTIONAL_DESIGN_SOURCES.md` gives the
source of every institutional rule and parameter, how FME's version differs where
it does, and which values are FME's own design. Several parameters match their
source directly: the 10 % daily price limit (15 % on the floor before automated
trading) with a 5 % recovery-board band, the
tick table, the removal of the 100-share board lot and odd-lot board, and T+3
settlement. The dates on which the rules change follow the same market's history.

## Where to start

| You want | Read |
| :--- | :--- |
| A short guide in plain English: what FME is, a trade and a run in three diagrams, and what the simulator cannot tell you (with a PDF beside it) | [`docs/FME_EXPLAINED.md`](docs/FME_EXPLAINED.md) |
| Three worked examples, each changing one rule in a simulated year: a shorter settlement cycle, short selling with a lending market, a lower exchange fee | [`../examples/README.md`](../examples/README.md) |
| The complete technical reference (Markdown, with a PDF build beside it) | [`docs/FRONTIER_MARKET_TECHNICAL_REFERENCE.md`](docs/FRONTIER_MARKET_TECHNICAL_REFERENCE.md) |
| Why the market's rules are what they are: each design decision, its trade-off and its consequence, with charts of a run and of the stylized facts (with a PDF beside it) | [`docs/MARKET_DESIGN.md`](docs/MARKET_DESIGN.md) |
| The synthetic world generator | [`synthetic/README.md`](synthetic/README.md) |
| Plots of a world, a run, the dated rules and the cost of a trade (the `visualization` extra) | [`viz/README.md`](viz/README.md) |

## Three turnkey entry points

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

## Two execution models, side by side

- **The daily tape-driven loop.** From 11 September 2006, and on any run with
  `era_aware=False`, every order fills from the price series, so participants do
  not move each other's prices, which is what makes counterfactual replay
  *exact*. This is the identification substrate for mechanism studies. Before
  that date an era-aware run clears orders in a call, or before 1954 with a
  dealer, where the participants' orders meet, so `counterfactual()` refuses it.
- **The exchange-grade order book.** Agents interact and genuinely move prices,
  producing real bilateral counterparties.

Both are correct; they answer different questions, so both are kept. See §5 and
§8 of the technical reference.

## Citing a run

Cite the version and the source fingerprint, together with the seed, every
non-default parameter, the execution model, the opt-in subsystems enabled, and
the run fingerprint. `simulation/provenance.py` records the version, the source
fingerprint and the configuration (`RunProvenance`). See §26 and §28 of the
technical reference.

## Testing

From the repository root, with the package's dependencies installed:

```bash
python -m pytest                 # full suite
python -m pytest -m "not slow"   # skip the end-to-end runs
```
