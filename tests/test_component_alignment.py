"""
Interface checks across components: the fee engine's public method, and the
trading-session enum whose member names other components use.
"""

import pytest


class TestFeeEngineAPI:
    """The fee engine prices a trade through ``equity_trade_cost``."""

    @pytest.fixture(autouse=True)
    def setup(self):
        from frontier_market.frictions.fees import FeeEngine

        self.engine = FeeEngine()

    @pytest.mark.unit
    def test_equity_trade_cost_exists(self):
        """FeeEngine should have equity_trade_cost method."""
        assert hasattr(self.engine, "equity_trade_cost")

    @pytest.mark.unit
    def test_equity_trade_cost_returns_a_fee_breakdown(self):
        """equity_trade_cost() returns the components, with the total apart."""
        from frontier_market.frictions import FeeBreakdown

        result = self.engine.equity_trade_cost(100_000, "buy")
        assert isinstance(result, FeeBreakdown)
        assert result.total == sum(result.values()) > 0


class TestTradingSessionEnum:
    """The session enum's member names, which other components use."""

    @pytest.mark.unit
    def test_trading_session_has_regular_not_continuous_trading(self):
        """The session enum names the continuous phase REGULAR."""
        from frontier_market.core.regulatory import TradingSession

        assert hasattr(TradingSession, "REGULAR")
        assert not hasattr(TradingSession, "CONTINUOUS_TRADING")
