"""
Reproducible Stylized-Fact Validation Report
============================================

Runs the daily + intraday stylized-fact battery (:mod:`.stylized_facts`) and the
6-moment calibration check (:mod:`.calibration`) over multiple seeded synthetic
worlds and writes a self-contained report: a JSON of per-seed + aggregate
results and a markdown table. The battery's curves for one world are drawn by
``frontier_market.viz.plot_stylized_facts`` (the ``visualization`` extra).

It shows, reproducibly, whether the synthetic market reproduces
literature-documented stylized facts (stylized-fact fidelity, not a replica of
any real named exchange), for downstream mechanism-design experiments.

Canonical mode: all seven facts are validated on a single intraday-up
``vol_clustering`` world. The daily GARCH(1,1) regime path scales per-day
intraday base volatility, so daily-aggregate volatility clustering survives
aggregation. Daily facts need >= 160 daily observations (the same horizon rule
as the daily-only mode), so the canonical world is generated at
``n_days = max(n_days, 160)``.

The ``daily_only, vol_clustering`` mode remains validated as a secondary mode
(its three daily facts are reported under ``daily_only:`` keys), and the
6-moment calibration check runs on it. Fat tails remain an intraday fact
either way: the daily +/-10% board clamp truncates daily tails by design.

Run::

    python -m frontier_market.synthetic.validation_report \
        --seeds 0 1 2 --securities 30 --days 90 --out results/validation
"""

from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict
from typing import Dict, List, Sequence

import numpy as np

from .calibration import validate_market_calibration
from .stylized_facts import StylizedFactThresholds, validate_stylized_facts
from .world import SyntheticMarket


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def validation_worlds(seed: int, n_securities: int = 30, n_days: int = 160):
    """The two worlds the report measures for one seed: ``(daily, intraday)``.

    The daily-only world gives the secondary mode's daily facts; the canonical
    battery runs on the intraday world, 60-second bars aggregated to days. Both
    have at least 160 days, since daily facts need 160 daily observations (the
    propagated regime is persistent, so short horizons under-sample it), and
    both cluster volatility. ``require_calibration=False``: the report measures
    and records outcomes, failures included, and a generate-time gate that
    raised would lose every other seed; the calibration verdict is written to
    the report instead. The gate stays on for ordinary callers. The intraday
    world takes about 40 seconds to generate.
    """
    daily = SyntheticMarket.generate(
        seed=seed, n_securities=n_securities, n_days=max(n_days, 160),
        build_indices=False, daily_only=True, vol_clustering=True,
        require_calibration=False)
    intraday = SyntheticMarket.generate(
        seed=seed, n_securities=n_securities, n_days=max(n_days, 160),
        build_indices=False, intraday_bar_interval_seconds=60.0,
        vol_clustering=True, require_calibration=False)
    return daily, intraday


def run_validation(
    seeds: Sequence[int] = (0, 1, 2),
    n_securities: int = 30,
    n_days: int = 90,
    out_dir: str = "results/validation",
    thresholds: StylizedFactThresholds | None = None,
) -> Dict:
    """Generate worlds across seeds, validate, and write the JSON and the markdown."""
    th = thresholds or StylizedFactThresholds()
    os.makedirs(out_dir, exist_ok=True)

    per_seed: List[Dict] = []
    fact_measured: Dict[str, List[float]] = {}
    fact_pass: Dict[str, List[bool]] = {}
    fact_meta: Dict[str, Dict[str, str]] = {}

    for seed in seeds:
        daily_world, intraday_world = validation_worlds(seed, n_securities, n_days)

        daily_rep = validate_stylized_facts(daily_world, th)
        intraday_rep = validate_stylized_facts(intraday_world, th)
        calib = validate_market_calibration(daily_world)

        # Canonical facts: the full battery on the intraday-up world.
        facts = list(intraday_rep.facts)
        for f in facts:
            fact_measured.setdefault(f.name, []).append(f.measured)
            fact_pass.setdefault(f.name, []).append(f.passed)
            fact_meta[f.name] = {"frequency": f.frequency,
                                 "condition": f.condition, "citation": f.citation}
        # Secondary mode: the daily-only world's daily facts, keyed apart.
        daily_only_facts = [f for f in daily_rep.facts if f.frequency == "daily"]
        for f in daily_only_facts:
            key = f"daily_only:{f.name}"
            fact_measured.setdefault(key, []).append(f.measured)
            fact_pass.setdefault(key, []).append(f.passed)
            fact_meta[key] = {"frequency": "daily (daily-only mode)",
                              "condition": f.condition, "citation": f.citation}

        per_seed.append({
            "seed": seed,
            "facts": [asdict(f) for f in facts],
            "daily_only_facts": [asdict(f) for f in daily_only_facts],
            "calibration_is_calibrated": calib.is_calibrated,
            "calibration_summary": calib.summary,
            "daily_summary": daily_rep.summary,
            "intraday_summary": intraday_rep.summary,
        })

    aggregate = {
        name: {
            "frequency": fact_meta[name]["frequency"],
            "condition": fact_meta[name]["condition"],
            "citation": fact_meta[name]["citation"],
            "mean_measured": float(np.mean(vals)),
            "std_measured": float(np.std(vals)),
            "pass_rate": float(np.mean(fact_pass[name])),
            "n_seeds": len(vals),
        }
        for name, vals in fact_measured.items()
    }
    all_pass = all(v["pass_rate"] == 1.0 for v in aggregate.values())

    result = {
        "config": {"seeds": list(seeds), "n_securities": n_securities, "n_days": n_days},
        "all_facts_pass_every_seed": all_pass,
        "aggregate": aggregate,
        "per_seed": per_seed,
    }

    with open(os.path.join(out_dir, "validation_report.json"), "w") as fh:
        json.dump(result, fh, indent=2)
    _write_markdown(result, os.path.join(out_dir, "validation_report.md"))

    return result


def _write_markdown(result: Dict, path: str) -> None:
    lines = ["# Stylized-fact validation report", "",
             f"Config: {result['config']}", "",
             f"All facts pass every seed: **{result['all_facts_pass_every_seed']}**", "",
             "| Fact | Freq | Mean measured | Condition | Pass rate | Citation |",
             "|------|------|--------------:|-----------|----------:|----------|"]
    for name, v in sorted(result["aggregate"].items(), key=lambda kv: kv[1]["frequency"]):
        lines.append(
            f"| {name} | {v['frequency']} | {v['mean_measured']:.4f} "
            f"| {v['condition']} | {v['pass_rate']:.0%} | {v['citation']} |")
    lines += ["", "Descriptive (not pass/fail): raw intraday excess kurtosis and "
              "zero-return fraction are reported per seed in the JSON; the raw 60s "
              "kurtosis is a tick-discreteness artifact (~90% exact-zero returns), "
              "so fat tails are measured on lightly block-aggregated returns.", ""]
    with open(path, "w") as fh:
        fh.write("\n".join(lines))


def _main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--seeds", type=int, nargs="+", default=[0, 1, 2])
    p.add_argument("--securities", type=int, default=30)
    p.add_argument("--days", type=int, default=90)
    p.add_argument("--out", type=str, default="results/validation")
    args = p.parse_args()
    result = run_validation(args.seeds, args.securities, args.days, args.out)
    print(f"all_facts_pass_every_seed={result['all_facts_pass_every_seed']}")
    for name, v in sorted(result["aggregate"].items()):
        print(f"  {v['frequency']:>8} {name:36s} mean={v['mean_measured']:+.4f} "
              f"pass={v['pass_rate']:.0%}")
    print(f"report -> {args.out}/validation_report.md")


if __name__ == "__main__":
    _main()
