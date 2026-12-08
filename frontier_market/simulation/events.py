"""
Simulation Event Log
====================

Thin wrapper over the reusable ``frontier_market.infrastructure.event_store.EventStore``
so a run's event stream is recorded for **event-sourced + counterfactual
replay**. Every step/fill/settlement is appended under one run correlation id;
events are tagged with the loop ``mode`` (full / fast-forward) so replay is
faithful.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from ..infrastructure.event_store import Event, EventStore, EventType

#: Namespace for seed-derived run ids. Fixed, so a run id is stable across
#: processes and installs. See :func:`run_id_for_seed`.
_RUN_ID_NAMESPACE = uuid.UUID("b2d4c8e0-91a7-5f36-8c14-3e9d7a5b0c62")


def run_id_for_seed(seed: int) -> str:
    """A ``run_id`` that is a pure function of the simulation seed.

    ``EventLog.run_id`` is the ``correlation_id`` on every event and therefore
    an input to every ``content_hash``. A random one would give two runs of the
    same seed different event identities while their numeric ledgers are
    bit-identical, so the event log could not be diffed against another run --
    which is most of the value of an event-sourced audit trail.

    Derived with the same uuid5 scheme as ``Event.create``'s ids, so it is
    stable across processes and installs rather than merely within one.
    """
    return uuid.uuid5(_RUN_ID_NAMESPACE, f"seed:{seed}").hex


@dataclass
class EventLog:
    """Records simulation events to an EventStore under one run id.

    ``run_id`` and ``clock`` are both reproducibility surfaces. Left at their
    defaults, the log takes a random id and wall-clock stamps;
    ``MarketSimulation`` supplies both so a seeded run's event stream is a pure
    function of its inputs. See :func:`run_id_for_seed`.

    One run id is one log: every event in the store under it is this log's.
    Two simulations recording under one run id in one store (one ``EventLog``
    passed to both, or two built with the same id) therefore read each other's
    events, and restoring either replaces both runs' events. Give each
    simulation its own run id, as ``MarketSimulation``'s default log does (its
    own store, a run id from the seed).
    """

    store: EventStore = field(default_factory=EventStore)
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    #: Returns the simulated timestamp for the next event, or ``None`` to fall
    #: back to the wall clock. Injected rather than read, because
    #: ``datetime.now()`` in an event stamp makes a replay non-comparable and
    #: puts a real-world date on a 1935 trade.
    clock: Optional[Callable[[], Optional[datetime]]] = None

    def record(
        self,
        event_type: EventType,
        payload: Dict[str, Any],
        aggregate_id: str = "market",
        mode: str = "full",
    ) -> Event:
        """Append an event tagged with the run id and loop mode."""
        return self.store.append(
            event_type=event_type,
            payload=payload,
            aggregate_id=aggregate_id,
            aggregate_type="fme_simulation",
            correlation_id=self.run_id,
            metadata={"mode": mode},
            timestamp=self.clock() if self.clock is not None else None,
        )

    def events(self) -> List[Event]:
        """All events for this run, in sequence order."""
        return self.store.get_correlated_events(self.run_id)

    # ------------------------------------------------------------- snapshot
    def snapshot(self) -> Dict[str, Any]:
        """This run's id and every event it holds, for :meth:`restore`.

        ``simulation.snapshot`` saves it with the rest of the run's state, so a
        restored simulation keeps its audit trail, ids and hashes included.
        """
        return {
            "run_id": self.run_id,
            "events": [e.to_dict() for e in self.events()],
        }

    def restore(self, snap: Dict[str, Any]) -> None:
        """Make this log the snapshot's: its run id and its events.

        The snapshot's events go back into the store with their original ids,
        hashes and sequence numbers (appending them again would mint new
        identities), in place of the store's events under this log's run id
        and the snapshot's. A restore into the simulation that took the
        snapshot (an ``atomic_steps`` rollback, or ``simulation.snapshot.restore``
        into the same object) therefore keeps no event of the days it undoes,
        and the store's sequence counter goes back with it, so the run records
        the same events, ids included, as a run that never went past the
        snapshot. Events of other runs in a shared store keep their place
        (``EventStore.replace_correlated``).

        Raises:
            ValueError: if the snapshot's run id differs from this log's and
                another log already records under it in this store (a branch
                restored into a shared store would replace that run's
                events), or if the snapshot's sequence numbers are held by
                another run in this store. Nothing is changed. Restore a
                branch into a simulation with its own store, as
                ``MarketSimulation`` builds by default.
        """
        run_id = snap.get("run_id", self.run_id)
        if run_id != self.run_id and self.store.get_correlated_events(run_id):
            raise ValueError(
                f"run id {run_id!r} already records in this log's store, so "
                "restoring this snapshot here would replace that run's events; "
                "restore it into a simulation with its own store (the default)"
            )
        events = [Event.from_dict(row) for row in snap.get("events") or []]
        self.store.replace_correlated({self.run_id, run_id}, events)
        self.run_id = run_id

    def of_type(self, event_type: EventType) -> List[Event]:
        return [e for e in self.events() if e.event_type == event_type]

    @property
    def fills(self) -> List[Event]:
        return self.of_type(EventType.TRADE_EXECUTED)

    def count(self) -> int:
        return len(self.events())
