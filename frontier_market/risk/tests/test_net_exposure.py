"""Net-aware concentration tests.

A ``market_neutral`` archetype (the long/short hedger) has its aggregate sector
exposure measured NET, so a balanced book is not flagged; every other
participant keeps the gross measure byte-for-byte.
"""

from __future__ import annotations

import pytest

from frontier_market.risk.monitors.concentration import ConcentrationMonitor
from frontier_market.risk.monitors.base import RiskContext
from frontier_market.risk.state import RiskState
from frontier_market.participants.registry import get_participant_registry


PRICES = {"A": 100.0, "B": 100.0}
SECTORS = {"A": "BANKING", "B": "BANKING"}


@pytest.fixture(scope="module")
def registry():
    return get_participant_registry()


def _participant(registry, archetype, holdings):
    p = registry.build_participant("x", archetype, capital=1_000_000.0)
    p.account.holdings = dict(holdings)
    p.account.cost_basis = {t: 100.0 for t in holdings}
    return p


def _sector_signals(p):
    ctx = RiskContext(prices=PRICES, participants=[p], state=RiskState(),
                      sector_map=SECTORS)
    return [s for s in ConcentrationMonitor().evaluate(ctx)
            if s.kind == "sector_concentration"]


def test_balanced_hedged_book_not_flagged(registry):
    # long A, short B (same sector) -> net sector ~ 0.
    p = _participant(registry, "long_short_fund", {"A": 5000.0, "B": -5000.0})
    assert _sector_signals(p) == []


def test_non_hedged_gross_book_still_flagged(registry):
    # fund_manager can also short but is NOT market_neutral -> gross measure.
    p = _participant(registry, "fund_manager", {"A": 5000.0, "B": -5000.0})
    sigs = _sector_signals(p)
    assert sigs and sigs[0].value == pytest.approx(1.0)


def test_net_directional_hedged_book_still_flagged(registry):
    # A "market neutral" book that is actually net long both names is flagged.
    p = _participant(registry, "long_short_fund", {"A": 5000.0, "B": 5000.0})
    assert _sector_signals(p)
