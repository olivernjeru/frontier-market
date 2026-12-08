"""
SLB Matching Engine
===================

Implements automatic matching.

Priority:
    Borrowing requests: highest fee rate first, FIFO tiebreak
    Lending requests:   lowest fee rate first, FIFO tiebreak

All 6 matching criteria must be satisfied:
    1. Same security
    2. Both requests active
    3. Max borrowing rate ≥ Min lending rate
    4. If borrower disallows multiple lenders: borrow qty ≤ available lend qty
    5. If lender disallows multiple borrowers: available borrow qty ≥ lend qty
    6. Borrowing min duration ≤ lending max duration

Post-match:
    - A loan (``SLBTransaction``) is recorded under a unique reference; the
      collateral and the borrowed shares are booked on the participant's
      ``Account`` by ``SLBMarket``
    - SLB Transaction Agreement formed (irrevocable)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from .core import (
    DEFAULT_SLB_DATE,
    SLBRequest,
    SLBRequestSide,
    SLBTransaction,
    SLBTransactionStatus,
    MIN_SLB_QUANTITY,
)


@dataclass
class SLBMatchingEngine:
    """
    Matches borrowing and lending requests for FME SLB.

    Eligible securities limited to Index 20 constituents.
    """

    # Active requests by side
    borrow_requests: List[SLBRequest] = field(default_factory=list)
    lend_requests: List[SLBRequest] = field(default_factory=list)

    # Matched transactions
    transactions: Dict[str, SLBTransaction] = field(default_factory=dict)

    # Eligible tickers (INDEX-20 constituents)
    eligible_tickers: List[str] = field(default_factory=list)

    # Collateral manager reference

    # Simulated trade date, set per bar by the driver (``SLBMarket`` does this
    # in ``seed_lenders`` / ``accrue_daily``). Loan start and return dates are
    # stamped from this.
    #
    # ``None`` falls back to ``DEFAULT_SLB_DATE`` -- a fixed, documented date --
    # never to today, which would stamp a 1995 or 2035 simulation's loans with
    # the wall clock and give the same seed different loan dates on different
    # days; this matches the ``DEFAULT_FEE_DATE`` convention in
    # ``frictions/fees.py``.
    current_date: Optional[date] = None

    # Transactions issued so far. Ids are counter-derived (``SLB-00000001``), so
    # the same seed gives the same ids in every process. A snapshot carries the
    # counter with the transactions it issued (``snapshot_state``), so a restore
    # sets both back together and one run never issues an id twice.
    _txn_seq: int = field(default=0, repr=False)

    def submit_request(
        self,
        request: SLBRequest,
        current_prices: Dict[str, float],
    ) -> tuple[bool, str]:
        """
        Submit a borrowing or lending request.

        Validates eligibility, then attempts automatic matching.

        Returns:
            (accepted, reason)
        """
        # Validate eligible security
        if self.eligible_tickers and request.ticker not in self.eligible_tickers:
            return False, f"{request.ticker} not eligible for SLB (not INDEX-20 constituent)"

        if request.side == SLBRequestSide.BORROW:
            self.borrow_requests.append(request)
        else:
            self.lend_requests.append(request)

        # Attempt automatic matching
        self._run_matching(current_prices)

        return True, ""

    def _run_matching(self, current_prices: Dict[str, float]) -> None:
        """
        Run automatic matching algorithm.

        Sort borrows by highest rate (desc), FIFO tiebreak.
        Sort lends by lowest rate (asc), FIFO tiebreak.
        Match if all 6 criteria satisfied.
        """
        # Sort active borrow requests: highest rate first, then FIFO
        active_borrows = sorted(
            [r for r in self.borrow_requests if r.is_active and r.remaining_quantity >= MIN_SLB_QUANTITY],
            key=lambda r: (-r.fee_rate, r.created_at or datetime.min),
        )

        # Sort active lend requests: lowest rate first, then FIFO
        active_lends = sorted(
            [r for r in self.lend_requests if r.is_active and r.remaining_quantity >= MIN_SLB_QUANTITY],
            key=lambda r: (r.fee_rate, r.created_at or datetime.min),
        )

        for borrow in active_borrows:
            if borrow.remaining_quantity < MIN_SLB_QUANTITY:
                continue

            for lend in active_lends:
                if lend.remaining_quantity < MIN_SLB_QUANTITY:
                    continue

                if self._criteria_met(borrow, lend):
                    self._execute_match(borrow, lend, current_prices)

                    if borrow.remaining_quantity < MIN_SLB_QUANTITY:
                        break

    def _criteria_met(self, borrow: SLBRequest, lend: SLBRequest) -> bool:
        """
        Check all 6 matching criteria.
        """
        # 1. Same security
        if borrow.ticker != lend.ticker:
            return False

        # 2. Both active
        if not borrow.is_active or not lend.is_active:
            return False

        # 3. Rate compatibility: borrower's max rate ≥ lender's min rate
        if borrow.fee_rate < lend.fee_rate:
            return False

        # 4. If borrower disallows multiple lenders
        if not borrow.allow_multiple and borrow.remaining_quantity > lend.remaining_quantity:
            return False

        # 5. If lender disallows multiple borrowers
        if not lend.allow_multiple and lend.remaining_quantity > borrow.remaining_quantity:
            return False

        # 6. Duration compatibility
        if borrow.duration_days > lend.duration_days:
            return False

        return True

    def _execute_match(
        self,
        borrow: SLBRequest,
        lend: SLBRequest,
        current_prices: Dict[str, float],
    ) -> None:
        """Execute a match, creating an SLB transaction."""
        matched_qty = min(borrow.remaining_quantity, lend.remaining_quantity)
        if matched_qty < MIN_SLB_QUANTITY:
            return

        # The agreed rate is the lender's rate, the lowest it accepts.
        agreed_rate = lend.fee_rate

        today = self.current_date or DEFAULT_SLB_DATE
        # A bad duration raises: a loan must not silently fall due the day it starts.
        return_date = today + timedelta(days=borrow.duration_days)

        self._txn_seq += 1
        txn_id = f"SLB-{self._txn_seq:08d}"
        if txn_id in self.transactions:
            raise ValueError(f"duplicate SLB transaction id {txn_id!r}")

        transaction = SLBTransaction(
            transaction_id=txn_id,
            borrower_agent_id=borrow.agent_id,
            lender_agent_id=lend.agent_id,
            borrower_client_id=borrow.client_id,
            lender_client_id=lend.client_id,
            ticker=borrow.ticker,
            quantity=matched_qty,
            agreed_rate=agreed_rate,
            start_date=today,
            return_date=return_date,
        )

        self.transactions[txn_id] = transaction

        # Update remaining quantities
        borrow.remaining_quantity -= matched_qty
        lend.remaining_quantity -= matched_qty

        # Deactivate fully filled requests
        if borrow.remaining_quantity < MIN_SLB_QUANTITY:
            borrow.is_active = False
        if lend.remaining_quantity < MIN_SLB_QUANTITY:
            lend.is_active = False

    # ------------------------------------------------------------- snapshot
    def snapshot_state(self) -> dict:
        """The book a run builds, as plain data: both request lists (each
        request with what remains of it), the transactions in the order they
        matched, the engine's date and its transaction counter. The eligible
        tickers are configuration and stay out."""
        return {
            "borrow_requests": [_request_row(r) for r in self.borrow_requests],
            "lend_requests": [_request_row(r) for r in self.lend_requests],
            "transactions": [_transaction_row(t) for t in self.transactions.values()],
            "current_date": (
                self.current_date.isoformat() if self.current_date is not None else None
            ),
            "txn_seq": self._txn_seq,
        }

    def restore_state(self, state: dict) -> None:
        """Reinstate :meth:`snapshot_state`, replacing the whole book."""
        self.borrow_requests = [_request_from_row(r) for r in state["borrow_requests"]]
        self.lend_requests = [_request_from_row(r) for r in state["lend_requests"]]
        self.transactions = {}
        for row in state["transactions"]:
            txn = _transaction_from_row(row)
            self.transactions[txn.transaction_id] = txn
        self.current_date = (
            date.fromisoformat(state["current_date"]) if state["current_date"] else None
        )
        self._txn_seq = int(state["txn_seq"])


def _request_row(r: SLBRequest) -> dict:
    return {
        "request_id": r.request_id,
        "agent_id": r.agent_id,
        "client_id": r.client_id,
        "side": r.side.name,
        "ticker": r.ticker,
        "quantity": r.quantity,
        "fee_rate": r.fee_rate,
        "duration_days": r.duration_days,
        "allow_multiple": r.allow_multiple,
        "expiry_date": r.expiry_date.isoformat() if r.expiry_date is not None else None,
        "created_at": r.created_at.isoformat() if r.created_at is not None else None,
        "is_active": r.is_active,
        "remaining_quantity": r.remaining_quantity,
    }


def _request_from_row(row: dict) -> SLBRequest:
    request = SLBRequest(
        request_id=row["request_id"],
        agent_id=row["agent_id"],
        client_id=row["client_id"],
        side=SLBRequestSide[row["side"]],
        ticker=row["ticker"],
        quantity=int(row["quantity"]),
        fee_rate=row["fee_rate"],
        duration_days=int(row["duration_days"]),
        allow_multiple=row["allow_multiple"],
        expiry_date=(
            date.fromisoformat(row["expiry_date"]) if row["expiry_date"] else None
        ),
        created_at=(
            datetime.fromisoformat(row["created_at"]) if row["created_at"] else None
        ),
        is_active=row["is_active"],
    )
    # Set after construction: ``__post_init__`` reads a remaining quantity of 0
    # as "not given" and would refill a request that matched in full.
    request.remaining_quantity = int(row["remaining_quantity"])
    return request


def _transaction_row(t: SLBTransaction) -> dict:
    return {
        "transaction_id": t.transaction_id,
        "borrower_agent_id": t.borrower_agent_id,
        "lender_agent_id": t.lender_agent_id,
        "borrower_client_id": t.borrower_client_id,
        "lender_client_id": t.lender_client_id,
        "ticker": t.ticker,
        "quantity": t.quantity,
        "agreed_rate": t.agreed_rate,
        "start_date": t.start_date.isoformat(),
        "return_date": t.return_date.isoformat(),
        "status": t.status.name,
        "adjusted_quantity": t.adjusted_quantity,
    }


def _transaction_from_row(row: dict) -> SLBTransaction:
    return SLBTransaction(
        transaction_id=row["transaction_id"],
        borrower_agent_id=row["borrower_agent_id"],
        lender_agent_id=row["lender_agent_id"],
        borrower_client_id=row["borrower_client_id"],
        lender_client_id=row["lender_client_id"],
        ticker=row["ticker"],
        quantity=int(row["quantity"]),
        agreed_rate=row["agreed_rate"],
        start_date=date.fromisoformat(row["start_date"]),
        return_date=date.fromisoformat(row["return_date"]),
        status=SLBTransactionStatus[row["status"]],
        adjusted_quantity=row["adjusted_quantity"],
    )
