"""
FME Index Calculations
======================

Implements the four major FME equity indices:

- **Index 20**: Equal-weighted geometric mean of 20 blue-chip stocks
- **ASI**: Market-cap weighted index of all listed equities
- **Index 25**: Free-float cap-weighted with 10% individual cap
- **Index 10**: Float-adjusted market-cap weighted (top 10 liquid stocks)

All indices are computed end-of-day. The INDEX-20 is also used for
circuit breaker trigger detection (>5% drop → 30-minute halt).
``IndexMaintenance`` keeps the members current: reviews, replacements,
listings, delistings and capital changes (see ``README.md``).
"""

from .index20 import Index20
from .all_share import AllShareIndex
from .index25 import Index25
from .index10 import Index10
from .engine import IndexEngine
from .maintenance import IndexMaintenance

__all__ = [
    "Index20",
    "AllShareIndex",
    "Index25",
    "Index10",
    "IndexEngine",
    "IndexMaintenance",
]
