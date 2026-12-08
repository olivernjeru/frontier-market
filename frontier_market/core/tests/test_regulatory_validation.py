"""
Unit Tests for FME Regulatory Validation Components
====================================================

Tests for:
- TickSizeRules: the tick grid by price band
- BoardLotRules: board routing by order size and era
- PriceLimitRules: the daily price bands by board

Test Design:
- Each regulatory component tested in isolation
- Timeline/era transitions tested explicitly
- Edge cases and boundary conditions covered
- Integration scenarios verified
"""

import pytest

# Core regulatory components
from frontier_market.core.regulatory.tick_sizes import TickSizeRules
from frontier_market.core.regulatory.board_lots import BoardLotRules, BoardType
from frontier_market.core.regulatory.price_limits import PriceLimitRules
from frontier_market.core.regulatory.timeline import Timeline, get_timeline


# =============================================================================
# Tick size validation tests
# =============================================================================


class TestTickSizeRules:
    """Test tick size validation rules."""

    @pytest.fixture
    def tick_rules(self):
        return TickSizeRules()

    def test_tick_size_tier_1_under_5(self, tick_rules):
        """Prices under 5 FMU should have 0.01 tick."""
        assert tick_rules.get_tick_size(3.00) == 0.01
        assert tick_rules.get_tick_size(4.99) == 0.01

    def test_tick_size_tier_2_5_to_10(self, tick_rules):
        """Prices 5-10 FMU should have 0.02 tick."""
        assert tick_rules.get_tick_size(5.00) == 0.02
        assert tick_rules.get_tick_size(9.99) == 0.02

    def test_tick_size_tier_3_10_to_50(self, tick_rules):
        """Prices 10-50 FMU should have 0.05 tick."""
        assert tick_rules.get_tick_size(10.00) == 0.05
        assert tick_rules.get_tick_size(49.99) == 0.05

    def test_tick_size_tier_4_50_to_500(self, tick_rules):
        """Prices 50-500 FMU should have 0.25 tick."""
        assert tick_rules.get_tick_size(50.00) == 0.25
        assert tick_rules.get_tick_size(499.99) == 0.25

    def test_tick_size_tier_5_500_to_1000(self, tick_rules):
        """Prices 500-1000 FMU should have 1.00 tick."""
        assert tick_rules.get_tick_size(500.00) == 1.00
        assert tick_rules.get_tick_size(999.99) == 1.00

    def test_tick_size_tier_6_over_1000(self, tick_rules):
        """Prices over 1000 FMU should have 5.00 tick."""
        assert tick_rules.get_tick_size(1000.00) == 5.00
        assert tick_rules.get_tick_size(5000.00) == 5.00

    def test_valid_price_on_tick(self, tick_rules):
        """Valid prices on tick boundary."""
        assert tick_rules.is_valid_price(45.05) is True
        assert tick_rules.is_valid_price(100.25) is True
        assert tick_rules.is_valid_price(750.00) is True

    def test_invalid_price_off_tick(self, tick_rules):
        """Invalid prices not on tick boundary."""
        assert tick_rules.is_valid_price(45.07) is False
        assert tick_rules.is_valid_price(100.13) is False
        assert tick_rules.is_valid_price(752.50) is False

    def test_round_to_tick_nearest(self, tick_rules):
        """Round to nearest tick."""
        assert tick_rules.round_to_tick(45.03, "nearest") == pytest.approx(45.05)
        assert tick_rules.round_to_tick(45.06, "nearest") == pytest.approx(45.05)
        assert tick_rules.round_to_tick(45.08, "nearest") == pytest.approx(45.10)

    def test_round_to_tick_up(self, tick_rules):
        """Round up to tick."""
        assert tick_rules.round_to_tick(45.01, "up") == pytest.approx(45.05)
        assert tick_rules.round_to_tick(45.05, "up") == pytest.approx(45.05)

    def test_round_to_tick_down(self, tick_rules):
        """Round down to tick."""
        assert tick_rules.round_to_tick(45.09, "down") == pytest.approx(45.05)
        assert tick_rules.round_to_tick(45.05, "down") == pytest.approx(45.05)


# =============================================================================
# Board lot validation tests
# =============================================================================


class TestBoardLotRules:
    """Test board lot routing rules across timelines."""

    def test_pre_2014_odd_lot_shares_only(self):
        """Pre-2014 (and ERA_2014_2021): Odd lot iff quantity < 100 shares.
        Board lot has been 100 since 2006 FME automation. Value-floor
        claim removed (no FME/CMR source). Same rule as 2021+."""
        timeline = get_timeline("2010-06-15")
        rules = BoardLotRules(timeline=timeline)

        # Below the 100-share board lot -> odd lot, value irrelevant
        assert rules.is_odd_lot(quantity=50, value_fmu=2000) is True
        assert rules.is_odd_lot(quantity=99, value_fmu=10_000_000) is True

        # Exactly at or above board lot -> normal
        assert rules.is_odd_lot(quantity=100, value_fmu=500) is False
        assert rules.is_odd_lot(quantity=200, value_fmu=2000) is False

    def test_post_2021_odd_lot_shares_only(self):
        """Post-2021: Odd lot if < 100 shares (value irrelevant)."""
        timeline = get_timeline("2022-06-15")
        rules = BoardLotRules(timeline=timeline)

        # Under 100 shares -> odd lot regardless of value
        assert rules.is_odd_lot(quantity=50, value_fmu=100000) is True

        # Exactly 100 shares -> normal
        assert rules.is_odd_lot(quantity=100, value_fmu=1000) is False

    def test_post_july_2025_no_odd_lots(self):
        """Post-July 2025: No odd lots board."""
        timeline = get_timeline("2025-08-15")
        rules = BoardLotRules(timeline=timeline)

        # All orders go to normal, regardless of size
        assert rules.is_odd_lot(quantity=1, value_fmu=10) is False
        assert rules.is_odd_lot(quantity=50, value_fmu=500) is False

    def test_block_trade_threshold(self):
        """Block trade qualification (≥3B FMU and ≥5% of shares)."""
        timeline = get_timeline("2024-06-15")
        rules = BoardLotRules(timeline=timeline)

        # Under value threshold
        assert rules.is_block_trade(value_fmu=1_000_000_000, pct_of_shares=0.10) is False

        # Over value threshold and over 5% of shares
        assert rules.is_block_trade(value_fmu=4_000_000_000, pct_of_shares=0.06) is True

    def test_block_trade_pre_2023(self):
        """Block trades don't exist before Feb 2023."""
        timeline = get_timeline("2022-06-15")
        rules = BoardLotRules(timeline=timeline)

        assert rules.is_block_trade(value_fmu=5_000_000_000) is False


# =============================================================================
# Price limit validation tests
# =============================================================================


class TestPriceLimitRules:
    """Test price limit enforcement."""

    @pytest.fixture
    def price_rules(self):
        rules = PriceLimitRules(timeline=Timeline.POST_JULY_2025)
        rules.previous_closes = {"MZIM": 100.0, "KIBE": 50.0}
        return rules

    def test_price_within_limits(self, price_rules):
        """Price within ±10% allowed."""
        is_valid, _, reason = price_rules.check_price("MZIM", 105.0)
        assert is_valid is True
        assert "within_limits" in reason

    def test_price_above_upper_limit(self, price_rules):
        """Price above +10% rejected."""
        is_valid, clamped, reason = price_rules.check_price("MZIM", 115.0)
        assert is_valid is False
        assert clamped == pytest.approx(110.0)
        assert "above_upper" in reason

    def test_price_below_lower_limit(self, price_rules):
        """Price below -10% rejected."""
        is_valid, clamped, reason = price_rules.check_price("MZIM", 85.0)
        assert is_valid is False
        assert clamped == 90.0
        assert "below_lower" in reason

    def test_no_previous_close_is_refused_not_waved_through(self, price_rules):
        """An unknown ticker has no band, so it cannot price-check clean.

        Guards against a fail-open default in the component whose job is
        refusing prices: ``get_limits`` returns ``(0.0, inf)`` with no
        reference, and a price of 1,000,000 on an unknown ticker must not be
        reported ``within_limits``.

        A security that legitimately has no reference is what the newly-listed
        exemption is for (next test), and it is checked first -- so reaching
        the band check without a reference means the ticker is unknown to the
        rules, not that it is exempt.
        """
        is_valid, clamped, reason = price_rules.check_price("NEW", 1000.0)
        assert is_valid is False
        assert reason == "no_reference_price"
        # Nothing to clamp to: the price comes back untouched rather than
        # snapped to a fabricated edge.
        assert clamped == 1000.0

    def test_newly_listed_is_the_legitimate_no_reference_case(self, price_rules):
        """The escape hatch the previous test's premise actually needed."""
        price_rules.add_newly_listed("NEW")
        is_valid, _, reason = price_rules.check_price("NEW", 1000.0)
        assert is_valid is True
        assert reason == "newly_listed_exempt_rule_7_7"

    def test_known_ticker_still_price_checks_normally(self, price_rules):
        """Control: the reference-present path is untouched by the above."""
        assert price_rules.check_price("MZIM", 105.0)[0] is True
        assert price_rules.check_price("MZIM", 115.0)[0] is False

    def test_block_trade_falls_back_to_previous_close_for_its_reference(
        self, price_rules
    ):
        """``_has_reference`` must mirror ``get_limits``'s own lookup.

        A block trade prefers the 1-month VWAP and falls back to the previous
        close. If the two disagreed, a ticker with a close but no VWAP would
        get a band from ``get_limits`` and a refusal from ``check_price``.
        """
        is_valid, _, reason = price_rules.check_price(
            "MZIM", 120.0, BoardType.BLOCK_TRADE
        )
        assert is_valid is True, reason  # within the block board's wider 30% band
        assert price_rules.check_price("NEW", 120.0, BoardType.BLOCK_TRADE)[0] is False

    def test_recovery_board_5_percent_limit(self, price_rules):
        """Recovery board has ±5% limit."""
        lower, upper = price_rules.get_limits("MZIM", BoardType.RECOVERY)
        assert lower == 95.0
        assert upper == 105.0


# =============================================================================
# Run tests
# =============================================================================

if __name__ == "__main__":
    pytest.main([__file__, "-v"])
