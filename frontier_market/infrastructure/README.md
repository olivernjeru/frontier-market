# `frontier_market/infrastructure`

Generic infrastructure `frontier_market` needs, owned by this package, so it is
**standalone** — its source imports nothing outside `frontier_market` (enforced
by [`../tests/test_standalone.py`](../tests/test_standalone.py)).

| Module | Used by | What it provides |
| --- | --- | --- |
| `event_store.py` | `simulation/events.py` (the sim `EventLog`), `simulation/loop.py`, `risk/engine.py`, `risk/report.py` | `EventType` (the 15 events the simulation records, incl. `BUYBACK_EXECUTED`; `tests/test_event_types_are_recorded.py` fails on a member no module records), `Event`, `EventStore` (in memory, indexed; events are appended, and a restore replaces one run's events with a snapshot's). |
| `settlement_risk.py` | `risk/monitors/settlement.py` | `SettlementRiskModel` (+ counterparty/margin types). |
| `exact_sum.py` | every float total in the package (fees, equity, index weights, returns, volumes; 61 call sites in 27 modules) | `exact_sum`: the sum, rounded exactly with `math.fsum` when any item is a float, otherwise the built-in `sum()` and its result type. Python 3.12 made the built-in sum of floats compensated and 3.11 adds left to right, so totals reached through `sum()` differed in the last bit between versions; through `exact_sum` a run gives the same bytes on 3.11, 3.12 and 3.13. `simulation/tests/test_run_fingerprint.py` checks the frozen fingerprints with the built-in replaced by left-to-right addition. `core/regulatory/` imports nothing else in the package, so its one float total calls `math.fsum` directly. |

**A live production importer is the condition for living here.**

## `__init__.py` is load-bearing

Every live consumer reaches these modules as
`from ..infrastructure.event_store import ...`, which imports the
`infrastructure` **package** first and therefore executes `__init__.py`. A
re-export naming a module that is not present is an `ImportError` when
`simulation/loop.py` is imported. Any change to what lives in this directory
must edit `__init__.py` in the same change.
