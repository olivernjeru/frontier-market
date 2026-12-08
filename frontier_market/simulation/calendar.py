"""
Event Calendar
==============

One queryable calendar over everything date-shaped in a synthetic world:
Frontier public holidays (from the same :class:`MarketCalendar` settlement
uses), corporate-action ex-dates, MPC meeting days, news events, and
experimenter-scheduled custom entries.

This module composes world artifacts for experiment use;
``core/regulatory/calendar.py`` stays the pure business-day engine and is
consumed, not modified.

Injection tiers (how a scheduled event takes effect)
----------------------------------------------------
1. **Pre-generation (primary, recommended)** — pass
   ``extra_corporate_actions=[...]`` / ``extra_news_events=[...]`` to
   ``SyntheticMarket.generate``. Injected events are first-class: priced
   into the tape, persisted with the world, visible here via
   :meth:`EventCalendar.from_world`. Regenerating a daily-only world is
   fast, so the build-events -> regenerate -> run flow is the deterministic,
   replay-safe default for scripts and automated studies.
2. **Mid-simulation (constrained)** — ``MarketSimulation.inject_event``
   for effects that do not rewrite the tape: cash dividends, ticker trading
   halts, market closures, terminal halts. Snapshot-safe and event-logged;
   a counterfactual comparison must receive the same injection list.
3. **Price-affecting mid-simulation** — never mutate a tape in place;
   :func:`branch_tape_with_action` returns a NEW tape with a corporate
   action applied from a given index, to resume on (via snapshot/restore).
   Comparisons with the un-branched run beyond the branch point are invalid
   by design — that is the point of a branch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .tape import PriceTape
from ..core.corporate_actions import CorporateAction
from ..core.regulatory.calendar import MarketCalendar

KINDS = ("holiday", "corporate_action", "mpc", "news", "custom")

# Corporate-action fields surfaced into entry payloads (type-dependent).
_CA_PAYLOAD_FIELDS = (
    "dividend_per_share", "ratio_new", "ratio_old", "bonus_shares",
    "per_existing", "rights_price", "ratio_existing",
)


def _world_span(world: object) -> Optional[Tuple[date, date]]:
    """(first, last) date covered by a world's series, or None if empty."""
    for bars in (getattr(world, "prices", None) or {}).values():
        if bars:
            return bars[0].date, bars[-1].date
    rates = getattr(world, "policy_rates", None) or []
    if rates:
        return rates[0].date, rates[-1].date
    return None


@dataclass(frozen=True)
class CalendarEntry:
    """One dated calendar item."""

    date: date
    kind: str                       # one of KINDS
    ticker: Optional[str] = None
    payload: Dict[str, Any] = field(default_factory=dict)
    source: str = "user"            # "market_calendar" | "world" | "user"

    def _sort_key(self):
        return (self.date, self.kind, self.ticker or "", self.source)


class EventCalendar:
    """Sorted, queryable collection of :class:`CalendarEntry` items."""

    def __init__(self, entries: Optional[Sequence[CalendarEntry]] = None) -> None:
        self._entries: List[CalendarEntry] = sorted(
            entries or [], key=CalendarEntry._sort_key,
        )

    # ------------------------------------------------------------- builders
    @classmethod
    def from_world(
        cls,
        world: object,
        market_calendar: Optional[MarketCalendar] = None,
        include_holidays: bool = True,
    ) -> "EventCalendar":
        """Aggregate a ``SyntheticMarket``'s dated artifacts.

        Sources: Frontier holidays over the world's date span (via
        ``MarketCalendar``), ``world.corporate_actions`` (generated and
        pre-generation-injected — they are indistinguishable by design),
        MPC meeting days from ``world.policy_rates``, and
        ``world.news_events``.
        """
        entries: List[CalendarEntry] = []

        span = _world_span(world)
        if include_holidays and span is not None:
            cal = market_calendar or MarketCalendar()
            start, end = span
            for year in range(start.year, end.year + 1):
                for holiday in cal.get_holidays(year):
                    if start <= holiday <= end:
                        entries.append(CalendarEntry(
                            date=holiday, kind="holiday",
                            source="market_calendar",
                        ))

        for action in getattr(world, "corporate_actions", []) or []:
            payload: Dict[str, Any] = {"action_type": action.action_type.name}
            for name in _CA_PAYLOAD_FIELDS:
                if hasattr(action, name):
                    payload[name] = getattr(action, name)
            entries.append(CalendarEntry(
                date=action.ex_date, kind="corporate_action",
                ticker=action.ticker, payload=payload, source="world",
            ))

        for snap in getattr(world, "policy_rates", []) or []:
            if getattr(snap, "is_mpc_date", False):
                entries.append(CalendarEntry(
                    date=snap.date, kind="mpc",
                    payload={"rate": snap.rate}, source="world",
                ))

        for event in getattr(world, "news_events", []) or []:
            entries.append(CalendarEntry(
                date=event.date, kind="news", ticker=event.ticker,
                payload={
                    "kind": event.kind,
                    "scope": event.scope,
                    "headline": event.headline,
                    "surprise": event.surprise,
                },
                source="world",
            ))

        return cls(entries)

    # -------------------------------------------------------------- queries
    def __len__(self) -> int:
        return len(self._entries)

    def events_on(self, d: date, kind: Optional[str] = None) -> List[CalendarEntry]:
        return [
            e for e in self._entries
            if e.date == d and (kind is None or e.kind == kind)
        ]

    def events_between(
        self, start: date, end: date, kind: Optional[str] = None,
    ) -> List[CalendarEntry]:
        """Entries with ``start <= date <= end`` (both inclusive), sorted."""
        return [
            e for e in self._entries
            if start <= e.date <= end and (kind is None or e.kind == kind)
        ]

    def next_event(
        self,
        after: date,
        kind: Optional[str] = None,
        ticker: Optional[str] = None,
    ) -> Optional[CalendarEntry]:
        """First entry strictly after ``after`` matching the filters."""
        for e in self._entries:
            if e.date <= after:
                continue
            if kind is not None and e.kind != kind:
                continue
            if ticker is not None and e.ticker != ticker:
                continue
            return e
        return None

    def upcoming(
        self, d: date, horizon_days: int, kind: Optional[str] = None,
    ) -> List[CalendarEntry]:
        """Entries within ``[d, d + horizon_days]`` — what a behavior
        anticipating events (dividend capture, pre-MPC de-risking) reads."""
        return self.events_between(d, d + timedelta(days=horizon_days), kind=kind)

    # ------------------------------------------------------------ mutation
    def schedule_event(
        self,
        d: date,
        kind: str,
        payload: Optional[Dict[str, Any]] = None,
        ticker: Optional[str] = None,
        source: str = "user",
    ) -> CalendarEntry:
        """Add a custom entry (experiment bookkeeping / behavior signals).

        Note: this records the event on the calendar only — it does not, by
        itself, change prices or ledgers. Pair it with tier 1 (regenerate
        the world with ``extra_*``) or tier 2 (``inject_event`` on the
        running simulation) for an effect; see the module docstring.
        """
        if kind not in KINDS:
            raise ValueError(f"kind must be one of {KINDS}, got {kind!r}")
        entry = CalendarEntry(
            date=d, kind=kind, ticker=ticker,
            payload=dict(payload or {}), source=source,
        )
        self._entries.append(entry)
        self._entries.sort(key=CalendarEntry._sort_key)
        return entry

    # ----------------------------------------------------------- export
    def to_records(self) -> List[Dict[str, Any]]:
        """JSON-ready rows (for display, persistence, or DataFrames)."""
        return [
            {
                "date": e.date.isoformat(),
                "kind": e.kind,
                "ticker": e.ticker,
                "payload": dict(e.payload),
                "source": e.source,
            }
            for e in self._entries
        ]


# ---------------------------------------------------------------------------
# Tape branching (price-affecting mid-sim events, tier 3)
# ---------------------------------------------------------------------------


def branch_tape_with_action(
    tape: PriceTape, action: CorporateAction, from_index: int,
) -> PriceTape:
    """A NEW tape with ``action``'s price adjustment applied from
    ``from_index`` onward (the original tape is never mutated).

    Uses the same factor math as the world generator's
    ``apply_to_daily_prices``: ``factor = adjusted_reference_price(prev) /
    prev`` where ``prev`` is the close at ``from_index - 1``. Resume a
    simulation on the branched tape from a snapshot taken at or before
    ``from_index``. A near-1.0 factor returns an equivalent copy.
    """
    if not 1 <= from_index < len(tape):
        raise ValueError(
            f"from_index must be in [1, {len(tape) - 1}], got {from_index}"
        )
    ticker = action.ticker
    if ticker not in tape.closes:
        raise ValueError(f"ticker {ticker!r} not on the tape")
    prev_close = tape.closes[ticker][from_index - 1]
    if prev_close <= 0:
        raise ValueError(f"non-positive prior close {prev_close} for {ticker}")
    adjusted = action.adjusted_reference_price(prev_close)
    factor = adjusted / prev_close
    if factor <= 0:
        raise ValueError(f"invalid adjustment factor {factor}")

    def _scaled(by_ticker):
        """Copy every series, scaling ``ticker``'s from ``from_index`` on.

        Every price series, not just closes. A corporate
        action re-denominates the whole bar; scaling the close alone left the
        branched tape internally impossible. Measured on a 2:1 split with a
        flat 98/100/102 bar: close 100.0 -> 50.0 while low stayed **98.0** and
        high **102.0**, i.e. the session low above its own close.

        It is not cosmetic. The resting-order ledger detects crossings from
        ``highs``/``lows``, so on a branched tape every resting SELL looked
        crossed (high 102 against post-split prices near 50) and no resting BUY
        ever did -- the branch corrupted the exact mechanism it exists to let
        you study.
        """
        out = {t: list(s) for t, s in by_ticker.items()}
        series = out.get(ticker)
        if series is not None:
            out[ticker] = (
                series[:from_index] + [v * factor for v in series[from_index:]]
            )
        return out

    # The history-only warmup prefix is carried through unscaled: it sits
    # entirely before ``from_index`` (i.e. before the ex-date), and the
    # in-run branch leaves pre-ex-date closes unscaled too. Dropping it would
    # silently blind long-lookback signals on the branched tape.
    return PriceTape(
        dates=list(tape.dates),
        closes=_scaled(tape.closes),
        volumes={t: list(s) for t, s in tape.volumes.items()},
        highs=_scaled(tape.highs),
        lows=_scaled(tape.lows),
        opens=_scaled(tape.opens),
        warmup_dates=list(tape.warmup_dates),
        warmup_closes={t: list(s) for t, s in tape.warmup_closes.items()},
        warmup_volumes={t: list(s) for t, s in tape.warmup_volumes.items()},
    )


__all__ = [
    "KINDS",
    "CalendarEntry",
    "EventCalendar",
    "branch_tape_with_action",
]
