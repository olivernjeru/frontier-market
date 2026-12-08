"""
Behavior / Strategy Registry
=============================

Named, parameterized behavior factories — the thin management layer that
makes the :class:`~.base.Behavior` protocol usable as a *strategy* system.
There is no Strategy base class: a strategy is a ``Behavior``
(``decide(archetype, account, portfolio, view) -> [OrderIntent]``); this
module only adds naming, parameters, YAML specs, and script loading on top.

A strategy travels through the stack as:

    @register_behavior("my_strat")     (script or module)
        -> StrategySpec in strategies.yaml   (name + params + archetype)
        -> build_strategy_participant(spec)  (Participant with that behavior)
        -> run_backtest / run_counterfactual_backtest  (simulation.backtest)

Determinism contract: a registered behavior draws randomness only from
``view.rng``, its participant's own seeded stream, and mutates no shared state
outside its participant's account. Then a run replays exactly from its seed,
and a counterfactual swap of one participant (``simulation/replay.py``) leaves
every other participant's draws unchanged. Every built-in behavior follows it,
and none draws.
"""

from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any, Callable, Dict, List, Optional, Union

import yaml

from .base import Behavior
from .param_momentum import ParamMomentum

# name -> factory. A factory is any callable returning a Behavior: a Behavior
# class (kwargs become __init__ params) or a zero-arg function/lambda.
BEHAVIOR_FACTORIES: Dict[str, Callable[..., Behavior]] = {}


def register_behavior(
    name: str, *, override: bool = False
) -> Callable[[Callable[..., Behavior]], Callable[..., Behavior]]:
    """Decorator: register a Behavior class (or factory callable) under ``name``.

    Re-registering an existing name raises unless ``override=True`` (scripts
    iterating on a strategy re-import themselves; make the override explicit).
    """

    def deco(obj: Callable[..., Behavior]) -> Callable[..., Behavior]:
        if not callable(obj):
            raise TypeError(f"@register_behavior('{name}') target must be callable")
        if name in BEHAVIOR_FACTORIES and not override:
            raise ValueError(
                f"behavior '{name}' already registered; pass override=True to replace"
            )
        BEHAVIOR_FACTORIES[name] = obj
        return obj

    return deco


def build_behavior(name: str, **params: Any) -> Behavior:
    """Instantiate a registered behavior with the given parameters."""
    if name not in BEHAVIOR_FACTORIES:
        raise KeyError(
            f"Unknown behavior '{name}'. Registered: {list_behaviors()}"
        )
    instance = BEHAVIOR_FACTORIES[name](**params)
    if not callable(getattr(instance, "decide", None)):
        raise TypeError(
            f"factory for '{name}' returned {type(instance).__name__}, "
            f"which has no decide() — not a Behavior"
        )
    return instance


def list_behaviors() -> List[str]:
    """Registered behavior names, sorted."""
    return sorted(BEHAVIOR_FACTORIES)


# ------------------------------------------------------------------- specs


@dataclass(frozen=True)
class StrategySpec:
    """A named, parameterized strategy: behavior + params + who runs it."""

    name: str
    behavior: str                       # registry key
    params: Dict[str, Any] = field(default_factory=dict)
    archetype: str = "foreign_investor"
    capital: Optional[float] = None     # None -> archetype's typical capital


_SPEC_KEYS = {"behavior", "params", "archetype", "capital"}


def load_strategy_specs(path: Union[str, Path]) -> Dict[str, StrategySpec]:
    """Load named specs from a YAML file (top-level ``strategies:`` mapping)."""
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    strategies = raw.get("strategies")
    if not isinstance(strategies, dict):
        raise ValueError(f"{path}: expected a top-level 'strategies:' mapping")
    specs: Dict[str, StrategySpec] = {}
    for name, cfg in strategies.items():
        cfg = cfg or {}
        unknown = set(cfg) - _SPEC_KEYS
        if unknown:
            raise ValueError(
                f"{path}: strategy '{name}' has unknown keys {sorted(unknown)}; "
                f"allowed: {sorted(_SPEC_KEYS)}"
            )
        if "behavior" not in cfg:
            raise ValueError(f"{path}: strategy '{name}' is missing 'behavior'")
        specs[name] = StrategySpec(
            name=name,
            behavior=str(cfg["behavior"]),
            params=dict(cfg.get("params") or {}),
            archetype=str(cfg.get("archetype", "foreign_investor")),
            capital=cfg.get("capital"),
        )
    return specs


def import_strategy_module(path: Union[str, Path]) -> ModuleType:
    """Import a user's strategy script so its ``@register_behavior`` runs.

    The module is loaded under a ``fme_user_strategy_<stem>`` name. Importing
    the same file twice re-executes its registrations — decorators in
    iterating scripts should pass ``override=True``.
    """
    p = Path(path).resolve()
    if not p.is_file():
        raise FileNotFoundError(f"strategy module not found: {p}")
    module_name = f"fme_user_strategy_{p.stem}"
    spec = importlib.util.spec_from_file_location(module_name, p)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load strategy module from {p}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


def build_strategy_participant(
    spec: StrategySpec,
    participant_id: str,
    *,
    settlement_lag_days: int = 3,
    sector_map: Optional[Dict[str, str]] = None,
    tier_map: Optional[Dict[str, str]] = None,
):
    """A Participant running ``spec``: archetype substrate + registered behavior."""
    # Local import: participant.py imports this package's __init__, so a
    # module-level import here would be circular.
    from ..registry import get_participant_registry

    registry = get_participant_registry()
    return registry.build_participant(
        participant_id=participant_id,
        archetype_name=spec.archetype,
        capital=spec.capital,
        settlement_lag_days=settlement_lag_days,
        sector_map=sector_map,
        tier_map=tier_map,
        behavior=build_behavior(spec.behavior, **spec.params),
    )


# --------------------------------------------------------------- bootstrap


def _market_maker_kit_factory() -> Behavior:
    """Lazy factory for the stateful market-maker kit, imported on demand as the
    buyback-issuer kit is: building a ``market_maker`` participant is the only
    thing that needs it."""
    from ..kits.market_maker.kit import MarketMakerKit
    return MarketMakerKit()


def _buyback_issuer_factory(**params: Any) -> Behavior:
    """Lazy factory for the stateful buyback-issuer kit. Accepts ``ticker`` /
    ``program`` kwargs; the zero-arg default (archetype ``trading_style``
    lookup) yields an inert issuer that emits no orders. The real bound instance
    is created by ``simulation.scenario.build_scenario`` once programs exist."""
    from ..kits.buyback_issuer.kit import BuybackIssuerKit
    return BuybackIssuerKit(**params)


def _adaptive_liquidity_factory(**params: Any) -> Behavior:
    """Lazy factory for the post-vs-take adaptive agent.

    Accepts the :class:`AdaptiveLiquidityBehavior` fields as keyword arguments;
    pass ``schedule=`` the same maker/taker schedule the run charges
    (``build_scenario(maker_taker_policy=...)``) so the agent adapts to the fees
    it actually pays.
    """
    from .adaptive import AdaptiveLiquidityBehavior
    return AdaptiveLiquidityBehavior(**params)


def _bootstrap_builtins() -> None:
    """Register the lightweight styles (shared stateless singletons), the
    parameterized example, and the stateful per-participant kits (market maker,
    buyback issuer, adaptive liquidity: they hold private state, so they must
    not be shared)."""
    from . import BEHAVIORS  # function-level: package __init__ may be mid-import

    for style, instance in BEHAVIORS.items():
        BEHAVIOR_FACTORIES.setdefault(style, lambda _inst=instance: _inst)
    BEHAVIOR_FACTORIES.setdefault("param_momentum", ParamMomentum)
    BEHAVIOR_FACTORIES.setdefault("market_maker", _market_maker_kit_factory)
    BEHAVIOR_FACTORIES.setdefault("buyback_issuer", _buyback_issuer_factory)
    BEHAVIOR_FACTORIES.setdefault("adaptive_liquidity", _adaptive_liquidity_factory)


_bootstrap_builtins()


__all__ = [
    "BEHAVIOR_FACTORIES",
    "register_behavior",
    "build_behavior",
    "list_behaviors",
    "StrategySpec",
    "load_strategy_specs",
    "import_strategy_module",
    "build_strategy_participant",
]
