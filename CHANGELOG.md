# Changelog

Changes to `frontier_market`, newest first. A change that moves a default output also
moves the frozen fingerprints in the test suite, and its entry says so.

## 0.1.1 (2026-12-20)

- **Every levy a fee schedule names is charged.** A schedule loaded through the
  configuration override (`engine.loader.set_config_root` or `FME_SIM_CONFIG_PATH`)
  may name levies beyond FME's six. In 0.1.0, `FeeEngine.equity_trade_cost` charged
  the six names only and left any other levy out of a trade's total, while
  `statutory_fee_rate` counted it: a 0.05 % levy added to the 2016 row left a
  100,000 FMU buy on 12 August 2022 at 2,120.00 instead of 2,170.00. One reader of
  the schedule now feeds both, a levy outside the six is charged under its own name,
  and the cost plot counts it among the statutory levies. A new function,
  `frictions.fees.statutory_levy_rates`, gives each levy of the schedule in force on
  a date. A schedule that gives a levy under both of its names, a true/false value,
  or the name of another line of the breakdown (`brokerage`, `stamp_duty`, ...)
  raises `ValueError`. The shipped schedule uses the six names on every row, so no
  shipped figure moves.
- **Day trading starts on 22 November 2021.** The day-trading rebate in
  `config/market_data/fees.yaml` started on 27 March 2017, a date with no source. It now
  starts on 22 November 2021, when the exchange launched day trading, and its labels
  credit the exchange's guidelines. A trade flagged `is_day_trading=True` and dated
  earlier raises `ValueError`, as a flagged trade before the rebate's start always did.
  No run built by `build_scenario` flags a trade, so no default output moves. The
  sources document's new section 5.4 covers the rebate, its sources, and the exchange's
  levy waiver of 2022, which FME does not model.
- **A dated rule takes the date of the supplement that prints it.** A schedule or
  regulation that names no start of its own is dated by the official supplement that
  prints it, not by the later weekly issue that lists it. The 2016 fee schedule now starts
  on 26 February 2016, not 11 March 2016, so trades dated 26 February to 10 March 2016
  move from the 2012 schedule to the 2016 one: the small-trade brokerage cap falls from
  1.78 % to 1.76 %, the cap above 100,000 FMU from 1.5 % to 1.36 %, the depository's fee
  rises from 0.06 % to 0.08 %, and an odd lot worth more than 3,000 FMU pays 1.76 %, not
  1.8 % (a 1,000,000 FMU purchase at the cap: 18,400.00 to 17,200.00). The 2013
  anti-money-laundering regulations are dated 28 March 2013, not 5 April 2013, with no
  value moved (US\$10,000 on both sides). The 2002 schedule and its 2012 amendment keep the
  dates of the issues that list them: their supplements' dates were not found. The
  sources document's Method states the rule. `frictions.fees.ARCHETYPE_RATE_REFERENCE_DATE` is now
  26 February 2016, the 2016 schedule's first day, with the same rates. No frozen
  fingerprint moves: no default run covers the dates that moved.
- **Texts no longer present the exchange's rules or the 2017 short-selling regulations
  as FME's.** Four module titles and the buy-in heading name their subject ("Tick sizes
  by era"), and the docstrings and documents that gave them to FME name them as the
  rules FME follows and the 2017 short-selling regulations. `PriceLimitRules.describe()`
  and `TickSizeRules.describe()`, which `RegulatoryEngine.describe()` and
  `Simulator.describe()` include, print the headers "FME Price Limits:" and "FME Tick
  Sizes:". A formal market maker's capital and quoting values are labeled FME's own
  stylized values, with no cited source (the sources document, section 1.2). No computed
  value moves.
- **Short selling starts on 29 December 2017.** It started on 12 January 2018, the date of
  the weekly issue that lists the 2017 short-selling regulations; it now starts on the
  date of the official supplement that prints them, as every dated rule does (above).
  `SHORT_SELLING_EFFECTIVE_DATE` is `date(2017, 12, 29)`, so a run with the lending
  market may sell short on the nine trading days from 29 December 2017 to 11 January
  2018. The default roster has no seat that sells short, so no default output moves.
- **The README's known limit on cost, restated.** It said that nothing in the
  participant model trades more or less because trading costs more or less. A levy
  enters no participant rule, but it reaches order sizes through equity: participants
  size orders as a share of their equity, so a seat that pays less sends slightly
  larger orders, and a few of its trades grow by a board lot. The README,
  `participants/README.md` and section 37 of the technical reference now say so. No
  computed value moves.
- **Examples.** `examples/` holds three short scripts, each a question about one rule:
  what a shorter settlement cycle, a securities lending market and a lower exchange fee
  change in a simulated year. Each runs the same year more than once with only that rule
  changed, prints what moved, and ends with what it cannot show. `tests/test_examples.py`
  runs all three and checks what their text says.
- **A notebook for Google Colab.** `examples/frontier_market_examples.ipynb` runs the
  three examples after a cell that installs this version. It is built from the scripts
  by `examples/build_notebook.py`, whose `--check` the tests run, and the README links to
  it in Colab.
- **Installation from PyPI.** `python -m pip install frontier-market`. The wheel and sdist
  on PyPI are the files the release gate tested: `.github/workflows/publish.yml`, started
  by hand with each file's SHA-256, checks both against the GitHub release's copies and
  uploads them by trusted publishing after a maintainer approves. The sdist carries the
  package and its metadata (`MANIFEST.in` leaves out `tests/`); the tests, examples and
  documents are in the repository. The PyPI page links the repository, the
  documentation, this changelog, the issue tracker and the DOI that cites every version.
- **matplotlib 3.10.0 is enough for the plots.** The `visualization` and `dev` extras
  accept matplotlib 3.10.0 and newer (3.10.9 in 0.1.0). The full test suite passes on
  3.10.0 with Python 3.13 and the numpy, PyYAML and pyarrow of Google Colab's runtime,
  so installing the extra in Colab keeps the matplotlib it already has.

Published to the repository after 0.1.0, with no change to `frontier_market/` or
`tests/`:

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
