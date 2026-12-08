"""
Participant Lifecycle
=====================

Shared start-of-day / risk-check / drawdown scaffolding, generalized from
the mature ``FormalMarketMaker`` lifecycle (reset daily PnL, track breaches)
so every archetype gets the same disciplined risk plumbing.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping, Optional

from .account import Account
from .constraints import CheckResult


@dataclass
class RiskLimits:
    """Per-participant risk limits (any may be None to disable)."""

    max_daily_loss_pct: Optional[float] = None   # vs start-of-day equity
    max_drawdown_pct: Optional[float] = None      # vs peak equity


@dataclass
class LifecycleState:
    """Mutable day/risk tracking for one participant."""

    start_of_day_equity: float = 0.0
    peak_equity: float = 0.0
    max_drawdown: float = 0.0
    unpriced_marks: int = 0                  # bars skipped for an incomplete valuation
    daily_loss_breaches: int = 0
    drawdown_breaches: int = 0

    def start_trading_day(self, account: Account, prices: Mapping[str, float]) -> None:
        """Reset daily markers; call at session open.

        ``prices`` must be the previous session's closing marks, not this
        bar's. A daily loss limit measures how far the book has fallen since
        the last close; marking the opening book at today's close instead
        measures nothing but the cost of today's own fills.

        On a daily bar there is one mark per name, so with this bar's marks
        start-of-day and end-of-day equity would differ only by the day's fees
        and realized P&L, and an overnight gap of any size would be invisible
        to ``max_daily_loss_pct``. ``MarketSimulation.step`` carries the
        previous bar's marks forward for this call.

        On the first bar there is no previous close; the caller passes the
        current marks and the limit is inert for that session, which is
        correct — no day has elapsed to lose anything over.
        """
        equity = account.equity(prices)
        self.start_of_day_equity = equity
        if equity > self.peak_equity:
            self.peak_equity = equity

    # ------------------------------------------------------------- snapshot
    # Duck-typed to match the convention used by behaviors, the index engine,
    # the dealer book and the presence accumulator: ``snapshot_state`` /
    # ``restore_state``, called by ``simulation/snapshot.py``.
    #
    # Without it a restore would silently reset every participant's risk
    # history: a drawdown limit keyed on a peak of 0.0 can never bind, and
    # ``Participant.statistics()`` would report a max drawdown of zero for a
    # book that had already lost money.

    def snapshot_state(self) -> dict:
        return {
            "start_of_day_equity": self.start_of_day_equity,
            "peak_equity": self.peak_equity,
            "max_drawdown": self.max_drawdown,
            "unpriced_marks": self.unpriced_marks,
            "daily_loss_breaches": self.daily_loss_breaches,
            "drawdown_breaches": self.drawdown_breaches,
        }

    def restore_state(self, state: Mapping[str, float]) -> None:
        self.start_of_day_equity = float(state["start_of_day_equity"])
        self.peak_equity = float(state["peak_equity"])
        self.max_drawdown = float(state["max_drawdown"])
        self.unpriced_marks = int(state["unpriced_marks"])
        self.daily_loss_breaches = int(state["daily_loss_breaches"])
        self.drawdown_breaches = int(state["drawdown_breaches"])

    def update(self, account: Account, prices: Mapping[str, float]) -> None:
        """Refresh peak/drawdown; call after fills or on each step.

        Skipped entirely when the valuation is incomplete — see
        :meth:`check_risk`. Recording a drawdown from a partial mark is how a
        reported -100% arises for a participant that never lost anything.
        """
        if account.unpriced_holdings(prices):
            self.unpriced_marks += 1
            return
        equity = account.equity(prices)
        if equity > self.peak_equity:
            self.peak_equity = equity
        if self.peak_equity > 0:
            dd = 1.0 - equity / self.peak_equity
            if dd > self.max_drawdown:
                self.max_drawdown = dd

    def check_risk(
        self,
        account: Account,
        prices: Mapping[str, float],
        limits: RiskLimits,
    ) -> CheckResult:
        """Return a failing CheckResult if a risk limit is breached.

        A risk limit is only meaningful against a complete valuation. If any
        held name is unmarked this bar, both tests below would measure the
        missing mark rather than the participant's risk, and a drawdown limit
        would gate it out of the run for a data gap. Marks are carried forward
        by ``MarketSimulation.prices``, so this should not fire; when it does,
        the honest answer is "cannot assess", not "breached".
        """
        unpriced = account.unpriced_holdings(prices)
        if unpriced:
            self.unpriced_marks += 1
            return CheckResult(True)

        equity = account.equity(prices)

        if limits.max_daily_loss_pct is not None and self.start_of_day_equity > 0:
            daily_loss = 1.0 - equity / self.start_of_day_equity
            if daily_loss > limits.max_daily_loss_pct:
                self.daily_loss_breaches += 1
                return CheckResult(
                    False,
                    f"daily loss {daily_loss:.3f} exceeds "
                    f"{limits.max_daily_loss_pct:.3f}",
                )

        if limits.max_drawdown_pct is not None and self.peak_equity > 0:
            dd = 1.0 - equity / self.peak_equity
            if dd > limits.max_drawdown_pct:
                self.drawdown_breaches += 1
                return CheckResult(
                    False,
                    f"drawdown {dd:.3f} exceeds {limits.max_drawdown_pct:.3f}",
                )

        return CheckResult(True)
