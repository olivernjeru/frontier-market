"""
Backtest Runner
===============

First-class backtesting on top of the existing simulation primitives: a
``PriceTape`` + ``MarketSimulation`` run with per-day equity-curve capture and
a standard performance report (:class:`FinancialMetrics` + turnover, fees, and
fill statistics harvested from the :class:`EventLog` and ``Account``).

This is a *runner*, not a framework — it adds no execution semantics of its
own. Determinism follows from the loop's own guarantee: same seed + roster
factory + tape produces an identical report. ``run_counterfactual_backtest``
pairs a baseline run with a one-participant behavior swap against the same
background, which stays identical when every day fills from the price series
(see :mod:`.replay`).

Usage::

    from frontier_market.simulation import (
        PriceTape, run_backtest, run_counterfactual_backtest,
    )

    reports = run_backtest(tape, roster_factory)
    print(reports["foreign_investor_1"].metrics["sharpe_ratio"])
"""

from __future__ import annotations

import copy
import dataclasses
import json
import math
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from .loop import ExecutionConfig, MarketSimulation, RunResult, TerminationConfig
from .metrics import FinancialMetrics
from .replay import ParticipantsFactory, _require_identical_background
from .tape import PriceTape
from ..participants.behaviors.base import Behavior
from ..infrastructure.exact_sum import exact_sum

# Constructor arguments owned by BacktestConfig; passing them through
# **sim_kwargs as well would silently shadow the config, so they are rejected.
_RESERVED_SIM_KWARGS = frozenset(
    {"seed", "history_window", "execution", "termination", "record_events", "event_log"}
)


@dataclass
class BacktestConfig:
    """Knobs for one backtest run (everything else rides on loop defaults)."""

    seed: int = 0
    # Longest behavior signal (63-day trend) + 1: trailing_return needs w+1 bars.
    history_window: int = 64
    execution: Optional[ExecutionConfig] = None
    termination: Optional[TerminationConfig] = None
    risk_free_rate: float = 0.0          # annualized, for risk-adjusted metrics
    track_fills: bool = True             # record events and harvest fill stats


@dataclass
class BacktestReport:
    """Per-participant outcome of a backtest run.

    ``metrics`` is :meth:`FinancialMetrics.to_dict` over the daily equity-curve
    returns (Sharpe, Sortino, Calmar, Omega, VaR/CVaR, max drawdown, ulcer,
    skew/kurtosis, annualized mean/vol). ``avg_cost_bps`` is the
    notional-weighted execution cost of this participant's fills versus the
    same-day tape close, signed so that adverse execution is positive.
    """

    participant_id: str
    dates: List[date]
    equity_curve: List[float]            # len(dates) + 1: pre-run value first
    returns: List[float]                 # daily, from the equity curve
    metrics: Dict[str, float]
    turnover: float                      # gross traded notional / mean equity
    total_fees: float
    n_fills: int
    fills: List[Dict[str, Any]]          # EventLog TRADE_EXECUTED payloads
    avg_cost_bps: float
    run: RunResult

    def to_dict(self) -> Dict[str, Any]:
        """JSON-ready dict (dates ISO-formatted, non-finite floats -> None)."""
        return {
            "participant_id": self.participant_id,
            "dates": [d.isoformat() for d in self.dates],
            "equity_curve": [_json_float(v) for v in self.equity_curve],
            "returns": [_json_float(v) for v in self.returns],
            "metrics": {k: _json_float(v) for k, v in self.metrics.items()},
            "turnover": _json_float(self.turnover),
            "total_fees": _json_float(self.total_fees),
            "n_fills": self.n_fills,
            "fills": self.fills,
            "avg_cost_bps": _json_float(self.avg_cost_bps),
            "run": {
                "steps": self.run.steps,
                "reason": self.run.reason,
                "final_equity": {
                    k: _json_float(v) for k, v in self.run.final_equity.items()
                },
            },
        }


def _json_float(value: Any) -> Optional[float]:
    """Plain finite float, or None (JSON has no NaN/inf)."""
    f = float(value)
    return f if math.isfinite(f) else None


def run_backtest(
    tape: PriceTape,
    factory: ParticipantsFactory,
    *,
    track_ids: Optional[Sequence[str]] = None,
    config: Optional[BacktestConfig] = None,
    **sim_kwargs,
) -> Dict[str, BacktestReport]:
    """Run a fresh roster over ``tape`` and report per-participant performance.

    Parameters
    ----------
    tape
        The (immutable) daily price tape.
    factory
        Zero-arg roster factory (same contract as :func:`.replay.simulate`).
    track_ids
        Participant ids to report on; ``None`` reports on the whole roster.
    config
        :class:`BacktestConfig`; defaults throughout.
    sim_kwargs
        Forwarded to :class:`MarketSimulation` (``sector_map``, ``tier_map``,
        ``fee_engine_factory``, ``slb_market``, ...). Arguments owned by
        ``config`` (seed, execution, ...) are rejected here.
    """
    cfg = config or BacktestConfig()
    _check_sim_kwargs(sim_kwargs)
    sim = MarketSimulation(
        tape,
        factory(),
        seed=cfg.seed,
        history_window=cfg.history_window,
        execution=cfg.execution,
        termination=cfg.termination,
        record_events=cfg.track_fills,
        **sim_kwargs,
    )
    return _run_capturing(sim, track_ids, cfg)


def run_counterfactual_backtest(
    tape: PriceTape,
    factory: ParticipantsFactory,
    swap_id: str,
    swap_behavior: Behavior,
    *,
    config: Optional[BacktestConfig] = None,
    **sim_kwargs,
) -> Tuple[BacktestReport, BacktestReport]:
    """(baseline, counterfactual) reports for ``swap_id``.

    Runs the roster twice from the same factory/seed: once as-is, once with
    ``swap_id``'s behavior replaced by ``swap_behavior``. When every day fills
    from the price series, the background is identical across the two runs and
    the report pair isolates the behavior change exactly: the guarantee of
    :func:`.replay.counterfactual`, surfaced at report level, behind the same
    guard.

    Each run gets its own deep copy of ``sim_kwargs``, both taken before the
    first run, so the two start from the state passed in, and the objects passed
    in are left as they were. Without the copies the second run would start
    where the first ended: a risk engine, for one, would compare the second
    run's first day with the first run's last.

    Raises KeyError if ``swap_id`` is not in the roster, and ValueError when the
    configuration voids the identical-background guarantee: ``endogenous_impact``
    (flow moves shared prices), an era-aware tape with a day before 11 September
    2006 (a call or the dealer links the participants), or a risk engine that is
    not replay-safe. Compare paired :func:`run_backtest` reports instead. It
    also raises ValueError on ``buyback_programs``: the issuers the factory
    builds hold their own program objects, which a copy would split from the
    loop's; compare paired :func:`run_backtest` reports, each with its programs
    and issuers built together.
    """
    _require_identical_background(
        tape, sim_kwargs, caller="run_counterfactual_backtest()",
        alternative="compare paired run_backtest() reports",
    )
    if sim_kwargs.get("buyback_programs"):
        raise ValueError(
            "run_counterfactual_backtest() cannot copy buyback_programs: the "
            "issuers the factory builds hold their own program objects, so a "
            "copy would split each issuer's program from the loop's. Compare "
            "paired run_backtest() reports instead, each with its programs and "
            "issuers built together."
        )
    cfg = config or BacktestConfig()
    baseline_kwargs = copy.deepcopy(sim_kwargs)
    counterfactual_kwargs = copy.deepcopy(sim_kwargs)
    baseline = run_backtest(
        tape, factory, track_ids=[swap_id], config=cfg, **baseline_kwargs
    )[swap_id]

    def swapped_factory():
        participants = factory()
        if not any(p.participant_id == swap_id for p in participants):
            raise KeyError(f"participant '{swap_id}' not in roster")
        for p in participants:
            if p.participant_id == swap_id:
                p.behavior = swap_behavior
        return participants

    counterfactual = run_backtest(
        tape, swapped_factory, track_ids=[swap_id], config=cfg,
        **counterfactual_kwargs,
    )[swap_id]
    return baseline, counterfactual


def save_report(
    report: BacktestReport,
    path: Union[str, Path],
    spec: Optional[Any] = None,
) -> Path:
    """Write a report (plus optional strategy spec provenance) as JSON.

    ``spec`` may be a dataclass (e.g. a registry ``StrategySpec``) or a plain
    mapping; it is embedded under ``"spec"`` so parameters and results persist
    together.
    """
    out: Dict[str, Any] = {"schema": REPORT_SCHEMA, **report.to_dict()}
    if spec is not None:
        if dataclasses.is_dataclass(spec) and not isinstance(spec, type):
            out["spec"] = dataclasses.asdict(spec)
        elif isinstance(spec, Mapping):
            out["spec"] = dict(spec)
        else:
            raise TypeError(f"spec must be a dataclass or mapping, got {type(spec)!r}")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, indent=2, allow_nan=False))
    return p


#: Schema tag written by :func:`save_report` and required by :func:`load_report`.
REPORT_SCHEMA = "fme-backtest-report/1"


def load_report(path: Union[str, Path]) -> Dict[str, Any]:
    """Read back a report written by :func:`save_report`.

    Returns the decoded mapping (``metrics``, ``equity_curve``, ``turnover``,
    ``avg_cost_bps``, ``final_equity``, and ``spec`` when it was saved). The
    round trip is dict-in/dict-out rather than reconstructing a
    :class:`BacktestReport`: a report references a live ``RunResult``, which a
    JSON file cannot restore, so re-hydrating the dataclass would produce an
    object whose ``run`` field lies. Callers that only need the numbers get
    them; callers that need a live run must re-run the backtest.

    Raises ``ValueError`` when the file is not a recognized report — a wrong
    file read as a report would silently yield empty metrics.
    """
    p = Path(path)
    data = json.loads(p.read_text())
    if not isinstance(data, dict) or data.get("schema") != REPORT_SCHEMA:
        raise ValueError(
            f"{p} is not a {REPORT_SCHEMA} report "
            f"(schema={data.get('schema') if isinstance(data, dict) else type(data)!r})"
        )
    return data


# ----------------------------------------------------------------- internals


def _check_sim_kwargs(sim_kwargs: Dict[str, Any]) -> None:
    clash = _RESERVED_SIM_KWARGS.intersection(sim_kwargs)
    if clash:
        raise ValueError(
            f"{sorted(clash)} are owned by BacktestConfig; set them there, "
            f"not in **sim_kwargs"
        )


def _run_capturing(
    sim: MarketSimulation,
    track_ids: Optional[Sequence[str]],
    cfg: BacktestConfig,
) -> Dict[str, BacktestReport]:
    roster_ids = [p.participant_id for p in sim.participants]
    if track_ids is None:
        tracked = roster_ids
    else:
        missing = set(track_ids) - set(roster_ids)
        if missing:
            raise KeyError(f"participants not in roster: {sorted(missing)}")
        tracked = list(track_ids)
    by_id = {p.participant_id: p for p in sim.participants}

    # Pre-run equity at day-0 prices (holdings start empty -> initial cash).
    curves: Dict[str, List[float]] = {
        pid: [by_id[pid].equity(sim.tape.prices_at(0))] for pid in tracked
    }
    dates: List[date] = []

    # Mirror MarketSimulation.run(), capturing day-close equity per step.
    steps = 0
    while not sim.is_terminal():
        consumed = sim.current_index
        if not sim.step():
            break
        steps += 1
        dates.append(sim.tape.dates[consumed])
        close_prices = sim.tape.prices_at(consumed)
        for pid in tracked:
            curves[pid].append(by_id[pid].equity(close_prices))
    run = RunResult(
        steps=steps,
        reason=sim._termination_reason(),
        final_equity={p.participant_id: p.equity(sim.prices()) for p in sim.participants},
    )

    fills_by_pid = _harvest_fills(sim, tracked) if cfg.track_fills else {}

    reports: Dict[str, BacktestReport] = {}
    for pid in tracked:
        curve = curves[pid]
        returns = [
            curve[i] / curve[i - 1] - 1.0 if curve[i - 1] > 0 else 0.0
            for i in range(1, len(curve))
        ]
        metrics = (
            {
                k: float(v)
                for k, v in FinancialMetrics(
                    returns, risk_free_rate=cfg.risk_free_rate
                ).to_dict().items()
            }
            if len(returns) >= 2
            else {}
        )
        account = by_id[pid].account
        mean_equity = exact_sum(curve) / len(curve)
        fills = fills_by_pid.get(pid, [])
        reports[pid] = BacktestReport(
            participant_id=pid,
            dates=list(dates),
            equity_curve=curve,
            returns=returns,
            metrics=metrics,
            turnover=account.cumulative_turnover / mean_equity if mean_equity > 0 else 0.0,
            total_fees=account.cumulative_fees,
            n_fills=len(fills),
            fills=fills,
            avg_cost_bps=_avg_cost_bps(fills, sim.tape),
            run=run,
        )
    return reports


def _harvest_fills(
    sim: MarketSimulation, tracked: Sequence[str]
) -> Dict[str, List[Dict[str, Any]]]:
    wanted = set(tracked)
    out: Dict[str, List[Dict[str, Any]]] = {pid: [] for pid in tracked}
    for event in sim.event_log.fills:
        payload = dict(event.payload)
        pid = payload.get("participant")
        if pid in wanted:
            out[pid].append(payload)
    return out


def _avg_cost_bps(fills: Sequence[Mapping[str, Any]], tape: PriceTape) -> float:
    """Notional-weighted execution cost vs same-day tape close, in bps.

    Positive = adverse (buys above / sells below the close), which is the
    expected sign under the loop's half-spread + impact model.
    """
    if not fills:
        return 0.0
    index_by_date = {d: i for i, d in enumerate(tape.dates)}
    total_cost = 0.0
    total_notional = 0.0
    for f in fills:
        d = date.fromisoformat(f["date"])
        idx = index_by_date.get(d)
        if idx is None:
            continue
        close = tape.prices_at(idx).get(f["ticker"], 0.0)
        if close <= 0:
            continue
        sign = 1.0 if f["side"] == "buy" else -1.0
        notional = f["quantity"] * f["price"]
        total_cost += sign * (f["price"] / close - 1.0) * 1e4 * notional
        total_notional += notional
    return total_cost / total_notional if total_notional > 0 else 0.0


__all__ = [
    "BacktestConfig",
    "BacktestReport",
    "run_backtest",
    "run_counterfactual_backtest",
    "save_report",
]
