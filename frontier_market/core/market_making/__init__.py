"""
Market-making core
==================

Framework-agnostic market-maker quoting math shared by both MM implementations
(the participant ``MarketMakerKit`` and the intraday ``SyntheticMarketMaker``).
Lives in ``core`` — the lowest layer both ``participants`` and ``synthetic``
depend on — so neither has to depend on the other (avoiding a circular
dependency) and the (pandas-heavy) market-maker kit package is not pulled in.
"""

from .presence import PresenceAccumulator, presence_ratio
from .quote_core import (
    QuoteParams,
    QuoteResult,
    compute_quote,
    is_toxic,
    update_fair_value,
)

__all__ = [
    "PresenceAccumulator",
    "presence_ratio",
    "QuoteParams",
    "QuoteResult",
    "compute_quote",
    "is_toxic",
    "update_fair_value",
]
