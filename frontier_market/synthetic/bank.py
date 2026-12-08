"""
Synthetic Central Bank
======================

A minimal abstract central bank for the synthetic emerging-market
exchange. Models the policy interest rate plus a couple of
macro-channel signals (capital-flight pressure, FX-pass-through) that
investor-side experiments can react to.

Why include this in the synthetic market?
    - In emerging markets, central-bank policy moves drive capital
      flight: a surprise rate cut compresses the carry, foreign holders
      exit, and stocks drop.
    - Without a central bank, nothing in the market carries the macro
      regime. Including one adds a signal that participants in real
      markets read.

This module stays simple: a stochastic policy-rate process
plus a derived "capital-flight pressure" gauge. Downstream consumers
(price simulator, agent population) read the rate and pressure and
adjust their behavior accordingly. This file does not couple back into
``prices.py`` — the integration happens in ``world.py``.

Process
-------
Policy rate evolves as an Ornstein-Uhlenbeck (mean-reverting) process
with optional discrete shocks at scheduled monetary-policy-committee
(MPC) dates.

    dr_t = κ * (μ - r_t) * dt + σ * dW_t  (between MPCs)
    r_{MPC} = r_{MPC^-} + jump  (on MPC days, jump in {-0.50, -0.25, 0, +0.25, +0.50}%)

Capital-flight pressure tracks the negative of the surprise component:
    pressure_t = clip(-(r_t - target_rate) * sensitivity, 0, 1)

where ``target_rate`` is the rolling expected rate. High pressure means
a sharp easing surprise (foreign holders exit emerging markets when the
local currency carry collapses).
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple


# ---- Default calibration (annualized rates, in decimal) ----

DEFAULT_NEUTRAL_RATE = 0.10            # 10% nominal neutral policy rate (EM-typical)
DEFAULT_MEAN_REVERSION = 0.5           # κ -- speed of mean reversion (per year)
DEFAULT_DAILY_VOL = 0.0008             # ~80 bps annual diffusion vol on the rate
DEFAULT_MPC_FREQUENCY_DAYS = 60        # MPC meets ~6x per year
DEFAULT_MPC_JUMP_OPTIONS = (-0.0050, -0.0025, 0.0, 0.0025, 0.0050)  # ±50 bps
DEFAULT_MPC_NO_CHANGE_PROB = 0.55       # 55% of meetings: hold
DEFAULT_INITIAL_RATE = 0.10
DEFAULT_RATE_FLOOR = 0.005             # 0.5% effective lower bound
DEFAULT_RATE_CEILING = 0.30            # 30% extreme cap
DEFAULT_FLIGHT_SENSITIVITY = 25.0      # pressure scale (so 100 bps surprise -> 0.25)


@dataclass(frozen=True)
class RateSnapshot:
    """Rate + derived signals on a given date.

    ``is_mpc_date`` marks scheduled monetary-policy-committee meeting days
    (whether or not the committee moved the rate) so downstream consumers —
    event calendars, news narration — can recover the MPC schedule from a
    persisted path.
    """

    date: date
    rate: float
    target_rate: float
    flight_pressure: float
    is_mpc_date: bool = False

    @property
    def surprise_bps(self) -> float:
        """Difference between actual and rolling-target rate, in basis points."""
        return (self.rate - self.target_rate) * 10_000


@dataclass
class SyntheticCentralBank:
    """Synthetic central bank modeling policy rate dynamics.

    Parameters
    ----------
    seed
        Master seed; determinism guaranteed.
    initial_rate
        Starting policy rate (decimal).
    neutral_rate
        Long-run mean to which the rate reverts.
    mean_reversion
        Speed of mean reversion (per year).
    daily_vol
        Daily diffusion vol on the rate.
    mpc_frequency_days
        Days between MPC meetings.
    mpc_jump_options
        Discrete jump sizes available at each MPC.
    mpc_no_change_prob
        Probability the MPC holds rates unchanged.
    rate_floor / rate_ceiling
        Hard bounds on the rate process.
    """

    seed: int = 0
    initial_rate: float = DEFAULT_INITIAL_RATE
    neutral_rate: float = DEFAULT_NEUTRAL_RATE
    mean_reversion: float = DEFAULT_MEAN_REVERSION
    daily_vol: float = DEFAULT_DAILY_VOL
    mpc_frequency_days: int = DEFAULT_MPC_FREQUENCY_DAYS
    mpc_jump_options: Tuple[float, ...] = DEFAULT_MPC_JUMP_OPTIONS
    mpc_no_change_prob: float = DEFAULT_MPC_NO_CHANGE_PROB
    rate_floor: float = DEFAULT_RATE_FLOOR
    rate_ceiling: float = DEFAULT_RATE_CEILING
    flight_sensitivity: float = DEFAULT_FLIGHT_SENSITIVITY

    _diffusion_rng: random.Random = field(init=False, repr=False)
    _mpc_rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not 0.0 <= self.rate_floor < self.rate_ceiling:
            raise ValueError(
                f"Invalid rate bounds: floor={self.rate_floor}, ceiling={self.rate_ceiling}"
            )
        if not 0.0 <= self.mpc_no_change_prob <= 1.0:
            raise ValueError("mpc_no_change_prob must be in [0, 1]")
        if self.mpc_frequency_days <= 0:
            raise ValueError("mpc_frequency_days must be positive")
        self._diffusion_rng = random.Random(self.seed + 700)
        self._mpc_rng = random.Random(self.seed + 800)

    # ----- Public API -----

    def simulate(
        self,
        n_days: int,
        start_date: Optional[date] = None,
        dates: Optional[List[date]] = None,
        policy_targets: Optional[Sequence[float]] = None,
    ) -> List[RateSnapshot]:
        """Generate a daily rate path of length ``n_days``.

        ``dates`` (optional, length >= n_days) supplies a shared trading-day
        axis (see :mod:`frontier_market.synthetic.trading_days`); when absent,
        consecutive calendar days from ``start_date`` are used (weekends
        included).

        ``policy_targets`` (optional, length >= n_days) supplies a per-day
        reversion anchor — the macro Taylor-rule target ``i*_t`` from
        :class:`~frontier_market.synthetic.macro.SyntheticMacroEconomy`. When
        given, the OU drift reverts toward ``policy_targets[i]`` and the
        flight-pressure "surprise" is measured against it, so the bank becomes
        the policy node of the coupled economy. ``None`` (default) uses an
        EWMA of the recent rate as the target.
        """
        if n_days < 0:
            raise ValueError(f"n_days must be non-negative, got {n_days}")
        if n_days == 0:
            return []
        if dates is not None and len(dates) < n_days:
            raise ValueError(
                f"dates length {len(dates)} is shorter than n_days={n_days}"
            )
        if policy_targets is not None and len(policy_targets) < n_days:
            raise ValueError(
                f"policy_targets length {len(policy_targets)} is shorter than "
                f"n_days={n_days}"
            )

        start_date = start_date or date(2024, 1, 2)
        # Reset rngs so simulate is deterministic per call.
        self._diffusion_rng = random.Random(self.seed + 700)
        self._mpc_rng = random.Random(self.seed + 800)

        out: List[RateSnapshot] = []
        rate = self.initial_rate
        target = self.neutral_rate
        cur_date = start_date

        for i in range(n_days):
            # Reversion anchor: the macro Taylor target when coupled, else the
            # rolling EWMA target maintained below.
            if policy_targets is not None:
                target = float(policy_targets[i])

            # Mean-reverting diffusion step
            dt = 1.0 / 252.0
            drift = self.mean_reversion * (target - rate) * dt
            shock = self._diffusion_rng.gauss(0.0, self.daily_vol)
            rate = rate + drift + shock

            # MPC scheduled jump every mpc_frequency_days
            is_mpc = i > 0 and i % self.mpc_frequency_days == 0
            if is_mpc:
                if self._mpc_rng.random() >= self.mpc_no_change_prob:
                    jump = self._mpc_rng.choice(self.mpc_jump_options)
                    rate = rate + jump

            # Hard bounds
            rate = max(self.rate_floor, min(self.rate_ceiling, rate))

            # Uncoupled: update the target as an exponentially weighted recent
            # rate. Coupled mode keeps the supplied macro target.
            if policy_targets is None:
                target = 0.95 * target + 0.05 * rate
            pressure = self._compute_flight_pressure(rate, target)

            out.append(RateSnapshot(
                date=dates[i] if dates is not None else cur_date,
                rate=rate, target_rate=target, flight_pressure=pressure,
                is_mpc_date=is_mpc,
            ))
            cur_date = cur_date + timedelta(days=1)

        return out

    def _compute_flight_pressure(self, rate: float, target: float) -> float:
        """Pressure rises when rate cuts (rate < target) — easing surprise."""
        surprise = rate - target  # negative when CB cuts vs expectation
        raw = -surprise * self.flight_sensitivity
        return max(0.0, min(1.0, raw))


def simulate_policy_path(
    n_days: int,
    seed: int = 0,
    start_date: Optional[date] = None,
    initial_rate: float = DEFAULT_INITIAL_RATE,
) -> List[RateSnapshot]:
    """One-shot convenience: simulate a policy-rate path."""
    return SyntheticCentralBank(seed=seed, initial_rate=initial_rate).simulate(
        n_days, start_date=start_date,
    )
