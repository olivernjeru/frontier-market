"""
Pre- and post-trade compliance checks for the FME market simulation.
====================================================================

``PreTradeCheck`` refuses orders from sanctioned or frozen accounts.
``PostTradeCheck`` files a cash-transaction report on each trade at or above
the cash-reporting threshold in force on its date, and a daily-total flag, at
most once per trader per day, when a trader's total for the day reaches it.
``simulation.ComplianceMonitor`` runs both in the daily loop when
``build_scenario(compliance=True)``. AML/KYC surveillance beyond these two
checks is not modeled.

Sources: ``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 8.
"""

from .hooks import PreTradeCheck, PostTradeCheck, CheckResult

__all__ = [
    "PreTradeCheck",
    "PostTradeCheck",
    "CheckResult",
]
