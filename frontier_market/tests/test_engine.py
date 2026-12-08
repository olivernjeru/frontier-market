"""
Unit tests for the fee engine, the bid-ask spread model and the YAML loader.
"""

import pytest
import numpy as np

from frontier_market.frictions import FeeBreakdown
from datetime import date, datetime, time


# ============================================================================
# FeeEngine Tests
# ============================================================================


class TestFeeEngine:
    """Test fee computation logic."""

    @pytest.fixture(autouse=True)
    def setup(self):
        from frontier_market.frictions.fees import FeeEngine

        self.FeeEngine = FeeEngine
        self.engine = FeeEngine()

    @pytest.mark.unit
    def test_fee_engine_instantiation(self):
        """FeeEngine should instantiate without errors."""
        assert self.engine is not None

    @pytest.mark.unit
    def test_fee_engine_computes_positive_fees(self):
        """Any trade should incur positive fees via equity_trade_cost()."""
        fee = self.engine.equity_trade_cost(
            fmu_value=100_000,
            transaction_type="buy",
        )
        assert isinstance(fee, FeeBreakdown)
        assert fee.total > 0

    @pytest.mark.unit
    def test_fee_engine_sell_costs_what_a_buy_does(self):
        """The schedule has no charge on sales alone."""
        buy = self.engine.equity_trade_cost(100_000, "buy")
        sell = self.engine.equity_trade_cost(100_000, "sell")
        assert sell.total == pytest.approx(buy.total)

    @pytest.mark.unit
    def test_fee_engine_vat_follows_the_dated_table(self):
        """By default VAT on brokerage is the rate in force on the engine's
        date: 16 % from 25 April 2020 to 15 December 2021, none at the default
        date. ``include_vat_on_brokerage=False`` drops it."""
        on = date(2021, 6, 1)
        b = self.FeeEngine(on=on).equity_trade_cost(100_000, "buy")
        assert b["vat_on_brokerage"] == pytest.approx(0.16 * b["brokerage"])
        raw = self.FeeEngine(on=on, include_vat_on_brokerage=False).equity_trade_cost(
            100_000, "buy"
        )
        assert "vat_on_brokerage" not in raw
        assert raw.total < b.total
        assert "vat_on_brokerage" not in self.FeeEngine().equity_trade_cost(100_000, "buy")

    @pytest.mark.unit
    def test_fee_engine_zero_consideration(self):
        """Zero consideration should yield zero or near-zero fees."""
        fee = self.engine.equity_trade_cost(fmu_value=0, transaction_type="buy")
        assert isinstance(fee, FeeBreakdown)
        assert fee.total >= 0


# ============================================================================
# BidAskSpread Tests
# ============================================================================


class TestBidAskSpread:
    """Test bid-ask spread model."""

    @pytest.fixture(autouse=True)
    def setup(self):
        from frontier_market.frictions.bid_ask_spread import (
            BidAskSpreadModel,
            calculate_spread,
        )

        self.model = BidAskSpreadModel()
        self.calculate_spread = calculate_spread

    @pytest.mark.unit
    def test_spread_is_non_negative(self):
        """Spread should never be negative."""
        quote = self.calculate_spread(
            ticker="MZIM", mid_price=50.0,
        )
        assert quote.spread >= 0


# ============================================================================
# Config Loader Tests
# ============================================================================


class TestConfigLoader:
    """YAML loading: the configuration root in force, and the cache."""

    @pytest.fixture(autouse=True)
    def setup(self, monkeypatch):
        from frontier_market.engine import loader

        self.loader = loader
        monkeypatch.delenv("FME_SIM_CONFIG_PATH", raising=False)
        yield
        loader.set_config_root(None)

    @pytest.mark.unit
    def test_load_yaml_returns_dict(self):
        """load_yaml returns the parsed file."""
        assert isinstance(self.loader.load_yaml("fees"), dict)

    @pytest.mark.unit
    def test_load_fees_config(self):
        """The shipped fee file holds the section the fee engine reads."""
        assert "fme_equities_trading_fees" in self.loader.load_yaml("fees")

    @pytest.mark.unit
    def test_set_config_root_is_the_root_in_force(self, tmp_path, monkeypatch):
        """The override wins over the environment variable, which wins over the default."""
        (tmp_path / "fees.yaml").write_text("fme_equities_trading_fees: {}\nmarker: override\n")
        assert self.loader.set_config_root(tmp_path) == tmp_path.resolve()
        assert self.loader.get_config_root() == tmp_path.resolve()
        assert self.loader.load_yaml("fees")["marker"] == "override"

        env_dir = tmp_path / "env"
        env_dir.mkdir()
        monkeypatch.setenv("FME_SIM_CONFIG_PATH", str(env_dir))
        assert self.loader.get_config_root() == tmp_path.resolve()
        assert self.loader.set_config_root(None) == env_dir.resolve()
        monkeypatch.delenv("FME_SIM_CONFIG_PATH")
        assert self.loader.get_config_root() == self.loader._DEFAULT_ROOT
        assert "marker" not in self.loader.load_yaml("fees")

    @pytest.mark.unit
    def test_clear_yaml_cache_rereads_an_edited_file(self, tmp_path):
        """A file is read once; clear_yaml_cache makes the next load read it again."""
        path = tmp_path / "x.yaml"
        path.write_text("v: 1\n")
        assert self.loader.load_yaml("x", tmp_path) == {"v": 1}
        path.write_text("v: 2\n")
        assert self.loader.load_yaml("x", tmp_path) == {"v": 1}
        self.loader.clear_yaml_cache()
        assert self.loader.load_yaml("x", tmp_path) == {"v": 2}
