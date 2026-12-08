"""Exactly rounded float sums, the same on every supported Python version.

Why this exists
---------------
Python 3.12 changed the built-in ``sum()`` of floats to compensate for rounding
error; Python 3.11 adds the items left to right. The two results can differ in
the last bit, so a total reached through ``sum()`` -- a fee, an equity, an index
weight -- would make the same seeded run differ between 3.11 and 3.12, frozen
fingerprints included. ``math.fsum`` tracks exact partial sums and rounds once,
so its result is the same on every version.

Algorithm
---------
One pass to collect the items and check their types, then ``math.fsum`` when the
items are plain ints and floats with at least one float. Anything else -- an
empty input, integers only, numpy scalars, other numeric types -- goes to the
built-in ``sum()``, which gives the same result on every version for those and
keeps its result type: an empty sum stays the integer ``0`` and an integer sum
stays an integer.

``simulation/tests/test_run_fingerprint.py`` replaces the built-in with 3.11's
left-to-right addition and checks the frozen fingerprints, so a float total that
bypasses this function fails the suite.
"""

from __future__ import annotations

import math
from typing import Iterable, Union

__all__ = ["exact_sum"]


def exact_sum(values: Iterable) -> Union[float, int]:
    """The sum of ``values``: exactly rounded when any item is a float."""
    items = list(values)
    if (items
            and all(type(v) is float or type(v) is int for v in items)
            and any(type(v) is float for v in items)):
        return math.fsum(items)
    return sum(items)
