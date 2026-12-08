"""
End-to-End Synthetic-Market Demo
================================

A runnable script that exercises every public surface of the synthetic
market:

    1. Generate a single deterministic world (seed=42, 60 securities,
       252 days, with bank-pressure coupling enabled).
    2. Validate its calibration against the stylized-fact targets.
    3. Save it to disk, reload, and confirm round-trip equivalence.
    4. Generate a multi-seed batch (5 worlds) and report cross-seed
       summary statistics.

Designed to be both a usage example and an integration smoke test.
Run directly::

    PYTHONPATH=.. python -m frontier_market.synthetic.demo

or import :func:`run_demo` from a notebook / experiment driver.

The demo writes its persisted market to a temp file by default; pass
``output_path=...`` to keep the output for inspection.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Optional

from .batch import generate_multi_seed_universes
from .calibration import (
    StylizedFactTargets,
    validate_market_calibration,
)
from .persistence import load_market, save_market
from .world import SyntheticMarket
from ..infrastructure.exact_sum import exact_sum


def run_demo(
    seed: int = 42,
    n_securities: int = 60,
    n_days: int = 252,
    flight_pressure_beta: float = 0.10,
    output_path: Optional[Path] = None,
    batch_seeds: Optional[list] = None,
    print_summary: bool = True,
) -> dict:
    """Run the end-to-end demo and return a summary dict.

    Parameters
    ----------
    seed
        Master seed for the primary world.
    n_securities
        Universe size.
    n_days
        Trading days to simulate.
    flight_pressure_beta
        Bank-pressure coupling. 0 = decoupled; 0.10 = mild coupling.
    output_path
        Where to persist the primary world. ``None`` -> temp file.
    batch_seeds
        Seeds for the multi-world batch step. ``None`` -> [1, 2, 3, 4, 5].
    print_summary
        If True, print human-readable summary.

    Returns
    -------
    dict with keys:
        ``world``          -- the primary :class:`SyntheticMarket`.
        ``persist_path``   -- :class:`Path` of the saved file.
        ``round_trip_ok``  -- bool, persistence round-trip equivalence.
        ``calibration``    -- :class:`CalibrationReport`.
        ``batch_worlds``   -- list of :class:`SyntheticMarket`.
        ``batch_summary``  -- dict of cross-seed metrics.
    """
    if batch_seeds is None:
        batch_seeds = [1, 2, 3, 4, 5]

    # 1. Primary world.
    # Demo uses the daily-only fast path so it stays runnable in seconds;
    # researchers wanting microstructure should call SyntheticMarket
    # directly with the canonical intraday default.
    world = SyntheticMarket.generate(
        seed=seed, n_securities=n_securities, n_days=n_days,
        flight_pressure_beta=flight_pressure_beta, daily_only=True,
    )
    if print_summary:
        print(f"== Generated {n_securities}-security world (seed={seed}) ==")
        print(f"  Tickers (first 10): {world.ticker_list()[:10]}")
        print(f"  Days simulated:     {world.n_days}")
        print(f"  Latest rate:        {world.latest_rate():.4f}")
        print(f"  Indices:            {sorted(world.indices.keys())}")

    # 2. Calibration.
    report = validate_market_calibration(world, StylizedFactTargets())
    if print_summary:
        print()
        print("== Calibration ==")
        print(f"  is_calibrated: {report.is_calibrated}")
        for key, val in report.summary.items():
            if isinstance(val, float):
                print(f"  {key:32s} {val:.4f}")
            else:
                print(f"  {key:32s} {val}")
        if report.failures:
            print("  Failures:")
            for f in report.failures:
                print(f"    - {f}")

    # 3. Persistence round-trip.
    if output_path is None:
        tmp = tempfile.NamedTemporaryFile(
            suffix=".json", prefix="syn_market_", delete=False,
        )
        tmp.close()
        output_path = Path(tmp.name)
    persist_path = save_market(world, output_path)
    reloaded = load_market(persist_path)
    round_trip_ok = (
        world.ticker_list() == reloaded.ticker_list()
        and world.latest_prices() == reloaded.latest_prices()
        and world.latest_rate() == reloaded.latest_rate()
    )
    if print_summary:
        print()
        print("== Persistence ==")
        print(f"  Saved to:       {persist_path}")
        print(f"  File size:      {persist_path.stat().st_size:,} bytes")
        print(f"  Round-trip OK:  {round_trip_ok}")

    # 4. Multi-seed batch.
    batch = generate_multi_seed_universes(
        batch_seeds, n_securities=n_securities, n_days=n_days,
        flight_pressure_beta=flight_pressure_beta, daily_only=True,
    )
    terminal_returns: dict = {}
    for w in batch:
        latest = w.latest_prices()
        # Compute average terminal return across the universe.
        rets = [
            latest[s.ticker] / s.initial_price - 1.0
            for s in w.securities
            if s.ticker in latest
        ]
        terminal_returns[w.seed] = exact_sum(rets) / len(rets) if rets else 0.0
    avg_across_seeds = (
        exact_sum(terminal_returns.values()) / len(terminal_returns)
        if terminal_returns
        else 0.0
    )
    batch_summary = {
        "n_worlds": len(batch),
        "avg_universe_return_per_seed": terminal_returns,
        "cross_seed_avg_return": avg_across_seeds,
    }
    if print_summary:
        print()
        print("== Multi-seed batch ==")
        print(f"  Worlds:                   {batch_summary['n_worlds']}")
        for s, r in terminal_returns.items():
            print(f"  Seed {s} avg return:        {r:+.2%}")
        print(f"  Cross-seed avg return:    {avg_across_seeds:+.2%}")

    return {
        "world": world,
        "persist_path": persist_path,
        "round_trip_ok": round_trip_ok,
        "calibration": report,
        "batch_worlds": batch,
        "batch_summary": batch_summary,
    }


if __name__ == "__main__":  # pragma: no cover
    run_demo()
