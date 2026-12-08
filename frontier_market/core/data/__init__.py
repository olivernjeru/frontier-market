"""
FME Core Data Module
====================

Reference-data access for the exchange engine.

Components:
-----------
- SecuritiesRegistry (``securities_registry.py``): the listed universe

There is no loader for external market data: the simulator's prices come from
``synthetic/``, which generates them and saves and loads them itself
(``synthetic.persistence``). Importing ``frontier_market.core`` does not load
pandas.
"""

from .securities_registry import SecuritiesRegistry

__all__ = ["SecuritiesRegistry"]
