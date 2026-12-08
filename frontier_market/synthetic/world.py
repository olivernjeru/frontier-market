"""
Synthetic Market World
======================

Top-level factory that wires together a complete synthetic market:
tickers + securities + price series + indices + central bank, all
deterministic from a single master seed.

Usage::

    from .world import SyntheticMarket

    world = SyntheticMarket.generate(
        seed=42,
        n_securities=80,
        n_days=252,
    )

    # All components accessible via attributes:
    world.securities         # list[SyntheticSecurity]
    world.prices             # dict[ticker, list[OHLCVBar]]
    world.indices            # dict[name, IndexBuildResult]
    world.policy_rates       # list[RateSnapshot]

A ``SyntheticMarket`` has zero state coupling to ``frontier_market.core``
beyond the rule application encoded in its components — feed any
of its outputs into the existing engines and they validate.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Dict, List, Optional, Sequence, TYPE_CHECKING

if TYPE_CHECKING:
    from .intraday.bars import IntradayBarStream

from ..core.corporate_actions import BuybackProgram, CorporateAction
from ..core.regulatory.timeline import hft_prohibited_for_date
from ..core.regulatory.era_profile import REGIONAL_DELISTING_DATE, get_era_profile
from ..core.regulatory.tick_sizes import UniformTickSizeRules
from .bank import RateSnapshot, SyntheticCentralBank
from .corporate_actions import (
    CorporateActionsConfig,
    apply_to_daily_prices,
    generate_buyback_programs,
    generate_corporate_actions,
)
from .indices import (
    IndexBuildResult,
    build_all_indices,
    build_all_reconstituted_series,
)
from .fx import (
    DEFAULT_INITIAL_RATES,
    FXSnapshot,
    SyntheticFXMarket,
    pair_for,
    simulate_fx_common_factor,
)
from .news import (
    NewsConfig,
    NewsEvent,
    NewsImpactPath,
    SyntheticNewsEngine,
    compute_news_impacts,
    earnings_surprises_from_events,
)
from .prices import (
    DEFAULT_MARKET_VOL,
    DEFAULT_PER_ASSET_IDIO_VOL_MEAN,
    DEFAULT_SECTOR_VOL,
    DEFAULT_TURNOVER_RATIO,
    OHLCVBar,
    PriceSimulator,
)
from .trading_days import trading_days
from .securities import (
    SyntheticSecuritiesFactory,
    SyntheticSecurity,
)
from .macro import (
    MacroConfig,
    MacroEquityConfig,
    MacroState,
    SyntheticMacroEconomy,
    build_equity_coupling,
    simulate_foreign_rate,
)
from .microstructure import MicrostructureConfig, MicrostructureStreams
from .intraday.price_path import PricePathConfig
from .intraday.volume_profile import VolumeProfileConfig
from .lifecycle import (
    LifecycleConfig,
    build_lifecycle,
)


logger = logging.getLogger(__name__)

#: The universe size of a world whose ``n_securities`` is not given and whose
#: universe is not era-aware. An era-aware world takes its era's mean listed
#: count instead (``EraProfile.typical_listed_count``).
_GENERATE_DEFAULT_N_SECURITIES = 60


# Minimum securities to support all four indices (need >= 25 for SYN-25).
MIN_SECURITIES_FOR_FULL_INDEX_SUITE = 25

# FX carry strength applied to auto-created FX engines when ``macro_couple``
# (annualized FMU appreciation per unit local-minus-foreign rate differential).
# Tunable for bespoke runs by passing an explicit ``fx_market`` with its own
# ``carry_beta``.
DEFAULT_FX_CARRY_BETA = 0.5


@dataclass
class SyntheticMarket:
    """A complete synthetic market for FME.

    Construct via :meth:`generate`. All component fields are populated.

    Two generation paths share calibration but produce *different*
    daily prices for the same seed (the intraday path anchors on its own
    previous close, never on the daily path; see ``_generate_intraday``):

    - **Daily-only fast path** (``daily_only=True`` or
      ``intraday_bar_interval_seconds=None``):
      Multi-factor OHLCV directly via :class:`PriceSimulator`. ~50ms per
      world. Used for fast unit tests, daily-resolution research.
    - **Intraday-up canonical path**
      (default; ``intraday_bar_interval_seconds=60.0``):
      Per-bar GBM + GARCH simulation via
      ``frontier_market.synthetic.intraday`` modules, with rule-grounded
      sessions and auctions. Daily OHLCV emerges as the aggregation of
      intraday bars. The canonical mode for any experiment that needs
      microstructure realism.

      **L2 books and MM behavior are opt-in** via ``microstructure=``. They
      are not the default because L2 is enormous -- measured 773.8 KB
      resident per ticker-day, an estimated ~11,400 MB for a default 60-name
      x 252-day world -- so it must be scoped explicitly. See
      ``synthetic/microstructure.py``.

    The ``intraday`` field is populated only on the intraday-up path;
    callers can check ``world.has_intraday()``.
    """

    seed: int
    securities: List[SyntheticSecurity] = field(default_factory=list)
    prices: Dict[str, List[OHLCVBar]] = field(default_factory=dict)
    indices: Dict[str, IndexBuildResult] = field(default_factory=dict)
    policy_rates: List[RateSnapshot] = field(default_factory=list)
    # Per-ticker intraday bar streams (one list per ticker, one stream
    # per trading day). Empty under the daily-only fast path.
    intraday: Dict[str, List["IntradayBarStream"]] = field(default_factory=dict)
    intraday_bar_interval_seconds: Optional[float] = None
    # Opt-in L2 order books + market-maker quote streams (empty unless
    # generated with ``microstructure=``). Tape-neutral: both generators are
    # pure functions of the already-simulated path, so populating them cannot
    # move a price. Not persisted -- persistence stores aggregated bars, not
    # the PricePath/VolumeProfile these consume, so they must be regenerated
    # with the world. See ``synthetic/microstructure.py``.
    microstructure: MicrostructureStreams = field(
        default_factory=MicrostructureStreams
    )
    # Synthetic corporate actions (cash dividends, splits, bonus, rights)
    # scheduled across the simulated horizon.
    corporate_actions: List[CorporateAction] = field(default_factory=list)
    # Share-buyback programs scheduled across the horizon. Empty
    # unless generated with buybacks=True (and the era permits, 2021+). Each
    # BuybackProgram carries its own treasury_shares / shares_bought_this_fy
    # counters (the single source of truth for that ticker's treasury; public
    # float = outstanding_shares - program.treasury_shares). The issuer
    # participant + the loop execute the demand and accounting at runtime.
    buyback_programs: List[BuybackProgram] = field(default_factory=list)
    # Synthetic news stream (empty unless generated with news=True).
    news_events: List[NewsEvent] = field(default_factory=list)
    # Synthetic FX paths keyed by pair symbol (e.g. "FMUUSD"); empty unless
    # generated with simulate_fx=True.
    fx_rates: Dict[str, List[FXSnapshot]] = field(default_factory=dict)
    # Latent macro-economy ground truth (growth/inflation/risk-appetite/
    # regime/policy-target), one per trading day. Empty unless generated with
    # simulate_macro=True. Exposed for factor / regime / OOD research.
    macro_states: List[MacroState] = field(default_factory=list)
    # Per-ticker active/printed mask aligned to the tape's date axis (True =
    # the security printed/traded that day). Empty unless generated with
    # dynamic_universe=True. Unifies listing/IPO + delisting + era no-trade days.
    active_mask: Dict[str, List[bool]] = field(default_factory=dict)
    # Index level series (per day) for a dynamic universe: {name -> [level...]},
    # maintained by the live index's rules (core/indices/maintenance.py), so
    # listings and delistings do not jump. Empty unless dynamic_universe=True.
    index_series: Dict[str, List[float]] = field(default_factory=dict)

    def delistings(self) -> Dict[str, date]:
        """Ticker -> delisting date, for every security that has one.

        Two things set one: a dynamic universe (``dynamic_universe=True``)
        delists names during the run, and a universe generated era-aware in the
        1954-1974 regional era tags its non-domestic listings to delist when the
        regional bloc dissolves, 1 January 1975, which can fall after the run
        ends. Pass to ``MarketSimulation(delistings=world.delistings())`` to
        stop trading those names after their delisting date.
        """
        return {
            s.ticker: s.delisting_date
            for s in self.securities
            if s.delisting_date is not None
        }

    def listings(self) -> Dict[str, date]:
        """Ticker -> listing (IPO) date for securities that list within the run.

        Empty unless the universe was generated with ``dynamic_universe=True``.
        Before its listing date a security is not tradable (its tape bars are
        masked); pass to ``MarketSimulation(listings=world.listings())`` to forbid
        trading those names until they list.
        """
        return {
            s.ticker: s.listing_date
            for s in self.securities
            if s.listing_date is not None
        }

    # ----- Factory -----

    @classmethod
    def generate(
        cls,
        seed: int = 0,
        n_securities: Optional[int] = None,
        n_days: int = 252,
        start_date: Optional[date] = None,
        build_indices: bool = True,
        simulate_bank: bool = True,
        flight_pressure_beta: float = 0.0,
        intraday_bar_interval_seconds: Optional[float] = 60.0,
        daily_only: bool = False,
        corporate_actions: bool = True,
        corporate_actions_config: Optional[CorporateActionsConfig] = None,
        buybacks: bool = False,
        holiday_aware_dates: bool = False,
        volume_return_coupling: float = 0.0,
        vol_clustering: bool = False,
        market_return_ar1: float = 0.0,
        garch_leverage_inverted: bool = False,
        garch_leverage: Optional[float] = None,
        uniform_tick_size: Optional[float] = None,
        realism_preset: Optional[str] = None,
        news: bool = False,
        news_config: Optional[NewsConfig] = None,
        simulate_fx: bool = False,
        fx_market: Optional[SyntheticFXMarket] = None,
        fx_currencies: Optional[Sequence[str]] = None,
        fx_equity_beta: float = 0.0,
        extra_corporate_actions: Sequence[CorporateAction] = (),
        extra_news_events: Sequence[NewsEvent] = (),
        era_aware_universe: bool = False,
        simulate_macro: bool = False,
        macro_mode: str = "structural",
        macro_config: Optional[MacroConfig] = None,
        macro_couple: bool = False,
        macro_equity_config: Optional[MacroEquityConfig] = None,
        fx_correlation: float = 0.0,
        era_aware_dynamics: bool = False,
        turnover_ratio: Optional[float] = None,
        market_vol: Optional[float] = None,
        sector_vol: Optional[float] = None,
        per_asset_idio_vol_mean: Optional[float] = None,
        dynamic_universe: bool = False,
        lifecycle_config: Optional[LifecycleConfig] = None,
        news_driven_lifecycle: bool = False,
        require_calibration: Optional[bool] = None,
        require_stylized_facts: bool = False,
        intraday_price_config: Optional["PricePathConfig"] = None,
        intraday_volume_config: Optional["VolumeProfileConfig"] = None,
        microstructure: Optional[MicrostructureConfig] = None,
    ) -> "SyntheticMarket":
        """Generate a complete synthetic market deterministically.

        The realism gate (``require_calibration``)
        ------------------------------------------
        A configuration that claims realism must be able to demonstrate it.
        ``synthetic.calibration.validate_market_calibration`` implements six
        checks against sourced targets and, until this gate, had **zero
        production callers and zero ``raise`` statements** — nothing had ever
        stopped a study running on a world that failed the package's own
        definition of realistic.

        ``None`` (the default) means *auto*: the gate applies exactly when the
        caller asked for realism, i.e. ``vol_clustering=True`` or a
        ``realism_preset``. Those configurations raise
        :class:`~frontier_market.synthetic.calibration.CalibrationError` if
        they do not pass.

        The plain Gaussian baseline is not gated by design, and that is not a
        loophole. ``StylizedFactTargets`` states as a design decision that a
        Gaussian tape should fail the volatility-clustering check — a market
        with no clustering is not FME-like and should not be able to pass as
        such. Measured on the default world: every other check passes
        (annualized vol 0.297, excess kurtosis -0.008, skew 0.009, drift
        0.080) and clustering fails at 0.007 against 0.10 ± 0.06, which is
        precisely the intended signature. Call ``Scenario.calibration()`` on
        any run you intend to cite.

        Pass ``True`` to gate a baseline world anyway, or ``False`` to
        generate a knowingly-unrealistic world without an exception.

        Intraday sub-configs -- the ablation surface
        --------------------------------------------
        ``intraday_price_config`` and ``intraday_volume_config`` are handed
        straight to ``simulate_intraday_path`` and ``make_volume_profile``.
        Both accepted a ``config`` argument from the day they were written and
        nothing ever passed one, so their parameters -- the intraday GARCH
        coefficients, the volume U-shape depth, the auction concentrations --
        were unreachable from the top-level generator.

        They exist to make single-knob ablations a supported configuration
        rather than a monkeypatch. An ablation study that has to reach inside
        the generator is not reproducible by a reader; one that passes a config
        object is. Both default to ``None`` = the module defaults = byte-identical
        output, so no default run changes.

        Examples, each targeting one battery fact:

            # flatten the volume U-shape -> intraday_volume_ushape should fail
            VolumeProfileConfig(u_depth=1.0)

            # remove intraday volatility clustering -> intraday_volatility_
            # clustering should fail
            PricePathConfig(garch_alpha=0.0, garch_beta=0.0)

        The full battery (``require_stylized_facts``)
        ---------------------------------------------
        ``require_calibration`` runs the cheap gate: six daily moments. Pass
        ``require_stylized_facts=True`` to additionally require the full
        seven-fact battery in ``synthetic.stylized_facts`` -- three daily and
        four intraday facts, the latter invisible to the daily moment check.

        It is opt-in and defaults to ``False``, so no default run changes. It is
        not the default because the intraday facts need an intraday-up world and
        a long enough horizon to be decidable, which is a study-level decision
        rather than something to impose on every generated world.

        Raises
        :class:`~frontier_market.synthetic.stylized_facts.StylizedFactError`,
        a different type from ``CalibrationError`` by design: a world can
        pass the six-moment gate and still fail an intraday fact.

        Parameters
        ----------
        seed
            Master seed for all deterministic processes.
        n_securities
            Universe size. ``None`` (the default) is the era's mean listed
            count on an era-aware universe (``era_aware_universe=True``) and
            60 otherwise; a number given is used as it is, in any era. Must be
            >= 25 if ``build_indices=True`` (SYN-25 requires 25 names).
        n_days
            Trading days of OHLCV + policy-rate history to simulate.
        start_date
            First simulated date. Defaults to 2024-01-02.
        build_indices
            If True, build SYN-20 / SYN-25 / SYN-10 / SYN-ASI.
        simulate_bank
            If True, simulate the policy-rate path.
        flight_pressure_beta
            Coupling coefficient between the central bank's
            capital-flight pressure and equity returns. When > 0 (and
            ``simulate_bank=True``), each day's market factor is reduced
            by ``beta * pressure[t] / 252``. Default 0 (decoupled).
        intraday_bar_interval_seconds
            Bar interval for the canonical intraday-up path. Default
            ``60.0`` (1-min bars). Sub-minute values allow research at
            high-frequency cadences; from 1 October 2019 they log a notice
            (sources document, section 2.8). Set to ``None`` together with
            ``daily_only=True`` to run the fast daily-only path.
        daily_only
            Speed escape hatch — when ``True``, skip the intraday-up
            canonical path entirely and use the multi-factor daily
            OHLCV simulator in :mod:`prices`. Useful for fast unit
            tests and any research that doesn't need microstructure.
            Equivalent to ``intraday_bar_interval_seconds=None``.
        corporate_actions
            If ``True`` (default), schedule and apply synthetic
            corporate actions (cash dividends, stock splits, bonus
            issues, rights issues) across the simulated horizon.
            Adjustments are reflected in the daily price tape and
            available on ``world.corporate_actions``.
        corporate_actions_config
            :class:`CorporateActionsConfig` overriding default
            schedule probabilities, ratios, dividend yields, etc.
            (also controls buyback rate / nominal / ADV window).
        buybacks
            If ``True`` (default ``False``), additionally schedule share-buyback
            programs for the post-2021 buyback-permitted era, exposed
            on ``world.buyback_programs``. Unlike other corporate actions a
            buyback is not baked into the tape; the issuer participant + the loop
            execute the demand and float/treasury accounting at runtime.
        holiday_aware_dates
            When ``True``, every generated series (prices, policy rates,
            intraday) shares one weekday- and holiday-aware trading-day
            axis built on :class:`MarketCalendar` (the calendar settlement
            uses). Default ``False`` keeps separate axes (prices, daily-only
            or with intraday bars: weekdays; bank: consecutive calendar
            days), which can disagree on holidays.
        turnover_ratio
            Daily traded volume as a fraction of shares outstanding, i.e. the
            market's liquidity level. ``None`` (default) uses
            :data:`~frontier_market.synthetic.prices.DEFAULT_TURNOVER_RATIO`
            (**4e-4 -> ~0.04% daily, ~10% annualized median**), a
            frontier-realistic level. Real frontier exchanges run roughly
            5-15% annualized (~2e-4 to 6e-4 daily); developed markets exceed
            100%.

            Median, not mean. This ratio sets the median; log-normal volume
            noise and volume spikes push the mean to ~1.62x it. Measured
            (seed 7, 40 names, 252 days): median 10.4% annualized,
            **mean 16.4%**. Use the median when describing the configured
            tape, the mean when reasoning about aggregate traded value. See
            ``prices.DEFAULT_TURNOVER_RATIO`` for the full decomposition
            (Jensen 1.528x x spikes 1.060x = 1.620x, measured 1.622x).

            Raise this further when the participant mix is institutional-scale:
            even at the current default a ``fund_manager``'s capital is many
            times a name's daily traded value, so orders sized purely from
            capital cannot be absorbed by the tape (see
            ``MarketSimulation(max_participation=...)`` for the sizing-side
            control; the two are complementary). Scaled by the era turnover
            factor when ``era_aware_dynamics=True``.
        market_vol / sector_vol / per_asset_idio_vol_mean
            Volatility levels of the market, sector and idiosyncratic return
            components. ``None`` (default) uses the ``DEFAULT_*`` constants in
            :mod:`~frontier_market.synthetic.prices`. Exposed alongside
            ``turnover_ratio`` so the whole risk/liquidity block is reachable
            from the public API rather than only by editing the engine.
        volume_return_coupling
            Volume-volatility coupling coefficient ``k``: daily volume is
            multiplied by ``1 + k * min(|r| / sigma_asset, 5)``. Default
            0.0 (off — volumes bit-identical). ~0.5 is a reasonable
            EM calibration (2-sigma day -> ~2x volume).
        vol_clustering
            Opt-in GARCH(1,1) daily volatility clustering (see
            :class:`~frontier_market.synthetic.prices.PriceSimulator`). Default
            ``False`` -> conditionally-Gaussian tape, bit-identical to the plain model.
            ``True`` -> persistent vol regimes (positive, slowly-decaying
            squared-return ACF), the defining stylized fact the baseline lacks.
        market_return_ar1, garch_leverage_inverted
            validation-ablation knobs, not realism settings. Both default to the
            no-op value and consume zero extra RNG, so a default world is
            bit-identical to one generated before they existed. They exist to
            build a matched null for the two daily facts that are upper bounds
            and therefore cannot be violated by removing an effect:
            ``market_return_ar1`` autocorrelates the market factor (violating
            ``absence_of_linear_autocorrelation``), and
            ``garch_leverage_inverted`` fires the GJR asymmetry on up-moves
            instead of down-moves, flipping the sign of the leverage
            correlation (violating ``leverage_effect``). The latter needs
            ``vol_clustering=True`` to do anything. See
            :class:`~frontier_market.synthetic.prices.PriceSimulator`.
            **Do not enable either in a world intended to be realistic.**
        uniform_tick_size
            validation-ablation control, not a market structure FME models.
            ``None`` (default) uses the shipped tiered tick table, where the tick
            depends on the price level. A float installs
            :class:`~frontier_market.core.regulatory.tick_sizes.UniformTickSizeRules`
            with that single tick at every level, so the level-dependence of the
            rounding grid can be switched off and its contribution to a measured
            statistic isolated. ``1e-6`` is effectively continuous for FME's
            price range. Applies to the intraday price path only, so it has no
            effect when ``daily_only=True``. This exists so an experiment need
            not monkey-patch the module-level ``get_tick_size``, which is unsafe:
            a failure between patch and restore silently corrupts every later
            measurement in the same interpreter.
        realism_preset
            One-switch realism mode. ``None`` / ``"decoupled"`` — exactly
            the defaults. ``"coupled"`` — turns on the full
            bank-equity channel with calibrated values for every coupling
            argument the caller left at its default:
            ``flight_pressure_beta=0.10``, ``holiday_aware_dates=True``,
            ``volume_return_coupling=0.5``. ``"clustered"`` — everything
            ``"coupled"`` does plus ``vol_clustering=True``. Explicit non-default
            arguments always win over the preset. News, FX and the macro driver
            remain independent opt-ins (``news=True`` / ``simulate_fx=True`` /
            ``simulate_macro=True``).
        news
            When ``True``, generate a deterministic seeded news stream
            (earnings surprises, sector / macro / regulatory headlines, MPC
            narration) and couple its price impacts into both price paths.
            Price coupling consumes zero extra RNG draws, so a world with
            and without news shares identical stochastic shocks. FY
            earnings surprises also bias the next dividend draw (the
            news-dividends-prices story is consistent).
        news_config
            :class:`NewsConfig` overriding stream intensities / impact
            scalings. Requires ``news=True``.
        simulate_fx
            When ``True``, simulate the FMU/USD exchange-rate path
            (:class:`SyntheticFXMarket`: OU around a drifting PPP trend,
            pressure-coupled depreciation, regime-switching vol). Stored on
            ``world.fx_rates`` keyed by pair symbol.
        fx_market
            Optional pre-configured :class:`SyntheticFXMarket` (its own
            seed/pair/calibration is used as-is). Requires
            ``simulate_fx=True``. Mutually exclusive with ``fx_currencies``.
        fx_currencies
            Optional list of foreign currencies (e.g. ``["USD", "EUR", "ZAR"]``)
            to simulate one FMU/<ccy> pair each, so diverse foreign investors
            carry different home-currency exposures. ``world.fx_rates`` is keyed
            by pair symbol (``FMUUSD``, ``FMUEUR``, ...). The first currency is
            the primary pair (drives ``fx_equity_beta``). Default ``None`` keeps
            the single FMUUSD pair. Requires ``simulate_fx=True``.
        fx_equity_beta
            FX-equity coupling: each day's market factor is reduced by
            ``beta * max(0, depreciation_1d)`` (foreign de-risking when the
            FMU weakens), threaded into both price paths like the
            flight-pressure drag. Requires ``simulate_fx=True``. Default
            0.0 (decoupled).
        extra_corporate_actions
            Experimenter-injected :class:`CorporateAction` instances,
            merged (and sorted) with the generated schedule before the tape
            adjustment — injected actions are first-class: priced into the
            tape, persisted, visible on
            ``simulation.calendar.EventCalendar.from_world``. Honored even
            with ``corporate_actions=False`` (the flag controls only the
            generated schedule).
        extra_news_events
            Experimenter-injected :class:`NewsEvent` instances, merged with
            the generated stream before impact computation. Honored even
            with ``news=False`` — inject a single custom shock without the
            full stream.
        simulate_macro
            When ``True``, generate the latent macro-economy path
            (:class:`SyntheticMacroEconomy`: growth / inflation / risk-appetite
            + a Taylor-rule policy target) and expose it on
            ``world.macro_states``. The state itself is ground-truth metadata;
            the couplings that let it move prices, rates and FX are separate
            opt-in parameters. Default off (output bit-identical).
        macro_mode
            ``"structural"`` (default, three independent OU factors) or
            ``"regime"`` (regime-switching). Requires ``simulate_macro=True``
            to have any effect.
        macro_config
            Optional :class:`MacroConfig` override. Requires
            ``simulate_macro=True``.
        macro_couple
            When ``True`` (requires ``simulate_macro=True`` and
            ``simulate_bank=True``), the macro state drives the tape: the bank's
            policy rate reverts toward the macro Taylor target, and equity gets
            the separable macro->equity channels (market-level discount +
            risk-appetite drift/vol, plus a de-meaned sector rate-duration tilt).
            This is the risk-appetite generalization of ``flight_pressure_beta``,
            so the flight-pressure drag is not additionally applied when coupled
            (no double-count). Default off (bit-identical).
        macro_equity_config
            Optional :class:`MacroEquityConfig` (coupling coefficients / sector
            scale). Requires ``macro_couple=True``.
        fx_correlation
            Cross-pair correlation loading in ``[0, 1]``. When > 0 and
            multiple FX pairs are simulated, every pair's daily shock blends a
            shared "global dollar" factor (pairwise corr ~= ``fx_correlation**2``)
            so the currencies co-move. Requires ``simulate_fx=True``. Default 0.0
            (independent per-pair streams — bit-identical). Carry (rate
            differential) and the sector-signed FX->equity tilt are wired
            automatically when ``macro_couple=True`` and ``simulate_fx=True``.
        era_aware_dynamics
            When ``True``, the tape's microstructure regime is scaled to the
            start date's :class:`EraProfile`: volatility rises and turnover
            (volume) thins in older / less-liquid eras (derived from the era's
            ``impact_multiplier`` / ``spread_multiplier``), on both price paths.
            With ``dynamic_universe=True`` it also adds the era's
            ``no_trade_probability`` of a day without a trade, unless
            ``lifecycle_config`` sets its own. So a 1960s tape looks materially
            different from a 2024 tape. Default off (modern multipliers are 1.0
            -> bit-identical).
        dynamic_universe
            When ``True``, securities can list (IPO) and delist mid-run per a
            seeded :class:`~frontier_market.synthetic.lifecycle.LifecycleConfig`
            schedule, and skip days without a trade when a no-trade probability
            is set (``era_aware_dynamics`` or ``lifecycle_config``). Realized via a
            per-ticker active/printed mask on ``world.active_mask``: masked tape
            bars carry the prior close forward with zero volume (uniform length).
            ``world.listings()`` / ``world.delistings()`` expose the schedule for
            the simulation loop. The 1954-1974 regional delisting is
            preserved. Default off -> bit-identical.
        lifecycle_config
            Optional :class:`LifecycleConfig` (IPO / delist / no-trade
            probabilities). Requires ``dynamic_universe=True``. Without it the
            probabilities come from the eras' listing and delisting rates over
            the run (:meth:`LifecycleConfig.era_default`), with no day without
            a trade unless ``era_aware_dynamics=True``.
        news_driven_lifecycle
            When ``True`` (endogenous event feedback, opt-in; requires
            ``dynamic_universe=True`` and a news stream), severe firm news —
            ``fraud`` / ``sanction`` (insolvency / regulatory) — drives a
            delisting ~30 days later. This breaks the event-study
            counterfactual (a world with vs without news now has a different
            universe), which is exactly the opt-in endogenous feedback. Still
            deterministic / reproducible. Default off.
        """
        if realism_preset not in (None, "decoupled", "coupled", "clustered"):
            raise ValueError(
                f"realism_preset must be None, 'decoupled', 'coupled' or "
                f"'clustered', got {realism_preset!r}"
            )
        # 'clustered' = the 'coupled' flight-pressure/date-axis/volume couplings
        # plus the opt-in GARCH daily volatility-clustering knob. 'coupled'
        # alone leaves the return distribution Gaussian.
        if realism_preset in ("coupled", "clustered"):
            if not simulate_bank:
                raise ValueError(
                    f"realism_preset={realism_preset!r} requires simulate_bank=True"
                )
            if flight_pressure_beta == 0.0:
                flight_pressure_beta = 0.10
            if not holiday_aware_dates:
                holiday_aware_dates = True
            if volume_return_coupling == 0.0:
                volume_return_coupling = 0.5
        if realism_preset == "clustered":
            vol_clustering = True

        # daily_only is the user-facing fast-path flag; it forces
        # intraday off regardless of what was passed.
        if daily_only:
            intraday_bar_interval_seconds = None
        if n_securities is not None and n_securities < 0:
            raise ValueError(f"n_securities must be non-negative, got {n_securities}")
        for _knob, _val in (
            ("turnover_ratio", turnover_ratio),
            ("market_vol", market_vol),
            ("sector_vol", sector_vol),
            ("per_asset_idio_vol_mean", per_asset_idio_vol_mean),
        ):
            if _val is not None and _val <= 0:
                raise ValueError(f"{_knob} must be > 0 or None, got {_val}")
        if (build_indices and n_securities is not None
                and n_securities < MIN_SECURITIES_FOR_FULL_INDEX_SUITE):
            raise ValueError(
                f"build_indices=True requires n_securities >= "
                f"{MIN_SECURITIES_FOR_FULL_INDEX_SUITE}, got {n_securities}"
            )
        if flight_pressure_beta < 0.0:
            raise ValueError(
                f"flight_pressure_beta must be non-negative, got {flight_pressure_beta}"
            )
        if flight_pressure_beta > 0.0 and not simulate_bank:
            raise ValueError(
                "flight_pressure_beta>0 requires simulate_bank=True"
            )
        if intraday_bar_interval_seconds is not None and intraday_bar_interval_seconds <= 0:
            raise ValueError(
                f"intraday_bar_interval_seconds must be > 0 if provided, "
                f"got {intraday_bar_interval_seconds}"
            )
        if news_config is not None and not news:
            raise ValueError("news_config requires news=True")
        if fx_market is not None and not simulate_fx:
            raise ValueError("fx_market requires simulate_fx=True")
        if fx_equity_beta < 0.0:
            raise ValueError(
                f"fx_equity_beta must be non-negative, got {fx_equity_beta}"
            )
        if fx_equity_beta > 0.0 and not simulate_fx:
            raise ValueError("fx_equity_beta>0 requires simulate_fx=True")
        if macro_config is not None and not simulate_macro:
            raise ValueError("macro_config requires simulate_macro=True")
        if macro_couple and not simulate_macro:
            raise ValueError("macro_couple=True requires simulate_macro=True")
        if macro_couple and not simulate_bank:
            raise ValueError("macro_couple=True requires simulate_bank=True")
        if macro_equity_config is not None and not macro_couple:
            raise ValueError("macro_equity_config requires macro_couple=True")
        if lifecycle_config is not None and not dynamic_universe:
            raise ValueError("lifecycle_config requires dynamic_universe=True")
        if news_driven_lifecycle and not dynamic_universe:
            raise ValueError("news_driven_lifecycle requires dynamic_universe=True")
        if not 0.0 <= fx_correlation <= 1.0:
            raise ValueError(
                f"fx_correlation must be in [0, 1], got {fx_correlation}"
            )
        if fx_correlation > 0.0 and not simulate_fx:
            raise ValueError("fx_correlation>0 requires simulate_fx=True")

        # 0. Shared trading-day axis (opt-in): one weekday- + holiday-aware
        # date axis consumed by every generator below, so prices, policy
        # rates, and intraday streams stay date-aligned with the
        # MarketCalendar that settlement uses.
        resolved_start = start_date or date(2024, 1, 2)
        # Era-aware universe (opt-in): when no size is given, size the universe
        # from the active era's mean listed count (``typical_listed_count``), and
        # disable the full index suite when the universe is too small to build
        # it. Default off keeps the fixed-size universe bit-identical.
        regional_delisting: Optional[date] = None
        if era_aware_universe:
            _era = get_era_profile(resolved_start)
            _era_n = max(1, _era.typical_listed_count)
            # A size given wins. The era's ``typical_listed_count`` is a
            # default for "how big was this market", not a rule the caller may
            # not override: every other era-aware property (matching mode,
            # board lot, settlement cycle, frictions) still applies, and
            # universe size is orthogonal to all of them. The era supplies the
            # size only when ``n_securities`` is not given (``None``), so any
            # number, the non-era default of 60 included, is used as given.
            if n_securities is None:
                n_securities = _era_n
            if n_securities < MIN_SECURITIES_FOR_FULL_INDEX_SUITE:
                build_indices = False
            # The regional multi-territory era (1954-1974): a fraction of
            # listings are non-domestic neighbors that delist when the regional
            # bloc dissolves. Modeled via SyntheticSecurity.region /
            # delisting_date.
            if _era.regional_listings:
                regional_delisting = REGIONAL_DELISTING_DATE
        if n_securities is None:
            n_securities = _GENERATE_DEFAULT_N_SECURITIES
        # Matching-mode microstructure is handled inside the intraday path
        # itself: ``simulate_intraday_path`` -> ``sessions.schedule_for_date``
        # already selects the CALL_OVER batch-auction schedule before 11 September 2006
        # (sparse opening + closing calls, no continuous bars) and the continuous
        # schedule from that date, by trading date. No extra wiring is needed here.
        shared_dates: Optional[List[date]] = (
            trading_days(resolved_start, n_days) if holiday_aware_dates else None
        )

        # 0b. Macro backbone (opt-in, an exogenous driver; root of the
        # generation DAG). The state itself is ground truth; it alters the tape
        # only through the opt-in couplings (bank Taylor target, equity/FX
        # channels under ``macro_couple``). Default off keeps output
        # bit-identical.
        macro_states: List[MacroState] = (
            SyntheticMacroEconomy(
                seed=seed, mode=macro_mode, config=macro_config or MacroConfig(),
            ).simulate(n_days=n_days, start_date=start_date, dates=shared_dates)
            if simulate_macro
            else []
        )

        # 1. Securities
        securities = SyntheticSecuritiesFactory(seed=seed).generate(
            n_securities, regional_delisting=regional_delisting,
        )

        # 2. Policy-rate path (computed first so it can be fed into prices).
        # When macro-coupled the bank reverts toward the macro Taylor target.
        _policy_targets = (
            [m.policy_target for m in macro_states]
            if (macro_couple and macro_states) else None
        )
        policy_rates: List[RateSnapshot] = (
            SyntheticCentralBank(seed=seed).simulate(
                n_days=n_days, start_date=start_date, dates=shared_dates,
                policy_targets=_policy_targets,
            )
            if simulate_bank
            else []
        )

        # 2b. News stream (opt-in). Impacts are index-mapped onto the daily
        # path's axis: the shared axis when holiday-aware, else the weekday-only
        # axis, which the intraday path takes too. (Without the shared axis
        # neither consults holidays; prefer holiday_aware_dates=True with news.)
        impact_axis: List[date] = (
            shared_dates
            if shared_dates is not None
            else _legacy_weekday_axis(resolved_start, n_days)
        )
        news_events: List[NewsEvent] = []
        news_impact: Optional[NewsImpactPath] = None
        if news:
            news_events = SyntheticNewsEngine(
                seed=seed, config=news_config or NewsConfig(),
            ).generate(securities, impact_axis, policy_rates=policy_rates)
        if extra_news_events:
            news_events = sorted(
                [*news_events, *extra_news_events],
                key=lambda e: (e.date, e.scope, e.ticker or "", e.event_id),
            )
        if news_events:
            news_impact = compute_news_impacts(news_events, securities, impact_axis)

        # 2c. FX path (opt-in): pressure-coupled FMU/<ccy> process(es). One
        # engine per requested currency (independent per-pair streams via the
        # engine's per-pair sub-seed); the first pair is the primary one used
        # for the optional fx_equity_beta coupling into prices. Default (no
        # fx_currencies, no fx_market) is the single FMUUSD pair, bit-identical
        # to the uncoupled behavior.
        fx_rates: Dict[str, List[FXSnapshot]] = {}
        fx_depreciation_path: Optional[List[float]] = None       # max(0,.) market drag
        fx_signed_depreciation: Optional[List[float]] = None     # signed, for sector FX tilt
        if simulate_fx:
            if fx_market is not None and fx_currencies:
                raise ValueError(
                    "pass either fx_market (one explicit engine) or "
                    "fx_currencies (multi-pair), not both"
                )
            # Carry: a foreign-rate anchor + carry strength on auto engines.
            _foreign_rate = (
                simulate_foreign_rate(n_days, seed=seed) if macro_couple else None
            )
            _carry_beta = DEFAULT_FX_CARRY_BETA if macro_couple else 0.0
            if fx_market is not None:
                engines = [fx_market]
            elif fx_currencies:
                engines = [
                    SyntheticFXMarket(
                        seed=seed,
                        pair=pair_for(ccy),
                        initial_rate=DEFAULT_INITIAL_RATES.get(ccy.upper(), 130.0),
                        carry_beta=_carry_beta,
                    )
                    for ccy in fx_currencies
                ]
            else:
                engines = [SyntheticFXMarket(seed=seed, carry_beta=_carry_beta)]
            # Cross-pair correlation: one shared "global dollar" factor.
            _common = (
                simulate_fx_common_factor(n_days, seed)
                if fx_correlation > 0.0 else None
            )
            base_path: Optional[List[FXSnapshot]] = None
            for eng in engines:
                fx_path = eng.simulate(
                    n_days=n_days, start_date=start_date,
                    policy_rates=policy_rates or None, dates=shared_dates,
                    common_factor=_common, correlation_load=fx_correlation,
                    foreign_rate_path=_foreign_rate,
                )
                fx_rates[eng.pair] = fx_path
                if base_path is None:
                    base_path = fx_path
            if base_path is not None:
                if fx_equity_beta > 0.0:
                    fx_depreciation_path = [
                        max(0.0, s.depreciation_1d) for s in base_path
                    ]
                if macro_couple:
                    # Signed daily depreciation feeds the de-meaned sector FX tilt.
                    fx_signed_depreciation = [s.depreciation_1d for s in base_path]

        # 2d. Macro->equity coupling arrays (rate channels + FX sector
        # tilt). Built after FX so the signed depreciation path is available.
        equity_coupling = (
            build_equity_coupling(
                macro_states=macro_states,
                rate_path=[r.rate for r in policy_rates],
                securities=securities,
                config=macro_equity_config or MacroEquityConfig(),
                fx_depreciation=fx_signed_depreciation,
            )
            if (macro_couple and macro_states and policy_rates)
            else None
        )

        # 3. Prices (daily-only fast path). Always run: the intraday-up path
        # takes its per-day volume targets and volatility regime from it, and
        # overwrites the prices below.
        # Flight-pressure drag is the uncoupled channel; when macro-coupled the
        # risk-appetite term generalizes it, so it is not additionally applied.
        bank_pressure_path = (
            [r.flight_pressure for r in policy_rates]
            if simulate_bank and flight_pressure_beta > 0.0 and not macro_couple
            else None
        )
        # Era-aware microstructure regime: vol up / turnover down in older,
        # less-liquid eras. Modern multipliers are 1.0 (bit-identical).
        _era_vol_scale, _era_turnover_scale = 1.0, 1.0
        if era_aware_dynamics:
            _ep = get_era_profile(resolved_start)
            _era_vol_scale = 1.0 + 0.5 * (_ep.impact_multiplier - 1.0)
            _era_turnover_scale = (
                1.0 / _ep.spread_multiplier if _ep.spread_multiplier > 0 else 1.0
            )
        # Bound to a name (rather than chained straight into .simulate) so the
        # recorded per-day GARCH regime path can be read back off it below and
        # threaded into the intraday-up generator -- see the daily-clustering
        # propagation in ``_generate_intraday``.
        _price_sim = PriceSimulator(
            seed=seed, flight_pressure_beta=flight_pressure_beta,
            volume_return_coupling=volume_return_coupling,
            vol_clustering=vol_clustering,
            market_return_ar1=market_return_ar1,
            garch_leverage_inverted=garch_leverage_inverted,
            **({} if garch_leverage is None
               else {"garch_leverage": garch_leverage}),
            fx_equity_beta=fx_equity_beta,
            news_volume_beta=(
                news_config.news_volume_beta if news_config is not None else 0.0
            ),
            news_spread_beta=(
                news_config.news_spread_beta if news_config is not None else 0.0
            ),
            market_vol=(
                DEFAULT_MARKET_VOL if market_vol is None else market_vol
            ) * _era_vol_scale,
            sector_vol=(
                DEFAULT_SECTOR_VOL if sector_vol is None else sector_vol
            ) * _era_vol_scale,
            per_asset_idio_vol_mean=(
                DEFAULT_PER_ASSET_IDIO_VOL_MEAN
                if per_asset_idio_vol_mean is None
                else per_asset_idio_vol_mean
            ) * _era_vol_scale,
            turnover_ratio=(
                DEFAULT_TURNOVER_RATIO if turnover_ratio is None else turnover_ratio
            ) * _era_turnover_scale,
        )
        prices = _price_sim.simulate(
            securities, n_days=n_days, start_date=start_date,
            bank_pressure_path=bank_pressure_path,
            dates=shared_dates,
            news_impact=news_impact,
            fx_depreciation_path=fx_depreciation_path,
            macro_market_drift_add=(
                equity_coupling.market_drift_add if equity_coupling else None
            ),
            macro_market_vol_mult=(
                equity_coupling.market_vol_mult if equity_coupling else None
            ),
            macro_sector_reprice=(
                equity_coupling.sector_reprice if equity_coupling else None
            ),
        )

        # 3b. Intraday-up canonical path (the default).
        intraday_streams: Dict[str, List["IntradayBarStream"]] = {}
        if intraday_bar_interval_seconds is not None:
            if (
                intraday_bar_interval_seconds < 60.0
                and hft_prohibited_for_date(resolved_start)
            ):
                logger.info(
                    "simulator-cadence notice: bar_interval_seconds=%.3fs is "
                    "sub-minute and start_date=%s is on or after 1 October 2019, "
                    "when the exchange's direct market access guidelines bar "
                    "high-frequency and algorithmic trading through that "
                    "facility; the default is 60 s or more. The override runs, "
                    "and this notice records it.",
                    intraday_bar_interval_seconds,
                    resolved_start.isoformat(),
                )
            # Market-wide drag for the canonical path: annualized drift
            # subtraction per day combining the capital-flight coupling and
            # the FX-equity coupling, mirroring the daily path (applied
            # uniformly — the intraday model has no per-asset market beta,
            # so the daily path's beta_market re-scaling is approximated
            # at 1.0). FX depreciation is a daily fraction, hence * 252.
            # Flight drag is replaced by the macro risk-appetite channel when
            # coupled (no double-count). The intraday path consumes the
            # MARKET-LEVEL macro drift only; the de-meaned sector tilt and vol
            # regime are applied on the daily path (a documented approximation,
            # mirroring the existing flight/FX market-wide threading).
            _use_flight = (
                flight_pressure_beta > 0.0 and policy_rates and not macro_couple
            )
            intraday_drift_add: Optional[List[float]] = None
            if _use_flight or fx_depreciation_path or equity_coupling is not None:
                intraday_drift_add = [0.0] * n_days
                if _use_flight:
                    for i, r in enumerate(policy_rates[:n_days]):
                        intraday_drift_add[i] -= (
                            flight_pressure_beta * r.flight_pressure
                        )
                if fx_depreciation_path:
                    for i, dep in enumerate(fx_depreciation_path[:n_days]):
                        intraday_drift_add[i] -= fx_equity_beta * dep * 252.0
                if equity_coupling is not None:
                    for i, d in enumerate(equity_coupling.market_drift_add[:n_days]):
                        intraday_drift_add[i] += d
            _micro_streams = MicrostructureStreams()
            intraday_streams = _generate_intraday(
                microstructure=microstructure,
                streams_out=_micro_streams if microstructure is not None else None,
                securities=securities,
                n_days=n_days,
                start_date=resolved_start,
                seed=seed,
                bar_interval_seconds=intraday_bar_interval_seconds,
                daily_baseline=prices,
                dates=shared_dates,
                daily_drift_add=intraday_drift_add,
                news_impact=news_impact,
                vol_scale=_era_vol_scale,
                vol_regime_path=_price_sim.last_vol_regime_path,
                price_config=intraday_price_config,
                volume_config=intraday_volume_config,
                tick_rules=(
                    None if uniform_tick_size is None
                    else UniformTickSizeRules(uniform_tick_size)
                ),
                macro_sector_reprice=(
                    equity_coupling.sector_reprice if equity_coupling else None
                ),
                macro_vol_mult=(
                    equity_coupling.market_vol_mult if equity_coupling else None
                ),
            )
            # Replace daily prices with the aggregated intraday output
            # (intraday-up is the canonical model).
            prices = _aggregate_intraday_to_daily(intraday_streams)
            _microstructure_streams = _micro_streams
        else:
            _microstructure_streams = MicrostructureStreams()
            if microstructure is not None:
                # Refused rather than silently ignored: the daily-only path has
                # no PricePath or VolumeProfile, so there is nothing to build a
                # book from. Returning an empty result would look like "the
                # world had no microstructure" instead of "you asked for it on
                # the wrong path".
                raise ValueError(
                    "microstructure= requires the intraday-up path, but this "
                    "world was generated daily_only (or with "
                    "intraday_bar_interval_seconds=None). L2 books and MM "
                    "quotes are derived from the per-bar price path and volume "
                    "profile, neither of which the daily path produces."
                )

        # 3c. Corporate actions (cash dividends, splits, bonus, rights)
        # Schedule deterministic events from seed + sector profile, and
        # apply ex-date adjustments to the daily price tape.
        # Macro dividend climate: per-fiscal-year average risk-appetite,
        # so dividends scale / suspend / pay specials with the regime. Only when
        # macro-coupled (keeps the ground-truth-only macro path tape-unchanged).
        _dividend_climate: Optional[Dict[int, float]] = None
        if macro_couple and macro_states:
            _sums: Dict[int, float] = {}
            _counts: Dict[int, int] = {}
            for m in macro_states:
                y = m.date.year
                _sums[y] = _sums.get(y, 0.0) + m.risk_appetite
                _counts[y] = _counts.get(y, 0) + 1
            _dividend_climate = {y: _sums[y] / _counts[y] for y in _sums}
        actions: List[CorporateAction] = []
        if corporate_actions and securities:
            actions = generate_corporate_actions(
                securities=securities,
                start_date=start_date or date(2024, 1, 2),
                n_days=n_days,
                seed=seed,
                config=corporate_actions_config,
                earnings_surprises=(
                    earnings_surprises_from_events(news_events)
                    if news_events else None
                ),
                dividend_climate=_dividend_climate,
            )
        if extra_corporate_actions:
            actions = [*actions, *extra_corporate_actions]
            actions.sort(key=lambda a: (a.ex_date, a.ticker, a.action_type.name))
        if actions:
            prices = apply_to_daily_prices(prices, actions)

        # Share-buyback programs. Scheduled from the final adjusted
        # tape (volumes are unchanged by CA adjustments) and gated to the
        # buyback-permitted era inside generate_buyback_programs. Not baked
        # into the tape — executed at runtime by the issuer + the loop.
        buyback_programs: List[BuybackProgram] = []
        if buybacks and securities and prices:
            buyback_programs = generate_buyback_programs(
                securities=securities,
                dates=[b.date for b in next(iter(prices.values()))],
                prices=prices,
                seed=seed,
                config=corporate_actions_config,
            )

        # Endogenous event feedback (opt-in): severe firm news (fraud / sanction = insolvency /
        # regulatory) drives a delisting ~30 days later. Endogenous feedback —
        # a world with vs without news now has a different universe (the
        # documented break of event-study isolation). Applied before the
        # lifecycle mask so it flows into world.delistings() + the active mask.
        if news_driven_lifecycle and dynamic_universe and news_events:
            _trigger_kinds = {"fraud", "sanction"}
            _earliest: Dict[str, date] = {}
            for e in news_events:
                if e.kind in _trigger_kinds and e.ticker is not None:
                    cur = _earliest.get(e.ticker)
                    if cur is None or e.date < cur:
                        _earliest[e.ticker] = e.date
            for sec in securities:
                trig = _earliest.get(sec.ticker)
                if trig is not None and sec.delisting_date is None:
                    sec.delisting_date = trig + timedelta(days=30)

        # 3d. Lifecycle (opt-in): seeded IPO/delisting schedule + the
        # active/printed mask (also folds in era no-trade days). Built from
        # the final tape's date axis so the mask aligns exactly; masked bars are
        # carried-forward / flat with zero volume (uniform length preserved).
        active_mask: Dict[str, List[bool]] = {}
        if dynamic_universe and securities and prices:
            _tape_dates = [b.date for b in next(iter(prices.values()))]
            _lc = lifecycle_config or LifecycleConfig.era_default(_tape_dates)
            if era_aware_dynamics and _lc.no_trade_probability == 0.0:
                _lc = replace(
                    _lc,
                    no_trade_probability=get_era_profile(
                        resolved_start).no_trade_probability,
                )
            _life = build_lifecycle(securities, _tape_dates, seed=seed, config=_lc)
            for sec in securities:
                sec.listing_date = _life.listing_dates.get(sec.ticker)
                _dl = _life.delisting_dates.get(sec.ticker)
                if _dl is not None:
                    sec.delisting_date = _dl
            active_mask = _life.active_mask
            prices = _apply_active_mask(prices, active_mask)

        # 4. Indices. With a dynamic universe, the baskets come from the
        # securities listed at the run start; later changes are made by the
        # index maintenance (step 4b here, and the loop with compute_indices).
        if dynamic_universe:
            _index_secs = [
                s for s in securities
                if s.listing_date is None or s.listing_date <= resolved_start
            ]
            indices: Dict[str, IndexBuildResult] = (
                build_all_indices(_index_secs)
                if build_indices
                and len(_index_secs) >= MIN_SECURITIES_FOR_FULL_INDEX_SUITE
                else {}
            )
        else:
            indices = (
                build_all_indices(securities) if build_indices and securities else {}
            )

        # 4b. Index levels over the dynamic universe, maintained by the live
        # index's rules (reviews, delistings, listings, capital changes).
        index_series: Dict[str, List[float]] = {}
        if dynamic_universe and prices and securities:
            index_series = build_all_reconstituted_series(
                securities, prices, corporate_actions=actions)

        market = cls(
            seed=seed,
            securities=securities,
            prices=prices,
            indices=indices,
            policy_rates=policy_rates,
            intraday=intraday_streams,
            intraday_bar_interval_seconds=intraday_bar_interval_seconds,
            microstructure=_microstructure_streams,
            corporate_actions=actions,
            buyback_programs=buyback_programs,
            news_events=news_events,
            fx_rates=fx_rates,
            macro_states=macro_states,
            active_mask=active_mask,
            index_series=index_series,
        )

        # 6. The realism gate. See ``require_calibration``.
        #
        # The auto-rule keys off ``vol_clustering`` alone, not on
        # ``realism_preset``. By this point the preset has already been
        # expanded, so ``'clustered'`` is covered; ``'coupled'`` is not, because
        # it turns on the flight-pressure and volume channels and leaves the
        # return distribution Gaussian. Gating it would fail a configuration
        # that never claimed the clustering property.
        if require_calibration is None:
            claims_realism = bool(vol_clustering)
        else:
            claims_realism = bool(require_calibration)
        if claims_realism:
            from .calibration import require_market_calibration

            require_market_calibration(
                market,
                context=(
                    f"vol_clustering={vol_clustering}, "
                    f"realism_preset={realism_preset!r}, seed={seed}"
                ),
            )
        # 6b. The full battery. Opt-in; see ``require_stylized_facts``.
        if require_stylized_facts:
            from .stylized_facts import require_stylized_facts as _require_facts

            _require_facts(
                market,
                context=(
                    f"vol_clustering={vol_clustering}, daily_only={daily_only}, "
                    f"n_days={n_days}, seed={seed}"
                ),
            )
        return market

    # ----- Convenience accessors -----

    @property
    def n_securities(self) -> int:
        return len(self.securities)

    @property
    def n_days(self) -> int:
        if not self.prices:
            return 0
        first = next(iter(self.prices.values()), [])
        return len(first)

    def ticker_list(self) -> List[str]:
        return [s.ticker for s in self.securities]

    def latest_prices(self) -> Dict[str, float]:
        """Return ticker -> last close from the simulated tape."""
        out: Dict[str, float] = {}
        for ticker, bars in self.prices.items():
            if bars:
                out[ticker] = bars[-1].close
        return out

    def latest_rate(self) -> Optional[float]:
        """Most recent policy rate, or None if bank not simulated."""
        return self.policy_rates[-1].rate if self.policy_rates else None

    def has_intraday(self) -> bool:
        """True iff the world was generated via the intraday-up path."""
        return bool(self.intraday)


# ---------------------------------------------------------------------------
# Intraday generation helpers (used only when intraday_bar_interval_seconds
# is set on SyntheticMarket.generate)
# ---------------------------------------------------------------------------


def _generate_intraday(
    *,
    securities: List[SyntheticSecurity],
    n_days: int,
    start_date: date,
    seed: int,
    bar_interval_seconds: float,
    daily_baseline: Dict[str, List[OHLCVBar]],
    dates: Optional[List[date]] = None,
    daily_drift_add: Optional[List[float]] = None,
    news_impact: Optional[NewsImpactPath] = None,
    vol_scale: float = 1.0,
    vol_regime_path: Optional[Sequence[float]] = None,
    price_config: Optional["PricePathConfig"] = None,
    volume_config: Optional["VolumeProfileConfig"] = None,
    tick_rules: Optional[object] = None,
    macro_sector_reprice: Optional[Sequence[Dict[str, float]]] = None,
    macro_vol_mult: Optional[Sequence[float]] = None,
    microstructure: Optional[MicrostructureConfig] = None,
    streams_out: Optional[MicrostructureStreams] = None,
) -> Dict[str, List["IntradayBarStream"]]:
    """Run the intraday-up path for every (security, trading day).

    Free-running carry-forward anchoring: the previous-close anchor for
    day ``d`` is the intraday path's own aggregated close from day
    ``d - 1`` (closing-auction print, else last continuous bar); for the
    first day it is the security's initial price. The daily baseline
    does not anchor prices — its only input here is the per-day volume
    target. Consequently the intraday-up daily closes diverge from the
    daily-only path's closes for the same seed.

    Exogenous coupling: ``daily_drift_add`` (annualized, per day) threads
    market-wide drift adjustments — e.g. the capital-flight drag — into
    every security's per-bar drift, so couplings reach the canonical
    intraday-up prices too.

    Date axis: ``dates`` (the shared holiday-aware axis) when provided;
    otherwise the daily path's weekday axis from ``start_date`` (holidays
    ignored), so intraday and daily-only worlds trade on the same days.
    """
    # Local imports — avoid circular imports at module load.
    from .intraday.bars import (
        aggregate_to_daily,
        build_intraday_bars,
    )
    from .intraday.price_path import simulate_intraday_path
    from .intraday.volume_profile import make_volume_profile

    if dates is None:
        dates = _legacy_weekday_axis(start_date, n_days)

    # Opt-in microstructure. Generated here because this is the
    # only place the PricePath and VolumeProfile both exist -- ``world.intraday``
    # keeps only the aggregated bars, so an L2 book cannot be reconstructed
    # afterwards. Both generators are pure functions of those two inputs, so
    # nothing below can move a price.
    micro_tickers: set = set()
    micro_days: Optional[int] = None
    mm_by_ticker: Dict[str, object] = {}
    if microstructure is not None and streams_out is not None:
        from .intraday.market_maker import SyntheticMarketMaker
        from .intraday.order_book import generate_l2_snapshots
        from ..core.regulatory.timeline import get_timeline
        from ..core.regulatory.tick_sizes import TickSizeRules

        selected = microstructure.selected([sec.ticker for sec in securities])
        micro_tickers = set(selected)
        micro_days = (
            n_days if microstructure.max_days is None
            else min(n_days, microstructure.max_days)
        )
        streams_out.estimated_megabytes = microstructure.check_budget(
            len(selected), micro_days
        )
        streams_out.days = [dates[i] for i in range(micro_days)]
        for sec in securities:
            if sec.ticker not in micro_tickers:
                continue
            streams_out.l2.setdefault(sec.ticker, [])
            streams_out.mm_quotes.setdefault(sec.ticker, [])
            streams_out.mm_status.setdefault(sec.ticker, [])
            if microstructure.market_maker:
                first_day = dates[0]
                mm_by_ticker[sec.ticker] = SyntheticMarketMaker(
                    security=sec,
                    timeline=get_timeline(first_day),
                    # The first day's era and tick table, like the timeline.
                    tick_rules=TickSizeRules(on=first_day),
                    initial_fair_value=sec.initial_price,
                )

    out: Dict[str, List["IntradayBarStream"]] = {sec.ticker: [] for sec in securities}
    for sec in securities:
        baseline = daily_baseline.get(sec.ticker, [])
        prev_close = sec.initial_price
        for i in range(n_days):
            trading_date = dates[i]
            daily_vol = (
                baseline[i].volume if i < len(baseline) else 0.0
            )
            drift_add = (
                daily_drift_add[i]
                if daily_drift_add is not None and i < len(daily_drift_add)
                else 0.0
            )
            vol_mult, jump = 1.0, 0.0
            price_limit_applies = True
            if news_impact is not None and i < news_impact.n_days:
                ni_drift, vol_mult, jump = news_impact.for_day(sec.ticker, i)
                drift_add += ni_drift
                # No daily limit in the issuer's announcement session (Rule
                # 5.10.5(i)), as on the daily path.
                price_limit_applies = not news_impact.is_issuer_event_day(sec.ticker, i)
            # Era microstructure regime: scale per-bar volatility.
            vol_mult *= vol_scale
            # Macro and FX refinement: de-meaned sector tilt as a one-off
            # repricing jump, and the macro risk-off vol regime multiplier.
            if macro_sector_reprice is not None and i < len(macro_sector_reprice):
                jump += macro_sector_reprice[i].get(sec.sector, 0.0)
            if macro_vol_mult is not None and i < len(macro_vol_mult):
                vol_mult *= float(macro_vol_mult[i])
            # Daily-clustering propagation: per-day GARCH regime multiplier
            # from the daily baseline (sigma_t / sigma_long). Composes
            # multiplicatively with news/era/macro vol exactly as on the daily
            # path. Pure arithmetic on existing draws -- zero extra RNG.
            if vol_regime_path is not None and i < len(vol_regime_path):
                vol_mult *= float(vol_regime_path[i])
            path = simulate_intraday_path(
                sec, trading_date, previous_close=prev_close,
                bar_interval_seconds=bar_interval_seconds, seed=seed,
                drift_add=drift_add, vol_mult=vol_mult, jump=jump,
                config=price_config, tick_rules=tick_rules,
                price_limit_applies=price_limit_applies,
            )
            vol = make_volume_profile(
                sec, trading_date, daily_volume=daily_vol,
                bar_interval_seconds=bar_interval_seconds, seed=seed,
                config=volume_config,
            )
            stream = build_intraday_bars(
                path, vol, previous_close=prev_close,
                price_limit_applies=price_limit_applies,
            )
            out[sec.ticker].append(stream)

            if sec.ticker in micro_tickers and i < (micro_days or 0):
                _collect_microstructure(
                    sec=sec, path=path, vol=vol, prev_close=prev_close,
                    seed=seed, config=microstructure, streams=streams_out,
                    maker=mm_by_ticker.get(sec.ticker),
                )
            # Carry-forward close: prefer closing-auction print, else last continuous bar
            prev_close = aggregate_to_daily(stream).close
    return out


def _collect_microstructure(
    *, sec, path, vol, prev_close: float, seed: int,
    config: MicrostructureConfig, streams: MicrostructureStreams, maker,
) -> None:
    """Materialize one (security, day) of L2 book and MM quotes.

    Observational only. Reads the already-simulated ``path`` and ``vol`` and
    writes into ``streams``; it returns nothing to the caller and touches no
    price, which is what makes the whole feature tape-neutral.

    The MM is fed bar by bar in the order the bars occurred -- ``observe`` then
    ``quote_for`` -- so its inventory, fair value and presence tally evolve as
    they would live. Feeding it out of order, or only sampling some bars, would
    produce a quote stream that never existed.
    """
    from .intraday.order_book import generate_l2_snapshots
    from .intraday.sessions import SessionPhase

    if config.l2:
        streams.l2[sec.ticker].append(
            generate_l2_snapshots(
                sec.ticker, path, vol, previous_close=prev_close, seed=seed,
            )
        )

    if maker is None:
        return

    quotes = []
    for pb in path.bars:
        maker.observe(pb.mid)
        # The path's own realized volatility, in FMU: ``quote_for`` sizes the
        # half-spread from it and expects price units, not a fraction.
        vol_estimate = abs(getattr(pb, "realized_return", 0.0)) * pb.mid
        quotes.append(maker.quote_for(pb.phase, pb.mid, vol_estimate))
    streams.mm_quotes[sec.ticker].append(quotes)
    streams.mm_status[sec.ticker].append(maker.status())


def _legacy_weekday_axis(start: date, n_days: int) -> List[date]:
    """The daily path's weekday-only axis: weekdays from ``start``, holidays
    ignored (mirrors ``PriceSimulator._next_trading_day`` iteration). Used to
    index news impacts when no shared holiday-aware axis is in force."""
    out: List[date] = []
    d = start
    one = timedelta(days=1)
    while len(out) < n_days:
        if d.weekday() < 5:
            out.append(d)
        d += one
    return out


def _aggregate_intraday_to_daily(
    streams: Dict[str, List["IntradayBarStream"]],
) -> Dict[str, List[OHLCVBar]]:
    """Aggregate per-day intraday streams into per-ticker daily OHLCV
    lists matching the existing :class:`OHLCVBar` shape used by
    ``world.prices``."""
    from .intraday.bars import aggregate_to_daily

    out: Dict[str, List[OHLCVBar]] = {}
    for ticker, day_streams in streams.items():
        out[ticker] = [aggregate_to_daily(s) for s in day_streams]
    return out


def _apply_active_mask(
    prices: Dict[str, List[OHLCVBar]],
    active_mask: Dict[str, List[bool]],
) -> Dict[str, List[OHLCVBar]]:
    """Realize the lifecycle / no-trade mask on a uniform-length tape.

    For each ticker, walk the bars carrying the last *active* close forward: an
    inactive day (pre-listing, post-delisting, or a no-trade day) emits a flat
    bar (open=high=low=close=carry, volume 0). Length is preserved so every
    index-by-day consumer keeps working with one extra ``active_mask`` lookup.
    """
    out: Dict[str, List[OHLCVBar]] = {}
    for ticker, bars in prices.items():
        mask = active_mask.get(ticker)
        if not mask or not bars:
            out[ticker] = list(bars)
            continue
        carry = bars[0].open
        new_bars: List[OHLCVBar] = []
        for i, b in enumerate(bars):
            if i < len(mask) and not mask[i]:
                new_bars.append(OHLCVBar(
                    ticker=b.ticker, date=b.date,
                    open=carry, high=carry, low=carry, close=carry, volume=0,
                ))
            else:
                new_bars.append(b)
                carry = b.close
        out[ticker] = new_bars
    return out
