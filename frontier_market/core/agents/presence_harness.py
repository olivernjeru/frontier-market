"""
Quote-Presence Harness
======================

Drives quote-presence measurement across a trading session, and reports it.

The obligation model (:class:`~frontier_market.core.agents.formal.
QuoteObligation`) measures presence through ``tick_presence``, which is driven
by the datetime, so ``presence_pct`` and ``presence_compliant`` are measured
only while a session runs. This harness drives it, hung off
:mod:`frontier_market.core.intraday_session`.

The phase gate (the judgment call)
-----------------------------------
Presence is only accrued while the obligation actually applies:

    ELIGIBLE_PHASES = {REGULAR, CALL_TRADING}

``REGULAR`` is continuous trading (from 11 September 2006). ``CALL_TRADING`` is the
non-continuous window of the pre-electronic call-over eras, and the OTC dealer
era's open session. Pre-trading, opening/closing auctions and after-hours are
not accrued: a maker has no continuous-quoting obligation when the market is
shut or in auction, and measuring those would penalize an honest maker for the
market's own schedule. The obligation is defined over "continuous trading
time", which is what this set means in each era.

``QuoteObligation`` itself knows nothing about phases — it accrues whatever it
is told to. The gate therefore has to live here, which is precisely why this
belongs in the engine rather than in each consumer.

Two measurement modes
---------------------
- **Event-driven (preferred).** Register as a
  :class:`~frontier_market.core.intraday_session.SessionObserver`; the session
  reports each tick's ``elapsed_seconds`` and every phase change, and presence
  is accrued exposure-weighted. Because the weight is the elapsed time rather
  than a sample count, the result is insensitive to the driver's tick size.
- **Sampled fallback.** :meth:`PresenceHarness.tick` can be called directly by
  a caller that owns its own clock and cannot emit events.

Both paths funnel into the same accrual, so they cannot diverge.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence

from ..regulatory.trading_sessions import TradingSession

# Phases during which the continuous-quoting obligation applies.
ELIGIBLE_PHASES = frozenset({TradingSession.REGULAR, TradingSession.CALL_TRADING})


@dataclass
class TickerPresence:
    """Presence outcome for one maker on one ticker."""

    ticker: str
    presence_pct: float
    compliant: bool
    spread_violations: int
    quotes_submitted: int
    quotes_filled: int

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ticker": self.ticker,
            "presence_pct": self.presence_pct,
            "compliant": self.compliant,
            "spread_violations": self.spread_violations,
            "quotes_submitted": self.quotes_submitted,
            "quotes_filled": self.quotes_filled,
        }


@dataclass
class MakerPresence:
    """Presence outcome for one market maker across its assigned tickers."""

    maker_id: str
    tickers: Dict[str, TickerPresence] = field(default_factory=dict)

    @property
    def worst_ticker(self) -> Optional[str]:
        """The assigned ticker with the lowest presence — a maker is judged on
        its weakest obligation, not its average."""
        if not self.tickers:
            return None
        return min(self.tickers.values(), key=lambda t: t.presence_pct).ticker

    @property
    def compliant(self) -> bool:
        """Compliant only if every assigned ticker meets its floor."""
        return bool(self.tickers) and all(t.compliant for t in self.tickers.values())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "maker_id": self.maker_id,
            "compliant": self.compliant,
            "worst_ticker": self.worst_ticker,
            "tickers": {k: v.to_dict() for k, v in self.tickers.items()},
        }


@dataclass
class SessionPresenceReport:
    """Presence for every maker over one session."""

    date: date
    makers: Dict[str, MakerPresence] = field(default_factory=dict)
    eligible_seconds: float = 0.0

    @property
    def all_compliant(self) -> bool:
        return bool(self.makers) and all(m.compliant for m in self.makers.values())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "date": self.date.isoformat(),
            "eligible_seconds": self.eligible_seconds,
            "all_compliant": self.all_compliant,
            "makers": {k: v.to_dict() for k, v in self.makers.items()},
        }


@dataclass
class PresenceHarness:
    """Measures quote-obligation presence across a session.

    Args:
        simulator: duck-typed; needs ``get_order_book`` and ``securities``.
        market_makers: ``FormalMarketMaker`` instances (duck-typed: each needs
            ``mm_id`` and ``obligations: Dict[ticker, QuoteObligation]``).
        tick_seconds: only used by the sampled :meth:`tick` path; the
            event-driven path takes its exposure from the session.
    """

    simulator: Any
    market_makers: List[Any] = field(default_factory=list)
    tick_seconds: int = 60

    _eligible_seconds: float = field(default=0.0, repr=False)
    _last_sample: Optional[datetime] = field(default=None, repr=False)

    # ------------------------------------------------------------- lifecycle
    def start_session(self, current_time: datetime) -> None:
        """Reset every obligation's daily presence tally."""
        self._eligible_seconds = 0.0
        self._last_sample = current_time
        for maker in self.market_makers:
            for obligation in self._obligations(maker).values():
                obligation.start_session(current_time)

    # ------------------------------------------------- SessionObserver hooks
    def on_tick(
        self,
        simulator: Any,
        current_time: datetime,
        phase: TradingSession,
        elapsed_seconds: float,
    ) -> None:
        """Event-driven accrual (see :class:`SessionObserver`)."""
        self._accrue(current_time, phase, elapsed_seconds)

    def on_phase_change(
        self, old: TradingSession, new: TradingSession, at: datetime
    ) -> None:
        """Re-baseline at a phase boundary.

        Without this, an interval straddling the open would be attributed
        entirely to one phase. Resetting each obligation's internal clock at the
        boundary keeps ineligible time out of the denominator.
        """
        for maker in self.market_makers:
            for obligation in self._obligations(maker).values():
                obligation._last_compliant_check = at

    # ------------------------------------------------------ sampled fallback
    def tick(self, current_time: Optional[datetime] = None) -> None:
        """Sampled measurement step for callers driving their own clock.

        Exposure is the wall-clock gap since the previous sample (falling back
        to ``tick_seconds`` on the first call), so this stays exposure-weighted
        and agrees with the event-driven path.
        """
        sim = self.simulator
        now = current_time or sim.current_time
        if self._last_sample is None:
            elapsed = float(self.tick_seconds)
        else:
            elapsed = (now - self._last_sample).total_seconds()
        self._last_sample = now
        self._accrue(now, sim.trading_session, elapsed)

    # ---------------------------------------------------------------- accrual
    def _accrue(
        self, current_time: datetime, phase: TradingSession, elapsed_seconds: float
    ) -> None:
        if phase not in ELIGIBLE_PHASES or elapsed_seconds <= 0:
            # Ineligible phase: do not accrue, and re-baseline so the skipped
            # stretch is not charged to the next eligible tick.
            for maker in self.market_makers:
                for obligation in self._obligations(maker).values():
                    obligation._last_compliant_check = current_time
            return

        self._eligible_seconds += elapsed_seconds
        for maker in self.market_makers:
            for ticker, obligation in self._obligations(maker).items():
                obligation.tick_presence(
                    current_time, self._reference_price(ticker)
                )

    def _reference_price(self, ticker: str) -> float:
        """Best available reference price for compliance evaluation.

        Prefers the book's L1 mid. An empty book falls back to the simulator's
        ``reference_prices`` — by design not treated as missing data, because
        an empty book is exactly the state in which a maker is absent, and
        skipping it would let a maker earn presence by never quoting.

        ``Simulator.reference_prices`` is the authoritative fallback: it is seeded
        by ``add_security`` and kept current by fills and corporate actions.
        (An earlier version probed ``sim.securities[ticker]`` for
        ``last_price``/``reference_price``/``previous_close``; that member is a
        ``BoardManager``, which has NONE of them, so the chain always fell
        through to 0.0 and the caller divided by it. Returning 0.0 here is now
        genuinely "unknown", and callers must treat it as such.)
        """
        sim = self.simulator
        try:
            depth = sim.get_order_book(ticker)
        except Exception:
            depth = None
        if isinstance(depth, dict) and "error" not in depth:
            bids, asks = depth.get("bids") or [], depth.get("asks") or []
            if bids and asks:
                best_bid = bids[0].get("price") if isinstance(bids[0], dict) else None
                best_ask = asks[0].get("price") if isinstance(asks[0], dict) else None
                if best_bid and best_ask:
                    return (float(best_bid) + float(best_ask)) / 2.0
            last = depth.get("last_price") or depth.get("last_trade")
            if last:
                return float(last)
        ref = (getattr(sim, "reference_prices", None) or {}).get(ticker)
        if ref:
            return float(ref)
        # Last resort for duck-typed simulators that expose neither.
        board_mgr = (getattr(sim, "securities", None) or {}).get(ticker)
        for attr in ("last_price", "reference_price", "previous_close"):
            value = getattr(board_mgr, attr, None)
            if value:
                return float(value)
        return 0.0

    @staticmethod
    def _obligations(maker: Any) -> Dict[str, Any]:
        return getattr(maker, "obligations", {}) or {}

    # ----------------------------------------------------------------- report
    def report(self, session_date: Optional[date] = None) -> SessionPresenceReport:
        """Build the presence report for what has been measured so far."""
        rpt = SessionPresenceReport(
            date=session_date or self.simulator.current_time.date(),
            eligible_seconds=self._eligible_seconds,
        )
        for maker in self.market_makers:
            maker_id = getattr(maker, "mm_id", None) or getattr(maker, "id", "?")
            mp = MakerPresence(maker_id=maker_id)
            for ticker, ob in self._obligations(maker).items():
                mp.tickers[ticker] = TickerPresence(
                    ticker=ticker,
                    presence_pct=ob.presence_pct,
                    compliant=ob.presence_compliant,
                    spread_violations=ob.spread_violations,
                    quotes_submitted=ob.quotes_submitted,
                    quotes_filled=ob.quotes_filled,
                )
            rpt.makers[maker_id] = mp
        return rpt

    # ------------------------------------------------------------ persistence
    def snapshot_state(self) -> Dict[str, Any]:
        """Mid-session presence state (see ``simulation/snapshot.py``)."""
        return {
            "eligible_seconds": self._eligible_seconds,
            "makers": {
                getattr(m, "mm_id", "?"): {
                    t: ob._presence.snapshot_state()
                    for t, ob in self._obligations(m).items()
                }
                for m in self.market_makers
            },
        }

    def restore_state(self, state: Dict[str, Any]) -> None:
        """Reinstate presence captured by :meth:`snapshot_state`."""
        self._eligible_seconds = float(state.get("eligible_seconds", 0.0))
        saved = state.get("makers", {})
        for maker in self.market_makers:
            per_ticker = saved.get(getattr(maker, "mm_id", "?"), {})
            for ticker, ob in self._obligations(maker).items():
                if ticker in per_ticker:
                    ob._presence.restore_state(per_ticker[ticker])


__all__ = [
    "ELIGIBLE_PHASES",
    "MakerPresence",
    "PresenceHarness",
    "SessionPresenceReport",
    "TickerPresence",
]
