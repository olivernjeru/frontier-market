"""Shared fixtures for simulation tests: a small deterministic tape + roster."""

from __future__ import annotations

from datetime import date, timedelta
from typing import List

import pytest

from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.participants.participant import Participant
from frontier_market.simulation.tape import PriceTape

TICKERS = ["MZIM", "KIBE", "RAFA", "KAGA", "JIRA"]


@pytest.fixture
def tape() -> PriceTape:
    n = 20
    dates = [date(2024, 1, 1) + timedelta(days=i) for i in range(n)]
    closes = {t: [10.0 * (1.0 + 0.01 * i) for i in range(n)] for t in TICKERS}
    volumes = {t: [5_000_000.0] * n for t in TICKERS}
    return PriceTape(dates=dates, closes=closes, volumes=volumes)


@pytest.fixture(scope="session")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


@pytest.fixture
def roster_factory(registry):
    def _factory() -> List[Participant]:
        return [
            registry.build_participant("retail_1", "retail", capital=1_000_000),
            registry.build_participant("institutional_1", "institutional", capital=50_000_000),
            registry.build_participant("crowd_1", "crowdfunding_investor", capital=100_000),
        ]

    return _factory
