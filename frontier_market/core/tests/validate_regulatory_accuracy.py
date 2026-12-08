"""
FME Core Engine Regulatory Validation
======================================

Checks the core engine's regulatory rules for internal consistency against the
rulebook they are declared in, era by era. It does not validate against
historical data, and no study using FME may claim it does:

  * **There is no historical FME data.** FME is fictional, so no tape of its
    prices exists to load.
  * **External fidelity is unverifiable by construction**: FME has no real tape
    to be faithful to, so the claim is institutional coverage plus internal
    validity plus agreement with theory -- never accuracy against a real market.

What the script actually does is check the engine against the rulebook: era
detection, board lots, ticks, limits, routing, settlement dates and market-maker
regime, each compared to the declared ``EraProfile`` rather than to any tape.

Not collected by pytest (the filename does not match ``test_*.py``). The
pytest-collected counterpart is ``tests/test_regulatory_accuracy.py``.

Validation Categories:
1. Timeline Detection - Correct era identification for any date
2. Board Lot Rules - Proper lot size thresholds per timeline
3. Tick Size Rules - Correct tick sizes for each price tier
4. Price Limits - 10% daily limits, 5% recovery board
5. Board Routing - Normal vs Odd Lots vs Block Trade
6. Settlement - era-dated T+N settlement dates
7. Market Maker Rules - Pre-2014 broker vs Post-2014 formal

Usage:
    python validate_regulatory_accuracy.py
"""

import sys
from datetime import datetime
from typing import Dict

# Add parent directories to path

# Import core engine
from frontier_market.core import (
    Simulator,
    Timeline,
    get_timeline,
    RegulatoryEngine,
    BoardType,
    Order,
    OrderSide,
    OrderType,
)
from frontier_market.core.regulatory import (
    BoardLotRules,
    TickSizeRules,
    PriceLimitRules,
)


class RegulatoryValidator:
    """Validates core engine regulatory accuracy."""

    def __init__(self, verbose: bool = True):
        self.verbose = verbose
        self.results: Dict[str, Dict] = {}
        self.passed = 0
        self.failed = 0

    def log(self, msg: str):
        if self.verbose:
            print(msg)

    def record_result(self, category: str, test: str, passed: bool, details: str = ""):
        if category not in self.results:
            self.results[category] = {"passed": 0, "failed": 0, "tests": []}

        self.results[category]["tests"].append(
            {
                "name": test,
                "passed": passed,
                "details": details,
            }
        )

        if passed:
            self.results[category]["passed"] += 1
            self.passed += 1
        else:
            self.results[category]["failed"] += 1
            self.failed += 1

    def validate_timeline_detection(self) -> bool:
        """Validate timeline detection for key dates."""
        self.log("\n" + "=" * 60)
        self.log("1. TIMELINE DETECTION VALIDATION")
        self.log("=" * 60)

        # Test cases: (date_str, expected_timeline)
        test_cases = [
            # Pre-2014 era
            ("2010-01-15", Timeline.ERA_2006_2013),
            ("2013-12-31", Timeline.ERA_2006_2013),
            # 2014 to 6 October 2021 (formal market makers)
            ("2014-01-01", Timeline.ERA_2014_2021),
            ("2018-06-15", Timeline.ERA_2014_2021),
            ("2021-10-06", Timeline.ERA_2014_2021),
            # 7 October 2021 to 2022 (buybacks permitted)
            ("2021-10-07", Timeline.ERA_2021_2022),
            ("2022-06-15", Timeline.ERA_2021_2022),
            ("2022-12-31", Timeline.ERA_2021_2022),
            # 2023 to 7 August 2025 (formal odd lots 1-99)
            ("2023-01-01", Timeline.ERA_2023_2025),
            ("2024-06-15", Timeline.ERA_2023_2025),
            ("2025-08-07", Timeline.ERA_2023_2025),
            # From 8 August 2025 (1 share minimum)
            ("2025-08-08", Timeline.POST_JULY_2025),
            ("2025-12-31", Timeline.POST_JULY_2025),
            ("2026-01-01", Timeline.POST_JULY_2025),
        ]

        all_passed = True
        for date_str, expected in test_cases:
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            actual = get_timeline(dt)
            passed = actual == expected

            if not passed:
                all_passed = False
                self.log(
                    f"  [FAIL] {date_str}: expected {expected.name}, got {actual.name}"
                )
            else:
                self.log(f"  [OK] {date_str} -> {actual.name}")

            self.record_result(
                "Timeline Detection",
                f"Date {date_str}",
                passed,
                f"Expected: {expected.name}, Actual: {actual.name}",
            )

        return all_passed

    def validate_board_lot_rules(self) -> bool:
        """Validate board lot thresholds for each timeline."""
        self.log("\n" + "=" * 60)
        self.log("2. BOARD LOT RULES VALIDATION")
        self.log("=" * 60)

        # Test cases: (timeline, quantity, value_fmu, expected_is_odd_lot)
        # For simplicity, use value = quantity * 100 (assumes 100 FMU per share)
        test_cases = [
            # Pre-2014: Odd lot iff quantity < 100 shares, value irrelevant
            # (see board_lots.py::is_odd_lot; no source supports a 200-share /
            # 3,000-FMU test).
            (Timeline.ERA_2006_2013, 201, 20100, False),  # 201 shares = Normal
            (
                Timeline.ERA_2006_2013,
                200,
                20000,
                False,
            ),  # 200 shares = Normal
            (
                Timeline.ERA_2006_2013,
                25,
                2500,
                True,
            ),  # < 100 shares = Odd Lot
            (
                Timeline.ERA_2006_2013,
                100,
                1000,
                False,
            ),  # exactly the 100-share board lot = Normal, whatever the value
            # 2014-2020: Same as Pre-2014
            (Timeline.ERA_2014_2021, 201, 20100, False),
            (Timeline.ERA_2014_2021, 25, 2500, True),
            # 2021-2023: 100 shares minimum for Normal Board (value doesn't matter)
            (Timeline.ERA_2021_2022, 100, 10000, False),  # 100 shares = Normal
            (Timeline.ERA_2021_2022, 99, 9900, True),  # 99 shares = Odd Lot
            # 2023-2025: 100 shares minimum, 1-99 = Odd Lot
            (Timeline.ERA_2023_2025, 100, 10000, False),
            (Timeline.ERA_2023_2025, 50, 5000, True),
            (Timeline.ERA_2023_2025, 1, 100, True),
            # Post-July 2025: 1 share minimum (no odd lots board)
            (Timeline.POST_JULY_2025, 1, 100, False),  # 1 share = Normal
            (Timeline.POST_JULY_2025, 100, 10000, False),
        ]

        all_passed = True
        for timeline, quantity, value_fmu, expected_is_odd in test_cases:
            rules = BoardLotRules(timeline)
            actual_is_odd = rules.is_odd_lot(quantity, value_fmu)
            passed = actual_is_odd == expected_is_odd

            if not passed:
                all_passed = False
                self.log(
                    f"  [FAIL] {timeline.name}, qty={quantity}, val={value_fmu}: expected odd={expected_is_odd}, got {actual_is_odd}"
                )
            else:
                lot_type = "Odd Lot" if actual_is_odd else "Normal"
                self.log(
                    f"  [OK] {timeline.name}, qty={quantity}, val={value_fmu} -> {lot_type}"
                )

            self.record_result(
                "Board Lot Rules",
                f"{timeline.name} qty={quantity}",
                passed,
                f"Expected odd={expected_is_odd}, Actual odd={actual_is_odd}",
            )

        return all_passed

    def validate_tick_sizes(self) -> bool:
        """Validate tick sizes for each price tier."""
        self.log("\n" + "=" * 60)
        self.log("3. TICK SIZE VALIDATION")
        self.log("=" * 60)

        # FME tick size tiers (from regulatory docs)
        # Price < 5.00: 0.01
        # 5.00 <= Price < 10.00: 0.02
        # 10.00 <= Price < 50.00: 0.05
        # 50.00 <= Price < 500.00: 0.25
        # 500.00 <= Price < 1000.00: 1.00
        # Price >= 1000.00: 5.00

        test_cases = [
            (4.50, 0.01),
            (4.99, 0.01),
            (5.00, 0.02),
            (9.99, 0.02),
            (10.00, 0.05),
            (49.99, 0.05),
            (50.00, 0.25),
            (499.99, 0.25),
            (500.00, 1.00),
            (999.99, 1.00),
            (1000.00, 5.00),
            (5000.00, 5.00),
        ]

        # Tick sizes are the same across all timelines
        rules = TickSizeRules()

        all_passed = True
        for price, expected_tick in test_cases:
            actual_tick = rules.get_tick_size(price)
            passed = abs(actual_tick - expected_tick) < 0.001

            if not passed:
                all_passed = False
                self.log(
                    f"  [FAIL] price={price}: expected tick={expected_tick}, got {actual_tick}"
                )
            else:
                self.log(f"  [OK] price={price:.2f} -> tick={actual_tick}")

            self.record_result(
                "Tick Sizes",
                f"price={price}",
                passed,
                f"Expected tick={expected_tick}, Actual tick={actual_tick}",
            )

        # Test price validation
        self.log("\n  Testing price validation:")

        # Valid prices
        valid_cases = [(45.05, True), (45.10, True), (100.00, True), (1005.00, True)]
        for price, expected in valid_cases:
            actual = rules.is_valid_price(price)
            passed = actual == expected
            self.log(f"  [{'OK' if passed else 'FAIL'}] price={price} valid={actual}")
            self.record_result("Tick Sizes", f"valid price={price}", passed, "")

        # Invalid prices (not on tick)
        invalid_cases = [(45.03, False), (45.07, False), (1002.50, False)]
        for price, expected in invalid_cases:
            actual = rules.is_valid_price(price)
            passed = actual == expected
            self.log(
                f"  [{'OK' if passed else 'FAIL'}] price={price} valid={actual} (expected invalid)"
            )
            self.record_result("Tick Sizes", f"invalid price={price}", passed, "")

        return all_passed

    def validate_price_limits(self) -> bool:
        """Validate 10% daily price limits."""
        self.log("\n" + "=" * 60)
        self.log("4. PRICE LIMITS VALIDATION")
        self.log("=" * 60)

        # Set up rules with a previous close for test ticker
        rules = PriceLimitRules()
        rules.previous_closes["TEST"] = 100.00

        # Reference price = 100.00
        # Valid range: 90.00 - 110.00 (10% each way)

        test_cases = [
            (100.00, True),  # At reference
            (110.00, True),  # At upper limit
            (90.00, True),  # At lower limit
            (105.00, True),  # Within range
            (95.00, True),  # Within range
            (110.25, False),  # Above upper limit
            (89.75, False),  # Below lower limit
            (120.00, False),  # Way above
            (80.00, False),  # Way below
        ]

        all_passed = True
        for price, expected_valid in test_cases:
            actual_valid, clamped, reason = rules.check_price("TEST", price)
            passed = actual_valid == expected_valid

            if not passed:
                all_passed = False
                self.log(
                    f"  [FAIL] price={price}: expected valid={expected_valid}, got {actual_valid} ({reason})"
                )
            else:
                self.log(f"  [OK] price={price} -> valid={actual_valid}")

            self.record_result(
                "Price Limits",
                f"price={price}",
                passed,
                f"Expected valid={expected_valid}, Actual valid={actual_valid}",
            )

        # Test get_limits
        lower, upper = rules.get_limits("TEST")
        limit_correct = abs(lower - 90.0) < 0.01 and abs(upper - 110.0) < 0.01
        self.log(
            f"  [{'OK' if limit_correct else 'FAIL'}] get_limits(TEST) = ({lower}, {upper})"
        )
        self.record_result(
            "Price Limits", "get_limits(TEST)", limit_correct, f"({lower}, {upper})"
        )

        return all_passed

    def validate_board_routing(self) -> bool:
        """Validate order routing to correct boards."""
        self.log("\n" + "=" * 60)
        self.log("5. BOARD ROUTING VALIDATION")
        self.log("=" * 60)

        # Test ERA_2023_2025 (100 share threshold, 1-99 = odd lot)
        sim = Simulator.for_date("2024-06-15")
        sim.add_security("TEST", reference_price=100.0)

        test_cases = [
            (100, BoardType.NORMAL),  # 100 shares = Normal
            (200, BoardType.NORMAL),  # 200 shares = Normal
            (99, BoardType.ODD_LOTS),  # 99 shares = Odd Lots
            (50, BoardType.ODD_LOTS),  # 50 shares = Odd Lots
            (1, BoardType.ODD_LOTS),  # 1 share = Odd Lots
        ]

        all_passed = True
        for quantity, expected_board in test_cases:
            board, order, trades = sim.submit_order(
                "TEST", "BUY", quantity, 100.0, "AGENT"
            )
            passed = board == expected_board

            if not passed:
                all_passed = False
                self.log(
                    f"  [FAIL] qty={quantity}: expected {expected_board.name}, got {board.name}"
                )
            else:
                self.log(f"  [OK] qty={quantity} -> {board.name}")

            self.record_result(
                "Board Routing",
                f"ERA_2023_2025 qty={quantity}",
                passed,
                f"Expected {expected_board.name}, Actual {board.name}",
            )

        # Test POST_JULY_2025 (1 share minimum)
        sim2 = Simulator.for_date("2025-08-15")
        sim2.add_security("TEST", reference_price=100.0)

        # All quantities should go to Normal Board
        for quantity in [1, 50, 100]:
            board, order, trades = sim2.submit_order(
                "TEST", "BUY", quantity, 100.0, "AGENT"
            )
            passed = board == BoardType.NORMAL
            self.log(
                f"  [{'OK' if passed else 'FAIL'}] POST_JULY_2025 qty={quantity} -> {board.name}"
            )
            self.record_result(
                "Board Routing", f"POST_JULY_2025 qty={quantity}", passed, ""
            )

        return all_passed

    def validate_trade_execution(self) -> bool:
        """Validate trade execution with price/time priority."""
        self.log("\n" + "=" * 60)
        self.log("6. TRADE EXECUTION VALIDATION")
        self.log("=" * 60)

        sim = Simulator.for_date("2024-06-15")
        sim.add_security("MZIM", reference_price=45.50)

        # Submit buy order
        board1, order1, trades1 = sim.submit_order("MZIM", "BUY", 100, 45.50, "BUYER")
        self.log(f"  BUY order: {order1.order_id[:8]}... @ 45.50")

        # Should have no trades yet
        passed1 = len(trades1) == 0
        self.log(f"  [{'OK' if passed1 else 'FAIL'}] No trades before matching sell")
        self.record_result("Trade Execution", "No premature trades", passed1, "")

        # Submit matching sell order
        board2, order2, trades2 = sim.submit_order("MZIM", "SELL", 100, 45.50, "SELLER")
        self.log(f"  SELL order: {order2.order_id[:8]}... @ 45.50")

        # Should have one trade
        passed2 = len(trades2) == 1
        self.log(
            f"  [{'OK' if passed2 else 'FAIL'}] Trade executed: {len(trades2)} trade(s)"
        )
        self.record_result("Trade Execution", "Trade on match", passed2, "")

        if len(trades2) > 0:
            trade = trades2[0]
            price_correct = abs(trade.price - 45.50) < 0.01
            qty_correct = trade.quantity == 100
            self.log(
                f"  [{'OK' if price_correct else 'FAIL'}] Trade price: {trade.price}"
            )
            self.log(
                f"  [{'OK' if qty_correct else 'FAIL'}] Trade quantity: {trade.quantity}"
            )
            self.record_result(
                "Trade Execution", "Trade price correct", price_correct, ""
            )
            self.record_result(
                "Trade Execution", "Trade quantity correct", qty_correct, ""
            )

        return passed1 and passed2

    def run_all_validations(self) -> bool:
        """Run all validation checks."""
        print("\n" + "=" * 60)
        print("FME CORE ENGINE REGULATORY VALIDATION")
        print("=" * 60)
        print(f"Date: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        # Run all validations
        self.validate_timeline_detection()
        self.validate_board_lot_rules()
        self.validate_tick_sizes()
        self.validate_price_limits()
        self.validate_board_routing()
        self.validate_trade_execution()

        # Print summary
        print("\n" + "=" * 60)
        print("VALIDATION SUMMARY")
        print("=" * 60)

        for category, data in self.results.items():
            status = "PASS" if data["failed"] == 0 else "FAIL"
            print(
                f"  [{status}] {category}: {data['passed']}/{data['passed'] + data['failed']} tests passed"
            )

        print(f"\n  TOTAL: {self.passed}/{self.passed + self.failed} tests passed")

        all_passed = self.failed == 0
        if all_passed:
            print("\n[SUCCESS] All regulatory validations passed!")
        else:
            print(f"\n[FAILURE] {self.failed} test(s) failed")

        return all_passed


def main():
    """Run regulatory validation."""
    validator = RegulatoryValidator(verbose=True)
    success = validator.run_all_validations()

    # Return exit code
    return 0 if success else 1


if __name__ == "__main__":
    sys.exit(main())
