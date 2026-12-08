"""The behavior statelessness contract, enforced rather than described.

Why this exists
---------------
``behaviors/__init__.get_behavior`` returns a **shared singleton** for the
nine lightweight built-ins and a **fresh instance** only for stateful kits
registered as class factories. That split is what keeps a run deterministic:
if a shared singleton accumulated per-participant state, every seat running
that style would read and write the same attributes, and seat N's decision
would depend on seat N-1's -- silently, and only at scale.

``Behavior``'s docstring (``behaviors/base.py``) states the contract and names
the escape hatch: a behavior with its own mutable decision state must expose
``snapshot_state``/``restore_state`` so a snapshot captures it. These tests
check both halves. Giving every seat its own behavior instance instead would
allocate an object per style per seat to solve a problem no built-in has, and
it would hide a violation rather than surface it.

What is and is not "state"
--------------------------
Attributes set once in ``__init__`` are configuration and are safe to share --
``long_short`` carries ``{'lookback': 21, 'top_k': 3, 'gross_exposure': 0.6}``
and is perfectly fine. The invariant is therefore about mutation during a run,
not about the presence of attributes. Testing "has no attributes" would fail on
correct code and pass on a behavior that mutates a dict in place.
"""

from __future__ import annotations

import copy

import pytest

from frontier_market.participants.behaviors import BEHAVIORS, get_behavior
from frontier_market.participants.behaviors.registry import (
    BEHAVIOR_FACTORIES,
    build_behavior,
)
from frontier_market.participants.registry import get_participant_registry
from frontier_market.simulation.scenario import build_scenario


@pytest.mark.unit
def test_shared_singletons_do_not_mutate_themselves_during_a_run():
    """The invariant. A shared behavior must end a run as it started it."""
    before = {
        style: copy.deepcopy(vars(get_behavior(style)))
        for style in sorted(BEHAVIORS)
        if not hasattr(get_behavior(style), "snapshot_state")
    }
    assert before, "no stateless behaviors found -- the fixture is wrong"

    sim = build_scenario(
        seed=17, n_days=60, n_securities=30, with_market_makers=1
    ).simulation
    for _ in range(60):
        if not sim.step():
            break

    drifted = {
        style: (snap, vars(get_behavior(style)))
        for style, snap in before.items()
        if vars(get_behavior(style)) != snap
    }
    assert not drifted, (
        "these shared behavior singletons mutated during a run, so every seat "
        "running the style shares the mutation and results depend on seat "
        f"order: {sorted(drifted)}. Either make the behavior stateless, or "
        "register it as a class factory (fresh instance per participant) and "
        "give it snapshot_state/restore_state."
    )


@pytest.mark.unit
def test_get_behavior_returns_the_same_object_for_stateless_styles():
    """The sharing is by design; pin it so it cannot regress into per-call
    allocation without someone deciding to."""
    for style in sorted(BEHAVIORS):
        behavior = get_behavior(style)
        if hasattr(behavior, "snapshot_state"):
            continue
        assert get_behavior(style) is behavior, (
            f"{style} started returning a fresh instance per call"
        )


@pytest.mark.unit
def test_stateful_behaviors_expose_both_snapshot_halves():
    """``snapshot_state`` without ``restore_state`` captures state that can
    never be put back -- worse than not capturing it, because the snapshot
    looks complete."""
    offenders = []
    for name in sorted(BEHAVIOR_FACTORIES):
        try:
            behavior = build_behavior(name)
        except TypeError:
            continue  # needs constructor arguments; not a shared default
        has_snap = hasattr(behavior, "snapshot_state")
        has_restore = hasattr(behavior, "restore_state")
        if has_snap != has_restore:
            offenders.append((name, has_snap, has_restore))
    assert not offenders, (
        f"behaviors exposing only half the snapshot contract: {offenders}"
    )


@pytest.mark.unit
def test_stateful_behaviors_get_a_fresh_instance_per_participant():
    """Two seats of the same stateful style must not share decision state."""
    for name in sorted(BEHAVIOR_FACTORIES):
        try:
            first = build_behavior(name)
        except TypeError:
            continue
        if not hasattr(first, "snapshot_state"):
            continue
        assert build_behavior(name) is not first, (
            f"{name} carries mutable state but is handed out as a SHARED "
            "singleton, so every seat running it shares one book"
        )


@pytest.mark.unit
def test_registered_but_archetype_less_behaviors_are_exactly_the_known_two():
    """``param_momentum`` and ``adaptive_liquidity`` have no archetype.

    Both are strategies dispatched by name for scripted callers
    (``build_behavior("param_momentum", lookback=10)``); ``adaptive_liquidity`` is
    the post-or-take participant used with ``build_scenario(maker_taker_policy=...)``.
    They are reachable by name, so they are live code, not archive candidates.

    This test pins the set so a third one cannot appear unnoticed -- an
    orphaned behavior that no archetype selects and no caller names is a
    different thing entirely, and should be caught when it is added rather
    than found in an audit months later.
    """
    registry = get_participant_registry()
    declared = {a.trading_style for a in registry.archetypes.values()}
    orphans = set(BEHAVIOR_FACTORIES) - declared
    assert orphans == {"param_momentum", "adaptive_liquidity"}, (
        "the set of registered-but-unselected behaviors changed. If you added "
        f"one on purpose, document why and update this test. Got: {sorted(orphans)}"
    )
