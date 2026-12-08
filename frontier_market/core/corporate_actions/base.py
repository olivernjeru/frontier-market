"""
Corporate Actions — Base classes and enums.
============================================

Provides the CorporateAction base dataclass and CorporateActionType enum
used by all specific action processors (dividends, splits, rights, buybacks).

All adjustments follow index methodology:
- Applied before start of business on Ex-Date (reference price adjustment)
- Divisor adjustments applied after close of trading on day before Ex-Date

"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from enum import Enum, auto
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from ..indices.engine import IndexEngine


class CorporateActionType(Enum):
    """Types of corporate actions tracked by the simulation."""

    CASH_DIVIDEND = auto()
    STOCK_SPLIT = auto()
    BONUS_ISSUE = auto()
    RIGHTS_ISSUE = auto()
    SHARE_BUYBACK = auto()


@dataclass
class CorporateAction(ABC):
    """
    Base representation of a corporate action event.

    Attributes:
        ticker: Security affected
        action_type: Type of corporate action
        ex_date: Date on which adjustment takes effect
        record_date: Date for determining entitled shareholders
        announced_date: Date of public announcement
        description: Human-readable summary
    """

    ticker: str
    action_type: CorporateActionType
    ex_date: date
    record_date: Optional[date] = None
    announced_date: Optional[date] = None
    description: str = ""

    @abstractmethod
    def adjusted_reference_price(self, cum_price: float) -> float:
        """
        Return the ex-date reference price given the cum-price.

        Subclasses must implement the specific formula.
        """
        ...
