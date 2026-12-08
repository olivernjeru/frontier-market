"""
FME Settlement Module
=====================

T+3 settlement engine with automatic buy-in process.

Settlement Process:
-------------------
1. Trade executes on T
2. Settlement obligation created
3. Securities/cash must be delivered by T+3
4. At 11:30 AM on T+3, undelivered trades trigger buy-in
5. Buy-in executes at 2% above previous average price

Components:
-----------
- SettlementEngine: Main settlement coordinator
- SettlementObligation: Individual trade settlement
- BuyInProcessor: Automatic forced purchases

Usage:
------
>>> from datetime import date, datetime
>>> from frontier_market.core.settlement import SettlementEngine
>>> engine = SettlementEngine()
>>> buy, sell = engine.record_trade(
...     "T1", "MZIM", "BUYER_1", "SELLER_1", 1000, 45.50, date(2024, 6, 19),
... )
>>> buy.settlement_date  # T+3, counted in business days
datetime.date(2024, 6, 24)
>>> engine.record_cash_delivery(buy.obligation_id, 45_500.0)
True
>>> engine.record_securities_delivery(sell.obligation_id, 1000)
True
>>> engine.get_statistics()["settled"]
2
>>> engine.process_settlement(buy.settlement_date)  # undelivered obligations fail here
{'settled': [], 'failed': []}
>>> engine.execute_buyins(datetime(2024, 6, 24, 15, 0))  # failed deliveries go to buy-in
[]
"""

from .engine import SettlementEngine
from .obligation import SettlementObligation, SettlementStatus
from .buyin import BuyInProcessor, BuyInResult, BUYIN_TRIGGER_TIME

__all__ = [
    "SettlementEngine",
    "SettlementObligation",
    "SettlementStatus",
    "BuyInProcessor",
    "BuyInResult",
    "BUYIN_TRIGGER_TIME",
]
