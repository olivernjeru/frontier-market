"""Every ``EventType`` member is one the simulation records.

An event type that nothing records tells a reader the simulation produces
events it never does (a pattern-detection alert, a settlement delivery). This
guard reads the package's modules and requires each member to appear as
``EventType.NAME`` in one of them.

Algorithm: a text search over the package's source files. Tests are skipped,
and so is ``infrastructure/event_store.py``, which defines the members and
shows one in its usage example; folders whose names start with an underscore
hold no importable module and are skipped too.
"""

from __future__ import annotations

import re
from pathlib import Path

import frontier_market as fm
from frontier_market.infrastructure.event_store import EventType

_ROOT = Path(fm.__file__).parent
_DEFINITION = _ROOT / "infrastructure" / "event_store.py"


def _recording_sources():
    """The text of every module that could record an event, by path."""
    out = {}
    for path in _ROOT.rglob("*.py"):
        parts = path.relative_to(_ROOT).parts
        if path == _DEFINITION or "tests" in parts:
            continue
        if any(p.startswith("_") for p in parts[:-1]):
            continue
        out[path] = path.read_text(encoding="utf-8")
    return out


def test_every_event_type_is_recorded_by_live_code():
    sources = _recording_sources()
    assert _ROOT / "simulation" / "loop.py" in sources
    unused = [
        member.name for member in EventType
        if not any(re.search(r"\bEventType\.%s\b" % member.name, text)
                   for text in sources.values())
    ]
    assert unused == [], f"event types nothing records: {unused}"
