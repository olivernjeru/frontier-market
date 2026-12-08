# Changelog

Changes to `frontier_market`, newest first. A change that moves a default output also
moves the frozen fingerprints in the test suite, and its entry says so.

## Unreleased

Changes to the repository only: every file under `frontier_market/` and `tests/` is
byte-identical to 0.1.0.

- **Continuous integration.** GitHub Actions runs the full test suite on Python 3.11,
  3.12 and 3.13 on every push to `main`.
- **Citation.** `CITATION.cff` gives the DOI that cites every version,
  10.5281/zenodo.24969083.
- **Packaging.** `pyproject.toml` sets `include-package-data = false`, so building the
  wheel gives no setuptools warning about the two configuration data folders. The
  wheel's contents are unchanged.
- **Housekeeping.** A `.gitignore` for the files that installing and testing leave in a
  copy of the repository, and a support statement in `CONTRIBUTING.md`.

## 0.1.0 (2026-12-08)

The first public release.

- **A simulator of a fictional exchange.** The Frontier Market Exchange (FME) trades in
  ten regulatory eras: an over-the-counter dealer market before 1954, a call-over from
  1954 to 10 September 2006, and a continuous limit order book after. Its rules, and the
  dates on which they change, follow a documented frontier market
  (`frontier_market/docs/INSTITUTIONAL_DESIGN_SOURCES.md`); every security and price is
  synthetic.
- **Two execution models.** A daily loop that fills participants against a price tape
  from 11 September 2006, with exact counterfactual replay there, and in a call or with
  a dealer before that date; and an exchange-grade order book in which participants trade
  with each other.
- **A synthetic world generator.** Securities, daily and intraday prices,
  macroeconomic factors, exchange rates, news, corporate actions, and listings and
  delistings, all from one seed.
- **Participants and rules.** Eleven participant archetypes seated by era; dated fees,
  settlement cycles, ticks and price limits; covered short selling with a lending
  market; market halts; an opt-in risk engine and an opt-in compliance gate.
- **Plots.** `frontier_market.viz` draws a world's prices, a backtest's equity, a run's
  market health, the stylized-fact curves, the dated rules and the cost of a trade
  through the eras, and writes each figure with no software or date stamp (the
  `visualization` extra).
- **Documentation.** The technical reference (`frontier_market/docs/`), the design
  document (`frontier_market/docs/MARKET_DESIGN.md`) and the sources document.
  Their charts are drawn by `frontier_market.viz`, and each is followed by a table of its
  numbers that the tests check against the code. A plain-language guide,
  `frontier_market/docs/FME_EXPLAINED.md`, explains FME, a trade and a run in three
  diagrams, with its dates and numbers checked against the code. Each of the four
  documents also ships as a PDF whose title page names the version and a hash of the
  text and figures it was built from; the tests check that every PDF matches them.
