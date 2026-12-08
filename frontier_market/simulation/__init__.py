"""
FME Simulation Loop
===================

The self-driving FME: a daily, friction-aware loop over a price tape and a
roster of participants, with runs to a terminal condition, event-sourced +
counterfactual replay, snapshots, and fast-forward.

Quick start::

    from frontier_market.synthetic.world import SyntheticMarket
    from frontier_market.participants import get_participant_registry
    from frontier_market.simulation import PriceTape, MarketSimulation

    world = SyntheticMarket.generate(seed=7, n_securities=25, n_days=60, daily_only=True)
    tape = PriceTape.from_synthetic_market(world)
    traders = get_participant_registry().build_roster("full_ecosystem")
    sim = MarketSimulation(tape, traders, seed=7)
    result = sim.run()           # advance until terminal
"""

from .tape import PriceTape
from .events import EventLog
from .loop import (
    MarketSimulation,
    ExecutionConfig,
    EndogenousImpactConfig,
    TerminationConfig,
    RunResult,
)
from .orders import PendingOrder, PendingOrderLedger
from .compliance import ComplianceMonitor
from .snapshot import snapshot, restore
from .replay import simulate, counterfactual
from .calendar import CalendarEntry, EventCalendar, branch_tape_with_action
from .metrics import FinancialMetrics
from .backtest import (
    BacktestConfig,
    BacktestReport,
    run_backtest,
    run_counterfactual_backtest,
    load_report,
    save_report,
)

__all__ = [
    "PriceTape",
    "EventLog",
    "MarketSimulation",
    "ExecutionConfig",
    "EndogenousImpactConfig",
    "TerminationConfig",
    "RunResult",
    "PendingOrder",
    "PendingOrderLedger",
    "ComplianceMonitor",
    "snapshot",
    "restore",
    "simulate",
    "counterfactual",
    "CalendarEntry",
    "EventCalendar",
    "branch_tape_with_action",
    "FinancialMetrics",
    "BacktestConfig",
    "BacktestReport",
    "run_backtest",
    "run_counterfactual_backtest",
    "load_report",
    "save_report",
]
