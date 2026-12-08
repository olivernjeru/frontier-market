"""Worlds that more than one test reads, built once per test process.

The validation report's intraday world for seed 0 takes about 40 seconds to
generate. The slow propagation test (``test_stylized_facts.py``) and the
documentation's figure test (``tests/test_figures_are_current.py``) both read
it, so it is built on the first call and cached here; each test reaches it
through a fixture. A caller must not change a world it gets from here.
"""

from __future__ import annotations

from functools import lru_cache

from frontier_market.synthetic.validation_report import validation_worlds


@lru_cache(maxsize=None)
def report_worlds(seed: int = 0):
    """``validation_worlds(seed)``, ``(daily, intraday)``, built on the first call."""
    return validation_worlds(seed)
