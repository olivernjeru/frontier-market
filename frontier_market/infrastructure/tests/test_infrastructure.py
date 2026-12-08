"""
Unit tests for ``frontier_market.infrastructure``: EventStore.

The fixtures import their subjects directly, so a missing module fails these
tests instead of skipping them.
"""

import pytest


# ============================================================================
# EventStore Tests
# ============================================================================


class TestEventStore:
    """Tests of the event store."""

    @pytest.fixture(autouse=True)
    def setup(self):
        from frontier_market.infrastructure.event_store import EventStore

        self.EventStore = EventStore

    @pytest.mark.unit
    def test_instantiation(self):
        """EventStore should instantiate."""
        store = self.EventStore()
        assert store is not None

    @pytest.mark.unit
    def test_append_and_retrieve(self):
        """Should append events and retrieve them."""
        from frontier_market.infrastructure.event_store import EventType

        store = self.EventStore()
        store.append(
            event_type=EventType.ORDER_ACCEPTED,
            payload={"key": "value"},
            aggregate_id="test-001",
            aggregate_type="test",
        )
        events = store.query(event_type=EventType.ORDER_ACCEPTED)
        assert len(events) >= 1


def _two_runs():
    """A store holding two runs' events, interleaved: run ``a`` takes sequence
    numbers 1, 3, 5 and run ``b`` takes 2, 4, 6."""
    import datetime as dt

    from frontier_market.infrastructure.event_store import (
        EventStore,
        EventType,
    )

    store = EventStore()
    stamp = dt.datetime(2024, 6, 19, tzinfo=dt.timezone.utc)
    for i in range(3):
        for run in ("a", "b"):
            store.append(
                EventType.TRADE_EXECUTED, {"run": run, "i": i},
                aggregate_id=f"seat-{run}", aggregate_type="test",
                correlation_id=run, timestamp=stamp,
            )
    return store


def _held(store):
    return [(e.correlation_id, e.sequence_number) for e in store.query()]


@pytest.mark.unit
def test_a_correlation_id_with_no_events_matches_none():
    """The correlation filter applies when the id has no index entry too, so a
    run that has recorded nothing reads no other run's events."""
    store = _two_runs()
    assert store.get_correlated_events("absent") == []
    assert len(store.get_correlated_events("a")) == 3


@pytest.mark.unit
def test_replace_correlated_touches_only_the_run_it_replaces():
    """Restoring run ``a`` to its first event removes its later two, keeps run
    ``b``'s events and every index consistent, and sets the counter to the
    highest number the store still holds."""
    from frontier_market.infrastructure.event_store import EventType

    store = _two_runs()
    first_of_a = store.get_correlated_events("a")[:1]
    store.replace_correlated({"a"}, first_of_a)

    assert _held(store) == [("a", 1), ("b", 2), ("b", 4), ("b", 6)]
    assert [e.payload["i"] for e in store.get_correlated_events("b")] == [0, 1, 2]
    assert len(store.query(event_type=EventType.TRADE_EXECUTED)) == 4
    assert len(store.query(aggregate_type="test", aggregate_id="seat-a")) == 1
    nxt = store.append(
        EventType.TRADE_EXECUTED, {}, aggregate_id="seat-a",
        aggregate_type="test", correlation_id="a",
    )
    assert nxt.sequence_number == 7


@pytest.mark.unit
def test_replace_correlated_resets_the_counter_of_a_store_holding_one_run():
    from frontier_market.infrastructure.event_store import EventType

    store = _two_runs()
    store.replace_correlated({"b"}, [])
    store.replace_correlated({"a"}, store.get_correlated_events("a")[:2])
    assert _held(store) == [("a", 1), ("a", 3)]
    nxt = store.append(
        EventType.TRADE_EXECUTED, {}, aggregate_id="seat-a",
        aggregate_type="test", correlation_id="a",
    )
    assert nxt.sequence_number == 4


@pytest.mark.unit
def test_replace_correlated_refuses_another_runs_events_or_a_shared_number():
    """Each refusal leaves the store as it was."""
    store = _two_runs()
    before = _held(store)
    with pytest.raises(ValueError, match="not among the ids being replaced"):
        store.replace_correlated({"a"}, store.get_correlated_events("b"))
    assert _held(store) == before
    # Run b's number 2 given to an event of run c: two events would hold it.
    from dataclasses import replace

    stray = replace(store.get_correlated_events("b")[0], correlation_id="c")
    with pytest.raises(ValueError, match="would be held by two events, the first 2"):
        store.replace_correlated({"c"}, [stray])
    assert _held(store) == before
