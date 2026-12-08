"""``docs/FME_EXPLAINED.md`` and its diagrams state what the code does.

The guide is for readers who do not write code. Its dates and numbers (when the
rules change, the settlement cycles, the buy-in's time and price, the kinds of
participant, a default run) are computed here from the code, and the guide and
the labels of its diagrams (``docs/FME_EXPLAINED.drawio``) must contain exactly
these:

* every date or number in them is an expected one, so an unchecked figure
  cannot be added (an axis year on the timeline page is the one exception: a
  multiple of 5 between the first and the last expected year);
* every expected one is in the guide, and each page carries its own, so a
  change to the code that moves a date fails here until the text and the
  pages say the new one.

It also checks the sentences that a date alone cannot pin (who may trade from
when, the kinds in a default run, the earliest year a run can use), that the
sentence naming the market the rules follow points to the sources document,
and that the diagram file has its three pages. The layout checks shared with the architecture diagram (each page
names the version; no two boxes partly overlap) are in the release root's
``tests/test_architecture_diagram_is_current.py``; that the PNG files are the
pages' current exports is checked by ``tests/test_figures_are_current.py``.

Algorithm: the text is reduced to plain words (a label's HTML tags dropped and
its entities decoded, all whitespace collapsed, so a date wrapped across two
lines is one date), then tokenized with one regular expression whose
alternatives are tried longest first: a full date, a settlement cycle (T+3), a
time, a percentage, a version, then a bare number. Each token is compared as a
string with the set computed from the code.
"""

from __future__ import annotations

import datetime as dt
import html
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

DOCS_DIR = Path(__file__).resolve().parents[1] / "docs"
GUIDE = DOCS_DIR / "FME_EXPLAINED.md"
DIAGRAMS = DOCS_DIR / "FME_EXPLAINED.drawio"
PAGES = ("FME through time", "The life of a trade", "A simulation run")

#: The default run's kinds of participant, as the guide names them.
PLAIN_NAMES = {
    "retail": "retail investors",
    "hnwi": "wealthy individuals",
    "institutional": "institutions",
    "fund_manager": "fund managers",
    "proprietary_trader": "proprietary traders",
}

_MONTHS = ("January|February|March|April|May|June|July|August|September|October"
           "|November|December")
TOKEN = re.compile(
    rf"\b\d{{1,2}} (?:{_MONTHS}) \d{{4}}\b"   # a full date
    r"|\bT\+\d+\b"                            # a settlement cycle
    r"|\b\d{1,2}:\d{2}\b"                     # a time of day
    r"|\b\d+(?:\.\d+)? ?%"                    # a percentage
    r"|\b\d+(?:\.\d+){2,}\b"                  # a version
    r"|\b\d+(?:[.,]\d+)?\b"                   # a number or a year
)


def long_date(day: dt.date) -> str:
    return f"{day.day} {day:%B} {day.year}"


def year_of_first_day(day: dt.date) -> str:
    """A date the guide writes as its year: it must be the year's first day."""
    assert (day.month, day.day) == (1, 1), f"{day} is not a 1 January, so a bare year misdates it"
    return str(day.year)


def plain(text: str) -> str:
    """Tags dropped, entities decoded, whitespace collapsed."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text)).split())


def tokens(text: str) -> set:
    return {m.group(0) for m in TOKEN.finditer(plain(text))}


def guide_text() -> str:
    return GUIDE.read_text(encoding="utf-8")


def page_labels() -> dict:
    """{page name: {cell id: plain label}} for each page of the diagram file.

    A step number that opens a label ("3. The price") is dropped: it orders the
    boxes and states nothing.
    """
    pages = {}
    for page in ET.parse(DIAGRAMS).getroot().iter("diagram"):
        pages[page.get("name")] = {
            cell.get("id"): re.sub(r"^\d+\. ", "", plain(cell.get("value") or ""))
            for cell in page.iter("mxCell") if cell.get("value")
        }
    return pages


def _era(predicate):
    from frontier_market.core.regulatory.era_profile import ERA_PROFILES

    return [p for p in ERA_PROFILES if predicate(p)]


@pytest.fixture(scope="module")
def facts() -> dict:
    """Name -> the token the guide writes for it, each computed from the code."""
    from frontier_market import __version__
    from frontier_market.core.regulatory import era_profile as ep
    from frontier_market.core.settlement.buyin import (
        BUYIN_TRIGGER_TIME, BuyInProcessor)
    from frontier_market.core.slb.market import SHORT_SELLING_EFFECTIVE_DATE
    from frontier_market.frictions.fees import fee_schedule_dates
    from frontier_market.participants.registry import ParticipantRegistry

    eras = ep.ERA_PROFILES
    dealer = _era(lambda p: p.matching_mode == ep.MatchingMode.OTC_DEALER)
    calls = _era(lambda p: p.matching_mode == ep.MatchingMode.CALL_OVER)
    regulated = _era(lambda p: p.has_statutory_regulator)
    buybacks = _era(lambda p: p.buybacks_permitted)
    # The board lot: one share before the exchange, one lot size from the first
    # call-over era to the last change, one share from that change on.
    first_lot, lot, last = eras[0].min_board_lot, calls[0].min_board_lot, eras[-1]
    lot_eras = [p for p in eras if p.start and calls[0].start <= p.start < last.start]
    assert {p.min_board_lot for p in lot_eras} == {lot} and last.min_board_lot == first_lot
    # The settlement cycle: one before the exchange, then dated changes, the
    # first of them on the call-over's first day (the guide writes it as a year).
    schedule = ep.SETTLEMENT_CYCLE_SCHEDULE
    assert schedule[0][0] is None and schedule[1][0] == calls[0].start
    premium = BuyInProcessor().buyin_premium_pct * 100
    facts = {
        "first fee year": year_of_first_day(fee_schedule_dates()[0]),
        "dealer market to": str(dealer[-1].end.year),
        "call-over from": year_of_first_day(calls[0].start),
        "continuous trading from": long_date(ep.CONTINUOUS_TRADING_FROM),
        "regulator from": long_date(regulated[0].start),
        "foreign investors from": long_date(ep.FOREIGN_INVESTORS_FROM),
        "depository from": long_date(ep.DEMATERIALIZED_FROM),
        "short selling from": long_date(SHORT_SELLING_EFFECTIVE_DATE),
        "buybacks from": long_date(buybacks[0].start),
        "one-share lot from": long_date(last.start),
        "last change year": str(last.start.year),
        "lot size to": long_date(lot_eras[-1].end),
        "lot size": str(lot),
        "one share": str(first_lot),
        "cycle before the exchange": f"T+{schedule[0][1]}",
        "current cycle": f"T+{schedule[-1][1]}",
        "current cycle from": long_date(schedule[-1][0]),
        "current cycle in days": str(schedule[-1][1]),
        "buy-in time": BUYIN_TRIGGER_TIME.strftime("%H:%M"),
        "buy-in premium": f"{premium:g} %",
        "kinds of participant": str(len(ParticipantRegistry().list_archetypes())),
        "version": __version__,
    }
    for i, (day, days) in enumerate(schedule[1:], 1):
        facts[f"cycle {i}"] = f"T+{days}"
        if i > 1:
            facts[f"cycle {i} from"] = long_date(day)
    return facts


@pytest.fixture(scope="module")
def default_run() -> dict:
    """What a default ``build_scenario()`` seats and runs (it builds in about 1 s)."""
    from collections import Counter

    from frontier_market.simulation.scenario import build_scenario

    scenario = build_scenario()
    kinds = Counter(p.archetype.name for p in scenario.participants)
    return {
        "start": long_date(scenario.tape.dates[0]),
        "days": str(len(scenario.tape.dates)),
        "kinds": kinds,
    }


def expected(facts, default_run) -> set:
    seats = set(default_run["kinds"].values())
    assert len(seats) == 1, f"a default run seats unequal numbers per kind: {default_run['kinds']}"
    return set(facts.values()) | {
        default_run["start"], default_run["days"],
        str(len(default_run["kinds"])), str(seats.pop()),
    }


def test_the_diagram_file_has_the_three_pages():
    assert tuple(page_labels()) == PAGES


def test_every_date_and_number_is_computed_from_the_code(facts, default_run):
    want = expected(facts, default_run)
    axis_years = {str(y) for y in range(int(facts["first fee year"]),
                                        int(facts["last change year"]) + 1) if y % 5 == 0}
    stray = {"guide": sorted(tokens(guide_text()) - want)}
    for page, labels in page_labels().items():
        allowed = want | (axis_years if page == PAGES[0] else set())
        stray[page] = sorted(set().union(*(tokens(t) for t in labels.values())) - allowed)
    assert not any(stray.values()), (
        "dates or numbers the code does not give, by place: "
        + "; ".join(f"{k}: {v}" for k, v in stray.items() if v))


def test_the_guide_states_every_fact(facts, default_run):
    missing = sorted(expected(facts, default_run) - {facts["version"]} - tokens(guide_text()))
    assert not missing, f"facts the guide does not state: {missing}"


def test_each_page_states_its_facts(facts, default_run):
    f = facts
    cycle_tokens = {v for k, v in f.items() if k.startswith(("cycle", "current cycle"))}
    per_page = {
        PAGES[0]: {f["first fee year"], f["dealer market to"], f["call-over from"],
                   f["continuous trading from"], f["regulator from"],
                   f["foreign investors from"], f["depository from"], f["current cycle"],
                   f["current cycle from"], f["short selling from"], f["buybacks from"],
                   f["one-share lot from"], f["lot size"], f["one share"],
                   f["last change year"]},
        PAGES[1]: cycle_tokens - {f["current cycle in days"]} | {
            f["call-over from"], f["continuous trading from"], f["depository from"],
            f["buy-in time"], f["buy-in premium"]},
        PAGES[2]: {f["kinds of participant"], str(len(default_run["kinds"])),
                   str(next(iter(default_run["kinds"].values())))},
    }
    labels = page_labels()
    missing = {}
    for page, want in per_page.items():
        have = set().union(*(tokens(t) for t in labels[page].values()))
        missing[page] = sorted(want - have)
        has_version = any(f"version {f['version']}" in t for t in labels[page].values())
        if not has_version:
            missing[page].append(f"version {f['version']}")
    assert not any(missing.values()), f"facts missing from a page: {missing}"


def test_who_may_trade_from_when():
    """The guide's examples: each kind is refused the day before its date, seated on it."""
    from frontier_market.core.regulatory import era_profile as ep
    from frontier_market.participants.registry import ParticipantRegistry

    registry = ParticipantRegistry()
    regulator = _era(lambda p: p.has_statutory_regulator)[0].start
    examples = {
        "fund_manager": regulator,
        "foreign_investor": ep.FOREIGN_INVESTORS_FROM,
        "proprietary_trader": ep.CONTINUOUS_TRADING_FROM,
    }
    text = plain(guide_text())
    for kind, day in examples.items():
        before = day - dt.timedelta(days=1)
        assert kind not in registry.eligible_archetypes(ep.get_era_profile(before), on=before)
        assert kind in registry.eligible_archetypes(ep.get_era_profile(day), on=day)
    sentence = ("for example, fund managers from {}, foreign investors from {}, and "
                "proprietary traders from {}".format(*(long_date(d) for d in examples.values())))
    assert sentence in text


def test_a_default_run_seats_the_kinds_the_guide_names(default_run):
    assert set(default_run["kinds"]) == set(PLAIN_NAMES)
    names = list(PLAIN_NAMES.values())
    listing = ", ".join(names[:-1]) + " and " + names[-1]
    assert listing in plain(guide_text())
    run_page = " ".join(page_labels()[PAGES[2]].values())
    assert listing in run_page


def test_the_first_year_is_the_first_a_run_can_use(facts):
    from frontier_market.frictions.fees import FeeEngine

    first = dt.date(int(facts["first fee year"]), 1, 1)
    FeeEngine(on=first).equity_trade_cost(100_000.0, "buy", quantity=1_000)
    with pytest.raises(ValueError, match="No effective fee rule"):
        FeeEngine(on=first - dt.timedelta(days=1)).equity_trade_cost(
            100_000.0, "buy", quantity=1_000)
    assert f"from {facts['first fee year']}, the earliest year a run can use" in plain(guide_text())


def test_the_market_the_rules_follow_points_to_the_sources_document():
    """The one sentence that names the market sends the reader to the sources.

    The market's name is not spelled here: the release scan allows it in the
    guide once, in this sentence, and nowhere else in the package.
    """
    sentence = re.compile(
        r"FME's rules, and the dates on which they change, follow [A-Z][a-z]+'s stock "
        r"market; the sources document, `INSTITUTIONAL_DESIGN_SOURCES\.md`, gives the "
        r"source of each rule")
    assert len(sentence.findall(plain(guide_text()))) == 1
    assert (DOCS_DIR / "INSTITUTIONAL_DESIGN_SOURCES.md").is_file()
