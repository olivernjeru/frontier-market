"""
Bespoke Participant Behaviors
==============================

Each archetype has its own behavior module (they are genuinely different).
This registry maps a YAML ``trading_style`` to its behavior instance. To add
or change an archetype's logic, edit its module here.
"""

from __future__ import annotations

from typing import Dict

from .base import Behavior, MarketView
from .momentum import behavior as _momentum
from .value import behavior as _value
from .balanced import behavior as _balanced
from .quantitative import behavior as _quantitative
from .market_neutral_long_short import behavior as _long_short
from .macro import behavior as _macro
from .buy_hold import behavior as _buy_hold
from .arbitrage import behavior as _arbitrage
from .index_tracking import behavior as _index_tracking

# trading_style -> bespoke behavior
BEHAVIORS: Dict[str, Behavior] = {
    "momentum": _momentum,
    "value": _value,
    "balanced": _balanced,
    "quantitative": _quantitative,
    "long_short": _long_short,
    "macro": _macro,
    "buy_hold": _buy_hold,
    "arbitrage": _arbitrage,
    "index_tracking": _index_tracking,
}

def get_behavior(trading_style: str) -> Behavior:
    """Return a behavior instance for a trading style.

    Raises ``ValueError`` for a style with no registered behavior, so a typo in
    the configuration fails when the participant is built instead of quietly
    leaving an archetype to buy and hold.

    Delegates to the registry, so a stateful kit registered as a class factory
    (the ``market_maker`` kit, for example) yields a fresh instance per
    participant, while the lightweight built-ins return their shared stateless
    instance.
    """
    from .registry import BEHAVIOR_FACTORIES, build_behavior
    if trading_style not in BEHAVIOR_FACTORIES:
        raise ValueError(
            f"unknown trading_style {trading_style!r}; registered styles: "
            f"{sorted(BEHAVIOR_FACTORIES)}"
        )
    return build_behavior(trading_style)


# Strategy registry (named/parameterized behavior factories). Imported last:
# registry bootstraps from the BEHAVIORS dict defined above.
from .registry import (  # noqa: E402
    BEHAVIOR_FACTORIES,
    StrategySpec,
    build_behavior,
    build_strategy_participant,
    import_strategy_module,
    list_behaviors,
    load_strategy_specs,
    register_behavior,
)

__all__ = [
    "Behavior",
    "MarketView",
    "BEHAVIORS",
    "get_behavior",
    "BEHAVIOR_FACTORIES",
    "StrategySpec",
    "build_behavior",
    "build_strategy_participant",
    "import_strategy_module",
    "list_behaviors",
    "load_strategy_specs",
    "register_behavior",
]
