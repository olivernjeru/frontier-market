"""
SLB Market — short-selling orchestration
========================================

Wires the SLB engine (`SLBMatchingEngine`, `ShortSellingManager`,
`CollateralManager`, `SLBFeeCalculator`) into a single service that lets a
participant open, carry, and cover **covered short sales** against the
participant's :class:`~frontier_market.participants.substrate.account.Account`.

Model (the lending and short-selling rules FME follows; sources document,
section 4):
- Covered short only: shares must be borrowed first. Borrowing uses full
  two-sided matching (`SLBMatchingEngine`) against **synthetic lender** supply
  with finite, replenished inventory — a borrow can fail when supply is
  exhausted.
- 110% collateral (`COLLATERAL_RATIO`) locked from the participant's own cash,
  daily mark-to-market with margin calls/penalties, daily borrow fee into PnL.
- Eligibility = Index-20 constituents only; allowed from 29 December 2017; a
  10% short position cap per participant; CMR suspension. All Regulatory rules are gated by ``enforce_rules``
  (a research toggle that relaxes them).

The matching engine does rate matching only; collateral is the ``Account``'s
responsibility here, keeping equity deterministic with a single collateral
ledger.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional, Set, Tuple

from .collateral import CollateralManager
from .core import (
    MAX_LOAN_DAYS,
    MIN_SLB_QUANTITY,
    SLBRequest,
    SLBRequestSide,
)
from .fees import SLBFeeCalculator
from .matching import SLBMatchingEngine
from .short_selling import MAX_PARTICIPANT_SHORT, ShortSellingManager

# Covered short selling is permitted from the regulations' publication, 29
# December 2017, the date of the official supplement that prints them (sources
# document, section 4, and its Method).
SHORT_SELLING_EFFECTIVE_DATE = date(2017, 12, 29)

DEFAULT_BASE_LEND_RATE = 0.02      # 2% annualized lending rate
DEFAULT_BORROWER_MAX_RATE = 0.10   # borrower's acceptable max rate
DEFAULT_LENDABLE_FRACTION = 0.05   # 5% of issued shares lendable per security
_SYN_LENDER_AGENT = "SYN_LENDER"


@dataclass
class SLBMarket:
    """Short-selling / securities-borrowing service for the exchange."""

    eligible_tickers: Set[str] = field(default_factory=set)
    shares_issued: Dict[str, int] = field(default_factory=dict)
    base_lend_rate: float = DEFAULT_BASE_LEND_RATE
    borrower_max_rate: float = DEFAULT_BORROWER_MAX_RATE
    lendable_fraction: float = DEFAULT_LENDABLE_FRACTION
    loan_days: int = MAX_LOAN_DAYS
    enabled: bool = True
    enforce_rules: bool = True # research toggle: relax rule eligibility/era/caps

    matching: SLBMatchingEngine = field(default_factory=SLBMatchingEngine)
    shorts: ShortSellingManager = field(default_factory=ShortSellingManager)
    collateral: CollateralManager = field(default_factory=CollateralManager)
    fees: SLBFeeCalculator = field(default_factory=SLBFeeCalculator)

    # per (participant_id, ticker): collateral currently locked for that short
    _posted: Dict[Tuple[str, str], float] = field(default_factory=dict, repr=False)
    margin_calls: List[dict] = field(default_factory=list, repr=False)
    # Requests issued so far: ids are counter-derived (``LEND-00000001``), so
    # the same seed gives the same ids in every process. A snapshot carries the
    # counter with the requests it issued, so a restore sets both back together
    # and one run never issues an id twice.
    _request_seq: int = field(default=0, repr=False)

    def __post_init__(self) -> None:
        self.eligible_tickers = {t.upper() for t in self.eligible_tickers}
        self.shares_issued = {k.upper(): v for k, v in self.shares_issued.items()}
        # Rule mode restricts matching to Index-20; the research toggle removes the
        # restriction (empty list = no eligibility check in the matching engine).
        self.matching.eligible_tickers = (
            list(self.eligible_tickers) if self.enforce_rules else []
        )
        self.shorts.shares_issued = dict(self.shares_issued)

    def _borrowable_tickers(self) -> Set[str]:
        """Tickers with lendable supply: Index-20 in rule mode, else any issued."""
        return self.eligible_tickers if self.enforce_rules else set(self.shares_issued)

    def _next_request_id(self, prefix: str) -> str:
        """``<prefix>-<n>``, from the market's request counter."""
        self._request_seq += 1
        return f"{prefix}-{self._request_seq:08d}"

    @classmethod
    def for_world(cls, world: object, **kwargs) -> "SLBMarket":
        """Build an SLBMarket from a SyntheticMarket: Index-20 (SYN-20)
        constituents as eligible tickers and securities' outstanding shares as
        issued shares."""
        indices = getattr(world, "indices", {}) or {}
        syn20 = indices.get("SYN-20")
        eligible = set(syn20.tickers) if syn20 is not None else set()
        shares = {
            s.ticker: getattr(s, "outstanding_shares", 0)
            for s in getattr(world, "securities", [])
        }
        return cls(eligible_tickers=eligible, shares_issued=shares, **kwargs)

    # ----------------------------------------------------------- lender supply
    def seed_lenders(
        self, prices: Dict[str, float], sim_date: Optional[date] = None
    ) -> None:
        """Top up synthetic lender inventory to target for each eligible ticker.

        Lendable target = ``lendable_fraction`` × issued shares. Called per day.

        ``sim_date`` is the simulated trading date, forwarded to the matching
        engine, which stamps loan start / return dates from it. Pass it: the
        fallback is a fixed constant rather than today, but a loan stamped with
        ``DEFAULT_SLB_DATE`` inside a 1990s run is still wrong.
        """
        if sim_date is not None:
            self.matching.current_date = sim_date
        # Sorted: a set's order varies between processes, and each request
        # takes the next id.
        for ticker in sorted(self._borrowable_tickers()):
            issued = self.shares_issued.get(ticker, 0)
            target = int(issued * self.lendable_fraction)
            if target < MIN_SLB_QUANTITY:
                continue
            available = self._lendable(ticker)
            gap = target - available
            if gap < MIN_SLB_QUANTITY:
                continue
            req = SLBRequest(
                request_id=self._next_request_id("LEND"),
                agent_id=_SYN_LENDER_AGENT,
                client_id=_SYN_LENDER_AGENT,
                side=SLBRequestSide.LEND,
                ticker=ticker,
                quantity=gap,
                fee_rate=self.base_lend_rate,
                duration_days=self.loan_days,
            )
            self.matching.lend_requests.append(req)

    def _lendable(self, ticker: str) -> int:
        return sum(
            r.remaining_quantity
            for r in self.matching.lend_requests
            if r.is_active and r.ticker == ticker
        )

    # ----------------------------------------------------------------- gates
    def short_allowed_on(self, sim_date: date) -> bool:
        if not self.enabled:
            return False
        if self.enforce_rules and sim_date < SHORT_SELLING_EFFECTIVE_DATE:
            return False
        return True

    def validate(
        self,
        participant_id: str,
        ticker: str,
        quantity: int,
        sim_date: date,
        can_short_sell: bool,
    ) -> Tuple[bool, str]:
        """Pre-trade gate (used by ConstraintSet + open_short)."""
        ticker = ticker.upper()
        if not can_short_sell:
            return False, "archetype not permitted to short-sell"
        if not self.short_allowed_on(sim_date):
            return False, "short-selling not permitted (disabled or before 29 December 2017)"
        if self.enforce_rules and self.eligible_tickers and ticker not in self.eligible_tickers:
            return False, f"{ticker} not Index-20 eligible for SLB"
        if ticker in self.shorts.suspended_tickers or self.shorts.global_suspension:
            return False, f"short-selling suspended for {ticker}"
        if self.enforce_rules and quantity < MIN_SLB_QUANTITY:
            return False, f"short below SLB minimum {MIN_SLB_QUANTITY}"
        if self.enforce_rules:
            issued = self.shares_issued.get(ticker, 0)
            position = self.shorts.participant_short(participant_id, ticker)
            if issued and position + quantity > issued * MAX_PARTICIPANT_SHORT:
                return False, "would exceed the 10% short position cap"
        return True, ""

    def locate(
        self, participant_id: str, ticker: str, quantity: int, sim_date: date,
    ) -> Tuple[bool, str]:
        """Whether ``quantity`` shares of ``ticker`` can be borrowed today: the
        pre-trade rules (:meth:`validate`) and the day's lendable supply.

        The check a short sale passes when the order is placed. Collateral is
        checked when the short opens, at fill (:meth:`can_open_short`).
        """
        ticker = ticker.upper()
        ok, reason = self.validate(participant_id, ticker, quantity, sim_date, True)
        if not ok:
            return False, reason
        if self._lendable(ticker) < quantity:
            return False, "insufficient lendable inventory"
        return True, ""

    def can_open_short(
        self,
        account,
        ticker: str,
        quantity: int,
        price: float,
        fee: float,
        sim_date: date,
        *,
        long_sold: float = 0.0,
        cash: Optional[float] = None,
    ) -> Tuple[bool, str]:
        """Every condition :meth:`open_short` checks, without borrowing or
        booking anything.

        A sell books its long part (``long_sold`` shares) before its short part
        opens, so ``cash`` is the account's cash after that long sale (default:
        its cash now). The account holds one net position per name, so the
        short opens only if nothing long remains after the long sale.
        """
        ticker = ticker.upper()
        ok, reason = self.validate(account.participant_id, ticker, quantity, sim_date, True)
        if not ok:
            return False, reason
        if self.matching.eligible_tickers and ticker not in self.matching.eligible_tickers:
            return False, f"{ticker} not eligible for SLB"
        self.seed_lenders({ticker: price})
        if self._lendable(ticker) < quantity:
            return False, "insufficient lendable inventory"
        if account.holdings.get(ticker, 0.0) - long_sold > 1e-9:
            return False, f"long position in {ticker} still open"
        required = self.collateral.calculate_required_collateral(quantity, price)
        available = account.cash if cash is None else cash
        if available + (quantity * price - fee) + 1e-9 < required:
            return False, "insufficient collateral for short"
        return True, ""

    # ------------------------------------------------------------ open short
    def open_short(
        self,
        account,
        ticker: str,
        quantity: int,
        price: float,
        fee: float,
        sim_date: date,
        can_short_sell: bool,
    ) -> Tuple[bool, str]:
        """Borrow + open a covered short on ``account``. Returns (ok, reason).

        Every condition is checked (:meth:`can_open_short`) before anything is
        borrowed, so a refused short leaves no loan behind.
        """
        ticker = ticker.upper()
        participant_id = account.participant_id
        if not can_short_sell:
            return False, "archetype not permitted to short-sell"
        ok, reason = self.can_open_short(account, ticker, quantity, price, fee, sim_date)
        if not ok:
            return False, reason
        required = self.collateral.calculate_required_collateral(quantity, price)

        # Borrow via full two-sided matching against synthetic lenders.
        before = set(self.matching.transactions)
        borrow = SLBRequest(
            request_id=self._next_request_id("BORROW"),
            agent_id=participant_id,
            client_id=participant_id,
            side=SLBRequestSide.BORROW,
            ticker=ticker,
            quantity=quantity,
            fee_rate=self.borrower_max_rate,
            duration_days=self.loan_days,
        )
        accepted, why = self.matching.submit_request(borrow, {ticker: price})
        if not accepted:
            return False, why or "borrow rejected"
        new_txn_ids = [t for t in self.matching.transactions if t not in before]
        matched = sum(self.matching.transactions[t].quantity for t in new_txn_ids)
        if matched < quantity:
            # can_open_short checked the lendable supply, so a short match means
            # the check and the matching engine disagree. Fail loudly: the loans
            # already matched cannot be unwound here.
            raise RuntimeError(
                f"borrow of {quantity} {ticker} matched {matched} after the "
                "supply check passed"
            )

        # Book the short on the ledger (locks collateral from cash).
        # can_open_short tested both conditions apply_short_open refuses on (a
        # long position left; free cash plus proceeds short of the collateral)
        # on the same cash, so a refusal means the two disagree. Fail loudly:
        # the loans are already matched.
        if not account.apply_short_open(ticker, quantity, price, fee, required):
            raise RuntimeError(
                f"the account refused a short of {quantity} {ticker} after its "
                "checks passed"
            )

        self.shorts.open_position(participant_id, ticker, quantity, new_txn_ids[0])
        self._posted[(participant_id, ticker)] = self._posted.get((participant_id, ticker), 0.0) + required
        return True, ""

    # ----------------------------------------------------------- cover short
    def on_cover(self, account, ticker: str, covered_qty: int, short_mag_before: float) -> None:
        """Update SLB state after ``account.apply_buy`` has covered a short.

        Releases collateral pro-rata, closes the short position, and returns the
        borrowed inventory to the lending pool.
        """
        ticker = ticker.upper()
        pid = account.participant_id
        key = (pid, ticker)
        posted = self._posted.get(key, 0.0)
        if short_mag_before > 0:
            release = posted * (covered_qty / short_mag_before)
        else:
            release = posted
        account.release_collateral(release)
        self._posted[key] = max(0.0, posted - release)
        self.shorts.close_position(pid, ticker, covered_qty)
        if self._posted[key] <= 1e-9:
            self._posted.pop(key, None)
        # Return borrowed inventory to the synthetic lender pool.
        #
        # The 100-share minimum is a rule about what size of request the market
        # accepts, not a license to invent inventory: rounding a 1-share cover
        # up to the minimum would put 100 shares back into the lendable pool
        # and inflate borrowable supply. A sub-minimum return is therefore
        # dropped rather than rounded up. The
        # shares are not lost: the borrower's position is already closed above,
        # and the synthetic pool is topped back up to its target by
        # ``seed_lenders`` on the next bar.
        returned = int(covered_qty)
        if returned >= MIN_SLB_QUANTITY:
            self.matching.lend_requests.append(
                SLBRequest(
                    request_id=self._next_request_id("RETURN"),
                    agent_id=_SYN_LENDER_AGENT,
                    client_id=_SYN_LENDER_AGENT,
                    side=SLBRequestSide.LEND,
                    ticker=ticker,
                    quantity=returned,
                    fee_rate=self.base_lend_rate,
                    duration_days=self.loan_days,
                )
            )

    # ------------------------------------------------------------ daily MTM
    def accrue_daily(
        self,
        accounts: Dict[str, object],
        prices: Dict[str, float],
        sim_date: date,
    ) -> None:
        """Daily borrow-fee accrual + collateral mark-to-market / margin calls."""
        # Keep the matching engine's clock in step even if the driver only
        # calls this entry point.
        self.matching.current_date = sim_date
        for (pid, ticker), posted in list(self._posted.items()):
            account = accounts.get(pid)
            if account is None:
                continue
            qty = -account.holdings.get(ticker, 0.0)  # short magnitude (>= 0)
            if qty <= 0:
                continue
            price = prices.get(ticker, 0.0)
            if price <= 0:
                continue

            # Daily borrow fee (S*P*R*D/365, D=1).
            daily_fee = self.fees.gross_lending_fee(int(qty), price, self.base_lend_rate, 1)
            account.accrue_borrow_fee(daily_fee)

            # Mark-to-market collateral (110% of current value).
            required = self.collateral.calculate_required_collateral(int(qty), price)
            delta = required - posted
            if delta > 1e-9:
                lock = min(delta, max(account.cash, 0.0))
                account.post_collateral(lock)
                posted += lock
                shortfall = delta - lock
                if shortfall > 1e-6:
                    penalty = self.collateral.calculate_margin_call_penalty(shortfall)
                    account.accrue_borrow_fee(penalty)
                    self.margin_calls.append(
                        {"participant": pid, "ticker": ticker, "date": sim_date.isoformat(),
                         "shortfall": shortfall, "penalty": penalty}
                    )
            elif delta < -1e-9:
                account.release_collateral(-delta)
                posted += delta
            self._posted[(pid, ticker)] = posted

    # ----------------------------------------------------------- suspension
    def suspend_ticker(self, ticker: str) -> None:
        self.shorts.suspend_ticker(ticker.upper())

    def aggregate_short_pct(self, ticker: str) -> float:
        return self.shorts.get_aggregate_short_pct(ticker.upper())

    # ------------------------------------------------------------- snapshot
    def snapshot(self) -> dict:
        """Everything a run changes: collateral, short positions with their
        loans, suspensions, margin calls, the request counter and the matching
        engine's book (requests, loans, its date and loan counter)."""
        return {
            "posted": {f"{p}|{t}": v for (p, t), v in self._posted.items()},
            "positions": {
                tk: {h: pos.quantity for h, pos in hp.items()}
                for tk, hp in self.shorts.positions.items()
            },
            "position_loans": {
                tk: {h: pos.borrowing_transaction_id for h, pos in hp.items()}
                for tk, hp in self.shorts.positions.items()
            },
            "suspended": list(self.shorts.suspended_tickers),
            "global_suspension": self.shorts.global_suspension,
            "unknown_issuance_checks": self.shorts.unknown_issuance_checks,
            "margin_calls": list(self.margin_calls),
            "request_seq": self._request_seq,
            "matching": self.matching.snapshot_state(),
        }

    def restore(self, snap: dict) -> None:
        """Reinstate :meth:`snapshot`. A section the snapshot lacks leaves that
        state as it is; a position without a recorded loan names it
        ``"restored"``."""
        from .short_selling import ShortPosition

        self._posted = {
            (k.split("|", 1)[0], k.split("|", 1)[1]): v
            for k, v in snap.get("posted", {}).items()
        }
        loans = snap.get("position_loans", {})
        self.shorts.positions = {
            tk: {
                h: ShortPosition(
                    holder_id=h, ticker=tk, quantity=q,
                    borrowing_transaction_id=loans.get(tk, {}).get(h, "restored"),
                )
                for h, q in hp.items()
            }
            for tk, hp in snap.get("positions", {}).items()
        }
        self.shorts.suspended_tickers = set(snap.get("suspended", []))
        self.shorts.global_suspension = snap.get("global_suspension", False)
        if "unknown_issuance_checks" in snap:
            self.shorts.unknown_issuance_checks = snap["unknown_issuance_checks"]
        self.margin_calls = list(snap.get("margin_calls", []))
        if "request_seq" in snap:
            self._request_seq = int(snap["request_seq"])
        if snap.get("matching") is not None:
            self.matching.restore_state(snap["matching"])
