"""
frontier_market infrastructure
==============================

Generic, domain-agnostic infrastructure the package depends on: event
sourcing, settlement risk and exact float sums. ``frontier_market`` is
**standalone**: nothing in
this package may import upward or sideways out of it, a rule enforced by
``frontier_market/tests/test_standalone.py``.

Modules
-------
- ``event_store``     — the in-memory event store. Backs the simulation
  ``EventLog`` and every ``EventType`` the loop records.
- ``settlement_risk`` — counterparty / delivery-failure risk (risk monitors).
- ``exact_sum``       — float totals rounded exactly (``math.fsum``), so a run
  gives the same bytes on every supported Python version; every float total in
  the package goes through it.

Every module here has a live production importer; that is the condition for
living here.

This file is load-bearing. ``simulation/loop.py``, ``simulation/events.py``,
``risk/engine.py`` and ``risk/report.py`` all reach ``event_store`` as
``from ..infrastructure.event_store import ...``, which executes this module
first. A re-export naming a module that is not there is an ``ImportError`` at
simulation import time, so any change to what lives in this directory must
edit this file in the same change.
"""

from .event_store import (
    Event,
    EventStore,
    EventType,
)
from .settlement_risk import (
    CounterpartyRisk,
    DeliveryFailureModel,
    MarginRequirement,
    SettlementRiskModel,
)
from .exact_sum import exact_sum

__all__ = [
    # Event sourcing
    "Event",
    "EventType",
    "EventStore",
    # Settlement risk
    "CounterpartyRisk",
    "SettlementRiskModel",
    "DeliveryFailureModel",
    "MarginRequirement",
    # Exact float sums
    "exact_sum",
]
