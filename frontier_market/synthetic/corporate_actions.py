"""
Synthetic Corporate Actions Scheduler
=====================================

Deterministically schedules cash dividends, stock splits, bonus
issues, and rights issues per security across the simulated horizon,
and applies them to the synthetic price tape using the existing
:mod:`frontier_market.core.corporate_actions` machinery.

Schedule (locked design)
------------------------
- **Cash dividend**: annual. The fiscal year ends on Dec 31; each company's
  ex-date falls 90-180 days later and its payment date 28-35 days after the
  ex-date, both drawn per company and year (``ex_date_delay_days``,
  ``payment_delay_days``). Dividend yield drawn at security-creation time from
  a Beta(α, β) distribution with sector-aware defaults (banks / telco ~3-6 %,
  industrials lower).
- **Stock split**: Bernoulli p ≈ 0.02 / year, 2:1 ratio, 30 days after the
  company's dividend ex-date.
- **Bonus issue**: Bernoulli p ≈ 0.05 / year, 1:10 ratio, 60 days after it.
- **Rights issue**: Bernoulli p ≈ 0.03 / year, 1:5 ratio at 20 % below the
  security's initial price, 90 days after it.
- **Share buyback**: Bernoulli p ≈ 0.01 / year (rare, and only from
  2021 when FME's buyback framework existed — gated by
  ``EraProfile.buybacks_permitted``). Unlike the other actions a buyback
  has NO ex-date reference-price jump and is not baked into the tape;
  :func:`generate_buyback_programs` only schedules the *program*
  (a:class:`BuybackProgram` with caps). The issuer's demand and
  the float/treasury accounting are executed at simulation runtime by the
  ``issuer`` participant + the loop (see ``simulation/loop.py``). This keeps
  buybacks empirically faithful: the price effect emerges endogenously from
  real issuer buying matched against real sellers, not from a baked formula.

All schedules are deterministic from the master seed combined with
the security's ticker and the calendar year, so the same seed
produces identical action calendars across runs and platforms.

Apply path
----------
Each action's ``adjusted_reference_price(cum_price)`` is called by
:func:`apply_to_daily_prices` to mutate the synthetic price tape on
the ex-date — the ex-date close is set to the adjusted value, and
subsequent days' opens / closes / highs / lows are shifted by the
same multiplicative factor so the post-ex-date series is internally
consistent. Volumes are unchanged.

Splits, bonus issues and rights issues also adjust the indices through
their ``apply_to_indices`` methods, which the index maintenance
(``core/indices/maintenance.py``) calls on the ex-date. Ordinary cash
dividends are not adjusted in the price indices.
"""

from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

from ..core.corporate_actions import (
    BonusIssue,
    BuybackProgram,
    CashDividend,
    CorporateAction,
    RightsIssue,
    StockSplit,
)
from ..core.regulatory.era_profile import get_era_profile
from .prices import OHLCVBar
from .securities import SyntheticSecurity


# Defaults — see module docstring for sourcing.
DEFAULT_DIVIDEND_YIELD_ALPHA = 2.0
DEFAULT_DIVIDEND_YIELD_BETA = 50.0      # Beta(2, 50) → mean ≈ 0.038, mode ≈ 0.02
DEFAULT_SPLIT_PROB_PER_YEAR = 0.02
DEFAULT_SPLIT_RATIO_NEW = 2
DEFAULT_BONUS_PROB_PER_YEAR = 0.05
DEFAULT_BONUS_RATIO_NEW = 1             # 1:10 → 1 new per 10 existing
DEFAULT_BONUS_RATIO_EXISTING = 10
DEFAULT_RIGHTS_PROB_PER_YEAR = 0.03
DEFAULT_RIGHTS_RATIO_NEW = 1            # 1:5
DEFAULT_RIGHTS_RATIO_EXISTING = 5
DEFAULT_RIGHTS_DISCOUNT = 0.20          # 20 % below cum-price

# Sectors that typically pay higher yields. Used to bias the per-security
# dividend yield draw without leaking real entity identity.
HIGHER_YIELD_SECTORS = {
    "Banking",
    "Insurance",
    "Telecommunications",
    "Energy & Petroleum",
    "Investment",
}


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class CorporateActionsConfig:
    """Tunable parameters for the synthetic corporate-actions scheduler."""

    dividend_yield_alpha: float = DEFAULT_DIVIDEND_YIELD_ALPHA
    dividend_yield_beta: float = DEFAULT_DIVIDEND_YIELD_BETA
    split_prob_per_year: float = DEFAULT_SPLIT_PROB_PER_YEAR
    split_ratio_new: int = DEFAULT_SPLIT_RATIO_NEW
    bonus_prob_per_year: float = DEFAULT_BONUS_PROB_PER_YEAR
    bonus_ratio_new: int = DEFAULT_BONUS_RATIO_NEW
    bonus_ratio_existing: int = DEFAULT_BONUS_RATIO_EXISTING
    rights_prob_per_year: float = DEFAULT_RIGHTS_PROB_PER_YEAR
    rights_ratio_new: int = DEFAULT_RIGHTS_RATIO_NEW
    rights_ratio_existing: int = DEFAULT_RIGHTS_RATIO_EXISTING
    rights_discount: float = DEFAULT_RIGHTS_DISCOUNT
    fiscal_year_end_month: int = 12
    fiscal_year_end_day: int = 31
    # Days from the fiscal year-end to a company's dividend ex-date, and from
    # the ex-date to the payment date, each drawn per company and year
    # (inclusive bounds). Calibrated to the disclosure regulations (audited
    # results within four months of the year-end) and the exchange's published
    # corporate calendar, a thin sample; the sources document cites both.
    ex_date_delay_days: Tuple[int, int] = (90, 180)
    payment_delay_days: Tuple[int, int] = (28, 35)
    # Earnings-dividend linkage (news engine): the dividend whose ex-date
    # follows fiscal year Y is scaled by (1 + sensitivity * surprise_Y),
    # floored at 0. Only applies when generate_corporate_actions receives
    # earnings_surprises; otherwise dividends are unchanged.
    dividend_surprise_sensitivity: float = 0.5
    # Macro dividend climate: when generate_corporate_actions receives a
    # per-fiscal-year climate signal in [-1, 1] (positive = expansion), each
    # dividend is scaled by (1 + climate_sensitivity * climate), suspended when
    # climate <= stress_suspension_threshold, and a special (windfall) dividend
    # is added when climate >= special_dividend_threshold. Inert when no climate
    # is supplied (dividends unchanged).
    dividend_climate_sensitivity: float = 0.4
    stress_suspension_threshold: float = -0.6
    special_dividend_threshold: float = 0.6
    special_dividend_yield: float = 0.015
    higher_yield_sectors: frozenset = field(
        default_factory=lambda: frozenset(HIGHER_YIELD_SECTORS),
    )
    # --- Share buybacks ---
    # Rare and recent: EM repurchases are infrequent (EMs more often issue/
    # dilute), and FME's buyback framework dates only to 2021. The low base rate
    # plus the EraProfile.buybacks_permitted gate keeps the synthetic schedule
    # faithful. A program is scheduled per (security, year) Bernoulli draw.
    buyback_prob_per_year: float = 0.01
    # Par/nominal value assumption (FMU). Used only for the minimum
    # buyback price = min(nominal, market); capped below the security's price.
    buyback_nominal_value: float = 5.0
    # Trading-day window (4 weeks) used to size avg_daily_volume_4w.
    buyback_adv_window_days: int = 20
    # Days after fiscal year-end at which a program commences.
    buyback_commencement_offset_days: int = 120

    def __post_init__(self) -> None:
        if self.dividend_yield_alpha <= 0 or self.dividend_yield_beta <= 0:
            raise ValueError("Beta distribution parameters must be > 0")
        for name in ("ex_date_delay_days", "payment_delay_days"):
            lo, hi = getattr(self, name)
            if not 0 <= lo <= hi:
                raise ValueError(f"{name} must satisfy 0 <= low <= high, got {(lo, hi)}")
        if self.dividend_climate_sensitivity < 0 or self.special_dividend_yield < 0:
            raise ValueError("climate sensitivity / special yield must be >= 0")
        for th in (self.stress_suspension_threshold, self.special_dividend_threshold):
            if not -1.0 <= th <= 1.0:
                raise ValueError("dividend climate thresholds must be in [-1, 1]")
        for p in (
            self.split_prob_per_year,
            self.bonus_prob_per_year,
            self.rights_prob_per_year,
        ):
            if not 0 <= p <= 1:
                raise ValueError(f"per-year probability must be in [0, 1], got {p}")
        if self.split_ratio_new < 2:
            raise ValueError("split_ratio_new must be >= 2")
        if self.bonus_ratio_new < 1 or self.bonus_ratio_existing < 1:
            raise ValueError("bonus ratio components must be >= 1")
        if self.rights_ratio_new < 1 or self.rights_ratio_existing < 1:
            raise ValueError("rights ratio components must be >= 1")
        if not 0 <= self.rights_discount < 1:
            raise ValueError("rights_discount must be in [0, 1)")
        if not 1 <= self.fiscal_year_end_month <= 12:
            raise ValueError("fiscal_year_end_month must be in 1..12")
        if not 1 <= self.fiscal_year_end_day <= 31:
            raise ValueError("fiscal_year_end_day must be in 1..31")
        if not 0 <= self.buyback_prob_per_year <= 1:
            raise ValueError("buyback_prob_per_year must be in [0, 1]")
        if self.buyback_nominal_value <= 0:
            raise ValueError("buyback_nominal_value must be > 0")
        if self.buyback_adv_window_days < 1:
            raise ValueError("buyback_adv_window_days must be >= 1")
        if self.buyback_commencement_offset_days < 0:
            raise ValueError("buyback_commencement_offset_days must be >= 0")


# ---------------------------------------------------------------------------
# Schedule generation
# ---------------------------------------------------------------------------


def _seed_for(master_seed: int, ticker: str, year: int, action: str) -> int:
    """Deterministic per-(security, year, action-kind) RNG seed."""
    key = f"ca|{master_seed}|{ticker}|{year}|{action}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(key).digest()[:8], "big") & 0x7FFF_FFFF_FFFF_FFFF


def _ex_date_after_fye(year: int, cfg: CorporateActionsConfig) -> date:
    """The calendar day after the fiscal year-end (buyback programs count
    their commencement from it)."""
    fye = date(year, cfg.fiscal_year_end_month, cfg.fiscal_year_end_day)
    return fye + timedelta(days=1)


def _dividend_dates(
    ticker: str, year: int, cfg: CorporateActionsConfig, master_seed: int,
) -> Tuple[date, date]:
    """A company's dividend ex-date and payment date for fiscal year ``year``.

    The ex-date falls ``cfg.ex_date_delay_days`` after the fiscal year-end and
    the payment ``cfg.payment_delay_days`` after the ex-date, each a uniform
    integer draw seeded by (seed, ticker, year), so companies spread over the
    season and a seed reproduces its calendar.
    """
    fye = date(year, cfg.fiscal_year_end_month, cfg.fiscal_year_end_day)
    rng = random.Random(_seed_for(master_seed, ticker, year, "dividend_dates"))
    ex_date = fye + timedelta(days=rng.randint(*cfg.ex_date_delay_days))
    return ex_date, ex_date + timedelta(days=rng.randint(*cfg.payment_delay_days))


def _yield_for_security(
    security: SyntheticSecurity, cfg: CorporateActionsConfig, master_seed: int,
) -> float:
    """Per-security dividend-yield draw from Beta(α, β), with a small
    upward shift for higher-yield sectors."""
    rng = random.Random(_seed_for(master_seed, security.ticker, 0, "yield_init"))
    base = rng.betavariate(cfg.dividend_yield_alpha, cfg.dividend_yield_beta)
    if security.sector in cfg.higher_yield_sectors:
        # Shift mean up modestly; keep within [0, 1)
        base = min(0.99, base + 0.02)
    return base


def generate_corporate_actions(
    securities: Sequence[SyntheticSecurity],
    start_date: date,
    n_days: int,
    seed: int = 0,
    config: Optional[CorporateActionsConfig] = None,
    earnings_surprises: Optional[Dict] = None,
    dividend_climate: Optional[Dict[int, float]] = None,
) -> List[CorporateAction]:
    """Build the deterministic corporate-action calendar.

    Returns a flat list of :class:`CorporateAction` instances sorted
    by ex-date.

    Parameters
    ----------
    securities
        Synthetic universe.
    start_date
        First simulated calendar date.
    n_days
        Total trading days simulated. Used only to determine which
        full calendar years fall within the horizon.
    seed
        Master seed. Combined with ticker + year + action-kind for
        stable per-event randomness.
    config
        :class:`CorporateActionsConfig` overriding defaults.
    earnings_surprises
        Optional ``{(ticker, fiscal_year): surprise}`` from the news
        engine's FY earnings events (see
        ``news.earnings_surprises_from_events``). The dividend whose
        ex-date follows fiscal year Y is scaled by
        ``1 + dividend_surprise_sensitivity * surprise_Y`` (floored at
        0), so news headlines, dividends, and prices tell one consistent
        story. ``None`` (default) leaves dividends bit-identical.
    dividend_climate
        Optional ``{fiscal_year: climate}`` signal in ``[-1, 1]`` (positive =
        expansion), typically the macro risk-appetite averaged over the year.
        Scales each dividend by ``1 + dividend_climate_sensitivity * climate``,
        suspends it when ``climate <= stress_suspension_threshold``, and adds a
        windfall special dividend when ``climate >= special_dividend_threshold``.
        ``None`` (default) leaves dividends bit-identical.
    """
    cfg = config or CorporateActionsConfig()
    if n_days <= 0:
        return []

    # Approximate end-date — overestimate using calendar days; events
    # past the actual end will just be filtered out below.
    end_date = start_date + timedelta(days=int(n_days * 1.5) + 365)
    # From the fiscal year before the start: its dividend falls inside the run.
    years = list(range(start_date.year - 1, end_date.year + 1))

    actions: List[CorporateAction] = []

    for sec in securities:
        # Per-security yield draw
        div_yield = _yield_for_security(sec, cfg, seed)

        for year in years:
            ex_date, payment_date = _dividend_dates(sec.ticker, year, cfg, seed)
            if ex_date < start_date or ex_date > end_date:
                continue

            # 1. Annual cash dividend
            # Dividend per share = yield × reference price (security's
            # initial). The ex-date follows the end of fiscal year `year`, so
            # the payout is for fiscal year `year`; an FY earnings surprise
            # for that fiscal year (news engine) scales it.
            dps = round(div_yield * sec.initial_price, 4)
            if earnings_surprises is not None:
                surprise = earnings_surprises.get((sec.ticker, year))
                if surprise is not None:
                    dps = round(
                        dps * max(
                            0.0, 1.0 + cfg.dividend_surprise_sensitivity * surprise
                        ),
                        4,
                    )
            # Macro dividend climate: scale, and suspend in deep stress.
            climate: Optional[float] = None
            if dividend_climate is not None:
                climate = dividend_climate.get(year, 0.0)
                dps = dps * max(0.0, 1.0 + cfg.dividend_climate_sensitivity * climate)
                if climate <= cfg.stress_suspension_threshold:
                    dps = 0.0
                dps = round(dps, 4)
            if dps > 0:
                actions.append(CashDividend(
                    ticker=sec.ticker,
                    action_type=None,  # populated by __post_init__
                    ex_date=ex_date,
                    dividend_per_share=dps,
                    payment_date=payment_date,
                ))
            # Windfall special dividend in strong-climate years.
            if (climate is not None
                    and climate >= cfg.special_dividend_threshold):
                special = round(
                    cfg.special_dividend_yield * sec.initial_price * climate, 4
                )
                if special > 0:
                    actions.append(CashDividend(
                        ticker=sec.ticker,
                        action_type=None,
                        ex_date=ex_date + timedelta(days=45),
                        dividend_per_share=special,
                        payment_date=payment_date + timedelta(days=45),
                        special=True,
                    ))

            # 2. Stock split (Bernoulli)
            rng = random.Random(_seed_for(seed, sec.ticker, year, "split"))
            if rng.random() < cfg.split_prob_per_year:
                actions.append(StockSplit(
                    ticker=sec.ticker,
                    action_type=None,
                    ex_date=ex_date + timedelta(days=30),  # avoid ex-date pile-up
                    ratio_new=cfg.split_ratio_new,
                    ratio_old=1,
                ))

            # 3. Bonus issue (Bernoulli)
            rng = random.Random(_seed_for(seed, sec.ticker, year, "bonus"))
            if rng.random() < cfg.bonus_prob_per_year:
                actions.append(BonusIssue(
                    ticker=sec.ticker,
                    action_type=None,
                    ex_date=ex_date + timedelta(days=60),
                    bonus_shares=cfg.bonus_ratio_new,
                    per_existing=cfg.bonus_ratio_existing,
                ))

            # 4. Rights issue (Bernoulli)
            rng = random.Random(_seed_for(seed, sec.ticker, year, "rights"))
            if rng.random() < cfg.rights_prob_per_year:
                rights_price = sec.initial_price * (1.0 - cfg.rights_discount)
                actions.append(RightsIssue(
                    ticker=sec.ticker,
                    action_type=None,
                    ex_date=ex_date + timedelta(days=90),
                    rights_price=round(rights_price, 4),
                    ratio_new=cfg.rights_ratio_new,
                    ratio_existing=cfg.rights_ratio_existing,
                ))

    actions.sort(key=lambda a: (a.ex_date, a.ticker, a.action_type.name))
    return actions


# ---------------------------------------------------------------------------
# Share-buyback program generation
# ---------------------------------------------------------------------------


def _adv_before(
    bars: Sequence[OHLCVBar], commencement: date, window: int,
) -> float:
    """Average daily volume over the ``window`` trading bars strictly before
    ``commencement`` ('s preceding-4-weeks ADV). Returns 0.0 when there
    are no prior bars."""
    prior = [b.volume for b in bars if b.date < commencement]
    if not prior:
        return 0.0
    sample = prior[-window:]
    return sum(sample) / len(sample)


def _close_on_or_before(bars: Sequence[OHLCVBar], day: date) -> Optional[float]:
    """The last close on or before ``day``; None when no bar is that early."""
    close = None
    for b in bars:
        if b.date > day:
            break
        close = b.close
    return close


def _statement_dates(
    start: date, end: date, cfg: CorporateActionsConfig,
) -> List[date]:
    """Half-yearly + annual financial-statement dates within [start, end].

    Used to seed the program's 14-day pre-statement blackout windows
    . We use the half-year (month 6 / day 30) and the fiscal year-end
    (``fiscal_year_end_month`` / ``fiscal_year_end_day``) of each calendar year
    the program spans."""
    out: List[date] = []
    for year in range(start.year, end.year + 1):
        for m, d in ((6, 30), (cfg.fiscal_year_end_month, cfg.fiscal_year_end_day)):
            try:
                stmt = date(year, m, d)
            except ValueError:
                continue
            if start <= stmt <= end:
                out.append(stmt)
    return sorted(set(out))


def generate_buyback_programs(
    securities: Sequence[SyntheticSecurity],
    dates: Sequence[date],
    prices: Dict[str, List[OHLCVBar]],
    seed: int = 0,
    config: Optional[CorporateActionsConfig] = None,
) -> List[BuybackProgram]:
    """Deterministically schedule share-buyback programs.

    Unlike :func:`generate_corporate_actions`, this returns
    :class:`BuybackProgram` *programs* (not :class:`CorporateAction`
    price-adjustment events): a buyback has no ex-date reference-price jump.
    The program carries the caps (10 %/FY, 10 % treasury, 25 % ADV,
    18-month window, 14-day pre-statement blackouts); the issuer's demand and
    the float/treasury/index accounting are executed at simulation runtime.

    Gating + determinism
    --------------------
    - Per (security, year): Bernoulli(``buyback_prob_per_year``), seeded from
      ``_seed_for(seed, ticker, year, "buyback")`` so the schedule is stable
      across runs/platforms.
    - A program is created only when its commencement date falls in a
      ``buybacks_permitted`` era (post-2021 FME framework) and inside the
      tape's date range, and respects the 365-day inter-program interval
       per ticker.
    - ``avg_daily_volume_4w`` is captured once from the tape;
      ``shares_class_total`` = the security's outstanding shares.
    """
    cfg = config or CorporateActionsConfig()
    if not dates or not securities:
        return []
    start_date, end_date = dates[0], dates[-1]
    years = range(start_date.year, end_date.year + 1)

    programs: List[BuybackProgram] = []
    for sec in securities:
        bars = list(prices.get(sec.ticker, ()))
        if not bars:
            continue
        previous: Optional[BuybackProgram] = None  # this ticker's prior program
        for year in years:
            rng = random.Random(_seed_for(seed, sec.ticker, year, "buyback"))
            if rng.random() >= cfg.buyback_prob_per_year:
                continue
            commencement = _ex_date_after_fye(year, cfg) + timedelta(
                days=cfg.buyback_commencement_offset_days
            )
            if commencement < start_date or commencement > end_date:
                continue
            if not get_era_profile(commencement).buybacks_permitted:
                continue
            # 365-day interval between programs.
            if previous is not None and commencement < previous.earliest_next_program:
                continue
            adv = _adv_before(bars, commencement, cfg.buyback_adv_window_days)
            if adv <= 0:
                continue
            prog = BuybackProgram(
                ticker=sec.ticker,
                commencement_date=commencement,
                shares_class_total=int(sec.outstanding_shares),
                nominal_value=min(cfg.buyback_nominal_value, sec.initial_price),
                avg_daily_volume_4w=adv,
                # The board resolution's date is the commencement: its last
                # close on or before that day sets the price floor.
                resolution_price=_close_on_or_before(bars, commencement),
            )
            for stmt in _statement_dates(commencement, prog.expiry_date, cfg):
                prog.add_blackout(stmt)
            programs.append(prog)
            previous = prog

    programs.sort(key=lambda p: (p.commencement_date, p.ticker))
    return programs


# ---------------------------------------------------------------------------
# Application to the daily price tape
# ---------------------------------------------------------------------------


def apply_to_daily_prices(
    prices: Dict[str, List[OHLCVBar]],
    actions: Sequence[CorporateAction],
) -> Dict[str, List[OHLCVBar]]:
    """Return a new price-tape dict with ex-date adjustments applied.

    For each action, finds the matching ex-date bar in the security's
    daily series and rescales prices on that bar (and all subsequent
    bars) by the action's price-adjustment factor:

        factor = adjusted_reference_price(prev_close) / prev_close

    Volumes are unchanged. Bars before the ex-date are unchanged.

    The input ``prices`` dict is not mutated; a fresh dict + new bar
    lists are returned.
    """
    if not actions:
        # Defensive shallow copy so callers can't mutate ours
        return {t: list(bars) for t, bars in prices.items()}

    out: Dict[str, List[OHLCVBar]] = {t: list(bars) for t, bars in prices.items()}
    by_ticker: Dict[str, List[CorporateAction]] = {}
    for a in actions:
        by_ticker.setdefault(a.ticker, []).append(a)

    for ticker, ticker_actions in by_ticker.items():
        if ticker not in out:
            continue
        bars = out[ticker]
        if not bars:
            continue
        # Process actions in date order
        sorted_actions = sorted(ticker_actions, key=lambda a: a.ex_date)
        for a in sorted_actions:
            # Find first bar on or after the ex-date
            idx = next(
                (i for i, b in enumerate(bars) if b.date >= a.ex_date),
                None,
            )
            if idx is None or idx == 0:
                # Action falls before any bar or on first bar — no
                # prior close to anchor against; skip safely.
                continue
            prev_close = bars[idx - 1].close
            adjusted = a.adjusted_reference_price(prev_close)
            if prev_close <= 0:
                continue
            factor = adjusted / prev_close
            if factor <= 0 or math.isclose(factor, 1.0):
                continue
            # Rescale ex-date bar and all subsequent bars
            for j in range(idx, len(bars)):
                old = bars[j]
                bars[j] = OHLCVBar(
                    ticker=old.ticker,
                    date=old.date,
                    open=old.open * factor,
                    high=old.high * factor,
                    low=old.low * factor,
                    close=old.close * factor,
                    volume=old.volume,
                )
        out[ticker] = bars
    return out
