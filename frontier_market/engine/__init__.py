"""
FME Simulation Engine - Execution Layer
========================================

This module contains execution and operational components:
- loader: YAML configuration loading
- resolver: Effective date resolution

The fee engine, which reads its schedules through this layer, lives in
``frontier_market.frictions``.

Usage:
------
>>> from datetime import date
>>> from frontier_market.engine import resolve_effective_item
>>>
>>> # The latest entry in force on a date
>>> schedules = [{"effective_from": "2002-07-19", "rate": 1.8},
...              {"effective_from": "2016-03-11", "rate": 1.76}]
>>> resolve_effective_item(schedules, date(2024, 3, 1))["rate"]
1.76
"""

from .loader import clear_yaml_cache, get_config_root, load_yaml, set_config_root
from .resolver import resolve_effective_item, is_active

__all__ = [
    # Configuration loading
    "load_yaml",
    "get_config_root",
    "set_config_root",
    "clear_yaml_cache",
    # Date resolution
    "resolve_effective_item",
    "is_active",
]
