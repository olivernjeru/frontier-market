"""
Synthetic Macro Economy (latent driver)
=======================================

The deterministic latent backbone of the synthetic coupled economy. It
produces a daily macro-state path (growth, inflation, risk-appetite, a
regime label, and a Taylor-rule policy-rate target) that every other
generator reads, so policy rates, FX, equity drift/vol, news intensity and
listing/delisting cadence co-move coherently instead of being independent
streams.

Design (see ``synthetic/COUPLED_ECONOMY_DESIGN.md``)
---------------------------------------------------
- **Exogenous.** The state is a pure function of the seed; it is an
  exogenous shared driver, not feedback from within-tape events, so it
  preserves the event-study counterfactual and 1-to-1 reproducibility.
- **Ground truth for research.** The path is exposed on ``world.macro_states``
  so factor models / regime detection / OOD evaluation can use the true
  latent state.
- **Off by default.** Nothing runs unless a caller opts in; default worlds
  are bit-identical.

Two layered modes (structural default, opt-in regime)
-----------------------------------------------------
- ``"structural"`` (default): three independent Ornstein-Uhlenbeck (OU,
  mean-reverting) factors — growth ``g_t`` -> trend, inflation ``pi_t`` ->
  target, and a latent risk factor ``u_t`` -> 0 reported squashed as
  ``risk_appetite = tanh(u_t) in (-1, 1)``. A coarse regime label is derived
  from (growth, appetite) for analysis.
- ``"regime"`` (opt-in): a discrete regime ``s_t in {expansion, slowdown,
  recession, crisis}`` evolves as a seeded first-order Markov chain; each
  regime sets the OU targets and vols of (g, pi, u). Yields heavier tails and
  clustered stress. Same transmission below, so downstream consumers are
  mode-agnostic.

Transmission (shared by both modes)
-----------------------------------
Policy-rate target via a Taylor-rule-lite (Taylor 1993):

    i*_t = r_neutral_real + pi_t + phi_pi * (pi_t - pi*) + phi_g * (g_t - g*)

clamped to ``[rate_floor, rate_ceiling]``. With the EM-typical defaults
(r_neutral_real=5%, pi*=5%) the baseline nominal target is ~10%, matching
``SyntheticCentralBank``'s neutral rate. With ``macro_couple=True`` the bank
reverts toward ``i*_t`` instead of a static neutral.

Algorithm / data structure
--------------------------
- OU factors: cheap O(n_days) recursions; reproducible via isolated
  ``random.Random`` streams sub-seeded from the master seed under the SHA-256
  namespace ``"macro|"`` (the registry in COUPLED_ECONOMY_DESIGN.md reserves
  this; new streams must not reuse existing integer offsets).
- Regime chain: O(n_days) categorical draws against a fixed transition matrix.

Methodology / sources
---------------------
Taylor rule (J. B. Taylor, 1993, "Discretion versus policy rules in
practice"); Ornstein-Uhlenbeck mean reversion for the latent factors (G. E.
Uhlenbeck & L. S. Ornstein, 1930, "On the theory of the Brownian motion"; the
process O. Vasicek, 1977, "An equilibrium characterization of the term
structure", used for the short rate); regime-switching macro dynamics
(Hamilton, 1989, "A new approach to the economic analysis of nonstationary time
series and the business cycle").
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from ..infrastructure.exact_sum import exact_sum

TRADING_DAYS_PER_YEAR = 252

# Regime labels (ordered worst -> best is not assumed anywhere; treated as a set)
REGIMES: Tuple[str, ...] = ("expansion", "slowdown", "recession", "crisis")


def _seed_for(master_seed: int, *parts: object) -> int:
    """SHA-256 sub-seed under the reserved ``"macro|"`` namespace (stable,
    cross-platform, PYTHONHASHSEED-independent)."""
    key = "macro|" + "|".join(str(p) for p in (master_seed, *parts))
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF


@dataclass(frozen=True)
class MacroState:
    """Latent macro state on one date (ground truth, exposed on the world)."""

    date: date
    growth: float          # g_t, annualized real growth
    inflation: float       # pi_t, annualized
    risk_appetite: float   # a_t = tanh(u_t) in (-1, 1); <0 = risk-off/stress
    regime: str            # one of REGIMES (derived in structural mode)
    policy_target: float   # i*_t, Taylor-rule nominal policy-rate target (decimal)


# Per-regime OU targets/vols for the regime-switching mode.
@dataclass(frozen=True)
class _RegimeParams:
    growth_mean: float
    inflation_mean: float
    appetite_mean: float      # target for the latent u_t (pre-tanh)
    vol_scale: float          # multiplies the base OU vols


_REGIME_TABLE: Dict[str, _RegimeParams] = {
    "expansion": _RegimeParams(0.07, 0.05, +0.8, 1.0),
    "slowdown": _RegimeParams(0.03, 0.06, +0.0, 1.2),
    "recession": _RegimeParams(-0.01, 0.04, -0.8, 1.6),
    "crisis": _RegimeParams(-0.04, 0.07, -1.6, 2.4),
}

# Persistent first-order Markov transition matrix (rows sum to 1).
_REGIME_TRANSITIONS: Dict[str, Tuple[Tuple[str, float], ...]] = {
    "expansion": (("expansion", 0.95), ("slowdown", 0.04), ("recession", 0.01),
                  ("crisis", 0.00)),
    "slowdown": (("expansion", 0.10), ("slowdown", 0.80), ("recession", 0.09),
                 ("crisis", 0.01)),
    "recession": (("expansion", 0.02), ("slowdown", 0.15), ("recession", 0.78),
                  ("crisis", 0.05)),
    "crisis": (("expansion", 0.00), ("slowdown", 0.10), ("recession", 0.40),
               ("crisis", 0.50)),
}


@dataclass
class MacroConfig:
    """Tunable macro parameters (every coupling coefficient is exposed for
    research sensitivity sweeps; defaults are EM-typical, finalized in the
    calibration artifact)."""

    # Structural-mode OU factors
    growth_trend: float = 0.05
    growth_kappa: float = 1.0
    growth_vol: float = 0.020
    inflation_target: float = 0.05
    inflation_kappa: float = 1.0
    inflation_vol: float = 0.015
    appetite_kappa: float = 2.0
    appetite_vol: float = 0.25            # on the latent u_t (pre-tanh)
    # Taylor rule
    r_neutral_real: float = 0.05
    phi_pi: float = 0.50
    phi_g: float = 0.50
    rate_floor: float = 0.005
    rate_ceiling: float = 0.30


@dataclass
class SyntheticMacroEconomy:
    """Deterministic latent macro driver. Mode ``"structural"`` (default) or
    ``"regime"``."""

    seed: int = 0
    mode: str = "structural"
    config: MacroConfig = field(default_factory=MacroConfig)

    def __post_init__(self) -> None:
        if self.mode not in ("structural", "regime"):
            raise ValueError(
                f"mode must be 'structural' or 'regime', got {self.mode!r}"
            )
        c = self.config
        if not 0.0 <= c.rate_floor < c.rate_ceiling:
            raise ValueError("invalid rate bounds")
        for name in ("growth_vol", "inflation_vol", "appetite_vol"):
            if getattr(c, name) <= 0:
                raise ValueError(f"{name} must be positive")

    # ----- Public API -----

    def simulate(
        self,
        n_days: int,
        start_date: Optional[date] = None,
        dates: Optional[Sequence[date]] = None,
    ) -> List[MacroState]:
        """Generate a daily macro-state path of length ``n_days``.

        ``dates`` (optional, length >= n_days) supplies a shared trading-day
        axis; absent, consecutive calendar days from ``start_date`` are used
        (the default axis of the bank and the FX engine)."""
        if n_days < 0:
            raise ValueError(f"n_days must be non-negative, got {n_days}")
        if n_days == 0:
            return []
        if dates is not None and len(dates) < n_days:
            raise ValueError(
                f"dates length {len(dates)} is shorter than n_days={n_days}"
            )

        c = self.config
        start_date = start_date or date(2024, 1, 2)
        # Isolated, per-call-reset streams (determinism per call).
        g_rng = random.Random(_seed_for(self.seed, "growth"))
        pi_rng = random.Random(_seed_for(self.seed, "inflation"))
        u_rng = random.Random(_seed_for(self.seed, "appetite"))
        regime_rng = random.Random(_seed_for(self.seed, "regime"))

        sqrt_dt = 1.0 / math.sqrt(TRADING_DAYS_PER_YEAR)
        dt = 1.0 / TRADING_DAYS_PER_YEAR

        # Initial conditions: start at the (structural) trend / target / neutral.
        g = c.growth_trend
        pi = c.inflation_target
        u = 0.0
        regime = "expansion"

        out: List[MacroState] = []
        cur_date = start_date
        for i in range(n_days):
            if self.mode == "regime":
                regime = self._step_regime(regime, regime_rng) if i > 0 else regime
                rp = _REGIME_TABLE[regime]
                g_target, pi_target, u_target = (
                    rp.growth_mean, rp.inflation_mean, rp.appetite_mean
                )
                vscale = rp.vol_scale
            else:
                g_target, pi_target, u_target = (
                    c.growth_trend, c.inflation_target, 0.0
                )
                vscale = 1.0

            # OU steps toward (regime/structural) targets.
            g += (c.growth_kappa * (g_target - g) * dt
                  + c.growth_vol * vscale * sqrt_dt * g_rng.gauss(0.0, 1.0))
            pi += (c.inflation_kappa * (pi_target - pi) * dt
                   + c.inflation_vol * vscale * sqrt_dt * pi_rng.gauss(0.0, 1.0))
            u += (c.appetite_kappa * (u_target - u) * dt
                  + c.appetite_vol * vscale * sqrt_dt * u_rng.gauss(0.0, 1.0))

            appetite = math.tanh(u)
            label = regime if self.mode == "regime" else _derive_label(g, appetite,
                                                                       c.growth_trend)
            target = self._taylor_target(g, pi)

            out.append(MacroState(
                date=dates[i] if dates is not None else cur_date,
                growth=g, inflation=pi, risk_appetite=appetite,
                regime=label, policy_target=target,
            ))
            cur_date = cur_date + timedelta(days=1)
        return out

    # ----- Internals -----

    def _taylor_target(self, g: float, pi: float) -> float:
        c = self.config
        i_star = (c.r_neutral_real + pi
                  + c.phi_pi * (pi - c.inflation_target)
                  + c.phi_g * (g - c.growth_trend))
        return max(c.rate_floor, min(c.rate_ceiling, i_star))

    @staticmethod
    def _step_regime(current: str, rng: random.Random) -> str:
        r = rng.random()
        cum = 0.0
        for nxt, p in _REGIME_TRANSITIONS[current]:
            cum += p
            if r < cum:
                return nxt
        return _REGIME_TRANSITIONS[current][-1][0]


def _derive_label(growth: float, appetite: float, trend: float) -> str:
    """Coarse regime label for the structural mode (analysis aid only)."""
    if appetite <= -0.5:
        return "crisis"
    if appetite <= -0.15 or growth < 0.4 * trend:
        return "recession"
    if appetite >= 0.25 and growth >= trend:
        return "expansion"
    return "slowdown"


# ---------------------------------------------------------------------------
# Sector-beta tables and the macro->equity coupling
# ---------------------------------------------------------------------------
#
# Signs are economically anchored (see COUPLED_ECONOMY_DESIGN.md); magnitudes
# are relative weights — the absolute effect is set by the scale coefficients in
# MacroEquityConfig. Keys must match securities.FME_SECTORS exactly (a test
# asserts this).

SECTOR_RATE_DURATION_BETA: Dict[str, float] = {
    "Banking": +0.30,
    "Insurance": +0.20,
    "Investment": +0.10,
    "Investment Services": +0.10,
    "Agricultural": -0.05,
    "Energy & Petroleum": -0.10,
    "Manufacturing & Allied": -0.20,
    "Commercial & Services": -0.20,
    "Construction & Allied": -0.40,
    "Automobiles & Accessories": -0.30,
    "Telecommunication & Technology": -0.30,
    "Real Estate Investment Trust": -0.60,
    "Exchange Traded Funds": 0.00,
}

# Used by the FX sector-differential equity coupling; defined here so the
# beta tables live together. Positive = benefits from FMU depreciation (exporter).
SECTOR_FX_EXPORT_BETA: Dict[str, float] = {
    "Banking": -0.10,
    "Insurance": -0.10,
    "Investment": -0.10,
    "Investment Services": 0.00,
    "Agricultural": +0.50,
    "Energy & Petroleum": -0.20,
    "Manufacturing & Allied": -0.10,
    "Commercial & Services": -0.20,
    "Construction & Allied": -0.20,
    "Automobiles & Accessories": -0.40,
    "Telecommunication & Technology": -0.30,
    "Real Estate Investment Trust": -0.10,
    "Exchange Traded Funds": 0.00,
}


@dataclass
class MacroEquityConfig:
    """Coupling coefficients for the macro->equity transmission. Every knob
    is exposed for research sensitivity sweeps; defaults are EM-typical."""

    rate_baseline: float = 0.10        # i_baseline (nominal neutral) for the discount channel
    discount_beta: float = -0.50       # annualized market-drift change per unit rate deviation
    erp_appetite: float = 0.05         # annualized market-drift change per unit risk-appetite
    vol_appetite: float = 0.50         # market-vol multiplier added per unit (-risk-appetite)
    rate_duration_scale: float = 0.05  # sector repricing return per unit-beta per +100bps move
    fx_exposure_scale: float = 1.0     # sector FX repricing return per unit-beta per unit depreciation


@dataclass(frozen=True)
class EquityCoupling:
    """Per-day macro->equity adjustment arrays consumed by ``PriceSimulator``.
    All deterministic functions of the macro state + rate path (no RNG)."""

    market_drift_add: List[float]            # annualized, per day (uniform across universe)
    market_vol_mult: List[float]             # per day (>= 0)
    sector_reprice: List[Dict[str, float]]   # per day: sector -> de-meaned one-off return


def build_equity_coupling(
    macro_states: Sequence[MacroState],
    rate_path: Sequence[float],
    securities: Sequence[object],
    config: Optional[MacroEquityConfig] = None,
    fx_depreciation: Optional[Sequence[float]] = None,
) -> EquityCoupling:
    """Build the separable, attributable macro->equity channels.

    Channels (each a labeled, additive component — see COUPLED_ECONOMY_DESIGN.md):
    - market-level discount + risk-appetite drift (uniform): ``discount_beta *
      (i_t - baseline) + erp_appetite * a_t`` (annualized);
    - market-level vol from risk-off: ``1 + vol_appetite * max(0, -a_t)``;
    - **de-meaned** sector rate-duration repricing (cross-sectional, zero market
      mean): ``(beta[s] - mean_beta) * (Δi_t / 100bps) * scale`` per day;
    - **de-meaned** sector FX-exposure repricing (only when
      ``fx_depreciation`` is supplied): ``(fx_beta[s] - mean_fx_beta) *
      depreciation_t * fx_scale`` per day — exporters gain when the FMU weakens,
      importers lose. Combined with the rate tilt into one ``sector_reprice``
      entry. De-meaning is over the actual universe so both tilts reallocate
      return across sectors without moving the market level (orthogonal +
      attributable).
    """
    cfg = config or MacroEquityConfig()
    n = len(macro_states)
    if len(rate_path) < n:
        raise ValueError(
            f"rate_path length {len(rate_path)} shorter than macro_states {n}"
        )
    if fx_depreciation is not None and len(fx_depreciation) < n:
        raise ValueError(
            f"fx_depreciation length {len(fx_depreciation)} shorter than "
            f"macro_states {n}"
        )

    sectors_present = {getattr(s, "sector", None) for s in securities}
    sectors_present.discard(None)

    # De-mean each sector-beta table over the actual universe (so the
    # cross-sectional tilt sums to ~0 each day -> no market-level leakage).
    def _demean(table: Dict[str, float]) -> Dict[str, float]:
        raw = [table.get(getattr(s, "sector", None), 0.0) for s in securities]
        mean_b = (exact_sum(raw) / len(raw)) if raw else 0.0
        return {sec: table.get(sec, 0.0) - mean_b for sec in sectors_present}

    rate_dm = _demean(SECTOR_RATE_DURATION_BETA)
    fx_dm = _demean(SECTOR_FX_EXPORT_BETA) if fx_depreciation is not None else {}

    market_drift_add: List[float] = []
    market_vol_mult: List[float] = []
    sector_reprice: List[Dict[str, float]] = []
    for t in range(n):
        a_t = macro_states[t].risk_appetite
        i_t = float(rate_path[t])
        market_drift_add.append(
            cfg.discount_beta * (i_t - cfg.rate_baseline) + cfg.erp_appetite * a_t
        )
        market_vol_mult.append(1.0 + cfg.vol_appetite * max(0.0, -a_t))
        d_rate = (i_t - float(rate_path[t - 1])) if t > 0 else 0.0
        moves = d_rate / 0.01  # in units of 100bps
        dep_t = float(fx_depreciation[t]) if fx_depreciation is not None else 0.0
        reprice: Dict[str, float] = {}
        for sec in sectors_present:
            val = rate_dm[sec] * moves * cfg.rate_duration_scale
            if fx_depreciation is not None:
                val += fx_dm[sec] * dep_t * cfg.fx_exposure_scale
            reprice[sec] = val
        sector_reprice.append(reprice)
    return EquityCoupling(
        market_drift_add=market_drift_add,
        market_vol_mult=market_vol_mult,
        sector_reprice=sector_reprice,
    )


def simulate_foreign_rate(
    n_days: int,
    seed: int = 0,
    neutral: float = 0.02,
    kappa: float = 0.5,
    vol: float = 0.005,
) -> List[float]:
    """Deterministic foreign (anchor) policy-rate path for FX carry.

    A simple Ornstein-Uhlenbeck process around a low developed-market neutral
    rate, seeded under the reserved ``"frate|"`` SHA-256 namespace (distinct
    from the local bank's ``+700/+800`` offsets, so no collision)."""
    if n_days <= 0:
        return []
    key = f"frate|{seed}".encode("utf-8")
    sub = int.from_bytes(hashlib.sha256(key).digest()[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF
    rng = random.Random(sub)
    dt = 1.0 / TRADING_DAYS_PER_YEAR
    sqrt_dt = 1.0 / math.sqrt(TRADING_DAYS_PER_YEAR)
    r = neutral
    out: List[float] = []
    for _ in range(n_days):
        r += kappa * (neutral - r) * dt + vol * sqrt_dt * rng.gauss(0.0, 1.0)
        out.append(max(0.0, r))
    return out


def simulate_macro(
    n_days: int,
    seed: int = 0,
    mode: str = "structural",
    start_date: Optional[date] = None,
) -> List[MacroState]:
    """One-shot convenience: simulate a macro-state path."""
    return SyntheticMacroEconomy(seed=seed, mode=mode).simulate(
        n_days, start_date=start_date,
    )


__all__ = [
    "MacroState",
    "MacroConfig",
    "SyntheticMacroEconomy",
    "simulate_macro",
    "REGIMES",
    "SECTOR_RATE_DURATION_BETA",
    "SECTOR_FX_EXPORT_BETA",
    "MacroEquityConfig",
    "EquityCoupling",
    "build_equity_coupling",
    "simulate_foreign_rate",
]
