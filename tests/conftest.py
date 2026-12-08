"""
Shared Test Fixtures
====================

Common fixtures and configuration for all test modules.
"""

import pytest
from datetime import date, datetime
from pathlib import Path
from typing import Any


# ============================================================================
# Markers
# ============================================================================


def pytest_configure(config):
    """Configure custom pytest markers."""
    config.addinivalue_line("markers", "unit: Unit tests for individual components")
    config.addinivalue_line(
        "markers", "integration: Integration tests for cross-module interaction"
    )
    config.addinivalue_line("markers", "regression: Regression tests for bug fixes")
    config.addinivalue_line("markers", "stress: Stress tests for high-volume scenarios")
    config.addinivalue_line("markers", "slow: Slow tests that should be skipped in CI")


# ============================================================================
# Timeline fixtures
# ============================================================================


@pytest.fixture(scope="function")
def timeline_2020():
    """Timeline for 2020 (modern era)."""
    from frontier_market.core import get_timeline

    return get_timeline(date(2020, 6, 15))


@pytest.fixture(scope="function")
def timeline_2000():
    """Timeline for 2000 (early era)."""
    from frontier_market.core import get_timeline

    return get_timeline(date(2000, 6, 15))


# ============================================================================
# Engine fixtures
# ============================================================================


@pytest.fixture(scope="function")
def fee_engine():
    """FeeEngine instance for testing."""
    from frontier_market.frictions.fees import FeeEngine

    return FeeEngine()
