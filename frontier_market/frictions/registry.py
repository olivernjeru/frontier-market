"""
Friction Registry
=================

Single load-point for the editable friction knobs in
``frictions/config/frictions.yaml``.

The friction *engines* (:class:`~frontier_market.frictions.fees.FeeEngine`,
:class:`~frontier_market.frictions.bid_ask_spread.BidAskSpreadModel`,
:class:`~frontier_market.frictions.market_impact.EnhancedMarketImpactModel`)
read their tier tables from here, so editing the YAML changes simulator
behavior without touching code.

Usage::

    from frontier_market.frictions.registry import get_friction_registry
    reg = get_friction_registry()
    reg.profile.spread_tick_multipliers          # {"tier_1": 1, ...}
    reg.profile.impact_max_caps                  # {"TIER_1_HIGHLY_LIQUID": 0.08, ...}
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

_CONFIG_PATH = Path(__file__).resolve().parent / "config" / "frictions.yaml"


@dataclass(frozen=True)
class FrictionProfile:
    """Immutable snapshot of the FME friction knobs.

    Mirrors ``frictions/config/frictions.yaml``. Defaults equal the file's
    values (stylized), so a missing file gives the same values.
    """

    spread_tick_multipliers: Dict[str, int] = field(
        default_factory=lambda: {
            "tier_1": 1, "tier_2": 2, "tier_3": 4, "tier_4": 8, "tier_5": 16,
        }
    )
    impact_max_caps: Dict[str, float] = field(
        default_factory=lambda: {
            "TIER_1_HIGHLY_LIQUID": 0.08, "TIER_2_LIQUID": 0.12,
            "TIER_3_MODERATE": 0.18, "TIER_4_ILLIQUID": 0.25,
            "TIER_5_HIGHLY_ILLIQUID": 0.35,
        }
    )
    #: Research override for the T+N settlement cycle. ``None`` (the default and
    #: the YAML default) means "use the dated settlement schedule", which is
    #: the authority -- ``era_profile.settlement_cycle_for_date``
    #: (``era_profile.SETTLEMENT_CYCLE_SCHEDULE``).
    #: ``MarketSimulation`` reads it; an integer overrides the era for every
    #: participant in the run.
    settlement_cycle_days: Optional[int] = None


class FrictionRegistry:
    """Loads :class:`FrictionProfile` from ``frictions/config/frictions.yaml``."""

    def __init__(self, config_path: Path | None = None) -> None:
        self._config_path = Path(config_path) if config_path else _CONFIG_PATH
        self.profile = self._load()

    def _load(self) -> FrictionProfile:
        if not self._config_path.exists():
            return FrictionProfile()
        with open(self._config_path, "r", encoding="utf-8") as f:
            raw: Dict[str, Any] = yaml.safe_load(f) or {}

        spread = raw.get("spread", {})
        impact = raw.get("market_impact", {})
        settlement = raw.get("settlement", {})

        defaults = FrictionProfile()
        return FrictionProfile(
            spread_tick_multipliers=spread.get(
                "tick_multipliers", defaults.spread_tick_multipliers
            ),
            impact_max_caps=impact.get(
                "max_impact_caps", defaults.impact_max_caps
            ),
            settlement_cycle_days=settlement.get(
                "cycle_days", defaults.settlement_cycle_days
            ),
        )


@lru_cache(maxsize=1)
def get_friction_registry() -> FrictionRegistry:
    """Return the process-wide :class:`FrictionRegistry` (cached)."""
    return FrictionRegistry()
