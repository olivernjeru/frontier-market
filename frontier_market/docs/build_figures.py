#!/usr/bin/env python3
"""Draw the documentation's figures and write the tables of their numbers.

The sources document and the design document show four charts drawn by
``frontier_market.viz``. Each chart is followed by a table of the numbers it
draws, its table view; a fifth table, liquidity across the eras in the design
document, has no chart. This script draws the charts into ``docs/figures/`` as
PNG files, with ``viz.save_figure`` (no software or date stamp), and writes
each table into a generated region of its document, between
``<!-- BEGIN GENERATED: name -->`` and ``<!-- END GENERATED: name -->``. The
prose around a region, the image link and its caption included, is written by
hand and never touched.

Regions:

* ``rules`` (sources 1.2): ``viz.rule_steps`` from 1954 to 2025.
* ``trading-cost`` (sources 5): ``viz.cost_steps`` for a 100,000 FMU trade at
  the schedule's maximum brokerage, 1954 to 2025.
* ``market-health`` (design 4): ``build_scenario(seed=0, n_days=250,
  n_securities=30)``, run to its end.
* ``stylized-facts`` (design 6): the battery on the validation report's
  seed-0 worlds (``synthetic.validation_report.validation_worlds``).
* ``liquidity-eras`` (design 27): twelve runs, seeds 0 to 3 from 4 March 1935,
  1985 and 2008, 250 days and 30 names each.

``--check`` recomputes the tables and compares them with the documents without
writing anything, and exits 1 when one is stale. It draws nothing: a PNG's
bytes move with matplotlib's version, so the test suite
(``tests/test_figures_are_current.py``) checks the tables, that every figure a
document links exists and that no figure carries a text chunk, not the image
bytes.

The guide ``FME_EXPLAINED.md`` shows three more figures in ``docs/figures/``,
diagrams that draw.io exports from the pages of ``FME_EXPLAINED.drawio``; this
script does not draw them. ``DIAGRAMS`` records each one's page and the SHA-256
of that page's XML at its export, so an edited page shows as stale (in
``--check`` and in the test) until it is exported again and its digest recorded.
``docs/README.md`` gives the export command.

Every number is computed once per invocation and shared by a chart and its
table, so a table cannot describe a different run from its chart. A run takes
about a minute, most of it the intraday world (about 40 s) and the twelve runs
(about 14 s).

Usage (from the folder that contains ``frontier_market/``)
--------------------------------------------------------
    python frontier_market/docs/build_figures.py
    python frontier_market/docs/build_figures.py --check
"""

from __future__ import annotations

import argparse
import hashlib
import html
import importlib
import math
import re
import sys
import textwrap
from datetime import date
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

DOCS_DIR = Path(__file__).resolve().parent
PKG_DIR = DOCS_DIR.parent                      # .../frontier_market
REPO_DIR = PKG_DIR.parent                      # the folder that holds frontier_market/

# The import name follows the folder layout, as in build_reference.py: inside a
# development tree frontier_market/ sits in a parent package; in a release it is
# the top-level package.
if (REPO_DIR / "__init__.py").is_file():
    PKG_NAME = f"{REPO_DIR.name}.{PKG_DIR.name}"
    ROOT_DIR = REPO_DIR.parent
else:
    PKG_NAME = PKG_DIR.name
    ROOT_DIR = REPO_DIR

FIGURES_DIR = DOCS_DIR / "figures"
SOURCES_MD = DOCS_DIR / "INSTITUTIONAL_DESIGN_SOURCES.md"
DESIGN_MD = DOCS_DIR / "MARKET_DESIGN.md"

BEGIN = "<!-- BEGIN GENERATED: {} -->"
END = "<!-- END GENERATED: {} -->"

#: The range the rules and the cost of a trade are drawn over.
FIRST_DAY, LAST_DAY = date(1954, 1, 1), date(2025, 12, 31)
#: The trade priced through the eras: the top of the statutory schedule's first
#: band from 19 July 2002.
TRADE_VALUE = 100_000.0
#: The runs of the liquidity table: three start dates, four seeds each.
ERA_STARTS = (date(1935, 3, 4), date(1985, 3, 4), date(2008, 3, 4))
ERA_SEEDS = (0, 1, 2, 3)


# --------------------------------------------------------------------------
# The package, from this tree
# --------------------------------------------------------------------------


def _module(name: str):
    """``frontier_market.<name>`` from this tree, never from another copy.

    The import root goes first on ``sys.path``; the package's resolved folder
    is then checked, since an installed copy's meta-path finder can still win.
    """
    if str(ROOT_DIR) not in sys.path:
        sys.path.insert(0, str(ROOT_DIR))
    package = importlib.import_module(PKG_NAME)
    resolved = Path(package.__file__).resolve().parent
    if resolved != PKG_DIR:
        raise SystemExit(
            f"REFUSING TO BUILD: `{PKG_NAME}` imports from {resolved}, but this "
            f"script lives in {PKG_DIR}. Remove the other copy or run from a "
            "clean environment.")
    return importlib.import_module(f"{PKG_NAME}.{name}")


# --------------------------------------------------------------------------
# Formatting
# --------------------------------------------------------------------------


def long_date(day: date) -> str:
    """``1 January 1954``: the documents' date style."""
    return f"{day.day} {day:%B} {day.year}"


def number(value: float, places: int) -> str:
    """``value`` to ``places`` decimals with trailing zeros dropped (2.1200 -> 2.12)."""
    if places == 0:
        return f"{value:,.0f}"
    text = f"{value:,.{places}f}".rstrip("0").rstrip(".")
    return "0" if text == "-0" else text


def fixed(value: float, places: int = 2) -> str:
    """``value`` to exactly ``places`` decimals, so a column aligns; never -0.00."""
    text = f"{value:,.{places}f}"
    return text[1:] if text.startswith("-") and not text.strip("-0.,") else text


def prose(text: str) -> str:
    """A generated sentence, wrapped as the documents wrap theirs (95 columns)."""
    return textwrap.fill(text, width=95, break_long_words=False, break_on_hyphens=False)


def share(fraction: float) -> str:
    """A fraction as a percentage, two significant figures below 10 %."""
    pct = fraction * 100.0
    return f"{pct:.0f} %" if pct >= 10.0 else f"{pct:.1f} %"


def table(header: Sequence[str], align: str, rows: Sequence[Sequence[Any]]) -> str:
    """A Markdown pipe table; ``align`` holds one letter per column, l or r."""
    if any(len(row) != len(header) for row in rows) or len(align) != len(header):
        raise ValueError("every row and the alignment need one entry per column")
    rule = {"l": ":---", "r": "---:"}

    def cells(values):
        return "| " + " | ".join(str(v).replace("|", "\\|") for v in values) + " |"

    return "\n".join([cells(header), cells(rule[a] for a in align)]
                     + [cells(row) for row in rows])


# --------------------------------------------------------------------------
# The five tables
# --------------------------------------------------------------------------

#: How the tables name what ``viz.plot_rules`` draws.
RULE_NAMES = {
    "price_limit": "Daily price limit, normal board",
    "settlement": "Settlement cycle",
    "board_lot": "Board lot",
    "dividend_tax": "Dividend withholding tax",
    "session_hours": "Trading session",
}
MECHANISM_NAMES = {
    "OTC_DEALER": "dealer market",
    "CALL_OVER": "call-over",
    "CONTINUOUS_LOB": "continuous order book",
}
FACT_NAMES = {
    "absence_of_linear_autocorrelation": "No autocorrelation of returns",
    "volatility_clustering": "Volatility clustering",
    "leverage_effect": "Leverage effect",
    "intraday_fat_tails": "Fat tails, intraday",
    "intraday_volatility_clustering": "Volatility clustering, intraday",
    "aggregational_gaussianity": "Aggregational Gaussianity",
    "intraday_volume_ushape": "U-shaped intraday volume",
}


def _clock(hours: float) -> str:
    return f"{int(hours):02d}:{round(hours % 1 * 60):02d}"


def _rule_value(name: str, value: Any) -> str:
    if name == "price_limit":
        return f"{number(value, 2)} %"
    if name == "settlement":
        return f"T+{value}"
    if name == "board_lot":
        return f"{value:,} share" + ("" if value == 1 else "s")
    if name == "dividend_tax":
        return f"{number(value[0], 2)} % residents, {number(value[1], 2)} % non-residents"
    if name == "session_hours":
        return f"{_clock(value[0])} to {_clock(value[1])}"
    raise ValueError(f"no table format for the rule {name!r}")


def rules_table(steps: Dict[str, List[Tuple[date, Any]]],
                mechanisms: List[Tuple[date, Any]]) -> str:
    """Each rule's value on the first day and at each change: date, rule, value."""
    rows = [(day, 0, "Matching mechanism", MECHANISM_NAMES[mode.name])
            for day, mode in mechanisms]
    for order, (name, changes) in enumerate(steps.items(), start=1):
        rows += [(day, order, RULE_NAMES[name], _rule_value(name, value))
                 for day, value in changes]
    rows.sort(key=lambda row: (row[0], row[1]))
    return table(("From", "Rule", "Value"), "lll",
                 [(long_date(day), rule, value) for day, _, rule, value in rows])


def cost_table(steps: List[Tuple[date, Dict[str, Tuple[float, ...]]]]) -> str:
    """Each group's cost on the first day and at each change, then the totals.

    Percentages of the trade to two decimals. A cell with two values gives a
    buy's cost, then a sell's. Totals are ``math.fsum``, correctly rounded, so
    they do not move with the Python version's float summation.
    """
    groups = _module("viz.plots").COST_GROUPS
    header = (["From"] + [label[0].upper() + label[1:] for _, label in groups]
              + ["Buy", "Sell"])
    rows = []
    for day, cost in steps:
        buy, sell = cost["buy"], cost["sell"]
        cells = []
        for b, s in zip(buy, sell):
            b_text, s_text = fixed(b), fixed(s)
            cells.append(b_text if b_text == s_text else f"{b_text} / {s_text}")
        rows.append([long_date(day)] + cells
                    + [fixed(math.fsum(buy)), fixed(math.fsum(sell))])
    return table(header, "l" + "r" * (len(groups) + 2), rows)


def health_table(scenario, result) -> str:
    """Each seat's trading cost and return, in the chart's order, then the tenths.

    Cost is the report's ``cost_share`` (fees and slippage over starting
    capital); return is final equity over the same starting capital, the
    archetype's default capital.
    """
    health = result.health
    seats = {p.participant_id: p for p in scenario.participants}
    rows = []
    for pid, cost in sorted(health.cost_share.items(), key=lambda kv: (-kv[1], kv[0])):
        capital = float(seats[pid].archetype.default_capital())
        gain = (result.final_equity[pid] - capital) / capital
        rows.append((f"`{pid}`", fixed(cost * 100.0), fixed(gain * 100.0)))
    tenths = ", ".join(f"{n:,}" for n in health.trades_by_decile)
    return (table(("Seat", "Trading cost, % of starting capital", "Return, %"), "lrr", rows)
            + "\n\n" + prose(f"Trades in each tenth of the run, first to last: {tenths}."))


def facts_table(daily_world, intraday_world) -> str:
    """The battery's seven facts on the intraday world, then the daily kurtosis."""
    facts = _module("synthetic.stylized_facts")
    report = facts.validate_stylized_facts(intraday_world)
    rows = [(FACT_NAMES[f.name], f.frequency, f"{f.measured:.3g}", f.condition,
             "pass" if f.passed else "fail") for f in report.facts]
    kurtosis = facts.daily_excess_kurtosis(daily_world)
    return (table(("Fact", "Frequency", "Measured", "Condition", "Result"), "llrll", rows)
            + "\n\n" + prose(f"The daily-only world's daily excess kurtosis: {kurtosis:.2f}."))


def liquidity_table(runs: Sequence[Tuple[date, int, Any, Any]]) -> str:
    """Orders and fills summed over each start date's four runs.

    The sentence after the table counts the orders of the seats that the 2008
    runs have and the earlier runs do not: two fund managers and two
    proprietary desks a run. It raises if the rosters change, since its words
    would then be wrong.
    """
    profile = _module("core.regulatory.era_profile").get_era_profile
    rows, kinds = [], {}
    for start in ERA_STARTS:
        group = [(sc, res) for s, _, sc, res in runs if s == start]
        seats = {len(sc.participants) for sc, _ in group}
        if len(seats) != 1:
            raise ValueError(f"the runs from {start} seat {sorted(seats)} participants")
        orders = sum(res.health.total_orders for _, res in group)
        fills = sum(res.health.total_fills for _, res in group)
        kinds[start] = {p.archetype.name for sc, _ in group for p in sc.participants}
        rows.append((str(start.year), MECHANISM_NAMES[profile(start).matching_mode.name],
                     seats.pop(), f"{orders:,}", f"{fills:,}", share(fills / orders)))
    last = ERA_STARTS[-1]
    added = kinds[last] - set().union(*(kinds[s] for s in ERA_STARTS[:-1]))
    late = [(sc, res) for s, _, sc, res in runs if s == last]
    counts = {(kind, sum(p.archetype.name == kind for p in sc.participants))
              for sc, _ in late for kind in added}
    if counts != {("fund_manager", 2), ("proprietary_trader", 2)}:
        raise ValueError(f"the sentence on the added seats no longer fits: {sorted(counts)}")
    added_orders = sum(
        sc.simulation.market_health.orders_by_participant.get(p.participant_id, 0)
        for sc, _ in late for p in sc.participants if p.archetype.name in added)
    total = sum(res.health.total_orders for _, res in late)
    return (table(("Runs from", "Mechanism", "Seats", "Orders", "Fills", "Filled"),
                  "llrrrr", rows)
            + "\n\n" + prose(
                f"In the runs from {last.year}, the two fund managers and two proprietary "
                f"desks, seats the earlier runs do not have, send {added_orders:,} of the "
                f"{total:,} orders."))


# --------------------------------------------------------------------------
# Inputs, tables and figures
# --------------------------------------------------------------------------

#: Region name -> (document, table function).
REGIONS: Dict[str, Tuple[Path, Callable[..., str]]] = {
    "rules": (SOURCES_MD, rules_table),
    "trading-cost": (SOURCES_MD, cost_table),
    "market-health": (DESIGN_MD, health_table),
    "stylized-facts": (DESIGN_MD, facts_table),
    "liquidity-eras": (DESIGN_MD, liquidity_table),
}


def inputs(worlds: Optional[Tuple[Any, Any]] = None) -> Dict[str, tuple]:
    """Region name -> the arguments of its table function.

    ``worlds`` is the validation report's seed-0 ``(daily, intraday)`` pair;
    it is built when not given (about 40 s). The test suite passes the pair it
    shares with the stylized-fact tests.
    """
    viz = _module("viz")
    build_scenario = _module("simulation.scenario").build_scenario
    if worlds is None:
        worlds = _module("synthetic.validation_report").validation_worlds(0)
    health = build_scenario(seed=0, n_days=250, n_securities=30)
    runs = []
    for start in ERA_STARTS:
        for seed in ERA_SEEDS:
            sc = build_scenario(seed=seed, n_days=250, n_securities=30, start_date=start)
            runs.append((start, seed, sc, sc.simulation.run()))
    return {
        "rules": viz.rule_steps(FIRST_DAY, LAST_DAY),
        "trading-cost": (viz.cost_steps(FIRST_DAY, LAST_DAY, TRADE_VALUE),),
        "market-health": (health, health.simulation.run()),
        "stylized-facts": tuple(worlds),
        "liquidity-eras": (runs,),
    }


def tables(args: Dict[str, tuple]) -> Dict[str, str]:
    """Region name -> its generated text, from :func:`inputs`."""
    return {name: fn(*args[name]) for name, (_, fn) in REGIONS.items()}


#: File in docs/figures/ -> how it is drawn from the inputs.
FIGURES: Dict[str, Callable[[Dict[str, tuple]], Any]] = {
    "rules.png": lambda a: _module("viz").plot_rules(FIRST_DAY, LAST_DAY),
    "trading-cost.png": lambda a: _module("viz").plot_trading_cost(
        FIRST_DAY, LAST_DAY, TRADE_VALUE),
    "market-health.png": lambda a: _module("viz").plot_market_health(a["market-health"][1]),
    "stylized-facts.png": lambda a: _module("viz").plot_stylized_facts(
        a["stylized-facts"][1], daily_world=a["stylized-facts"][0]),
}


#: The guide's diagrams, which draw.io exports rather than this script draws:
#: file in docs/figures/ -> (page of DIAGRAM_SOURCE, SHA-256 of that page's
#: ``<diagram>`` element at the export). After editing a page, export it again
#: (docs/README.md) and record the digest that ``diagram_digest`` returns.
DIAGRAM_SOURCE = DOCS_DIR / "FME_EXPLAINED.drawio"
DIAGRAMS: Dict[str, Tuple[str, str]] = {
    "fme-through-time.png": (
        "FME through time",
        "2be1292acc607fab052bc9f2a53a7a8a0950066b7929cffc79d8dcee6e4adb2c"),
    "life-of-a-trade.png": (
        "The life of a trade",
        "bf19dc9fdd6563618a022806f9b7d363f25a15ae1dcb79d104243de56c599f3b"),
    "simulation-run.png": (
        "A simulation run",
        "b667375fa82ea3e6800d61ce4214fadd893fd8c33b221f7c8034d9c02e712979"),
}


def diagram_digest(page: str) -> str:
    """SHA-256 of page ``page``'s ``<diagram>`` element, as written in the file.

    The element's own text is hashed, from ``<diagram`` to ``</diagram>``, so
    any edit to the page changes the digest and nothing outside it does.
    """
    text = DIAGRAM_SOURCE.read_text(encoding="utf-8")
    name = re.escape(html.escape(page, quote=True))
    found = re.findall(rf'<diagram\b[^>]*\bname="{name}"[^>]*>.*?</diagram>', text, re.S)
    if len(found) != 1:
        raise SystemExit(f"REFUSING TO BUILD: {DIAGRAM_SOURCE.name} needs one page named {page!r}")
    return hashlib.sha256(found[0].encode("utf-8")).hexdigest()


def stale_diagrams() -> List[str]:
    """The diagram files whose page changed since the digest was recorded."""
    return [f"{file_name} (page {page!r})" for file_name, (page, digest) in DIAGRAMS.items()
            if diagram_digest(page) != digest]


def region(md: str, name: str) -> str:
    """The text between region ``name``'s markers, stripped."""
    begin, end = BEGIN.format(name), END.format(name)
    if md.count(begin) != 1 or md.count(end) != 1:
        raise SystemExit(f"REFUSING TO BUILD: region {name!r} needs one begin and one end marker")
    return md.split(begin, 1)[1].split(end, 1)[0].strip()


def splice(md: str, texts: Dict[str, str]) -> str:
    """Replace each named region in place; leave all other prose alone."""
    for name, text in texts.items():
        region(md, name)                       # refuses a missing or doubled region
        begin, end = BEGIN.format(name), END.format(name)
        pre, rest = md.split(begin, 1)
        _, post = rest.split(end, 1)
        md = f"{pre}{begin}\n\n{text.rstrip()}\n\n{end}{post}"
    return md


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true",
                        help="write nothing; exit 1 if a table is stale")
    args = parser.parse_args(argv)

    args_by_region = inputs()
    texts = tables(args_by_region)
    stale = []
    for doc in (SOURCES_MD, DESIGN_MD):
        old = doc.read_text(encoding="utf-8")
        new = splice(old, {n: t for n, t in texts.items() if REGIONS[n][0] == doc})
        if new == old:
            continue
        if args.check:
            stale.append(doc.name)
        else:
            doc.write_text(new, encoding="utf-8")
            print(f"wrote {doc.name}", flush=True)
    if args.check:
        stale += stale_diagrams()
        if stale:
            print("STALE: " + ", ".join(stale))
            return 1
        print("current")
        return 0

    viz = _module("viz")
    FIGURES_DIR.mkdir(exist_ok=True)
    for file_name, draw in FIGURES.items():
        path = viz.save_figure(draw(args_by_region), FIGURES_DIR / file_name)
        print(f"wrote figures/{file_name} ({path.stat().st_size:,} bytes)", flush=True)
    diagrams = stale_diagrams()
    if diagrams:
        print("STALE: " + ", ".join(diagrams) + ". Export each page again with draw.io "
              "(docs/README.md) and record its digest in DIAGRAMS.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
