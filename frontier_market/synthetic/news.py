"""
Synthetic News Engine
=====================

A deterministic, seeded stream of information events for the synthetic
exchange: firm earnings surprises, sector shocks, market-wide macro and
regulatory headlines, plus narration of the central bank's MPC decisions.

Why pre-generated (the ``SyntheticCentralBank`` pattern), not runtime
generation: the simulation loop's replay/counterfactual guarantee depends on
the tape and all background state being a pure function of the seed — and
price coupling has to happen at generation time anyway, because prices are
baked into the tape. Events are frozen dataclasses persisted with the world,
exactly like ``policy_rates``.

Event-study property
--------------------
Price coupling consumes ZERO extra RNG draws: the daily path applies the
impact arithmetic on its existing idiosyncratic draw, and the intraday path
derives the announcement bar by hash. A world generated with and without
news therefore shares identical stochastic shocks — the difference IS the
news impact, isolated exactly.

Impact model
------------
Each event carries three signed effects, decayed exponentially over
``decay_days`` from its effective bar (the first trading day on/after the
event date — the same convention corporate actions use):

- ``jump``        one-shot log-return on the effective bar only;
- ``drift_shift`` annualized drift addition, decayed;
- ``vol_mult``    volatility multiplier (>= 1 for |surprise| > 0), decayed
  toward 1.

Firm events hit one ticker; sector events fan out flat to the sector's
members; macro/regulatory events fan out market-wide — each scope with its
own impact scale. MPC narration events carry ZERO price impact: the policy
channel is already priced via ``flight_pressure_beta``, and double-counting
it would be a modeling error.

Seeding uses the SHA-256 sub-seed idiom from the corporate-actions
scheduler, so adding a security or changing one stream's config does not
reshuffle every other event.

Chronology note: the FY results headline (early February) precedes the
synthetic dividend ex-date (90-180 days after the fiscal year-end). The
earnings-dividend linkage (``earnings_surprises`` fed to the corporate-
actions scheduler) therefore tells a consistent same-fiscal-year story in
order: good year, beat headline, bigger dividend.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, FrozenSet, List, Optional, Sequence, Tuple

from .bank import RateSnapshot
from .securities import SyntheticSecurity
from ..infrastructure.exact_sum import exact_sum


# ---------------------------------------------------------------------------
# Data records
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class NewsEvent:
    """One synthetic information event (text + structured price effects)."""

    event_id: str
    date: date
    scope: str                      # "firm" | "sector" | "macro" | "regulatory"
    kind: str                       # e.g. "earnings_fy", "sector_shock", "mpc_decision"
    surprise: float                 # signed magnitude in [-1, 1]
    drift_shift: float              # annualized drift addition (decayed)
    vol_mult: float                 # >= 1.0 (decayed toward 1.0)
    jump: float                     # one-shot log-return on the effective bar
    decay_days: int
    headline: str                   # templated text (for text features)
    ticker: Optional[str] = None    # firm scope
    sector: Optional[str] = None    # sector scope
    payload: Dict[str, Any] = field(default_factory=dict)

    @property
    def has_price_impact(self) -> bool:
        return (
            self.drift_shift != 0.0 or self.jump != 0.0 or self.vol_mult != 1.0
        )

    @property
    def sentiment(self) -> float:
        """Signed directional tone in [-1, 1] (the event surprise). Derived,
        not stored, so it adds no serialization surface."""
        return self.surprise

    @property
    def severity(self) -> float:
        """Unsigned impact magnitude in [0, 1]."""
        return abs(self.surprise)


@dataclass(frozen=True)
class NewsImpactPath:
    """Per-ticker daily impact arrays (index-aligned with the date axis).

    ``drift_add`` is annualized; ``jump`` is a log-return applied on its day;
    ``vol_mult`` multiplies the day's volatility. Tickers without any event
    effect are absent from the dicts. ``issuer_event_days`` holds, per ticker,
    the day indices of its own (firm-scope) announcements, results or other
    material information, whatever their price impact: the sessions in which
    the daily price limit does not apply (Rule 5.10.5(i)).
    """

    n_days: int
    drift_add: Dict[str, List[float]]
    vol_mult: Dict[str, List[float]]
    jump: Dict[str, List[float]]
    issuer_event_days: Dict[str, FrozenSet[int]] = field(default_factory=dict)

    def is_issuer_event_day(self, ticker: str, i: int) -> bool:
        """Whether ``ticker``'s issuer announces on day ``i``."""
        days = self.issuer_event_days.get(ticker)
        return days is not None and i in days

    def for_day(self, ticker: str, i: int) -> Tuple[float, float, float]:
        """(drift_add, vol_mult, jump) for ``ticker`` on day ``i``."""
        d = self.drift_add.get(ticker)
        v = self.vol_mult.get(ticker)
        j = self.jump.get(ticker)
        return (
            d[i] if d is not None else 0.0,
            v[i] if v is not None else 1.0,
            j[i] if j is not None else 0.0,
        )


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class NewsConfig:
    """Tunable parameters for the synthetic news stream."""

    # Stream intensities
    earnings_per_year: int = 2              # FY (early Feb, prior fiscal year) + H1 (early Aug)
    earnings_surprise_std: float = 0.5
    sector_events_per_year: float = 2.0     # Poisson, per sector
    macro_events_per_year: float = 6.0      # Poisson, market-wide
    regulatory_events_per_year: float = 1.5  # Poisson, market-wide
    # Impact scalings (per unit |surprise| at firm scope)
    jump_per_unit_surprise: float = 0.04    # 4% log-return at |surprise| = 1
    drift_per_unit_surprise: float = 0.30   # annualized, decayed
    vol_mult_max: float = 2.0               # at |surprise| = 1
    default_decay_days: int = 10
    # Scope dampening (sector/market-wide events are individually weaker)
    sector_impact_scale: float = 0.5
    macro_impact_scale: float = 0.3
    regulatory_impact_scale: float = 0.3
    # Narrate MPC decisions as zero-impact headlines (the policy channel is
    # already priced via flight_pressure_beta; narration adds text only).
    narrate_mpc: bool = True
    # Extended firm-event taxonomy (opt-in): Poisson rate per security/year
    # over the catalog (M&A, profit warning, fraud, rating change, ...). 0.0
    # (default) adds no extended events and leaves the stream unchanged.
    extended_events_per_year: float = 0.0
    # Hawkes-lite clustering: scale the extended-event intensity by
    # (1 + beta * year-average flight pressure) so adverse news clusters in
    # stressed periods. Needs policy_rates. 0.0 (default) = no clustering.
    stress_clustering_beta: float = 0.0
    # Direct news-day volume surge: the day's volume is multiplied by
    # (1 + news_volume_beta * (news_vol_mult - 1)) in the price simulator, so
    # news days trade heavier directly. 0.0 (default) = off. For example, 3.0
    # gives a news day whose volatility multiplier is 2 four times its volume.
    # No source calibrates the value.
    news_volume_beta: float = 0.0
    # News-day range (spread) widening: widens the daily high-low band on
    # news days by (1 + news_spread_beta * (news_vol_mult - 1)). 0.0 (default) =
    # off. ~1.0 widens a 2x-vol news day's range ~2x.
    news_spread_beta: float = 0.0

    def __post_init__(self) -> None:
        if self.earnings_per_year not in (0, 1, 2):
            raise ValueError("earnings_per_year must be 0, 1 or 2")
        for name in ("sector_events_per_year", "macro_events_per_year",
                     "regulatory_events_per_year", "extended_events_per_year",
                     "stress_clustering_beta", "news_volume_beta",
                     "news_spread_beta"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must be non-negative")
        if self.vol_mult_max < 1.0:
            raise ValueError("vol_mult_max must be >= 1.0")
        if self.default_decay_days < 1:
            raise ValueError("default_decay_days must be >= 1")


# ---------------------------------------------------------------------------
# Internals
# ---------------------------------------------------------------------------


def _seed_for(master_seed: int, *parts: object) -> int:
    key = "news|" + "|".join(str(p) for p in (master_seed, *parts))
    digest = hashlib.sha256(key.encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF


def _event_id(master_seed: int, *parts: object) -> str:
    key = "news|" + "|".join(str(p) for p in (master_seed, *parts))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _poisson(rng: random.Random, lam: float) -> int:
    """Knuth's algorithm (random.Random has no Poisson sampler)."""
    if lam <= 0:
        return 0
    threshold = math.exp(-lam)
    k, p = 0, 1.0
    while True:
        p *= rng.random()
        if p <= threshold:
            return k
        k += 1


def _clamp_surprise(x: float) -> float:
    return max(-1.0, min(1.0, x))


def _pct(surprise: float) -> str:
    return f"{abs(surprise) * 20:.0f}%"


# ---------------------------------------------------------------------------
# Extended firm-event taxonomy and template-grammar headlines
# ---------------------------------------------------------------------------
#
# Each kind carries a sign tendency (+1 good / -1 bad / 0 two-sided) and base
# jump/drift/vol/decay magnitudes; the per-event magnitude scales them. Headline
# templates are slot-filled deterministically (ticker / pct / entity number) — no
# LLM. Selection weights bias toward the more common event types.

# Headline counterparties and agencies carry a role and a number, never a
# name ("Ratings Agency 2").
_ENTITY_NUMBERS: Tuple[int, ...] = tuple(range(1, 15))


@dataclass(frozen=True)
class _ExtKind:
    kind: str
    weight: float       # selection weight
    sign: int           # +1 good, -1 bad, 0 two-sided
    jump: float         # base one-shot |log-return| at magnitude 1
    drift: float        # base annualized |drift| at magnitude 1
    vol_mult: float     # max vol multiplier at magnitude 1 (>= 1)
    decay_days: int
    templates: Tuple[str, ...]


_EXTENDED_CATALOG: Tuple[_ExtKind, ...] = (
    _ExtKind("m_and_a", 1.0, +1, 0.12, 0.0, 1.6, 5, (
        "{ticker} surges on buyout approach from Holding Company {entity}",
        "Investment Firm {entity} tables takeover offer for {ticker}",
    )),
    _ExtKind("profit_warning", 1.5, -1, 0.08, 0.20, 1.8, 10, (
        "{ticker} issues profit warning; FY earnings seen down ~{pct}",
        "{ticker} flags weaker outlook, shares slide",
    )),
    _ExtKind("fraud", 0.4, -1, 0.18, 0.30, 2.5, 20, (
        "Regulator probes {ticker} over accounting irregularities",
        "{ticker} hit by fraud allegations; board launches review",
    )),
    _ExtKind("dividend_cut", 0.8, -1, 0.05, 0.10, 1.4, 8, (
        "{ticker} slashes dividend amid cash-flow strain",
        "{ticker} suspends payout to preserve capital",
    )),
    _ExtKind("special_dividend", 0.7, +1, 0.04, 0.05, 1.2, 5, (
        "{ticker} declares special dividend after windfall",
        "{ticker} returns cash via bumper special payout",
    )),
    _ExtKind("rating_upgrade", 0.9, +1, 0.05, 0.08, 1.2, 7, (
        "Ratings Agency {entity} upgrades {ticker} on improving fundamentals",
    )),
    _ExtKind("rating_downgrade", 0.9, -1, 0.06, 0.10, 1.4, 7, (
        "Ratings Agency {entity} downgrades {ticker} citing leverage",
    )),
    _ExtKind("ceo_change", 0.8, 0, 0.04, 0.0, 1.3, 4, (
        "{ticker} names new CEO in surprise board move",
    )),
    _ExtKind("strike", 0.6, -1, 0.05, 0.05, 1.5, 6, (
        "Labor strike halts operations at {ticker}",
    )),
    _ExtKind("sanction", 0.5, -1, 0.07, 0.10, 1.6, 12, (
        "FME sanctions {ticker} for a disclosure breach",
    )),
    _ExtKind("index_inclusion", 0.6, +1, 0.05, 0.0, 1.2, 5, (
        "{ticker} added to the SYN-25 index",
    )),
    _ExtKind("index_exclusion", 0.6, -1, 0.05, 0.0, 1.3, 5, (
        "{ticker} dropped from the SYN-25 index",
    )),
)

_EXT_TOTAL_WEIGHT = exact_sum(k.weight for k in _EXTENDED_CATALOG)


def _pick_ext_kind(rng: random.Random) -> _ExtKind:
    """Weighted categorical pick from the extended catalog (deterministic)."""
    r = rng.random() * _EXT_TOTAL_WEIGHT
    cum = 0.0
    for k in _EXTENDED_CATALOG:
        cum += k.weight
        if r < cum:
            return k
    return _EXTENDED_CATALOG[-1]


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------


@dataclass
class SyntheticNewsEngine:
    """Deterministic seeded news stream over a trading-day axis."""

    seed: int = 0
    config: NewsConfig = field(default_factory=NewsConfig)

    def generate(
        self,
        securities: Sequence[SyntheticSecurity],
        dates: Sequence[date],
        policy_rates: Optional[Sequence[RateSnapshot]] = None,
    ) -> List[NewsEvent]:
        """Generate all events whose date falls within ``dates``' span.

        ``dates`` is the world's trading-day axis (event effects are later
        index-mapped onto it by :func:`compute_news_impacts`).
        """
        if not dates or not securities:
            return []
        cfg = self.config
        start, end = dates[0], dates[-1]
        years = list(range(start.year, end.year + 1))
        sectors = sorted({s.sector for s in securities})
        out: List[NewsEvent] = []

        def in_window(d: date) -> bool:
            return start <= d <= end

        # ---- Firm earnings (FY reports the prior fiscal year) -----------
        for sec in securities:
            for year in years:
                slots = []
                if cfg.earnings_per_year >= 1:
                    slots.append(("earnings_fy", date(year, 2, 5), year - 1, "FY"))
                if cfg.earnings_per_year >= 2:
                    slots.append(("earnings_h1", date(year, 8, 5), year, "H1"))
                for kind, when, fiscal_year, period in slots:
                    if not in_window(when):
                        continue
                    rng = random.Random(
                        _seed_for(self.seed, "earn", sec.ticker, fiscal_year, period)
                    )
                    surprise = _clamp_surprise(
                        rng.gauss(0.0, cfg.earnings_surprise_std)
                    )
                    verb = "beats" if surprise >= 0 else "misses"
                    out.append(NewsEvent(
                        event_id=_event_id(self.seed, kind, sec.ticker, fiscal_year, period),
                        date=when,
                        scope="firm",
                        kind=kind,
                        ticker=sec.ticker,
                        surprise=surprise,
                        drift_shift=cfg.drift_per_unit_surprise * surprise,
                        vol_mult=1.0 + (cfg.vol_mult_max - 1.0) * abs(surprise),
                        jump=cfg.jump_per_unit_surprise * surprise,
                        decay_days=cfg.default_decay_days,
                        headline=(
                            f"{sec.ticker} {period}{fiscal_year} results {verb} "
                            f"expectations by {_pct(surprise)}"
                        ),
                        payload={"fiscal_year": fiscal_year, "period": period},
                    ))

        # ---- Sector / macro / regulatory Poisson streams -----------------
        streams = (
            [("sector_shock", "sector", s, cfg.sector_events_per_year,
              cfg.sector_impact_scale) for s in sectors]
            + [("macro_headline", "macro", None, cfg.macro_events_per_year,
                cfg.macro_impact_scale)]
            + [("regulatory_announcement", "regulatory", None,
                cfg.regulatory_events_per_year, cfg.regulatory_impact_scale)]
        )
        for kind, scope, sector, rate, scale in streams:
            for year in years:
                rng = random.Random(_seed_for(self.seed, kind, sector, year))
                for k in range(_poisson(rng, rate)):
                    when = date(year, 1, 1) + timedelta(days=rng.randrange(0, 365))
                    if not in_window(when):
                        continue
                    surprise = _clamp_surprise(rng.gauss(0.0, 0.5))
                    tone = "lifts" if surprise >= 0 else "weighs on"
                    subject = {
                        "sector": f"{sector} sector",
                        "macro": "macro sentiment",
                        "regulatory": "regulatory announcement",
                    }[scope]
                    out.append(NewsEvent(
                        event_id=_event_id(self.seed, kind, sector, year, k),
                        date=when,
                        scope=scope,
                        kind=kind,
                        sector=sector,
                        surprise=surprise,
                        drift_shift=cfg.drift_per_unit_surprise * surprise * scale,
                        vol_mult=1.0 + (cfg.vol_mult_max - 1.0) * abs(surprise) * scale,
                        jump=cfg.jump_per_unit_surprise * surprise * scale,
                        decay_days=cfg.default_decay_days,
                        headline=(
                            f"{subject.capitalize()} {tone} the Frontier market"
                            f" ({_pct(surprise)} swing in sentiment)"
                        ),
                        payload={"year": year, "occurrence": k},
                    ))

        # ---- Extended firm-event taxonomy (opt-in) -----------------------
        if cfg.extended_events_per_year > 0.0:
            out.extend(self._generate_extended(
                securities, years, in_window, policy_rates,
            ))

        # ---- MPC narration (zero price impact) ---------------------------
        if cfg.narrate_mpc and policy_rates:
            prev_rate: Optional[float] = None
            for snap in policy_rates:
                if snap.is_mpc_date and in_window(snap.date):
                    move_bps = (
                        round((snap.rate - prev_rate) * 10_000)
                        if prev_rate is not None else 0
                    )
                    if move_bps > 0:
                        decision = f"raises policy rate ~{move_bps} bps to {snap.rate:.2%}"
                    elif move_bps < 0:
                        decision = f"cuts policy rate ~{-move_bps} bps to {snap.rate:.2%}"
                    else:
                        decision = f"holds policy rate at {snap.rate:.2%}"
                    out.append(NewsEvent(
                        event_id=_event_id(self.seed, "mpc", snap.date.isoformat()),
                        date=snap.date,
                        scope="macro",
                        kind="mpc_decision",
                        surprise=0.0,
                        drift_shift=0.0,
                        vol_mult=1.0,
                        jump=0.0,
                        decay_days=1,
                        headline=f"Central bank MPC {decision}",
                        payload={"rate": snap.rate, "move_bps": move_bps},
                    ))
                prev_rate = snap.rate

        out.sort(key=lambda e: (e.date, e.scope, e.ticker or "", e.event_id))
        return out

    # ----- Extended taxonomy -----

    def _generate_extended(
        self,
        securities: Sequence[SyntheticSecurity],
        years: Sequence[int],
        in_window,
        policy_rates: Optional[Sequence[RateSnapshot]],
    ) -> List[NewsEvent]:
        """Per-security/year Poisson draws from the extended firm-event catalog.

        Firm-scope, so the events flow through the existing impact aggregation
        and event calendar unchanged. Seeded under ``news|ext|<ticker>|<year>``.
        """
        cfg = self.config
        # Year-average flight pressure for the Hawkes-lite clustering scaler.
        stress_by_year: Dict[int, float] = {}
        if cfg.stress_clustering_beta > 0.0 and policy_rates:
            sums: Dict[int, float] = {}
            counts: Dict[int, int] = {}
            for snap in policy_rates:
                y = snap.date.year
                sums[y] = sums.get(y, 0.0) + snap.flight_pressure
                counts[y] = counts.get(y, 0) + 1
            stress_by_year = {y: sums[y] / counts[y] for y in sums}

        events: List[NewsEvent] = []
        for sec in securities:
            for year in years:
                rng = random.Random(_seed_for(self.seed, "ext", sec.ticker, year))
                rate = cfg.extended_events_per_year
                if cfg.stress_clustering_beta > 0.0:
                    rate *= 1.0 + cfg.stress_clustering_beta * stress_by_year.get(
                        year, 0.0)
                for k in range(_poisson(rng, rate)):
                    spec = _pick_ext_kind(rng)
                    when = date(year, 1, 1) + timedelta(days=rng.randrange(0, 365))
                    if not in_window(when):
                        continue
                    mag = min(1.0, abs(rng.gauss(0.0, 0.5)))
                    direction = spec.sign if spec.sign != 0 else rng.choice((-1, 1))
                    surprise = _clamp_surprise(direction * mag)
                    headline = rng.choice(spec.templates).format(
                        ticker=sec.ticker, pct=_pct(surprise),
                        entity=rng.choice(_ENTITY_NUMBERS),
                    )
                    events.append(NewsEvent(
                        event_id=_event_id(self.seed, "ext", sec.ticker, year, k),
                        date=when,
                        scope="firm",
                        kind=spec.kind,
                        ticker=sec.ticker,
                        surprise=surprise,
                        drift_shift=spec.drift * surprise,
                        vol_mult=1.0 + (spec.vol_mult - 1.0) * mag,
                        jump=spec.jump * direction * mag,
                        decay_days=spec.decay_days,
                        headline=headline,
                        payload={"year": year, "occurrence": k, "extended": True},
                    ))
        return events


# ---------------------------------------------------------------------------
# Impact aggregation
# ---------------------------------------------------------------------------


def compute_news_impacts(
    events: Sequence[NewsEvent],
    securities: Sequence[SyntheticSecurity],
    dates: Sequence[date],
) -> NewsImpactPath:
    """Aggregate events into per-ticker daily impact arrays on ``dates``.

    Effective bar = first index with ``dates[i] >= event.date`` (the
    corporate-actions convention); events past the axis are dropped. Drift
    and vol decay exponentially (``exp(-k / decay_days)``, truncated at 3
    decay constants); jumps land on the effective bar only.
    """
    n = len(dates)
    by_sector: Dict[str, List[str]] = {}
    all_tickers = [s.ticker for s in securities]
    for s in securities:
        by_sector.setdefault(s.sector, []).append(s.ticker)

    drift: Dict[str, List[float]] = {}
    vol: Dict[str, List[float]] = {}
    jump: Dict[str, List[float]] = {}

    def _arrs(t: str):
        if t not in drift:
            drift[t] = [0.0] * n
            vol[t] = [1.0] * n
            jump[t] = [0.0] * n
        return drift[t], vol[t], jump[t]

    issuer_days: Dict[str, set] = {}
    for e in events:
        idx = next((i for i, d in enumerate(dates) if d >= e.date), None)
        if idx is None:
            continue
        if e.scope == "firm" and e.ticker in all_tickers:
            issuer_days.setdefault(e.ticker, set()).add(idx)
        if not e.has_price_impact:
            continue
        if e.scope == "firm":
            targets = [e.ticker] if e.ticker in all_tickers else []
        elif e.scope == "sector":
            targets = by_sector.get(e.sector, [])
        else:
            targets = all_tickers
        if not targets:
            continue
        horizon = min(n, idx + 3 * e.decay_days + 1)
        for t in targets:
            d_arr, v_arr, j_arr = _arrs(t)
            j_arr[idx] += e.jump
            for k in range(idx, horizon):
                w = math.exp(-(k - idx) / e.decay_days)
                d_arr[k] += e.drift_shift * w
                v_arr[k] *= 1.0 + (e.vol_mult - 1.0) * w

    return NewsImpactPath(
        n_days=n, drift_add=drift, vol_mult=vol, jump=jump,
        issuer_event_days={t: frozenset(s) for t, s in issuer_days.items()},
    )


def news_events_by_date(
    events: Sequence[NewsEvent],
) -> Dict[date, List[NewsEvent]]:
    """Group events by date — the shape `MarketSimulation(news_by_date=...)` takes."""
    out: Dict[date, List[NewsEvent]] = {}
    for e in events:
        out.setdefault(e.date, []).append(e)
    return out


def earnings_surprises_from_events(
    events: Sequence[NewsEvent],
) -> Dict[Tuple[str, int], float]:
    """{(ticker, fiscal_year): surprise} from FY earnings events — the shape
    ``generate_corporate_actions(earnings_surprises=...)`` takes."""
    return {
        (e.ticker, e.payload["fiscal_year"]): e.surprise
        for e in events
        if e.kind == "earnings_fy" and e.ticker is not None
    }


__all__ = [
    "NewsEvent",
    "NewsConfig",
    "NewsImpactPath",
    "SyntheticNewsEngine",
    "compute_news_impacts",
    "news_events_by_date",
    "earnings_surprises_from_events",
]
