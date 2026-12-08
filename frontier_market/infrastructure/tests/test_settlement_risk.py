"""Tests for common.infrastructure.settlement_risk."""

import pytest
from frontier_market.infrastructure.settlement_risk import (
    CreditRating,
    SettlementStatus,
    CounterpartyRisk,
    DeliveryFailureModel,
    SettlementRiskModel,
)


# ---------------------------------------------------------------------------
# CreditRating
# ---------------------------------------------------------------------------
class TestCreditRating:
    def test_all_ratings_exist(self):
        names = [r.rating_name for r in CreditRating]
        assert names == ["AAA", "AA", "A", "BBB", "BB", "B", "CCC", "CC", "C", "D"]

    def test_default_probability_increases(self):
        ratings = list(CreditRating)
        for i in range(len(ratings) - 1):
            assert ratings[i].default_probability <= ratings[i + 1].default_probability

    def test_risk_weight_increases(self):
        ratings = list(CreditRating)
        for i in range(len(ratings) - 1):
            assert ratings[i].risk_weight <= ratings[i + 1].risk_weight


# ---------------------------------------------------------------------------
# CounterpartyRisk
# ---------------------------------------------------------------------------
class TestCounterpartyRisk:
    def test_default_construction(self):
        cp = CounterpartyRisk(counterparty_id="C1")
        assert cp.credit_rating == CreditRating.BBB
        assert cp.total_trades == 0

    def test_failure_rate_zero_trades(self):
        cp = CounterpartyRisk(counterparty_id="C1")
        assert cp.failure_rate == 0.0

    def test_on_time_rate_zero_trades(self):
        cp = CounterpartyRisk(counterparty_id="C1")
        assert cp.on_time_rate == 1.0

    def test_failure_rate_with_failures(self):
        cp = CounterpartyRisk(counterparty_id="C1", total_trades=10, failed_settlements=2)
        assert abs(cp.failure_rate - 0.2) < 1e-9

    def test_default_probability_adjusted_by_history(self):
        cp = CounterpartyRisk(
            counterparty_id="C1",
            credit_rating=CreditRating.A,
            total_trades=100,
            failed_settlements=15,
        )
        # 15% failure rate → 3x base
        base = CreditRating.A.default_probability
        assert abs(cp.default_probability - base * 3) < 1e-9

    def test_margin_compliant(self):
        cp = CounterpartyRisk(counterparty_id="C1", margin_posted=100.0, margin_required=80.0)
        assert cp.is_margin_compliant is True
        assert cp.margin_shortfall == 0.0

    def test_margin_shortfall(self):
        cp = CounterpartyRisk(counterparty_id="C1", margin_posted=50.0, margin_required=80.0)
        assert cp.is_margin_compliant is False
        assert cp.margin_shortfall == 30.0

    def test_record_settlement_success_on_time(self):
        cp = CounterpartyRisk(counterparty_id="C1")
        cp.record_settlement(success=True, on_time=True, value=1000.0)
        assert cp.total_trades == 1
        assert cp.successful_settlements == 1

    def test_record_settlement_failure(self):
        cp = CounterpartyRisk(counterparty_id="C1")
        cp.record_settlement(success=False, on_time=False, value=1000.0)
        assert cp.failed_settlements == 1

    def test_record_settlement_late(self):
        cp = CounterpartyRisk(counterparty_id="C1")
        cp.record_settlement(success=True, on_time=False, value=1000.0)
        assert cp.late_settlements == 1

    def test_downgrade_on_high_failure_rate(self):
        cp = CounterpartyRisk(counterparty_id="C1", credit_rating=CreditRating.A)
        # 2/10 = 20% failure > 15% → downgrade 2 levels
        for _ in range(8):
            cp.record_settlement(True, True, 1000.0)
        cp.record_settlement(False, False, 1000.0)
        cp.record_settlement(False, False, 1000.0)
        # After 10 trades with 20% failure rate
        assert cp.credit_rating.default_probability > CreditRating.A.default_probability

    def test_upgrade_on_excellent_history(self):
        cp = CounterpartyRisk(counterparty_id="C1", credit_rating=CreditRating.BB)
        # 51 on-time settlements, 0 failures → < 1% failure → upgrade
        for _ in range(51):
            cp.record_settlement(True, True, 1000.0)
        assert cp.credit_rating.default_probability < CreditRating.BB.default_probability

    def test_downgrade_capped_at_D(self):
        cp = CounterpartyRisk(counterparty_id="C1", credit_rating=CreditRating.D)
        cp._downgrade(5)
        assert cp.credit_rating == CreditRating.D

    def test_upgrade_capped_at_AAA(self):
        cp = CounterpartyRisk(counterparty_id="C1", credit_rating=CreditRating.AAA)
        cp._upgrade(5)
        assert cp.credit_rating == CreditRating.AAA

    def test_no_rating_change_under_10_trades(self):
        cp = CounterpartyRisk(counterparty_id="C1", credit_rating=CreditRating.BBB)
        for _ in range(9):
            cp.record_settlement(False, False, 1000.0)
        # 9 trades, all failures — but still <10 trades
        assert cp.credit_rating == CreditRating.BBB


# ---------------------------------------------------------------------------
# DeliveryFailureModel
# ---------------------------------------------------------------------------
class TestDeliveryFailureModel:
    def test_basic_probability(self):
        cp = CounterpartyRisk(counterparty_id="C1", credit_rating=CreditRating.A)
        model = DeliveryFailureModel()
        prob = model.predict_failure_probability(cp, "MZIM", 100, 4500.0)
        assert 0.0 < prob < 1.0

    def test_illiquid_higher_probability(self):
        cp = CounterpartyRisk(counterparty_id="C1", credit_rating=CreditRating.A)
        model = DeliveryFailureModel()
        prob_liq = model.predict_failure_probability(
            cp, "MZIM", 100, 4500.0, "high_liquidity"
        )
        prob_illiq = model.predict_failure_probability(
            cp, "MZIM", 100, 4500.0, "low_liquidity"
        )
        assert prob_illiq > prob_liq

    def test_stress_multiplier(self):
        cp = CounterpartyRisk(counterparty_id="C1", credit_rating=CreditRating.BBB)
        model = DeliveryFailureModel()
        base_prob = model.predict_failure_probability(cp, "X", 100, 5000.0)
        model.stress_multiplier = 3.0
        stress_prob = model.predict_failure_probability(cp, "X", 100, 5000.0)
        assert stress_prob > base_prob

    def test_probability_capped_at_1(self):
        cp = CounterpartyRisk(
            counterparty_id="C1",
            credit_rating=CreditRating.D,
            total_trades=100,
            failed_settlements=20,
        )
        model = DeliveryFailureModel(stress_multiplier=100.0)
        prob = model.predict_failure_probability(
            cp, "X", 100, 200_000_000, "low_liquidity"
        )
        assert prob <= 1.0

    def test_predict_buyin_cost(self):
        model = DeliveryFailureModel()
        expected, worst = model.predict_buyin_cost("MZIM", 100, 45.0, "high_liquidity")
        # FME 2% premium + 0.5% impact = 2.5%
        assert expected > 45.0 * 100
        assert worst > expected

    def test_set_stress_level_clamped(self):
        model = DeliveryFailureModel()
        model.set_stress_level(0.5)  # Below 1.0 → clamped
        assert model.stress_multiplier >= 1.0


# ---------------------------------------------------------------------------
# SettlementRiskModel
# ---------------------------------------------------------------------------
class TestSettlementRiskModel:
    @pytest.fixture
    def model(self):
        return SettlementRiskModel()

    def test_register_counterparty(self, model):
        cp = model.register_counterparty("C1", initial_rating="A")
        assert cp.counterparty_id == "C1"
        assert cp.credit_rating == CreditRating.A

    def test_get_counterparty(self, model):
        model.register_counterparty("C1")
        assert model.get_counterparty("C1") is not None
        assert model.get_counterparty("NONE") is None

    def test_assess_trade_risk(self, model):
        model.register_counterparty("B1")
        model.register_counterparty("S1")
        assessment = model.assess_trade_risk("T1", "B1", "S1", "MZIM", 100, 45.0)
        assert assessment.trade_id == "T1"
        assert assessment.buyer_id == "B1"
        assert assessment.seller_id == "S1"
        assert assessment.trade_value == 4500.0

    def test_assess_trade_auto_creates_counterparty(self, model):
        # Unregistered counterparties should be auto-created with BB rating
        assessment = model.assess_trade_risk("T1", "NEW_B", "NEW_S", "MZIM", 100, 45.0)
        cp = model.get_counterparty("NEW_B")
        assert cp is not None
        assert cp.credit_rating == CreditRating.BB

    def test_risk_level_property(self, model):
        model.register_counterparty("B1", initial_rating="D")
        model.register_counterparty("S1", initial_rating="D")
        assessment = model.assess_trade_risk("T1", "B1", "S1", "MZIM", 1000, 100.0)
        assert assessment.risk_level in ("HIGH", "MEDIUM", "LOW")

    def test_calculate_margin_unregistered_raises(self, model):
        with pytest.raises(ValueError):
            model.calculate_margin("UNKNOWN", [])

    def test_calculate_margin_registered(self, model):
        model.register_counterparty("C1", initial_rating="BBB")
        margin = model.calculate_margin("C1", [{"value": 100000, "ticker": "MZIM"}])
        assert margin.required_margin >= 0

    def test_record_settlement(self, model):
        model.register_counterparty("C1")
        model.record_settlement("C1", "T1", "MZIM", 100, 4500.0, True, True)
        cp = model.get_counterparty("C1")
        assert cp.total_trades == 1
        assert cp.successful_settlements == 1

    def test_post_margin(self, model):
        model.register_counterparty("C1")
        assert model.post_margin("C1", 10000.0) is True
        cp = model.get_counterparty("C1")
        assert cp.margin_posted == 10000.0

    def test_post_margin_unknown_returns_false(self, model):
        assert model.post_margin("UNKNOWN", 10000.0) is False

    def test_withdraw_margin(self, model):
        model.register_counterparty("C1")
        model.post_margin("C1", 10000.0)
        success, amount = model.withdraw_margin("C1", 5000.0)
        assert success is True
        assert amount == 5000.0

    def test_set_stress_level(self, model):
        model.set_stress_level("extreme")
        # Should not raise

    def test_get_system_risk_summary(self, model):
        model.register_counterparty("C1")
        model.register_counterparty("C2")
        summary = model.get_system_risk_summary()
        assert "counterparty_count" in summary
        assert summary["counterparty_count"] == 2

    def test_update_exposure(self, model):
        model.register_counterparty("C1")
        model.update_exposure(
            "C1",
            gross_exposure=100.0,
            net_exposure=50.0,
            pending_deliveries=30.0,
            pending_receipts=20.0,
        )
        cp = model.get_counterparty("C1")
        assert cp.gross_exposure == 100.0
        assert cp.net_exposure == 50.0
