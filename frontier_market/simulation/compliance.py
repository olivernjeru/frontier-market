"""
Loop-Side Compliance Adapter (opt-in, era-gated)
================================================

A thin facade that plugs the ``core.compliance`` AML primitives into the
self-driving :class:`~frontier_market.simulation.loop.MarketSimulation`, so that
every order is screened before it reaches the market, a sanctioned or frozen
account's open orders are canceled at the next open, and every booked fill is
checked after it books, by the rules of its era.

Design
------
Duck-typed and opt-in, exactly like the loop's ``risk_engine`` / ``index_engine``
hooks: when the loop's ``compliance`` argument is ``None`` the loop runs
bit-identically and no compliance code executes. When a :class:`ComplianceMonitor`
is supplied the loop calls, per trading day:

    - ``start_day()``                  -> reset the day's totals and
      daily-total flags
    - ``blocks(trader_id)`` (the open) -> a sanctioned or frozen trader's
      open orders are canceled and their holds released, so an account
      sanctioned or frozen during a run cannot trade through orders that
      rested before
    - ``vet(trader_id)`` (pre-trade)   -> sanctions / account-freeze gate; a
      blocked trader's intent is dropped (like a risk REJECT)
    - ``record_fill(trader_id, fmu)``  -> post-trade check of every booked fill
      (taker, maker and batch paths): a cash-transaction report for a fill at
      or above the threshold, and a daily-total flag at most once per trader
      per day; each goes to ``filings`` with its ``kind``

A snapshot carries the monitor's whole state (``snapshot_state``): its gate,
its record (filings and counts), the day's totals and daily-total flags, the
threshold and the screening lists, so a restore or an ``atomic_steps``
rollback neither repeats nor loses a filing.

Era / timeline gating
-------------------------------
The Frontier AML/CFT regime did not always exist. A monitor built with
:meth:`ComplianceMonitor.for_date` is inactive (a pure pass-through) before the
statutory regime and enforces from ``AML_REGIME_START``; the cash-reporting
threshold steps up on ``AML_THRESHOLD_UPLIFT``. It re-checks both dates at the
open of every trading day (:meth:`ComplianceMonitor.start_day`), so a run that
crosses either date switches on that day. Pre-2006 eras clear on the call-over /
OTC-dealer batch path before the regime starts, so an era-gated monitor passes
their fills; a monitor built directly with ``active=True`` checks them too.

Sources
-----------------
The regime's start and the cash-transaction report follow the
anti-money-laundering statute and regulations that the sources document cites
(``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 8), which also gives why the
threshold rises on 6 October 2023 and why the daily-total flag is FME's own. The
pre-trade screening and the cancellation at the open follow the guidelines' rule
that a listed customer's funds are frozen, or the transaction blocked, without
delay; a daily step acts at the first open after the listing. Numeric thresholds
live in ``core.compliance.hooks``.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Dict, Iterable, List, Optional

from ..core.compliance.hooks import CheckResult, PreTradeCheck, PostTradeCheck


# Statutory regime boundaries (sources document, section 8). The regime starts
# on the day the source statute came into force, 28 June 2010, not in the year
# in its name (assented to on 31 December 2009). The threshold rises on
# 6 October 2023, when the regulations that set the lower amount were replaced:
# the statute's own schedule rose three weeks earlier, and a reporting
# institution bound by both reported from the lower amount until then.
AML_REGIME_START = date(2010, 6, 28)     # the statute's commencement
AML_THRESHOLD_UPLIFT = date(2023, 10, 6)  # the lower amount's regulations end


@dataclass
class ComplianceMonitor:
    """Era-gated AML pre-/post-trade gate for the simulation loop.

    Construct directly, or via :meth:`for_date` to gate it by the AML
    timeline, which it then follows day by day.
    """

    active: bool = True
    pre: PreTradeCheck = field(default_factory=PreTradeCheck)
    post: PostTradeCheck = field(default_factory=PostTradeCheck)
    #: Filings in the order made, one dict per flagged fill, each with its
    #: ``kind``: ``CASH_TRANSACTION_REPORT`` or ``DAILY_TOTAL_FLAG``
    #: (``core.compliance.hooks``).
    filings: List[Dict] = field(default_factory=list)
    blocked_count: int = 0
    flagged_count: int = 0
    #: Set by :meth:`for_date`. An era-gated monitor re-checks the AML timeline
    #: at the open of each trading day; one built directly keeps the ``active``
    #: flag and threshold it was given.
    era_gated: bool = False

    @classmethod
    def for_date(
        cls,
        as_of: Optional[date],
        *,
        sanctioned_ids: Iterable[str] = (),
        frozen_accounts: Iterable[str] = (),
    ) -> "ComplianceMonitor":
        """Build a monitor gated to the AML regime active on ``as_of``.

        Before ``AML_REGIME_START`` the monitor is inactive (pass-through). The
        cash-reporting threshold is set to the era-correct value. The monitor is
        era-gated: :meth:`start_day` moves both with the simulated date.
        """
        pre = PreTradeCheck(
            sanctioned_ids=set(sanctioned_ids),
            frozen_accounts=set(frozen_accounts),
        )
        monitor = cls(pre=pre, post=PostTradeCheck(), era_gated=True)
        monitor._follow_timeline(as_of)
        return monitor

    def _follow_timeline(self, on: Optional[date]) -> None:
        """Set ``active`` and the cash-reporting threshold for the date ``on``."""
        self.active = on is not None and on >= AML_REGIME_START
        if on is not None:
            self.post.set_era_threshold(post_2023=(on >= AML_THRESHOLD_UPLIFT))

    def start_day(self, on: Optional[date] = None) -> None:
        """Open a trading day.

        An era-gated monitor first follows the AML timeline to ``on``; then the
        day's totals and daily-total flags are reset.
        """
        if self.era_gated and on is not None:
            self._follow_timeline(on)
        if self.active:
            self.post.reset_daily()

    def blocks(self, trader_id: str) -> bool:
        """Whether the gate blocks ``trader_id`` today: the monitor is active
        and the account is sanctioned or frozen.

        Counts nothing; the loop asks it at each open, to cancel a blocked
        trader's open orders, and :meth:`vet` counts each blocked intent.
        """
        if not self.active:
            return False
        result, _reason = self.pre.check(trader_id)
        return result in (CheckResult.BLOCK, CheckResult.FREEZE)

    def vet(self, trader_id: str) -> bool:
        """Pre-trade gate. Returns ``True`` to ALLOW, ``False`` to BLOCK.

        Sanctioned or frozen accounts are blocked, and each blocked intent is
        counted in ``blocked_count``.
        """
        if self.blocks(trader_id):
            self.blocked_count += 1
            return False
        return True

    def record_fill(
        self,
        trader_id: str,
        value_fmu: float,
        when: Optional[date] = None,
    ) -> None:
        """Post-trade check of one booked fill; a flagged fill is filed with
        its kind."""
        if not self.active:
            return
        ts = datetime(when.year, when.month, when.day) if when else None
        result, reason = self.post.check_trade(trader_id, abs(value_fmu), ts)
        if result == CheckResult.FLAG:
            self.flagged_count += 1
            self.filings.append(
                {"trader_id": trader_id, "value_fmu": abs(value_fmu),
                 "date": when.isoformat() if when else None,
                 "kind": self.post.flagged_trades[-1]["kind"], "reason": reason}
            )

    # ------------------------------------------------------------ snapshot
    def snapshot_state(self) -> Dict[str, object]:
        """Everything a run changes in the monitor, for ``simulation.snapshot``.

        The gate (``active`` and the threshold, which the AML timeline moves),
        the record (filings, flagged trades and counts), the day's totals and
        daily-total flags, and the screening lists (``pre.add_sanction`` can
        change them mid-run). ``era_gated`` is set at construction and stays
        out.
        """
        return {
            "active": self.active,
            "blocked_count": self.blocked_count,
            "flagged_count": self.flagged_count,
            "filings": copy.deepcopy(self.filings),
            "sanctioned_ids": sorted(self.pre.sanctioned_ids),
            "frozen_accounts": sorted(self.pre.frozen_accounts),
            "daily_values": dict(self.post.daily_values),
            "daily_total_flagged": sorted(self.post.daily_total_flagged),
            "cash_threshold_fmu": self.post.cash_threshold_fmu,
            "flagged_trades": copy.deepcopy(self.post.flagged_trades),
        }

    def restore_state(self, state: Dict[str, object]) -> None:
        """Reinstate :meth:`snapshot_state`. Copies, so two restores from one
        snapshot share no list."""
        self.active = state["active"]
        self.blocked_count = state["blocked_count"]
        self.flagged_count = state["flagged_count"]
        self.filings = copy.deepcopy(state["filings"])
        self.pre.sanctioned_ids = set(state["sanctioned_ids"])
        self.pre.frozen_accounts = set(state["frozen_accounts"])
        self.post.daily_values = dict(state["daily_values"])
        self.post.daily_total_flagged = set(state["daily_total_flagged"])
        self.post.cash_threshold_fmu = state["cash_threshold_fmu"]
        self.post.flagged_trades = copy.deepcopy(state["flagged_trades"])
