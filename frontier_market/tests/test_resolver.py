"""
Tests for engine/resolver.py (effective-date resolution).

Validates:
- _parse: None, str, date passthrough
- is_active: effective_from/effective_to filtering, status=projected
- resolve_effective_item: picks latest active item
"""

from __future__ import annotations

import pytest
import datetime as dt

from frontier_market.engine.resolver import _parse, is_active, resolve_effective_item


class TestParse:
    def test_none(self):
        assert _parse(None) is None

    def test_false(self):
        assert _parse(False) is None

    def test_date_passthrough(self):
        d = dt.date(2025, 1, 1)
        assert _parse(d) is d

    def test_string_iso(self):
        assert _parse("2025-06-15") == dt.date(2025, 6, 15)

    def test_unknown_type(self):
        assert _parse(12345) is None


class TestIsActive:
    def test_dict_active_within_range(self):
        item = {"effective_from": "2024-01-01", "effective_to": "2025-12-31"}
        assert is_active(item, dt.date(2025, 6, 1))

    def test_dict_before_effective_from(self):
        item = {"effective_from": "2025-01-01"}
        assert not is_active(item, dt.date(2024, 6, 1))

    def test_dict_after_effective_to(self):
        item = {"effective_to": "2024-12-31"}
        assert not is_active(item, dt.date(2025, 1, 1))

    def test_dict_no_dates_always_active(self):
        item = {}
        assert is_active(item, dt.date(2025, 1, 1))

    def test_projected_excluded_by_default(self):
        item = {"status": "projected", "effective_from": "2025-01-01"}
        assert not is_active(item, dt.date(2025, 6, 1))

    def test_projected_included_when_requested(self):
        item = {"status": "projected", "effective_from": "2025-01-01"}
        assert is_active(item, dt.date(2025, 6, 1), include_projected=True)


class TestResolveEffectiveItem:
    def test_picks_latest_active(self):
        items = [
            {"effective_from": "2020-01-01", "effective_to": "2022-12-31", "val": "old"},
            {"effective_from": "2023-01-01", "effective_to": "2025-12-31", "val": "new"},
        ]
        result = resolve_effective_item(items, dt.date(2024, 6, 1))
        assert result["val"] == "new"

    def test_returns_none_when_no_match(self):
        items = [
            {"effective_from": "2030-01-01", "val": "future"},
        ]
        assert resolve_effective_item(items, dt.date(2025, 1, 1)) is None

    def test_empty_list(self):
        assert resolve_effective_item([], dt.date(2025, 1, 1)) is None

    def test_single_item_active(self):
        items = [{"effective_from": "2020-01-01", "val": "only"}]
        result = resolve_effective_item(items, dt.date(2025, 1, 1))
        assert result["val"] == "only"

    def test_projected_excluded(self):
        items = [
            {"effective_from": "2025-01-01", "status": "projected", "val": "proj"},
        ]
        assert resolve_effective_item(items, dt.date(2025, 6, 1)) is None

    def test_projected_included(self):
        items = [
            {"effective_from": "2025-01-01", "status": "projected", "val": "proj"},
        ]
        result = resolve_effective_item(
            items, dt.date(2025, 6, 1), include_projected=True
        )
        assert result["val"] == "proj"
