"""Tests for archetype loading + ParticipantRegistry."""

from __future__ import annotations

import pytest

from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.participants.behaviors import get_behavior


EXPECTED_ARCHETYPES = {
    "retail", "hnwi", "institutional", "fund_manager", "market_maker",
    "foreign_investor", "crowdfunding_investor", "proprietary_trader",
    "passive_investor", "long_short_fund", "issuer",
}


@pytest.fixture(scope="module")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


def test_all_archetypes_loaded(registry):
    assert set(registry.list_archetypes()) == EXPECTED_ARCHETYPES


def test_archetype_constraints_from_yaml(registry):
    retail = registry.archetype("retail")
    assert retail.constraints.max_position_pct == pytest.approx(0.05)
    assert retail.constraints.can_short_sell is False
    assert retail.trading_style == "momentum"

    fm = registry.archetype("fund_manager")
    assert fm.constraints.can_short_sell is True

    mm = registry.archetype("market_maker")
    assert mm.constraints.can_market_make is True


def test_long_short_fund_is_market_neutral(registry):
    ls = registry.archetype("long_short_fund")
    assert ls.constraints.can_short_sell is True
    assert ls.constraints.market_neutral is True
    assert ls.trading_style == "long_short"
    # Other archetypes default to gross (market_neutral False).
    assert registry.archetype("fund_manager").constraints.market_neutral is False


def test_proprietary_risk_limits(registry):
    prop = registry.archetype("proprietary_trader")
    assert prop.risk_limits.max_daily_loss_pct == pytest.approx(0.02)


def test_every_archetype_has_a_behavior(registry):
    # Resolves via the registry: lightweight singletons OR a kit class factory
    # (e.g. market_maker -> MarketMakerKit). Each must be a real Behavior.
    for name, arch in registry.archetypes.items():
        behavior = get_behavior(arch.trading_style)
        assert callable(getattr(behavior, "decide", None)), f"{name}: {arch.trading_style}"


def test_an_unknown_trading_style_raises():
    with pytest.raises(ValueError, match="unknown trading_style"):
        get_behavior("no_such_style")


def test_build_participant_defaults_to_typical_capital(registry):
    p = registry.build_participant("r1", "retail")
    assert p.account.initial_cash == registry.archetype("retail").default_capital()
    assert p.account.cash == p.account.initial_cash


def test_build_full_ecosystem_roster(registry):
    parts = registry.build_roster("full_ecosystem")
    # 5 retail + 2 hnwi + 2 inst + 2 fm + 1 mm + 1 foreign = 13
    assert len(parts) == 13
    ids = [p.participant_id for p in parts]
    assert "retail_1" in ids and "market_maker_1" in ids
    # capital overridden by the preset
    assert parts[0].account.initial_cash == 500_000



def test_the_adaptive_liquidity_behavior_is_registered():
    from frontier_market.frictions.maker_taker import MakerTakerSchedule
    from frontier_market.participants.behaviors import get_behavior
    from frontier_market.participants.behaviors.adaptive import (
        AdaptiveLiquidityBehavior,
    )
    from frontier_market.participants.behaviors.registry import build_behavior

    assert isinstance(get_behavior("adaptive_liquidity"), AdaptiveLiquidityBehavior)
    schedule = MakerTakerSchedule(maker_fee_bps=-1.0, taker_fee_bps=2.0)
    assert build_behavior("adaptive_liquidity", schedule=schedule).schedule == schedule
    assert get_behavior("adaptive_liquidity") is not get_behavior("adaptive_liquidity")
