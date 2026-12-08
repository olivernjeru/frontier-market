"""
Tests for Securities Registry.

Uses a synthetic YAML fixture (not the real securities.yaml) to avoid
coupling tests to external data changes.

Validates:
- Loading from YAML
- Look-up by ticker (get, __getitem__, __contains__)
- Collection helpers (all, tickers, by_sector, by_segment, active)
- Index constituents
- Reference prices extraction
- Sector mapping
"""

from __future__ import annotations

import pytest
import tempfile
from pathlib import Path

import yaml

from frontier_market.core.regulatory.listing_segment import ListingSegment
from frontier_market.core.data.securities_registry import SecuritiesRegistry


@pytest.fixture
def registry_yaml(tmp_path):
    """Create a synthetic securities.yaml for testing."""
    data = {
        "securities": [
            {
                "ticker": "KIBE",
                "segment": "MAIN_RESTRICTED",
                "isin": "ZZ0000000001",
                "name": "Synthetic Co KIBE",
                "sector": "Banking",
                "outstanding_shares": 3200000000,
                "reference_price": 42.0,
                "foreign_cap": 0.75,
                "status": "active",
            },
            {
                "ticker": "MZIM",
                "segment": "MAIN_UNRESTRICTED",
                "isin": "ZZ0000000002",
                "name": "Synthetic Co MZIM",
                "sector": "Telecom",
                "outstanding_shares": 40065000000,
                "reference_price": 20.0,
                "status": "active",
            },
            {
                "ticker": "PALM",
                "segment": "MAIN_RESTRICTED",
                "name": "Synthetic Co PALM",
                "sector": "Manufacturing",
                "outstanding_shares": 790000000,
                "reference_price": 150.0,
                "status": "suspended",
            },
            {
                "ticker": "SMEG",
                "segment": "GROWTH_RESTRICTED",
                "name": "SME Corp",
                "sector": "Technology",
                "outstanding_shares": 50000000,
                "reference_price": 5.0,
                "status": "active",
            },
        ],
        "index_constituents": {
            "fme_20_core": {
                "tickers": ["KIBE", "MZIM"],
            },
            "all_share": {
                "tickers": ["KIBE", "MZIM", "PALM"],
            },
        },
    }
    yaml_path = tmp_path / "securities.yaml"
    with open(yaml_path, "w") as f:
        yaml.dump(data, f)
    return yaml_path


@pytest.fixture
def registry(registry_yaml):
    return SecuritiesRegistry(yaml_path=registry_yaml)


class TestRegistryLoading:
    def test_loads_all_securities(self, registry):
        assert len(registry) == 4

    def test_repr(self, registry):
        r = repr(registry)
        assert "4 securities" in r


class TestLookup:
    def test_get_existing(self, registry):
        listing = registry.get("KIBE")
        assert listing is not None
        assert listing.ticker == "KIBE"
        assert listing.segment == ListingSegment.MAIN_RESTRICTED

    def test_get_case_insensitive(self, registry):
        assert registry.get("kibe") is not None

    def test_get_missing(self, registry):
        assert registry.get("NONEXIST") is None

    def test_getitem(self, registry):
        listing = registry["MZIM"]
        assert listing.name == "Synthetic Co MZIM"

    def test_getitem_keyerror(self, registry):
        with pytest.raises(KeyError):
            registry["NOPE"]

    def test_contains(self, registry):
        assert "KIBE" in registry
        assert "MISSING" not in registry


class TestCollections:
    def test_all_returns_sorted(self, registry):
        all_listings = registry.all()
        tickers = [s.ticker for s in all_listings]
        assert tickers == sorted(tickers)

    def test_tickers(self, registry):
        tickers = registry.tickers()
        assert "KIBE" in tickers
        assert "MZIM" in tickers
        assert tickers == sorted(tickers)

    def test_by_sector(self, registry):
        banking = registry.by_sector("Banking")
        assert len(banking) == 1
        assert banking[0].ticker == "KIBE"

    def test_by_sector_empty(self, registry):
        assert registry.by_sector("Nonexistent") == []

    def test_sectors(self, registry):
        sectors = registry.sectors()
        assert "Banking" in sectors
        assert "Telecom" in sectors

    def test_by_segment(self, registry):
        mims_r = registry.by_segment(ListingSegment.MAIN_RESTRICTED)
        tickers = {s.ticker for s in mims_r}
        assert "KIBE" in tickers
        assert "PALM" in tickers

    def test_active_excludes_suspended(self, registry):
        active = registry.active()
        tickers = {s.ticker for s in active}
        assert "PALM" not in tickers
        assert "KIBE" in tickers


class TestIndexConstituents:
    def test_index_tickers(self, registry):
        index20 = registry.index_tickers("fme_20_core")
        assert "KIBE" in index20
        assert "MZIM" in index20

    def test_index_names(self, registry):
        names = registry.index_names()
        assert "fme_20_core" in names
        assert "all_share" in names

    def test_missing_index(self, registry):
        assert registry.index_tickers("nonexistent") == []


class TestReferencePrices:
    def test_reference_prices(self, registry):
        prices = registry.reference_prices()
        assert prices["KIBE"] == 42.0
        assert prices["MZIM"] == 20.0

    def test_reference_prices_excludes_zero(self, registry_yaml):
        # Modify YAML to include a zero-price entry
        with open(registry_yaml, "r") as f:
            data = yaml.safe_load(f)
        data["securities"].append({
            "ticker": "ZERO",
            "segment": "MAIN_RESTRICTED",
            "reference_price": 0.0,
            "status": "active",
        })
        with open(registry_yaml, "w") as f:
            yaml.dump(data, f)
        reg = SecuritiesRegistry(yaml_path=registry_yaml)
        assert "ZERO" not in reg.reference_prices()


class TestShippedSecuritiesFile:
    """The shipped config/market_data/securities.yaml is internally consistent."""

    def test_every_index_member_is_a_listed_security(self):
        registry = SecuritiesRegistry()
        assert registry.index_names(), "the shipped file defines no index"
        for name in registry.index_names():
            members = registry.index_tickers(name)
            assert len(members) == len(set(members)), f"{name} repeats a member"
            missing = [t for t in members if t not in registry]
            assert not missing, f"{name} lists securities that are not listed: {missing}"

    def test_the_index_modules_take_their_members_from_the_file(self):
        from frontier_market.core.indices.index20 import DEFAULT_INDEX20_CONSTITUENTS
        from frontier_market.core.indices.index25 import DEFAULT_INDEX25_CONSTITUENTS

        registry = SecuritiesRegistry()
        assert DEFAULT_INDEX20_CONSTITUENTS == registry.index_tickers("fme_20_core")
        assert DEFAULT_INDEX25_CONSTITUENTS == registry.index_tickers("fme_25_core")

    def test_the_shipped_file_is_the_synthetic_factorys_output(self):
        """Every value in securities.yaml comes from the seeded synthetic factory."""
        import yaml

        from frontier_market.core.data.securities_registry import _CONFIG_DIR
        from frontier_market.synthetic.securities import synthetic_registry

        shipped = yaml.safe_load((_CONFIG_DIR / "securities.yaml").read_text(encoding="utf-8"))
        assert shipped == synthetic_registry(n=36, seed=0)
        assert all(e["isin"].startswith("ZZ") for e in shipped["securities"])
