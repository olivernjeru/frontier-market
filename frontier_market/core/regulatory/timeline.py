"""
FME Timeline Definitions
========================

Defines the regulatory eras for FME trading rules. Each era has its own rules
for board lots, boards, market makers, matching and frictions; rules that change
on their own dates (the settlement cycle, foreign access, dividend tax, tick
sizes and session hours) are read by date.

As of the era-registry refactor, the per-era *values* live in
:mod:`frontier_market.core.regulatory.era_profile` as a single
auditable data table (one :class:`~.era_profile.EraProfile` per era). The
``Timeline`` enum below is the stable identifier / dict key; every ``@property``
delegates to the active profile. See ``era_profile.py`` for the rationale and the
full per-era matrix.

Timeline periods (the stages ``era_profile.ERA_PROFILES`` labels):
-----------------------------------------------------------------
- PRE_1954:       OTC gentleman's agreement (pre-exchange)
- ERA_1954_1974:  Regional multi-territory call-over
- ERA_1975_1989:  Domestic-only broker club (after the regional breakup)
- ERA_1989_2001:  Statutory regulator established; floor open outcry
- ERA_2002_2006:  Floor call-over before automation
- ERA_2006_2013:  Automated continuous trading
- ERA_2014_2021:  Formal market makers
- ERA_2021_2022:  Share buybacks
- ERA_2023_2025:  Block-trade board; odd lots of 1-99 shares
- POST_JULY_2025: 1-share minimum for the Normal Board (current rules)

Rule changes the era table encodes:
- 1954-01-01: the exchange; call-over; 100-share lots and an odd-lot board
- 1975-01-01: the regional listings delist
- 1989-12-15: a statutory regulator
- 2006-09-11: automated continuous trading
- 2014-01-01: formal market makers
- 2021-10-07: share buybacks
- 2023-01-01: the block-trade board
- 2025-08-08: a one-share board lot; no odd-lot board

Rule changes read by date (``era_profile.py``): the settlement cycle (T+7 from
1954, T+5 from 2000-08-01, T+4 from 2004-11-10, T+3 from 2011-07-04),
dematerialized settlement (2004-11-10), foreign investors (1995-01-01) and the
dividend withholding rates.

FME is fictional. These dates follow the history of the market FME's rulebook
is drawn from, and they are load-bearing: settlement arithmetic and era
resolution both depend on them. The sources document
(``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 1) gives each date's source
and where FME's date differs.

Usage:
------
>>> from frontier_market.core.regulatory import Timeline, get_timeline
>>> timeline = get_timeline("2024-06-19")
>>> print(timeline)
Timeline.ERA_2023_2025
>>> print(timeline.min_board_lot)
100
"""

from __future__ import annotations

from enum import Enum
from datetime import datetime, date
from typing import Union

from .era_profile import (
    MatchingMode,
    get_era_profile,
    get_era_profile_by_id,
    settlement_cycle_for_date,  # noqa: F401 -- re-exported; core/regulatory/__init__.py imports it from here
)


class Timeline(Enum):
    """
    FME Regulatory Timeline Eras.

    Stable identifiers whose ``value`` matches an ``EraProfile.era_id``. Each
    era's parameters (board lots, market-maker mode, matching, etc.) come
    from the era registry; the properties below are thin delegations.
    """

    # Pre-2002 historical eras
    PRE_1954 = "pre_1954"            # OTC gentleman's agreement (pre-exchange)
    ERA_1954_1974 = "1954_1974"      # regional multi-territory call-over
    ERA_1975_1989 = "1975_1989"      # domestic-only broker club (after the regional breakup)
    ERA_1989_2001 = "1989_2001"      # statutory regulator established, floor open outcry

    # Floor call-over before automation, then automated continuous trading
    ERA_2002_2006 = "2002_2006"
    ERA_2006_2013 = "2006_2013"

    # 2014-2021: market-participant rules, formal market makers
    ERA_2014_2021 = "2014_2021"

    # October 2021-2022: share buybacks
    ERA_2021_2022 = "2021_2022"

    # 2023-August 2025: Formal odd lot definition, block-trade board
    ERA_2023_2025 = "2023_2025"

    # Post-July 2025: 1 share minimum (current)
    POST_JULY_2025 = "post_july_2025"

    # ------------------------------------------------------------------
    # Profile accessor
    # ------------------------------------------------------------------

    @property
    def profile(self):
        """The :class:`~.era_profile.EraProfile` backing this era."""
        return get_era_profile_by_id(self.value)

    @property
    def matching_mode(self) -> MatchingMode:
        """Market microstructure / matching mode for this era."""
        return self.profile.matching_mode

    @property
    def spread_multiplier(self) -> float:
        """Era-relative bid-ask spread multiplier (1.0 = modern baseline)."""
        return self.profile.spread_multiplier

    @property
    def no_trade_probability(self) -> float:
        """Per-order no-fill probability from illiquidity (0.0 = modern)."""
        return self.profile.no_trade_probability

    # ------------------------------------------------------------------
    # Board-lot properties
    # ------------------------------------------------------------------

    @property
    def min_board_lot(self) -> int:
        """Minimum shares for Normal Board."""
        return self.profile.min_board_lot

    @property
    def min_board_lot_value_fmu(self) -> float:
        """Minimum value for Normal Board (FMU). No value-based threshold applies."""
        return 0.0

    # ------------------------------------------------------------------
    # Market-maker properties
    # ------------------------------------------------------------------

    @property
    def has_formal_market_makers(self) -> bool:
        """Whether formal market makers exist (introduced 2014)."""
        return self.profile.has_formal_market_makers

    # ------------------------------------------------------------------
    # Odd-lot properties
    # ------------------------------------------------------------------

    @property
    def has_odd_lots_board(self) -> bool:
        """Whether Odd Lots Board exists in this era."""
        return self.profile.has_odd_lots_board

    # ------------------------------------------------------------------
    # Block-trade properties
    # ------------------------------------------------------------------

    @property
    def has_block_trade_board(self) -> bool:
        """Whether Block Trade Board exists (formalized Feb 2023)."""
        return self.profile.has_block_trade_board

    # ------------------------------------------------------------------
    # Price-limit properties (5.10.2)
    # ------------------------------------------------------------------

    @property
    def recovery_board_limit_pct(self) -> float:
        """Recovery board daily price limit."""
        return 0.05  # 5%

    @property
    def normal_board_limit_pct(self) -> float:
        """Normal Board daily price limit: 15 % in the call-over eras, 10 % otherwise."""
        return self.profile.normal_board_limit_pct

    # ------------------------------------------------------------------
    # Tax properties
    # ------------------------------------------------------------------

    @property
    def vat_rate(self) -> float:
        """Applicable VAT rate for financial-service fees (16% since 2013)."""
        return 0.16

    # ------------------------------------------------------------------
    # Descriptive
    # ------------------------------------------------------------------

    @property
    def description(self) -> str:
        """Human-readable description of this era."""
        return self.profile.description


def get_timeline(date_input: Union[str, datetime, date]) -> Timeline:
    """
    Determine the regulatory timeline for a given date.

    Args:
        date_input: Date to check (string, datetime, or date object)

    Returns:
        Timeline enum value for that date

    Examples:
        >>> print(get_timeline("2010-06-15"))
        Timeline.ERA_2006_2013
        >>> print(get_timeline("2024-03-01"))
        Timeline.ERA_2023_2025
        >>> print(get_timeline("2025-08-15"))
        Timeline.POST_JULY_2025
    """
    return Timeline(get_era_profile(date_input).era_id)


def hft_prohibited_for_date(date_input: Union[str, datetime, date]) -> bool:
    """Return True from 1 October 2019, when the exchange's direct market access
    guidelines bar high-frequency and algorithmic trading through the direct
    market access facility (sources document, section 2.8).

    The source gives the month, not a day; FME applies its first day. The rule
    restricts one channel, not all trading, and FME enforces nothing: the date
    only decides whether ``SyntheticMarket.generate`` logs a notice about
    intraday bars under 60 seconds.
    """
    if isinstance(date_input, str):
        dt = datetime.strptime(date_input, "%Y-%m-%d")
    elif isinstance(date_input, datetime):
        dt = date_input
    elif isinstance(date_input, date):
        dt = datetime.combine(date_input, datetime.min.time())
    else:
        raise TypeError(f"Expected date, got {type(date_input)}")

    return dt >= datetime(2019, 10, 1)
