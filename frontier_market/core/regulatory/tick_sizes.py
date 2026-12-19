"""
Tick sizes by era
=================

Enforces the price increments (bidding advances) by price level: R2023 Rule
5.9's table from 11 September 2006 and the floor's dealing spreads before it
(``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 2.1).

Tick Size Table (automated trading, from 11 September 2006; Rule 5.9):
----------------------------------------------------------------------
Price Range          Tick Size
< 5.00               0.01
5.00 - 10.00         0.02
10.00 - 50.00        0.05
50.00 - 500.00       0.25
500.00 - 1000.00     1.00
> 1000.00            5.00

Floor Table (every date before 11 September 2006):
--------------------------------------------------
Price Range          Tick Size
< 20.00              0.05
20.00 - 50.00        0.25
50.00 - 100.00       0.50
> 100.00             1.00

The floor's dealing spreads are sourced for the open-outcry floor; FME applies
them back to 1954 (sources document, section 2.1). Each range includes its
lower bound, in both tables.

Usage:
------
>>> from frontier_market.core.regulatory import TickSizeRules
>>> from datetime import date
>>> rules = TickSizeRules()
>>> rules.get_tick_size(45.00)
0.05
>>> rules.round_to_tick(45.03)
45.05
>>> rules.is_valid_price(45.05)
True
>>> TickSizeRules(on=date(1985, 3, 4)).get_tick_size(45.00)
0.25
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import List, Optional, Tuple, Union
import math

from .era_profile import CONTINUOUS_TRADING_FROM


# ---------------------------------------------------------------------------
# Canonical FME tick-size table (single source of truth).
#
# These are the tick tables for the whole package. Other modules
# (frictions.bid_ask_spread, frictions.market_impact) import these module-level
# helpers instead of redefining their own tables, so there is exactly one
# definition to keep correct. A caller that knows the date passes ``on``; a
# caller that does not gets the automated market's table.
# ---------------------------------------------------------------------------

#: Rule 5.9 (R2023 and R2025), from 11 September 2006: (upper bound, tick).
TICK_TABLE: List[Tuple[float, float]] = [
    (5.00, 0.01),
    (10.00, 0.02),
    (50.00, 0.05),
    (500.00, 0.25),
    (1000.00, 1.00),
    (float("inf"), 5.00),
]

#: The floor's dealing spreads, every date before 11 September 2006.
FLOOR_TICK_TABLE: List[Tuple[float, float]] = [
    (20.00, 0.05),
    (50.00, 0.25),
    (100.00, 0.50),
    (float("inf"), 1.00),
]

DateLike = Union[date, datetime, str, None]


def tick_table_on(on: DateLike = None) -> List[Tuple[float, float]]:
    """The tick table in force on ``on``; the automated market's for ``None``."""
    if on is None:
        return TICK_TABLE
    if isinstance(on, str):
        on = date.fromisoformat(on[:10])
    elif isinstance(on, datetime):
        on = on.date()
    return FLOOR_TICK_TABLE if on < CONTINUOUS_TRADING_FROM else TICK_TABLE


def get_tick_size(price: float, on: DateLike = None) -> float:
    """Canonical FME tick size (bidding advance) for a price level on ``on``.

    Prices below each table threshold use that tick size.
    """
    table = tick_table_on(on)
    if price <= 0:
        return table[0][1]  # Default for invalid prices: the smallest tick
    for max_price, tick in table:
        if price < max_price:
            return tick
    return table[-1][1]  # Highest tier


def round_to_tick(price: float, direction: str = "nearest", on: DateLike = None) -> float:
    """Round a price to the nearest valid tick (canonical) on ``on``.

    Uses integer arithmetic with a small epsilon to avoid float precision
    artifacts (e.g. 45.05 / 0.05 == 900.9999999999999).
    """
    if price <= 0:
        return 0.0
    tick = get_tick_size(price, on)
    ticks_f = price / tick
    if direction == "up":
        result = math.ceil(ticks_f - 1e-9) * tick
    elif direction == "down":
        result = math.floor(ticks_f + 1e-9) * tick
    else:  # nearest
        result = round(ticks_f) * tick
    return round(result, 10)


@dataclass
class TickSizeRules:
    """
    FME tick size (bidding advance) rules for a date.

    ``on`` selects the table (:func:`tick_table_on`): the floor's spreads before
    11 September 2006, Rule 5.9 from then; ``None`` (the default) is Rule 5.9.
    Prices must be multiples of the tick size for their price range.
    """

    on: Optional[date] = None

    @property
    def TICK_TABLE(self) -> List[Tuple[float, float]]:
        """The table in force on ``on``: (upper bound, tick size) rows."""
        return tick_table_on(self.on)

    def get_tick_size(self, price: float) -> float:
        """
        Get the tick size for a given price level (delegates to canonical).

        Examples:
            >>> get_tick_size(4.50)
            0.01
            >>> get_tick_size(7.50)
            0.02
            >>> get_tick_size(45.00)
            0.05
            >>> get_tick_size(250.00)
            0.25
            >>> get_tick_size(750.00)
            1.0
            >>> get_tick_size(1500.00)
            5.0
        """
        return get_tick_size(price, self.on)

    def round_to_tick(
        self,
        price: float,
        direction: str = "nearest",
    ) -> float:
        """
        Round a price to the nearest valid tick.

        Args:
            price: Price to round
            direction: "nearest", "up", or "down"

        Returns:
            Rounded price

        Examples:
            >>> round_to_tick(45.03, "nearest")
            45.05
            >>> round_to_tick(45.03, "down")
            45.0
            >>> round_to_tick(45.03, "up")
            45.05
        """
        return round_to_tick(price, direction, self.on)

    def is_valid_price(self, price: float, tolerance: float = 1e-9) -> bool:
        """
        Check if a price is a valid tick multiple.

        Args:
            price: Price to validate
            tolerance: Floating-point tolerance

        Returns:
            True if price is valid
        """
        if price <= 0:
            return False

        tick = self.get_tick_size(price)
        remainder = price % tick

        return remainder < tolerance or (tick - remainder) < tolerance

    def describe(self) -> str:
        """Get human-readable description of tick size rules."""
        lines = ["FME Tick Sizes:", "-" * 30]
        prev_max = 0.0
        for max_price, tick in self.TICK_TABLE:
            if max_price == float("inf"):
                lines.append(f"Price > {prev_max:.2f}: {tick:.2f}")
            else:
                lines.append(f"Price {prev_max:.2f} - {max_price:.2f}: {tick:.2f}")
            prev_max = max_price
        return "\n".join(lines)


class UniformTickSizeRules(TickSizeRules):
    """A single tick size at every price level -- a validation-ablation control.

    Not a market structure FME models. Real venues, FME included, use a tiered
    table where the tick depends on the price level. This class exists so that
    dependence can be switched off and its contribution to a measured statistic
    isolated.

    Why it is needed: a tiered grid makes a security's own rounding noise floor
    a function of its price, so drifting across a tier boundary shifts that
    floor -- which contaminates statistics computed on rounded returns. The
    mechanism is prior work: Amilon & Byström (2000, section 5.2) trace the
    dependence they find in rounded i.i.d. returns to non-stationarity linked
    to the price level, under a price-level-dependent tick schedule. A control
    arm built by patching the module-level ``get_tick_size`` mid-run would be
    unsafe: any failure between patch and restore would corrupt every later
    measurement in the same interpreter without an error. This class is the
    control arm instead, and ``SyntheticMarket.generate(uniform_tick_size=...)``
    plumbs it through.

    Choose a tick small enough that rounding cannot bite at the price levels in
    play; ``1e-6`` is effectively continuous for FME's price range.

    Subclassing trap: ``TickSizeRules.round_to_tick`` and ``.get_tick_size``
    both delegate to the module-level functions of the same name, not to
    ``self``. So overriding ``get_tick_size`` alone changes nothing:
    ``round_to_tick`` -- which is where the snapping happens in
    ``price_path.py`` -- still consults the module table. Both methods are
    therefore overridden below. Any subclass of ``TickSizeRules`` must override
    every method it means to change, not just the one that looks like the seam.
    """

    def __init__(self, tick: float) -> None:
        if tick <= 0:
            raise ValueError(f"tick must be > 0, got {tick}")
        self._tick = float(tick)
        self.on = None

    def get_tick_size(self, price: float) -> float:  # noqa: D102 - see base
        return self._tick

    def round_to_tick(self, price: float, direction: str = "nearest") -> float:
        """Round to a multiple of the uniform tick.

        Overridden because the base implementation delegates to the module-level
        ``round_to_tick``, which reads the tiered table and would ignore this
        class entirely. See the trap note in the class docstring.
        """
        if price <= 0:
            return price
        t = self._tick
        if direction == "up":
            return math.ceil(price / t) * t
        if direction == "down":
            return math.floor(price / t) * t
        if direction != "nearest":
            raise ValueError(f"unknown direction {direction!r}")
        return round(price / t) * t
