# frontier_market is standalone: nothing here may import upward.
"""
Event store
===========

The in-memory event store behind the simulation's ``EventLog``
(``simulation/events.py``).

- Events are immutable: ``Event`` is a frozen dataclass.
- Events are ordered: each carries a strictly increasing sequence number.
- Events are only appended, except by ``replace_correlated``, which restores
  one run's events from a snapshot and removes the ones it recorded since.
- Event identities are deterministic when the caller passes a correlation id
  and a timestamp, as the simulation's ``EventLog`` does: ``event_id`` is
  derived from the correlation id and the sequence number, and
  ``content_hash`` from the event's content, so two runs of the same seed
  record identical events. Without them the correlation id is random and the
  timestamp is the wall clock.
- ``query`` filters by type, aggregate, correlation id, sequence range and time
  range, through indices kept on append.

A run is replayed by re-running its seed and inputs (``simulation/replay.py``),
not from its events.

Usage:
------
>>> import datetime as dt
>>> from frontier_market.infrastructure import EventStore, EventType
>>> store = EventStore()
>>> event = store.append(
...     EventType.ORDER_ACCEPTED,
...     {"ticker": "AAA", "side": "BUY", "quantity": 1000, "price": 45.50},
...     aggregate_id="order-1", aggregate_type="order", correlation_id="run-1",
...     timestamp=dt.datetime(2025, 1, 2, tzinfo=dt.timezone.utc),
... )
>>> orders = store.query(event_type=EventType.ORDER_ACCEPTED)
"""

from __future__ import annotations

import json
import hashlib
import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional
import uuid


#: Namespace for deterministic ``event_id`` derivation. A fixed UUID5 namespace
#: (not generated at import) so ids are stable across processes, installs and
#: package versions. See ``Event.create``.
_EVENT_ID_NAMESPACE = uuid.UUID("6f0f5f4a-2f5e-5b3a-9d21-6a1c0f7e2b84")


class EventType(Enum):
    """
    The events the simulation records.

    - ORDER_*: an order accepted to rest, modified, canceled or expired, and an
      order or intent refused (``ORDER_REJECTED``)
    - TRADE_EXECUTED: a booked fill
    - CORPORATE_ACTION_APPLIED, BUYBACK_EXECUTED: a corporate action's effect on
      a holder, and an issuer's buyback fill
    - TRADING_HALTED: a halt of one security, of the market for a day, or of
      the run
    - MARKET_OPENED, MARKET_CLOSED: each trading day's open and close (and a
      close with the reason ``index20_circuit_breaker`` when the index breaker
      ends the run)
    - IMPACT_CAP_SATURATED: a fill whose modeled impact the cap truncated
    - RISK_*: the market-risk engine (``risk/``)
    """

    # Order Lifecycle
    ORDER_ACCEPTED = "order.accepted"
    ORDER_REJECTED = "order.rejected"
    ORDER_CANCELED = "order.canceled"
    ORDER_MODIFIED = "order.modified"
    ORDER_EXPIRED = "order.expired"

    # Trade Execution
    TRADE_EXECUTED = "trade.executed"

    # Corporate Actions
    CORPORATE_ACTION_APPLIED = "corporate_action.applied"
    BUYBACK_EXECUTED = "corporate_action.buyback_executed" # issuer buyback fill

    # Halts
    TRADING_HALTED = "circuit.trading_halted"

    # Market Sessions
    MARKET_OPENED = "market.opened"
    MARKET_CLOSED = "market.closed"
    # Emitted when an order's modeled price impact exceeds
    # ExecutionConfig.max_impact and is therefore truncated by the cap: the
    # fill is still booked in full at the capped concession, so this event is
    # the audit trail for "this fill was larger than the market could absorb".
    IMPACT_CAP_SATURATED = "market.impact_cap_saturated"

    # Market Risk Management (the ``risk`` package's engine)
    RISK_BREACH_DETECTED = "risk.breach_detected"        # a monitor flagged a breach
    RISK_MITIGATION_APPLIED = "risk.mitigation_applied"  # engine applied a mitigation
    RISK_DECISION_RECORDED = "risk.decision_recorded"    # supervised channel decision (record-and-replay)


@dataclass(frozen=True)
class Event:
    """
    Immutable event record.

    Events are the fundamental unit of state change in the system.
    They are immutable (frozen=True) and carry a hash of their content.

    Attributes:
        event_id: Deterministic identifier (UUID5 of the correlation id and
            sequence number; see ``create``)
        sequence_number: Strictly ordered sequence number
        event_type: Type of event (see EventType enum)
        timestamp: When the event occurred (UTC)
        correlation_id: Links related events together
        causation_id: Event that caused this event
        aggregate_id: Entity this event belongs to (e.g., order_id, agent_id)
        aggregate_type: Type of aggregate (e.g., "order", "position", "agent")
        payload: Event-specific data
        metadata: Additional context (user, system info, etc.)
        content_hash: SHA-256 hash of the event's content
    """

    event_id: str
    sequence_number: int
    event_type: EventType
    timestamp: datetime
    correlation_id: str
    causation_id: Optional[str]
    aggregate_id: str
    aggregate_type: str
    payload: Dict[str, Any]
    metadata: Dict[str, Any]
    content_hash: str

    @classmethod
    def create(
        cls,
        event_type: EventType,
        payload: Dict[str, Any],
        sequence_number: int,
        aggregate_id: str,
        aggregate_type: str,
        correlation_id: Optional[str] = None,
        causation_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        timestamp: Optional[datetime] = None,
    ) -> "Event":
        """
        Factory method to create a new event.

        Args:
            event_type: Type of event
            payload: Event-specific data
            sequence_number: Global sequence number
            aggregate_id: ID of the aggregate this event belongs to
            aggregate_type: Type of aggregate
            correlation_id: Links related events (auto-generated if None)
            causation_id: Event that caused this one
            metadata: Additional context
            timestamp: Event time (defaults to now)

        Returns:
            New immutable Event
        """
        ts = timestamp or datetime.now(timezone.utc)
        corr_id = correlation_id or str(uuid.uuid4())
        # Derived, not random. ``event_id`` feeds ``content_hash`` below, so a
        # random id would give two runs of the same seed different event
        # identities and hashes while their numeric ledgers are bit-identical,
        # and the event log could not be compared between runs.
        #
        # (correlation_id, sequence_number) already identifies an event
        # uniquely within a store: the sequence number is monotonic per store
        # and the correlation id separates runs. Hashing that pair with uuid5
        # keeps the UUID shape and the uniqueness while making the value a pure
        # function of the run, so an identical-seed replay produces identical
        # event ids. Random ids remain available by passing an explicit
        # ``correlation_id`` that itself varies.
        event_id = str(uuid.uuid5(_EVENT_ID_NAMESPACE, f"{corr_id}:{sequence_number}"))
        meta = metadata or {}

        # Add standard metadata
        meta.setdefault("created_at", ts.isoformat())
        meta.setdefault("version", "1.0")

        # Compute content hash for integrity verification
        content = {
            "event_id": event_id,
            "sequence_number": sequence_number,
            "event_type": event_type.value,
            "timestamp": ts.isoformat(),
            "correlation_id": corr_id,
            "causation_id": causation_id,
            "aggregate_id": aggregate_id,
            "aggregate_type": aggregate_type,
            "payload": payload,
        }
        content_hash = hashlib.sha256(
            json.dumps(content, sort_keys=True, default=str).encode()
        ).hexdigest()

        return cls(
            event_id=event_id,
            sequence_number=sequence_number,
            event_type=event_type,
            timestamp=ts,
            correlation_id=corr_id,
            causation_id=causation_id,
            aggregate_id=aggregate_id,
            aggregate_type=aggregate_type,
            payload=payload,
            metadata=meta,
            content_hash=content_hash,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert event to dictionary for serialization."""
        return {
            "event_id": self.event_id,
            "sequence_number": self.sequence_number,
            "event_type": self.event_type.value,
            "timestamp": self.timestamp.isoformat(),
            "correlation_id": self.correlation_id,
            "causation_id": self.causation_id,
            "aggregate_id": self.aggregate_id,
            "aggregate_type": self.aggregate_type,
            "payload": self.payload,
            "metadata": self.metadata,
            "content_hash": self.content_hash,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Event":
        """Reconstruct event from dictionary."""
        return cls(
            event_id=data["event_id"],
            sequence_number=data["sequence_number"],
            event_type=EventType(data["event_type"]),
            timestamp=datetime.fromisoformat(data["timestamp"]),
            correlation_id=data["correlation_id"],
            causation_id=data.get("causation_id"),
            aggregate_id=data["aggregate_id"],
            aggregate_type=data["aggregate_type"],
            payload=data["payload"],
            metadata=data.get("metadata", {}),
            content_hash=data["content_hash"],
        )



@dataclass
class EventStore:
    """
    Thread-safe, in-memory event store.

    - Writes append (``append``); a restore replaces one run's events
      (``replace_correlated``). An event never changes once stored.
    - Thread-safe concurrent access
    - Queries by type, aggregate, correlation id, sequence and time range
    """

    # Internal state
    _events: List[Event] = field(default_factory=list)
    _sequence_counter: int = field(default=0)
    _lock: threading.RLock = field(default_factory=threading.RLock)

    # Indices for fast queries
    _by_type: Dict[EventType, List[int]] = field(default_factory=dict)
    _by_aggregate: Dict[str, List[int]] = field(default_factory=dict)
    _by_correlation: Dict[str, List[int]] = field(default_factory=dict)

    def append(
        self,
        event_type: EventType,
        payload: Dict[str, Any],
        aggregate_id: str,
        aggregate_type: str,
        correlation_id: Optional[str] = None,
        causation_id: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        timestamp: Optional[datetime] = None,
    ) -> Event:
        """
        Append a new event to the store.

        Every event a run records comes through here, with the next sequence
        number.

        Args:
            event_type: Type of event
            payload: Event-specific data
            aggregate_id: ID of the aggregate
            aggregate_type: Type of aggregate
            correlation_id: Links related events
            causation_id: Event that caused this one
            metadata: Additional context
            timestamp: Event time. Defaults to the wall clock, which is wrong
                for a simulated event -- it stamps a 1935 trade with today's
                date and makes two identical-seed runs produce different
                ``content_hash`` values. A simulator should pass its own clock
                (``simulation.events.EventLog`` does).

        Returns:
            The created Event
        """
        with self._lock:
            self._sequence_counter += 1
            seq = self._sequence_counter

            event = Event.create(
                event_type=event_type,
                payload=payload,
                sequence_number=seq,
                aggregate_id=aggregate_id,
                aggregate_type=aggregate_type,
                correlation_id=correlation_id,
                causation_id=causation_id,
                metadata=metadata,
                timestamp=timestamp,
            )

            self._events.append(event)
            self._index_event(event, len(self._events) - 1)

            return event

    def _index_event(self, event: Event, idx: int) -> None:
        """Add event to indices for fast queries."""
        # By type
        if event.event_type not in self._by_type:
            self._by_type[event.event_type] = []
        self._by_type[event.event_type].append(idx)

        # By aggregate
        agg_key = f"{event.aggregate_type}:{event.aggregate_id}"
        if agg_key not in self._by_aggregate:
            self._by_aggregate[agg_key] = []
        self._by_aggregate[agg_key].append(idx)

        # By correlation
        if event.correlation_id not in self._by_correlation:
            self._by_correlation[event.correlation_id] = []
        self._by_correlation[event.correlation_id].append(idx)

    def replace_correlated(
        self, correlation_ids: Iterable[str], events: Iterable[Event]
    ) -> None:
        """Replace the events of ``correlation_ids`` with ``events``.

        For ``EventLog.restore``: a simulation restored from a snapshot gets
        the snapshot's events back, with their ids, hashes and sequence
        numbers, and loses the events it recorded after the snapshot. Events
        under any other correlation id keep their content and order. The store
        stays in sequence order with every index rebuilt, and the sequence
        counter is set to the highest number the store then holds, so the next
        ``append`` takes the number it would have taken had the removed events
        never been recorded.

        Raises:
            ValueError: if an event in ``events`` has a correlation id not in
                ``correlation_ids``, or if two events would share a sequence
                number (a snapshot from another store whose numbers another
                run in this store already holds). The store is then unchanged.
        """
        replaced = set(correlation_ids)
        incoming = list(events)
        stray = sorted({e.correlation_id for e in incoming} - replaced)
        if stray:
            raise ValueError(
                f"events with correlation ids {stray} are not among the ids "
                f"being replaced ({sorted(replaced)})"
            )
        with self._lock:
            merged = sorted(
                [e for e in self._events if e.correlation_id not in replaced]
                + incoming,
                key=lambda e: e.sequence_number,
            )
            shared = sorted({
                a.sequence_number for a, b in zip(merged, merged[1:])
                if a.sequence_number == b.sequence_number
            })
            if shared:
                raise ValueError(
                    f"{len(shared)} sequence number(s) would be held by two "
                    f"events, the first {shared[0]}; a store holds one event "
                    "per sequence number"
                )
            self._events = []
            self._by_type = {}
            self._by_aggregate = {}
            self._by_correlation = {}
            for event in merged:
                self._events.append(event)
                self._index_event(event, len(self._events) - 1)
            self._sequence_counter = merged[-1].sequence_number if merged else 0

    def query(
        self,
        event_type: Optional[EventType] = None,
        aggregate_type: Optional[str] = None,
        aggregate_id: Optional[str] = None,
        correlation_id: Optional[str] = None,
        from_sequence: Optional[int] = None,
        to_sequence: Optional[int] = None,
        from_time: Optional[datetime] = None,
        to_time: Optional[datetime] = None,
        limit: Optional[int] = None,
    ) -> List[Event]:
        """
        Query events with filters.

        All filters are AND-ed together.

        Args:
            event_type: Filter by event type
            aggregate_type: Filter by aggregate type
            aggregate_id: Filter by aggregate ID
            correlation_id: Filter by correlation ID
            from_sequence: Start from this sequence number
            to_sequence: End at this sequence number
            from_time: Events after this time
            to_time: Events before this time
            limit: Maximum events to return

        Returns:
            List of matching events
        """
        with self._lock:
            # Start with all events or indexed subset
            if correlation_id and correlation_id in self._by_correlation:
                indices = self._by_correlation[correlation_id]
                candidates = [self._events[i] for i in indices]
            elif event_type and event_type in self._by_type:
                indices = self._by_type[event_type]
                candidates = [self._events[i] for i in indices]
            elif aggregate_type and aggregate_id:
                agg_key = f"{aggregate_type}:{aggregate_id}"
                if agg_key in self._by_aggregate:
                    indices = self._by_aggregate[agg_key]
                    candidates = [self._events[i] for i in indices]
                else:
                    candidates = []
            else:
                candidates = list(self._events)

            # Apply filters
            results = []
            for event in candidates:
                if correlation_id and event.correlation_id != correlation_id:
                    continue
                if event_type and event.event_type != event_type:
                    continue
                if aggregate_type and event.aggregate_type != aggregate_type:
                    continue
                if aggregate_id and event.aggregate_id != aggregate_id:
                    continue
                if from_sequence and event.sequence_number < from_sequence:
                    continue
                if to_sequence and event.sequence_number > to_sequence:
                    continue
                if from_time and event.timestamp < from_time:
                    continue
                if to_time and event.timestamp > to_time:
                    continue
                results.append(event)
                if limit and len(results) >= limit:
                    break

            return results

    def get_correlated_events(self, correlation_id: str) -> List[Event]:
        """Get all events with same correlation ID."""
        return self.query(correlation_id=correlation_id)




