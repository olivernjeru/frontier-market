"""
FME Era Profile Registry
========================

Single source-of-truth data table describing every regulatory era of the
Frontier Market Exchange (FME). Each era is one immutable :class:`EraProfile`
record; the flat :class:`~frontier_market.core.regulatory.timeline.Timeline`
enum delegates all of its per-era ``@property`` lookups to the active profile.

Why a registry
--------------
One ordered list of ``EraProfile`` literals holds the whole per-era matrix, so it
reads side by side and adding an era means appending one literal. Date -> era
resolution is one linear scan over the ``(start, end)`` bounds
(:func:`get_era_profile`).

Some rules change on their own dates, inside an era: the settlement cycle, the
end of physical settlement, the admission of foreign investors and the dividend
withholding rates. They are not era fields. Each is a dated schedule below, read
by date (:func:`settlement_cycle_for_date`, :func:`settlement_is_physical_on`,
:func:`foreign_investors_allowed_on`, :func:`dividend_wht_on`), so a run that
crosses one of those dates changes the rule on the day it changed.

Data structure
--------------
- ``EraProfile`` (frozen dataclass): one record per era, keyed by ``era_id``
  (a string equal to the matching ``Timeline`` enum *value*, so this module never
  needs to import ``Timeline`` — that keeps the import one-directional:
  ``timeline.py`` imports this module, never the reverse).
- ``ERA_PROFILES``: list ordered by ``start`` (oldest first).
- ``get_era_profile(date)``: linear scan returning the active profile for a date.
- Dated schedules: tuples of ``(effective_from, value)`` ordered by date; the
  value in force on a date is the last entry whose ``effective_from`` is on or
  before it (``None`` = from the open past). One bisect-free linear scan, since
  no schedule has more than five entries.

Field consumers
---------------
The ``matching_mode``, friction multipliers and ``no_trade_probability`` fields
are consumed by the simulation loop when ``MarketSimulation(era_aware=True)``
(call-over / OTC dealer clearing, spread / impact scaling — see
``simulation/README.md``). ``has_formal_market_makers`` / ``has_statutory_regulator``
gate the participant roster (``ParticipantRegistry.eligible_archetypes``), with
foreign investors gated by date (:func:`foreign_investors_allowed_on`);
``buybacks_permitted`` gates synthetic buyback-program generation, the ``issuer``
archetype's eligibility, and the loop's buyback execution accounting;
``typical_listed_count`` sizes the synthetic universe when no size is given
(``SyntheticMarket.generate(era_aware_universe=True)``); ``regional_listings``
gives the regional era's universe its regional listings, which delist on
:data:`REGIONAL_DELISTING_DATE`. The settlement cycle drives both the loop's and
the order-book Simulator's settlement timing, and physical settlement adds a
certificate-handling cost in ``frictions/fees.py``. Commission, stamp duty and
VAT on brokerage are not era fields: fees take them from the dated fee schedule
(``config/market_data/fees.yaml``, read by ``frictions/fees.py``), and board
routing takes the block-trade thresholds from ``board_lots.py``.

Methodology note: the era boundaries follow the dated history of the market
FME's rulebook is drawn from.
Its stages -- informal dealing, voluntary broker association, regional then
domestic-only market, statutory regulator, floor trading, automation, central
depository, modern electronic order book -- recur in frontier-exchange
development. The regional -> domestic-only split anchors the change in
listable universe; the introduction of automated trading anchors the
call-over -> continuous-LOB matching split. FME is fictional: its names,
securities and participants are invented. The sources document
(``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 1) gives the source of every
era field, boundary and dated rule.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, date
from enum import Enum
from typing import List, Optional, Tuple, TypeVar, Union


class MatchingMode(Enum):
    """How trades clear in an era.

    - ``OTC_DEALER``: bilateral dealer market with counterparty search and
      bargaining (the pre-exchange era).
    - ``CALL_OVER``: periodic single-price batch auction, securities called
      sequentially (the call-over and floor decades, to 10 September 2006).
    - ``CONTINUOUS_LOB``: continuous limit-order-book matching (automated
      trading, from 11 September 2006).
    """

    OTC_DEALER = "otc_dealer"
    CALL_OVER = "call_over"
    CONTINUOUS_LOB = "continuous_lob"


@dataclass(frozen=True)
class EraProfile:
    """Immutable parameter record for one FME regulatory era.

    ``era_id`` equals the corresponding ``Timeline`` enum value. ``start``/``end``
    are inclusive calendar bounds; ``None`` means open-ended (deep past / present).
    """

    era_id: str
    label: str
    start: Optional[date]
    end: Optional[date]

    # --- microstructure ---
    matching_mode: MatchingMode

    # --- board / lot rules ---
    min_board_lot: int
    has_odd_lots_board: bool
    has_block_trade_board: bool

    # --- market makers ---
    has_formal_market_makers: bool

    # --- institutions / access ---
    has_statutory_regulator: bool
    regional_listings: bool

    # --- synthetic generation ---
    #: The era's mean listed count: company-years over years for the source
    #: period of the era's listing rates (sources document, section 7.3). The
    #: default universe size of a world built for the era.
    typical_listed_count: int

    description: str

    # --- era-relative friction multipliers (modern/no-op defaults; consumed by
    #     the simulation loop when MarketSimulation(era_aware=True)) ---
    spread_multiplier: float = 1.0       # widens bid-ask vs modern baseline
    impact_multiplier: float = 1.0       # scales market impact vs modern baseline
    no_trade_probability: float = 0.0    # chance an order does not fill (illiquidity)
    # Lifecycle rates, per listed company per year: new listings (initial
    # public offers and listings by introduction) and delistings, measured on
    # the source market's published counts (sources document, "Listing and
    # delisting rates"). ``LifecycleConfig.era_default`` turns them into a
    # run's probabilities when ``SyntheticMarket.generate(dynamic_universe=True)``
    # gets no ``lifecycle_config``.
    listing_rate: float = 0.0
    delisting_rate: float = 0.0
    # Share buybacks: permitted from the date of the regulator's buyback
    # guidelines, which the listing regulations later codified (sources
    # document, section 6.1).
    # Gates synthetic program generation, ``issuer`` archetype eligibility, and
    # a hard guard in the loop's buyback execution accounting.
    buybacks_permitted: bool = False
    # The normal board's daily price limit, a fraction of the previous
    # session's average price (Rule 5.10.1: 10 %). On the trading floor a
    # quotation moved at most 15 % from the opening bid or offer in a day
    # (sources document, section 2.1); FME applies 15 % in every call-over era,
    # back to 1954 (simplified before November 1991). The recovery board keeps
    # 5 % in every era.
    normal_board_limit_pct: float = 0.10


# ---------------------------------------------------------------------------
# The era registry. Ordered oldest -> newest. Ten eras from the open past to the
# present.
#
# Friction multipliers (spread/impact/no-trade) worsen going back in time. The
# loop applies them when ``MarketSimulation(era_aware=True)``: the multipliers to
# continuous-era fills, and before 1954 the spread multiplier and the no-trade
# probability to the dealer; a call reads none. The generator applies them to a
# world with ``era_aware_dynamics=True``. They are stylized.
#
# No era sets a foreign ownership cap: FME enforces none (sources document,
# section 2.7).
#
# ``label`` and ``description`` are runtime data strings, and they ship. They
# describe institutional stages only, since FME is not a model of any named
# venue: no real statute names, no real proper nouns, no real-world dated
# events. The structural fields and dates are load-bearing -- changing one
# moves a frozen fingerprint. Prose is free; data is not.
# ---------------------------------------------------------------------------

ERA_PROFILES: List[EraProfile] = [
    EraProfile(
        era_id="pre_1954",
        label="Pre-1954: OTC gentleman's agreement",
        start=None,
        end=date(1953, 12, 31),
        matching_mode=MatchingMode.OTC_DEALER,
        min_board_lot=1,
        has_odd_lots_board=False,
        has_block_trade_board=False,
        has_formal_market_makers=False,
        has_statutory_regulator=False,
        regional_listings=False,
        # Stylized: no formal list existed to count.
        typical_listed_count=3,
        description=(
            "Pre-1954: informal over-the-counter dealing in a pre-exchange "
            "frontier economy; no formal exchange, no statutory rules; fixed "
            "standard commissions, physical certificate delivery, bilateral "
            "dealer negotiation."
        ),
        spread_multiplier=4.0,
        impact_multiplier=3.0,
        no_trade_probability=0.60,
        # Lifecycle: No formal list to join or leave before the exchange existed.
        listing_rate=0.0,
        delisting_rate=0.0,
    ),
    EraProfile(
        era_id="1954_1974",
        label="1954-1974: Regional multi-territory call-over",
        start=date(1954, 1, 1),
        end=date(1974, 12, 31),
        matching_mode=MatchingMode.CALL_OVER,
        min_board_lot=100,
        has_odd_lots_board=True,
        has_block_trade_board=False,
        has_formal_market_makers=False,
        has_statutory_regulator=False,
        regional_listings=True,
        # 1954-1979: 1,503 company-years over 26 years.
        typical_listed_count=58,
        description=(
            "1954-1974: the exchange constituted as a voluntary association of "
            "stockbrokers; a regional market listing companies of neighboring "
            "territories; call-over; no statutory regulator."
        ),
        spread_multiplier=3.0,
        impact_multiplier=2.5,
        no_trade_probability=0.40,
        # Lifecycle: 1954-1979: 39 new listings and 24 delistings over 1,503
        # company-years. The 2 delistings that followed the regional
        # break-up are left out: the regional cohort carries them.
        listing_rate=39 / 1503,
        delisting_rate=24 / 1503,
        normal_board_limit_pct=0.15,
    ),
    EraProfile(
        era_id="1975_1989",
        label="1975-1989: Domestic-only broker club (after the regional breakup)",
        start=date(1975, 1, 1),
        end=date(1989, 12, 14),
        matching_mode=MatchingMode.CALL_OVER,
        min_board_lot=100,
        has_odd_lots_board=True,
        has_block_trade_board=False,
        has_formal_market_makers=False,
        has_statutory_regulator=False,
        regional_listings=False,
        # 1980-1989: 570 company-years over 10 years.
        typical_listed_count=57,
        description=(
            "1975-1989: domestic-only after the regional bloc dissolved "
            "(neighboring-territory listings removed); exchange controls, "
            "foreign investors excluded; first state divestiture through the "
            "exchange; call-over; no statutory regulator."
        ),
        spread_multiplier=3.0,
        impact_multiplier=2.5,
        no_trade_probability=0.45,
        # Lifecycle: 1980-1989: 3 new listings over 570 company-years; 57 listed at
        # both ends, so 3 delistings.
        listing_rate=3 / 570,
        delisting_rate=3 / 570,
        normal_board_limit_pct=0.15,
    ),
    EraProfile(
        era_id="1989_2001",
        label="1989-2001: Statutory regulator established, floor open outcry",
        start=date(1989, 12, 15),
        end=date(2001, 12, 31),
        matching_mode=MatchingMode.CALL_OVER,
        min_board_lot=100,
        has_odd_lots_board=True,
        has_block_trade_board=False,
        has_formal_market_makers=False,
        has_statutory_regulator=True,
        regional_listings=False,
        # 1990-1998: 517.5 company-years over 9 years.
        typical_listed_count=58,
        description=(
            "1989-2001: a capital-markets statute creates a statutory "
            "regulator; the exchange incorporates and trades by floor-based "
            "open outcry; foreign portfolio investors are admitted and "
            "delivery against payment shortens settlement; a central "
            "depository is chartered late in the era, ahead of automation."
        ),
        spread_multiplier=2.0,
        impact_multiplier=1.8,
        no_trade_probability=0.20,
        # Lifecycle: 1990-1998: 9 new listings over 517.5 company-years; 57 listed in
        # 1989 and 58 in 1998, so 8 delistings.
        listing_rate=9 / 517.5,
        delisting_rate=8 / 517.5,
        normal_board_limit_pct=0.15,
    ),
    EraProfile(
        era_id="2002_2006",
        label="2002-2006: Pre-automation floor call-over",
        start=date(2002, 1, 1),
        end=date(2006, 9, 10),
        matching_mode=MatchingMode.CALL_OVER,
        # Frictions: a floor market without automated trading cannot be
        # cheaper to trade than the electronic order book that replaced it, so
        # the friction triple is interpolated between its neighbors and kept on
        # the illiquid side of 2006_2013 (the dataclass defaults, 1.0 / 1.0 /
        # 0.0, would make the table non-monotonic):
        #   1989_2001  2.00 / 1.80 / 0.20
        #   2002_2006  1.80 / 1.60 / 0.10   <-- this era
        #   2006_2013  1.50 / 1.40 / 0.00
        spread_multiplier=1.80,
        impact_multiplier=1.60,
        no_trade_probability=0.10,
        min_board_lot=100,
        has_odd_lots_board=True,
        has_block_trade_board=False,
        has_formal_market_makers=False,
        has_statutory_regulator=True,
        regional_listings=False,
        # 2000-2005: 300 company-years over 6 years.
        typical_listed_count=50,
        description=(
            "2002-2006: floor trading before automation; brokers supply the "
            "liquidity, with no designated market makers; the central "
            "depository dematerializes settlement late in the era."
        ),
        # Lifecycle: 2000-2005: 2 new listings and 3 delistings, about 50 listed
        # (300 company-years).
        listing_rate=2 / 300,
        delisting_rate=3 / 300,
        normal_board_limit_pct=0.15,
    ),
    EraProfile(
        era_id="2006_2013",
        label="2006-2013: Automated continuous trading",
        start=date(2006, 9, 11),
        end=date(2013, 12, 31),
        matching_mode=MatchingMode.CONTINUOUS_LOB,
        min_board_lot=100,
        has_odd_lots_board=True,
        has_block_trade_board=False,
        has_formal_market_makers=False,
        has_statutory_regulator=True,
        regional_listings=False,
        # 2006-2013: 450 company-years over 8 years.
        typical_listed_count=56,
        spread_multiplier=1.5,   # early automated trading: thinner than the modern market
        impact_multiplier=1.4,
        description=(
            "2006-2013: automated continuous order-driven trading; brokers "
            "supply the liquidity, with no designated market makers."
        ),
        # Lifecycle: 2006-2013: 15 new listings and 2 delistings over 450 company-years.
        listing_rate=15 / 450,
        delisting_rate=2 / 450,
    ),
    EraProfile(
        era_id="2014_2021",
        label="2014-2021: Formal market makers",
        start=date(2014, 1, 1),
        end=date(2021, 10, 6),
        matching_mode=MatchingMode.CONTINUOUS_LOB,
        min_board_lot=100,
        has_odd_lots_board=True,
        has_block_trade_board=False,
        has_formal_market_makers=True,
        has_statutory_regulator=True,
        regional_listings=False,
        # 2014-2020: 459 company-years over 7 years.
        typical_listed_count=66,
        spread_multiplier=1.25,
        impact_multiplier=1.2,
        description="2014-2021: market-participant rules seat formal market makers",
        # Lifecycle: 2014-2020: 8 new listings and 5 delistings over 459 company-years.
        listing_rate=8 / 459,
        delisting_rate=5 / 459,
    ),
    EraProfile(
        era_id="2021_2022",
        label="2021-2022: Share buybacks permitted",
        start=date(2021, 10, 7),
        end=date(2022, 12, 31),
        matching_mode=MatchingMode.CONTINUOUS_LOB,
        min_board_lot=100,
        has_odd_lots_board=True,
        has_block_trade_board=False,
        has_formal_market_makers=True,
        has_statutory_regulator=True,
        regional_listings=False,
        # 2021-2025, pooled: 329 company-years over 5 years.
        typical_listed_count=66,
        spread_multiplier=1.1,
        impact_multiplier=1.1,
        buybacks_permitted=True,
        description="2021-2022: listed companies may buy back their own shares",
        # Lifecycle: 2021-2025, pooled over the last three eras: 2 new listings and 2
        # delistings over 329 company-years.
        listing_rate=2 / 329,
        delisting_rate=2 / 329,
    ),
    EraProfile(
        era_id="2023_2025",
        label="2023-August 2025: Odd-lot + block-trade boards",
        start=date(2023, 1, 1),
        end=date(2025, 8, 7),
        matching_mode=MatchingMode.CONTINUOUS_LOB,
        min_board_lot=100,
        has_odd_lots_board=True,
        has_block_trade_board=True,
        has_formal_market_makers=True,
        has_statutory_regulator=True,
        regional_listings=False,
        # 2021-2025, pooled: 329 company-years over 5 years.
        typical_listed_count=66,
        spread_multiplier=1.05,
        impact_multiplier=1.05,
        buybacks_permitted=True,
        description="2023-August 2025: odd lots of 1 to 99 shares on their own board",
        # Lifecycle: 2021-2025, pooled over the last three eras: 2 new listings and 2
        # delistings over 329 company-years.
        listing_rate=2 / 329,
        delisting_rate=2 / 329,
    ),
    EraProfile(
        era_id="post_july_2025",
        label="From 8 August 2025: 1-share minimum (current)",
        start=date(2025, 8, 8),
        end=None,
        matching_mode=MatchingMode.CONTINUOUS_LOB,
        min_board_lot=1,
        has_odd_lots_board=False,
        has_block_trade_board=True,
        has_formal_market_makers=True,
        has_statutory_regulator=True,
        regional_listings=False,
        # 2021-2025, pooled: 329 company-years over 5 years.
        typical_listed_count=66,
        buybacks_permitted=True,
        description="From 8 August 2025: a board lot of one share (current)",
        # Lifecycle: 2021-2025, pooled over the last three eras: 2 new listings and 2
        # delistings over 329 company-years.
        listing_rate=2 / 329,
        delisting_rate=2 / 329,
    ),
]

# Fast lookup by era_id (== Timeline enum value).
ERA_PROFILE_BY_ID = {p.era_id: p for p in ERA_PROFILES}

#: The regional listings delist on the first day after the regional era.
REGIONAL_DELISTING_DATE: date = date(1975, 1, 1)

#: Automated continuous trading begins; the floor's tick table and session
#: hours apply before this date (``tick_sizes.py``, ``trading_sessions.py``).
CONTINUOUS_TRADING_FROM: date = date(2006, 9, 11)


# ---------------------------------------------------------------------------
# Dated schedules: rules that change on their own dates, inside eras. Each is a
# tuple of ``(effective_from, value)`` ordered by date; ``None`` = from the open
# past. Sources and statuses: the sources document, sections 1.2 and 5.3.
# ---------------------------------------------------------------------------

#: Settlement cycle, in business days after the trade date.
#:   before 1954       T+14  stylized
#:   from 1954         T+7   the cycle before delivery against payment,
#:                           applied back to 1954 (simplified)
#:   from 2000-08-01   T+5   delivery against payment
#:   from 2004-11-10   T+4   the central depository commissioned (date stylized)
#:   from 2011-07-04   T+3   the current cycle
SETTLEMENT_CYCLE_SCHEDULE: Tuple[Tuple[Optional[date], int], ...] = (
    (None, 14),
    (date(1954, 1, 1), 7),
    (date(2000, 8, 1), 5),
    (date(2004, 11, 10), 4),
    (date(2011, 7, 4), 3),
)

#: Settlement is dematerialized from the central depository's commissioning;
#: before it, certificates move physically.
DEMATERIALIZED_FROM: date = date(2004, 11, 10)

#: Foreign portfolio investors are admitted from January 1995 (the source gives
#: the month; FME applies its first day).
FOREIGN_INVESTORS_FROM: date = date(1995, 1, 1)

#: Dividend withholding tax on a resident's dividend. The source's dated table
#: gives each cut by month; FME applies the first day of the month (simplified).
#: The same source's text gives another path (sources document, section 5.3).
RESIDENT_DIVIDEND_WHT_SCHEDULE: Tuple[Tuple[Optional[date], float], ...] = (
    (None, 0.15),
    (date(1992, 6, 1), 0.10),
    (date(1995, 6, 1), 0.075),
    (date(1996, 6, 1), 0.05),
)

#: Dividend withholding tax on a non-resident's dividend. The 10 % rate's start
#: is stylized; the 15 % rate is in force from 25 April 2020, on assent of the
#: amending statute.
NONRESIDENT_DIVIDEND_WHT_SCHEDULE: Tuple[Tuple[Optional[date], float], ...] = (
    (None, 0.15),
    (date(1989, 1, 1), 0.10),
    (date(2020, 4, 25), 0.15),
)


def _to_date(date_input: Union[str, datetime, date]) -> date:
    """Normalize str/datetime/date to a ``date`` (matches ``get_timeline``)."""
    if isinstance(date_input, str):
        return datetime.strptime(date_input, "%Y-%m-%d").date()
    if isinstance(date_input, datetime):
        return date_input.date()
    if isinstance(date_input, date):
        return date_input
    raise TypeError(f"Expected date, got {type(date_input)}")


_V = TypeVar("_V")


def dated_value(
    schedule: Tuple[Tuple[Optional[date], _V], ...],
    date_input: Union[str, datetime, date],
) -> _V:
    """The value of a dated schedule in force on ``date_input``: the last entry
    whose ``effective_from`` is on or before it."""
    d = _to_date(date_input)
    value = schedule[0][1]
    for effective_from, v in schedule:
        if effective_from is None or d >= effective_from:
            value = v
        else:
            break
    return value


def settlement_cycle_for_date(date_input: Union[str, datetime, date]) -> int:
    """Settlement cycle, in business days, for trades made on ``date_input``
    (:data:`SETTLEMENT_CYCLE_SCHEDULE`)."""
    return dated_value(SETTLEMENT_CYCLE_SCHEDULE, date_input)


def settlement_is_physical_on(date_input: Union[str, datetime, date]) -> bool:
    """Whether settlement moves physical certificates on ``date_input``."""
    return _to_date(date_input) < DEMATERIALIZED_FROM


def foreign_investors_allowed_on(date_input: Union[str, datetime, date]) -> bool:
    """Whether foreign portfolio investors may trade on ``date_input``."""
    return _to_date(date_input) >= FOREIGN_INVESTORS_FROM


def normal_board_limit_on(date_input: Union[str, datetime, date]) -> float:
    """The normal board's daily price limit on a date: the era's
    ``normal_board_limit_pct`` (15 % in the call-over eras, 10 % otherwise)."""
    return get_era_profile(date_input).normal_board_limit_pct


def dividend_wht_on(
    date_input: Union[str, datetime, date], *, non_resident: bool
) -> float:
    """Dividend withholding tax rate on a dividend paid on ``date_input``."""
    schedule = (
        NONRESIDENT_DIVIDEND_WHT_SCHEDULE if non_resident
        else RESIDENT_DIVIDEND_WHT_SCHEDULE
    )
    return dated_value(schedule, date_input)


def get_era_profile(date_input: Union[str, datetime, date]) -> EraProfile:
    """Return the :class:`EraProfile` active on ``date_input``.

    One linear scan over ``ERA_PROFILES`` (oldest first); the first profile whose
    ``[start, end]`` window contains the date wins. Dates earlier than every
    profile fall through to the oldest open-past profile.
    """
    d = _to_date(date_input)
    for profile in ERA_PROFILES:
        after_start = profile.start is None or d >= profile.start
        before_end = profile.end is None or d <= profile.end
        if after_start and before_end:
            return profile
    # Fall back to the oldest profile (open past) if nothing matched.
    return ERA_PROFILES[0]


def get_era_profile_by_id(era_id: str) -> EraProfile:
    """Return the profile for a ``Timeline`` enum value / era_id."""
    return ERA_PROFILE_BY_ID[era_id]
