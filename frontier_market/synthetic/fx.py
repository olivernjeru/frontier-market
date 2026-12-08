"""
Synthetic FX Market
===================

A seeded FMU/USD exchange-rate process for the synthetic frontier exchange,
mirroring the :class:`SyntheticCentralBank` pattern (pre-generated frozen
path, deterministic from seed, persisted with the world).

Model
-----
Log-rate Ornstein-Uhlenbeck around a drifting purchasing-power trend, with
depreciation pressure coupled to the central bank's existing
``flight_pressure`` signal, and 2-state regime-switching volatility whose
stress-entry probability rises with that pressure:

    m_t      = log(S_0) + ppp_drift * t / 252          (FMU depreciates ~4%/yr)
    dlogS_t  = kappa * (m_t - logS_t) / 252
               + beta_f * pressure_t / 252
               + sigma(regime_t) / sqrt(252) * z_t
    P(calm -> stress)_t = p_enter + lambda_p * pressure_t
    sigma_stress ~ 3 * sigma_calm

This reuses the macro channel that already exists (easing-rate surprises
compress the local-currency carry) and gives EM-realistic behavior: long
calm drift punctuated by sharp depreciation episodes around policy
surprises. Rates are quoted FMU per USD, so rising rate = FMU depreciating.

One pair ships in v1 (``"FMUUSD"`` — USD dominates repatriation/invoice
flows in frontier equity markets), but everything is keyed by pair symbol: the
world stores ``Dict[pair, List[FXSnapshot]]`` and additional pairs are
config (extra engine instances with distinct sub-seed offsets), not code.

RNG sub-seeds continue the bank's convention: ``seed + 900`` (diffusion) and
``seed + 1000`` (regime), offset further by a stable per-pair hash so
multiple pairs draw independent streams.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import List, Optional, Sequence

from .bank import RateSnapshot

DEFAULT_PAIR = "FMUUSD"

# Diverse foreign-investor home currencies. The synthetic FX market is keyed by
# pair symbol "FMU<CCY>" (FMU per unit of the foreign currency); these are
# EM-typical opening levels used when a multi-currency world is requested. USD
# dominates repatriation/invoice flows, so it remains the default single pair.
DEFAULT_INITIAL_RATES = {
    "USD": 130.0,
    "EUR": 140.0,
    "GBP": 165.0,
    "ZAR": 7.0,
    "CNY": 18.0,
    "JPY": 0.9,
}


def pair_for(currency: str) -> str:
    """Pair symbol for a home currency, e.g. ``"EUR" -> "FMUEUR"``."""
    return f"FMU{currency.upper()}"


def currency_of(pair: str) -> str:
    """Inverse of :func:`pair_for`: ``"FMUEUR" -> "EUR"`` (else the pair as-is)."""
    return pair[3:] if pair.upper().startswith("FMU") and len(pair) > 3 else pair


TRADING_DAYS_PER_YEAR = 252


@dataclass(frozen=True)
class FXSnapshot:
    """Exchange rate + regime on one date. Rate is FMU per USD (rising =
    FMU depreciating); ``depreciation_1d`` is the fractional daily change."""

    date: date
    pair: str
    rate: float
    regime: str                 # "calm" | "stress"
    depreciation_1d: float


def _pair_offset(pair: str) -> int:
    """Stable small offset per pair so multi-pair streams are independent."""
    return int.from_bytes(
        hashlib.sha256(f"fx|{pair}".encode("utf-8")).digest()[:2], "big"
    )


@dataclass
class SyntheticFXMarket:
    """Synthetic FX process for one currency pair.

    Parameters
    ----------
    seed
        Master seed (sub-seeded per stream and pair; deterministic).
    pair
        Pair symbol, quoted FMU per unit of foreign currency.
    initial_rate
        Starting rate (FMU per USD; EM-typical level).
    ppp_drift
        Annualized drift of the purchasing-power trend (positive = the FMU
        structurally depreciates).
    mean_reversion
        OU reversion speed toward the drifting trend (per year).
    calm_vol / stress_vol
        Annualized log-rate volatility per regime.
    p_enter_stress / p_exit_stress
        Daily regime-transition base probabilities.
    pressure_stress_coupling
        Added to the daily stress-entry probability per unit of
        capital-flight pressure (lambda_p).
    pressure_depreciation_beta
        Annualized depreciation drift added per unit of pressure (beta_f) —
        the carry channel: easing surprises weaken the FMU.
    """

    seed: int = 0
    pair: str = DEFAULT_PAIR
    initial_rate: float = 130.0
    ppp_drift: float = 0.04
    mean_reversion: float = 1.0
    calm_vol: float = 0.05
    stress_vol: float = 0.15
    p_enter_stress: float = 0.01
    p_exit_stress: float = 0.10
    pressure_stress_coupling: float = 0.05
    pressure_depreciation_beta: float = 0.10
    # Rate-differential carry (UIP/CIP): when a foreign-rate path is supplied
    # to simulate(), the FMU appreciates per unit (local - foreign) rate
    # differential at this annualized strength. 0.0 (default) = no carry.
    carry_beta: float = 0.0

    _diffusion_rng: random.Random = field(init=False, repr=False)
    _regime_rng: random.Random = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if self.initial_rate <= 0:
            raise ValueError(f"initial_rate must be > 0, got {self.initial_rate}")
        if self.calm_vol <= 0 or self.stress_vol <= 0:
            raise ValueError("volatilities must be positive")
        for name in ("p_enter_stress", "p_exit_stress"):
            if not 0.0 <= getattr(self, name) <= 1.0:
                raise ValueError(f"{name} must be in [0, 1]")
        self._reset_rngs()

    def _reset_rngs(self) -> None:
        off = _pair_offset(self.pair)
        self._diffusion_rng = random.Random(self.seed + 900 + off)
        self._regime_rng = random.Random(self.seed + 1000 + off)

    # ----- Public API -----

    def simulate(
        self,
        n_days: int,
        start_date: Optional[date] = None,
        policy_rates: Optional[Sequence[RateSnapshot]] = None,
        dates: Optional[Sequence[date]] = None,
        common_factor: Optional[Sequence[float]] = None,
        correlation_load: float = 0.0,
        foreign_rate_path: Optional[Sequence[float]] = None,
    ) -> List[FXSnapshot]:
        """Generate a daily FX path of length ``n_days``.

        ``policy_rates`` (index-aligned) supplies the capital-flight
        pressure coupling; absent, pressure is 0 throughout. ``dates``
        supplies the shared trading-day axis; absent, consecutive calendar
        days from ``start_date`` are used (the bank's default axis).

        ``common_factor`` + ``correlation_load`` (cross-pair correlation):
        when given, each daily shock is ``load * common_factor[i] +
        sqrt(1 - load^2) * idio`` — a shared "global dollar" factor that makes
        multiple pairs co-move (pairwise corr ~= load^2). ``load=0`` (default)
        reduces exactly to the independent idiosyncratic draw (bit-identical).

        ``foreign_rate_path`` (carry): with ``policy_rates`` and
        ``carry_beta>0``, the FMU appreciates by ``carry_beta * (local - foreign)``
        per year (high local rates attract inflows). ``None`` (default) = no carry.
        """
        if n_days < 0:
            raise ValueError(f"n_days must be non-negative, got {n_days}")
        if n_days == 0:
            return []
        if dates is not None and len(dates) < n_days:
            raise ValueError(
                f"dates length {len(dates)} is shorter than n_days={n_days}"
            )
        if not 0.0 <= correlation_load <= 1.0:
            raise ValueError(
                f"correlation_load must be in [0, 1], got {correlation_load}"
            )
        if common_factor is not None and len(common_factor) < n_days:
            raise ValueError(
                f"common_factor length {len(common_factor)} shorter than "
                f"n_days={n_days}"
            )
        if foreign_rate_path is not None and len(foreign_rate_path) < n_days:
            raise ValueError(
                f"foreign_rate_path length {len(foreign_rate_path)} shorter than "
                f"n_days={n_days}"
            )

        start_date = start_date or date(2024, 1, 2)
        self._reset_rngs()  # deterministic per call

        log_rate = math.log(self.initial_rate)
        log_anchor = log_rate
        stress = False
        cur_date = start_date
        out: List[FXSnapshot] = []

        for i in range(n_days):
            pressure = (
                policy_rates[i].flight_pressure
                if policy_rates is not None and i < len(policy_rates)
                else 0.0
            )

            # Regime transition (pressure raises the stress-entry hazard).
            if stress:
                if self._regime_rng.random() < self.p_exit_stress:
                    stress = False
            else:
                p_enter = min(
                    1.0,
                    self.p_enter_stress
                    + self.pressure_stress_coupling * pressure,
                )
                if self._regime_rng.random() < p_enter:
                    stress = True

            trend = log_anchor + self.ppp_drift * (i + 1) / TRADING_DAYS_PER_YEAR
            sigma = (self.stress_vol if stress else self.calm_vol) / math.sqrt(
                TRADING_DAYS_PER_YEAR
            )
            # Always draw the idiosyncratic shock (preserves the RNG sequence);
            # blend with a shared common factor when correlating pairs. load=0
            # or no common factor -> z == idio (bit-identical).
            idio_z = self._diffusion_rng.gauss(0.0, 1.0)
            if common_factor is not None and correlation_load > 0.0:
                z = (
                    correlation_load * float(common_factor[i])
                    + math.sqrt(1.0 - correlation_load * correlation_load) * idio_z
                )
            else:
                z = idio_z
            # Rate-differential carry: high local rate -> FMU appreciates
            # (dlog down). Requires a foreign-rate path + local policy rates.
            carry = 0.0
            if (foreign_rate_path is not None and policy_rates is not None
                    and self.carry_beta != 0.0 and i < len(policy_rates)):
                local_rate = policy_rates[i].rate
                carry = -self.carry_beta * (
                    local_rate - float(foreign_rate_path[i])
                ) / TRADING_DAYS_PER_YEAR
            dlog = (
                self.mean_reversion * (trend - log_rate) / TRADING_DAYS_PER_YEAR
                + self.pressure_depreciation_beta * pressure / TRADING_DAYS_PER_YEAR
                + carry
                + sigma * z
            )
            log_rate += dlog

            out.append(FXSnapshot(
                date=dates[i] if dates is not None else cur_date,
                pair=self.pair,
                rate=math.exp(log_rate),
                regime="stress" if stress else "calm",
                depreciation_1d=math.exp(dlog) - 1.0,
            ))
            cur_date = cur_date + timedelta(days=1)

        return out


def simulate_fx_common_factor(n_days: int, seed: int) -> List[float]:
    """Shared "global dollar" standard-normal factor path for cross-pair
    correlation. Deterministic; sub-seeded under the ``"fx|common"`` SHA-256
    namespace (distinct from the per-pair offsets, so it never collides)."""
    if n_days <= 0:
        return []
    key = f"fx|common|{seed}".encode("utf-8")
    sub = int.from_bytes(hashlib.sha256(key).digest()[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF
    rng = random.Random(sub)
    return [rng.gauss(0.0, 1.0) for _ in range(n_days)]


__all__ = [
    "DEFAULT_PAIR",
    "DEFAULT_INITIAL_RATES",
    "FXSnapshot",
    "SyntheticFXMarket",
    "pair_for",
    "currency_of",
    "simulate_fx_common_factor",
]
