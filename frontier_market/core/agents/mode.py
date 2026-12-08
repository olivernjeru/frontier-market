"""
Market Maker Mode Definitions
=============================

Defines the types of market makers based on FME timeline.
"""

from __future__ import annotations

from enum import Enum


class MarketMakerMode(Enum):
    """
    Market maker modes based on FME regulatory timeline.

    Pre-2014 eras: Informal broker-driven market making
    2014 onward: Formal market makers
    """

    BROKER_DRIVEN = "broker_driven"
    FORMAL = "formal"
