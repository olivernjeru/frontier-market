"""
Trade-Level AML Hooks
=====================

Pre-trade and post-trade compliance checks, run by
``simulation.compliance.ComplianceMonitor``.

Pre-trade: sanctions/CFT screening before order entry; the daily loop also
asks it at each open, to cancel a blocked trader's open orders
Post-trade: a cash-transaction report on each trade at or above the reporting
threshold, and a daily-total flag, at most once per trader per day, when a
trader's total for the day reaches the threshold

Cash transaction reporting threshold:
    - Before 6 October 2023: FMU 1,300,000 (USD 10,000)
    - From 6 October 2023: FMU 1,950,000 (USD 15,000)

The sources document (``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 8)
gives the statute and regulations these follow, why the threshold rises on
6 October 2023, and why the daily-total flag is FME's own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum, auto
from typing import Dict, List, Optional, Set


# Cash transaction reporting thresholds (FMU equivalent). Both amounts convert
# at FME's default rate, 130 FMU per US dollar (sources document, section 8).
# Before 6 October 2023:  USD 10,000 = FMU 1,300,000
# From 6 October 2023:    USD 15,000 = FMU 1,950,000
CASH_THRESHOLD_PRE_2023 = 1_300_000.0
CASH_THRESHOLD_POST_2023 = 1_950_000.0

#: The kinds of filing (``flagged_trades[i]["kind"]``). A cash-transaction
#: report is one trade at or above the threshold, filed whether it looks
#: suspicious or not; a daily-total flag is a trader's total for the day
#: reaching the threshold, at most once per trader per day.
CASH_TRANSACTION_REPORT = "cash_transaction_report"
DAILY_TOTAL_FLAG = "daily_total_flag"


class CheckResult(Enum):
    """Result of a compliance check."""
    ALLOW = auto()
    FLAG = auto()       # Allow but flag for review
    BLOCK = auto()      # Reject the order
    FREEZE = auto()     # Freeze the account


@dataclass
class PreTradeCheck:
    """
    Pre-trade compliance screening.

    Checks before order entry:
    - Sanctions list screening (freeze without delay)
    - Account freeze status
    """

    # Sanctioned entity IDs (``add_sanction`` also freezes each one's account)
    sanctioned_ids: Set[str] = field(default_factory=set)

    # Frozen accounts
    frozen_accounts: Set[str] = field(default_factory=set)

    def check(self, trader_id: str) -> tuple[CheckResult, str]:
        """
        Pre-trade check for a trader/client.

        Returns:
            (result, reason)
        """
        # Sanctions: immediate freeze
        if trader_id in self.sanctioned_ids:
            return CheckResult.FREEZE, "Sanctions match — freeze without delay"

        # Frozen account
        if trader_id in self.frozen_accounts:
            return CheckResult.BLOCK, "Account frozen"

        return CheckResult.ALLOW, ""

    def add_sanction(self, trader_id: str) -> None:
        """Add to sanctions list (UNSC lists)."""
        self.sanctioned_ids.add(trader_id)
        self.frozen_accounts.add(trader_id)


@dataclass
class PostTradeCheck:
    """
    Post-trade compliance monitoring.

    Each trade is checked after it books, against the threshold in force:
    - A trade at or above the threshold is a cash-transaction report, every
      time (``CASH_TRANSACTION_REPORT``).
    - Otherwise, the first trade of the day that finds the trader's total for
      the day at or above the threshold raises a daily-total flag, at most once
      per trader per day (``DAILY_TOTAL_FLAG``). Every trade, reported or not,
      counts toward the day's total.
    """

    # Daily cumulative trade values per trader {trader_id: total_fmu}
    daily_values: Dict[str, float] = field(default_factory=dict)

    # Traders whose daily total has been flagged today (cleared by reset_daily)
    daily_total_flagged: Set[str] = field(default_factory=set)

    # Current threshold (post-2023 by default)
    cash_threshold_fmu: float = CASH_THRESHOLD_POST_2023

    # Flagged transactions, each with its kind
    flagged_trades: List[Dict] = field(default_factory=list)

    def check_trade(
        self,
        trader_id: str,
        value_fmu: float,
        timestamp: Optional[datetime] = None,
    ) -> tuple[CheckResult, str]:
        """
        Post-trade threshold check.

        ``timestamp`` is stored with a flag as given, ``None`` when the caller
        gives none: the check never reads the clock.

        Returns:
            (result, reason). On ``FLAG``, the entry appended to
            ``flagged_trades`` names its ``kind``.
        """
        # Accumulate daily value
        self.daily_values[trader_id] = self.daily_values.get(trader_id, 0.0) + value_fmu
        cumulative = self.daily_values[trader_id]

        if value_fmu >= self.cash_threshold_fmu:
            # Single transaction threshold: reported each time.
            kind = CASH_TRANSACTION_REPORT
            reason = (
                f"Single transaction FMU {value_fmu:,.0f} ≥ threshold {self.cash_threshold_fmu:,.0f}"
            )
        elif cumulative >= self.cash_threshold_fmu and trader_id not in self.daily_total_flagged:
            # Daily total: FME's own flag, once per trader per day (sources
            # document, section 8).
            self.daily_total_flagged.add(trader_id)
            kind = DAILY_TOTAL_FLAG
            reason = f"Cumulative daily value FMU {cumulative:,.0f} ≥ threshold"
        else:
            return CheckResult.ALLOW, ""

        self.flagged_trades.append({
            "trader_id": trader_id,
            "value_fmu": value_fmu,
            "cumulative_fmu": cumulative,
            "timestamp": timestamp,
            "kind": kind,
            "reasons": [reason],
        })
        return CheckResult.FLAG, reason

    def reset_daily(self) -> None:
        """Reset the day's totals and daily-total flags (call at the start of
        each trading day)."""
        self.daily_values.clear()
        self.daily_total_flagged.clear()

    def set_era_threshold(self, post_2023: bool) -> None:
        """
        Set threshold based on regulatory era.

        Before 6 October 2023: USD 10,000 (FMU 1,300,000)
        From 6 October 2023: USD 15,000 (FMU 1,950,000)
        """
        self.cash_threshold_fmu = (
            CASH_THRESHOLD_POST_2023 if post_2023 else CASH_THRESHOLD_PRE_2023
        )
