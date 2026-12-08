"""The reachability matrix, derived from code.

``MarketSimulation`` takes 40 constructor parameters and ``build_scenario``, the
package's turnkey entry point, exposes 40. Under a maximal invocation (every
option on, ``_MAXIMAL_KWARGS``) every simulation input is in use: nothing is
unreachable. Eight of the inputs are not passed by ``build_scenario`` and keep
``MarketSimulation``'s own defaults on that path.

The tests below make reachability mechanical: the matrix is recomputed from the
live object on every run, so a subsystem cannot quietly become unreachable.

Three things are guarded:

* ``test_unreachable_set_is_exactly_as_expected`` -- pins the unreachable set
  (empty). A change in either direction fails until the set is updated.
* ``test_reachable_subsystems_stay_reachable`` -- a regression guard, so a
  refactor cannot silently unplug something that currently works.
* ``test_the_readme_table_names_every_input_as_the_code_wires_it`` -- the table
  in ``simulation/README.md``, the matrix a reader sees, names every input once,
  says "yes" exactly for the inputs in use, says "default" exactly for the inputs
  ``build_scenario`` does not pass, and quotes only real ``build_scenario``
  parameters.

Algorithm
---------
Introspect ``MarketSimulation.__init__``'s signature for the parameter set, then
probe the constructed object for the attribute each parameter is stored under.
The mapping is explicit (``_ATTR_FOR_PARAM``) rather than guessed, because
several parameters are transformed on the way in (``corporate_actions`` becomes
``_ca_by_step``; ``fx_rates`` is split into ``_fx_dates`` / ``_fx_levels``) and a
name-mangling heuristic would silently mis-report those as missing.
"""

from __future__ import annotations

import ast
import inspect
import re
from datetime import date
from pathlib import Path

import pytest

from frontier_market.frictions.maker_taker import (
    MakerTakerFeePolicy,
    MakerTakerSchedule,
)
from frontier_market.synthetic.lifecycle import LifecycleConfig
from frontier_market.synthetic.news import NewsConfig
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.scenario import build_scenario


#: ctor parameter -> attribute it is stored under. Explicit because several are
#: transformed on the way in; a heuristic would mis-report those as missing.
_ATTR_FOR_PARAM = {
    "active_mask": "_active_mask",
    "buyback_programs": "_buyback_programs",
    "cash_interest_rates": "_cash_rates",
    "corporate_actions": "_ca_by_step",
    "delistings": "_delistings",
    "endogenous_impact": "_impact",
    "era_aware": "_era_aware",
    "fx_rates": "_fx_levels",
    "fx_rates_by_pair": "_fx_by_pair",
    "injected_events": "_injection_queue",
    "listings": "_listings",
    "news_by_date": "_news_by_date",
    "settlement_cycle_days": "_settlement_cycle_override",
    "spread_multipliers": "_spread_multipliers",
    "ex_date_order_policy": "_ex_date_order_policy",
}

#: Parameters that are plumbing rather than subsystems -- always supplied by
#: ``build_scenario`` because the simulation cannot be built without them.
_STRUCTURAL = {"tape", "participants", "seed"}

# The parameters the maximal build_scenario invocation below leaves unset.
# Moving a name out of this set is the definition of "wired"; a name
# appearing here that is not listed is a regression.
#: Every MarketSimulation input is reachable through build_scenario.
EXPECTED_UNREACHABLE: set = set()

#: The maximal invocation, as data so a test can check it against the
#: signature: a hand-maintained list of flags goes stale the moment a flag is
#: added, so ``test_the_maximal_invocation_sets_every_boolean_flag`` derives
#: the flag set from the signature and fails if any is missing here.
_MAXIMAL_KWARGS = dict(
    seed=6, n_days=300, n_securities=40, start_date=date(2022, 1, 4),
    domestic_per_archetype=2, n_foreign=2, foreign_currencies=["USD"],
    simulate_fx=True,
    dynamic_universe=True, buybacks=True, vol_clustering=True,
    compute_indices=True, index_halt_on_breaker=True, compliance=True,
    with_market_makers=2,
    extra_archetypes=("passive_investor", "long_short_fund"),
    era_aware=True, realism_preset="coupled", warmup_bars=64,
    enable_resting_orders=True, turnover_ratio=4e-4, max_participation=0.2,
    passive_limit_bps=25.0,
    risk_engine=True, slb_market=True, tier_map=True,
    cash_interest=True, news=True, event_calendar=True,
    endogenous_impact=True,
    # Settlement realism.
    settlement_day_count="business", lock_sale_proceeds=True,
    settlement_cycle_days=1,
    maker_taker_policy=MakerTakerFeePolicy(
        schedule=MakerTakerSchedule(maker_fee_bps=-0.5, taker_fee_bps=1.0)),
    injected_events=[{"date": date(2022, 6, 1), "kind": "market_closure"}],
    lifecycle_config=LifecycleConfig(ipo_probability=0.2, delist_probability=0.2),
    news_config=NewsConfig(news_volume_beta=3.0, news_spread_beta=1.0),
    news_spread_widening=1.0,
    ex_date_order_policy="cancel",
)


def _maximal_scenario():
    """Every flag ``build_scenario`` exposes, turned on. See ``_MAXIMAL_KWARGS``."""
    return build_scenario(**_MAXIMAL_KWARGS)


def _is_unset(value) -> bool:
    if value is None:
        return True
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        return len(value) == 0
    return False


def reachability(sim) -> dict:
    """param -> True when the maximal invocation actually populates it."""
    params = [
        p for p in inspect.signature(MarketSimulation.__init__).parameters
        if p != "self" and p not in _STRUCTURAL
    ]
    out = {}
    for p in params:
        attr = _ATTR_FOR_PARAM.get(p, p)
        assert hasattr(sim, attr), (
            f"MarketSimulation has no attribute {attr!r} for constructor "
            f"parameter {p!r}. Update _ATTR_FOR_PARAM -- an unmapped parameter "
            f"would otherwise be silently reported as unreachable."
        )
        out[p] = not _is_unset(getattr(sim, attr))
    return out


#: Parameter counts quoted in this module's docstring and in
#: ``simulation/README.md``, pinned so the prose cannot drift from the
#: signatures. Update these two numbers, the docstring and the README
#: together.
EXPECTED_CTOR_PARAMS = 40
EXPECTED_SCENARIO_PARAMS = 40


@pytest.mark.unit
def test_the_quoted_parameter_counts_are_still_true():
    """The prose in this module and in the README must match the signatures."""
    ctor = [
        p for p in inspect.signature(MarketSimulation.__init__).parameters
        if p != "self"
    ]
    scenario = list(inspect.signature(build_scenario).parameters)
    assert len(ctor) == EXPECTED_CTOR_PARAMS, (
        f"MarketSimulation now takes {len(ctor)} constructor parameters, not "
        f"{EXPECTED_CTOR_PARAMS}. Update EXPECTED_CTOR_PARAMS, this module's "
        "docstring, and the reachability section of simulation/README.md."
    )
    assert len(scenario) == EXPECTED_SCENARIO_PARAMS, (
        f"build_scenario now exposes {len(scenario)} parameters, not "
        f"{EXPECTED_SCENARIO_PARAMS}. Update EXPECTED_SCENARIO_PARAMS, this "
        "module's docstring, and simulation/README.md."
    )


@pytest.mark.unit
def test_every_ctor_param_maps_to_a_real_attribute():
    """Fails loudly if a parameter is renamed without updating the map."""
    reachability(_maximal_scenario().simulation)


@pytest.mark.unit
def test_unreachable_set_is_exactly_as_expected():
    """Pins today's reachability gap in both directions."""
    reach = reachability(_maximal_scenario().simulation)
    unreachable = {k for k, ok in reach.items() if not ok}

    newly_unreachable = unreachable - EXPECTED_UNREACHABLE
    assert not newly_unreachable, (
        "these subsystems are no longer reachable from build_scenario -- a "
        f"regression: {sorted(newly_unreachable)}"
    )

    now_wired = EXPECTED_UNREACHABLE - unreachable
    assert not now_wired, (
        f"these subsystems are now reachable: {sorted(now_wired)}. Remove them "
        "from EXPECTED_UNREACHABLE and update the reachability table in "
        "simulation/README.md."
    )


@pytest.mark.unit
def test_reachable_subsystems_stay_reachable():
    """The positive half: what works today must keep working."""
    reach = reachability(_maximal_scenario().simulation)
    must_work = [
        "fee_engine_factory", "risk_engine", "slb_market", "tier_map",
        "compliance", "index_engine", "spread_model", "impact_model",
        "event_log", "buyback_programs", "active_mask", "corporate_actions",
        "sector_map", "fx_rates_by_pair", "max_participation",
        "enable_resting_orders", "era_aware",
        "fx_rates", "cash_interest_rates", "news_by_date", "calendar",
        "endogenous_impact", "settlement_cycle_days",
    ]
    broken = [k for k in must_work if not reach.get(k)]
    assert not broken, f"wired subsystems are unset: {broken}"


@pytest.mark.unit
def test_the_maximal_invocation_sets_every_boolean_flag():
    """The "maximal" probe must actually be maximal, derived from the signature.

    Every boolean build_scenario flag must be on (True) in the maximal scenario
    -- "maximal" means every feature enabled, which is not the same as "every
    flag flipped from its default": ``era_aware`` defaults to True, so its
    maximal value is its default. Every boolean flag in this package enables a
    feature when True.
    """
    params = inspect.signature(build_scenario).parameters
    booleans = {n for n, p in params.items() if isinstance(p.default, bool)}
    not_on = sorted(
        n for n in booleans
        if _MAXIMAL_KWARGS.get(n, params[n].default) is not True
    )
    assert not not_on, (
        "_MAXIMAL_KWARGS leaves these boolean flags OFF, so the 'maximal' "
        f"scenario is not maximal: {not_on}. Add each, set to True."
    )


@pytest.mark.unit
def test_default_scenario_wires_less_than_the_maximal_one():
    """A default run reaches strictly fewer subsystems -- worth stating.

    Readers reasonably assume the default configuration is the representative
    one. It is not: several subsystems require an explicit opt-in flag, and the
    gap between the two is exactly what a study must declare.
    """
    default = reachability(build_scenario(seed=6, n_days=20, n_securities=40).simulation)
    maximal = reachability(_maximal_scenario().simulation)
    default_on = {k for k, v in default.items() if v}
    maximal_on = {k for k, v in maximal.items() if v}
    assert default_on < maximal_on, (
        "the default scenario now reaches as much as the maximal one -- if "
        "intentional, simplify this test"
    )


_SIM_DIR = Path(__file__).resolve().parents[1]


def _readme_table() -> dict:
    """{input name: its "Reachable?" cell} from the README's reachability table."""
    text = (_SIM_DIR / "README.md").read_text(encoding="utf-8")
    section = text.split("## Reachability matrix", 1)[1].split("\n## ", 1)[0]
    table = {}
    for line in section.splitlines():
        if not line.startswith("| `"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        for name in re.findall(r"`([a-z_]+)`", cells[0]):
            assert name not in table, f"{name} has two rows in the README table"
            table[name] = cells[1]
    return table


def _passed_by_build_scenario() -> set:
    """The keywords ``build_scenario`` passes to ``MarketSimulation``, parsed."""
    tree = ast.parse((_SIM_DIR / "scenario.py").read_text(encoding="utf-8"))
    calls = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Call) and getattr(n.func, "id", None) == "MarketSimulation"
    ]
    assert len(calls) == 1, "expected one MarketSimulation(...) call in scenario.py"
    return {k.arg for k in calls[0].keywords}


@pytest.mark.unit
def test_the_readme_table_names_every_input_as_the_code_wires_it():
    """The README's table is the reachability matrix, checked against the code."""
    table = _readme_table()
    reach = reachability(_maximal_scenario().simulation)
    assert set(table) == set(reach), (
        "the README table and the constructor's inputs differ: missing "
        f"{sorted(set(reach) - set(table))}, extra {sorted(set(table) - set(reach))}"
    )
    wrong = {
        name: cell for name, cell in table.items()
        if cell.lower().lstrip("*").startswith("yes") != reach[name]
    }
    assert not wrong, f"rows whose yes or no disagrees with the code: {wrong}"
    not_passed = set(reach) - _passed_by_build_scenario()
    marked = {name for name, cell in table.items() if "default" in cell}
    assert marked == not_passed, (
        f"rows marked default: {sorted(marked)}; inputs build_scenario does not "
        f"pass: {sorted(not_passed)}"
    )
    params = set(inspect.signature(build_scenario).parameters)
    for name, cell in table.items():
        for call in re.findall(r"build_scenario\(([^)]*)\)", cell):
            unknown = set(re.findall(r"([a-z_]+)=", call)) - params
            assert not unknown, f"{name}: build_scenario has no {sorted(unknown)}"
