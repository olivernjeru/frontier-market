"""
Turnkey Synthetic Scenario Bundler
==================================

One call that assembles a ready-to-run :class:`MarketSimulation` from the
synthetic coupled economy: it generates the tape, builds an era-appropriate
participant roster (domestic mix + optional foreign cohort), and wires the
loop-side features (FX-by-pair for home-currency participants, listings /
delistings / active-mask gates, era-aware execution), so that wiring is done
for the caller.

The bundler bridges three packages (``synthetic`` tape, ``participants``
roster, ``simulation`` loop), which is why it lives in ``simulation`` (imported
as ``frontier_market.simulation``); the synthetic world is
consumed duck-typed via :meth:`PriceTape.from_synthetic_market`.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from dataclasses import dataclass
from datetime import date
from typing import List, Mapping, Optional, Sequence, Union

from ..core.regulatory.era_profile import MatchingMode, get_era_profile
from ..participants.behaviors.base import candidate_universe
from ..participants.kits.buyback_issuer.kit import BuybackIssuerKit
from ..participants.registry import ParticipantRegistry
from ..participants.substrate.account import SETTLEMENT_DAY_COUNTS
from ..synthetic.fx import currency_of
from ..synthetic.lifecycle import LifecycleConfig
from ..synthetic.news import NewsConfig, compute_news_impacts, news_events_by_date
from ..synthetic.world import MIN_SECURITIES_FOR_FULL_INDEX_SUITE, SyntheticMarket
from .calendar import EventCalendar
from .compliance import ComplianceMonitor
from .loop import EndogenousImpactConfig, MarketSimulation
from .provenance import RunProvenance
from .tape import PriceTape

logger = logging.getLogger(__name__)

# Domestic archetypes to populate (filtered by era eligibility).
_DOMESTIC_ARCHETYPES = (
    "retail", "institutional", "hnwi", "fund_manager", "proprietary_trader",
)

#: Default single-order participation cap, as a fraction of the name's trailing
#: ADV value. The conservative end of the 10-20 % industry band: that band
#: comes from developed markets, and this simulator's premise is a thinner
#: frontier one where 20 % of ADV in a single order is aggressive.
#:
#: Chosen from a sweep of the cap (None, 0.30, 0.20, 0.15, 0.10, 0.05, 0.02)
#: over long default runs: tighter caps cut impact saturations, slippage and
#: participant cost steeply, and at 0.10 saturations are rare and participant
#: turnover plausible, while the value stays inside the cited band rather than
#: being tuned to taste.
#:
#: ``MarketSimulation``'s own ``max_participation`` default stays ``None``.
#: The engine is unopinionated -- many tests construct it directly to
#: exercise one mechanism, where an ADV cap is noise. ``build_scenario`` is
#: the turnkey "ready-to-run" entry point, so it is where a safe default
#: belongs.
DEFAULT_MAX_PARTICIPATION = 0.10

#: Fraction of each seat's capital held as an opening portfolio in a CALL_OVER
#: era (stylized), spread evenly over the names the seat trades.
#:
#: Load-bearing. The call-over clears a batch cross among the seats, nobody
#: may short before the lending market exists, and the exchange had no jobber
#: or specialist to carry a book (sources document, section 10.1). Seats that
#: all start in cash could only bid, and nothing would ever trade. Investors
#: in a call-over market already owned the listed shares; this reproduces that
#: opening condition. Later eras start in cash: there, orders fill against the
#: tape.
_CALL_OVER_OPENING_PORTFOLIO_PCT = 0.50


@dataclass
class Scenario:
    """A bundled, ready-to-run scenario."""

    world: SyntheticMarket
    tape: PriceTape
    participants: List[object]
    simulation: MarketSimulation
    # Which code and which configuration produced this: cite the version and
    # ``provenance.source_fingerprint``. See ``simulation/provenance.py``.
    provenance: Optional[RunProvenance] = None

    def calibration(self, min_observations: int = 60):
        """Measured stylized facts of this world vs the empirical targets.

        Wraps :func:`synthetic.calibration.validate_market_calibration`, so a
        run can be told whether its own tape is realistic. A default world has
        no volatility clustering and fails that target.

        This is a report, not a gate: it never raises and never alters the
        world. Read ``report.is_calibrated`` and ``report.failures`` before
        treating a run's statistics as representative. Computing it costs one
        pass over the tape, so it is a method rather than an eager field.

        Returns
        -------
        CalibrationReport
            ``is_calibrated``, per-ticker ``measurements``, aggregate
            ``summary``, and a ``failures`` list naming each breached target.
        """
        from ..synthetic.calibration import validate_market_calibration

        return validate_market_calibration(
            self.world, min_observations=min_observations
        )


def build_scenario(
    *,
    seed: int = 0,
    start_date: Optional[date] = None,
    n_days: int = 252,
    n_securities: Optional[int] = None,
    domestic_per_archetype: int = 2,
    n_foreign: int = 0,
    foreign_currencies: Optional[Sequence[str]] = None,
    simulate_fx: bool = False,
    realism_preset: Optional[str] = None,
    dynamic_universe: bool = False,
    buybacks: bool = False,
    vol_clustering: bool = False,
    compute_indices: bool = False,
    index_halt_on_breaker: bool = False,
    compliance: bool = False,
    with_market_makers: int = 0,
    extra_archetypes: Sequence[str] = (),
    era_aware: bool = True,
    turnover_ratio: Optional[float] = None,
    # Capped by default; the liquidity paragraph of the docstring says what an
    # uncapped run does. Pass ``max_participation=None`` to run uncapped.
    max_participation: Optional[float] = DEFAULT_MAX_PARTICIPATION,
    warmup_bars: int = 0,
    enable_resting_orders: bool = False,
    order_tif_days: Optional[int] = 5,
    passive_limit_bps: Optional[float] = None,
    ex_date_order_policy: str = "stand",
    risk_engine: bool = False,
    slb_market: bool = False,
    tier_map: bool = False,
    cash_interest: bool = False,
    news: bool = False,
    news_config: Optional[NewsConfig] = None,
    news_spread_widening: float = 0.0,
    event_calendar: bool = False,
    # Participant flow moves the market. In a CONTINUOUS_LOB era it is the only
    # channel by which one participant's actions change another's payoff on
    # this loop (in the earlier eras a call or the dealer is another). With it
    # off, in such an era, a seat's result is the same whether another seat
    # holds or trades at maximum size: there is no game between participants,
    # so an equilibrium or exploitability number computed over such a scenario
    # is a category error. See ``MarketSimulation``'s ``EndogenousImpactConfig``
    # for the tradeoff: enabling it voids counterfactual background-invariance
    # and ``replay.counterfactual`` refuses to run.
    endogenous_impact: Union[bool, EndogenousImpactConfig] = False,
    # The settlement levers, reachable from this entry point so a study can set
    # them without mutating accounts after the build or editing the
    # process-wide frictions.yaml. Defaults: "business", True, and None
    # (defer to the registry, then the dated settlement schedule).
    #   settlement_day_count  "business" | "calendar" -- how T+N is counted
    #   lock_sale_proceeds    hold long-sale proceeds until T+N (the second leg;
    #                         without it, shortening T+N relaxes only half the
    #                         capital lockup)
    #   settlement_cycle_days per-run T+N override, beats the registry and era
    settlement_day_count: str = "business",
    lock_sale_proceeds: bool = True,
    settlement_cycle_days: Optional[int] = None,
    maker_taker_policy: Optional[object] = None,
    injected_events: Optional[Sequence[Mapping[str, object]]] = None,
    lifecycle_config: Optional[LifecycleConfig] = None,
) -> Scenario:
    """Generate a tape + era-appropriate roster + wired ``MarketSimulation``.

    ``n_securities=None`` (the default) sizes the universe from the start date's
    era (``EraProfile.typical_listed_count``) when ``era_aware`` is on, and to 60
    names otherwise; a number given is used as it is, in any era.

    Foreign participants are added only when ``n_foreign > 0`` and the active
    era admits ``foreign_investor`` (post-1995); their home-currency FX paths
    are simulated and routed into the loop. Listings / delistings / the
    active mask flow through automatically when ``dynamic_universe=True``.
    The world is generated without ``era_aware_dynamics``, so the mask has no
    day without a trade unless ``lifecycle_config`` sets a no-trade
    probability.

    ``simulate_fx`` (default ``False``) generates an FX series even with NO
    foreign participants seated, so a domestic-only study can still carry an
    exchange rate. It is tape-neutral: ``fx_equity_beta`` defaults to 0.0, so
    the FX process does not feed back into prices.
    FX is generated whenever this flag is set OR foreign seats are requested.

    Whichever way FX is generated, the global/base series is passed to the
    loop as ``fx_rates``, so ``MarketView.fx_rate`` / ``fx_history``
    are populated for participants without a home currency too. Foreign seats
    keep their own per-pair
    series via ``fx_rates_by_pair``; see :func:`_primary_fx_series` for which
    pair is "the" base and why. No behavior changes as a result: ``macro`` is
    the only FX-reading behavior and only ``foreign_investor`` uses it, so the
    base series reaches only seats that do not read it.

    Corporate-action holder effects (dividend cash, split/bonus share ratios,
    rights-sale proceeds) are wired into the loop from ``world.corporate_actions``
    so a participant holding through an ex-date does not leak the price drop.

    ``buybacks`` (default ``False``): when set and the era permits (2021+), schedule buyback programs and add one ``issuer`` participant per
    programmed ticker (bound to its :class:`BuybackProgram`), funded with a
    budget covering the annual 10 % cap, with the programs wired into the loop
    for treasury / public-float accounting. One program per ticker: if the
    generator produces sequential programs for a ticker, the earliest is
    wired.

    ``turnover_ratio`` / ``max_participation`` are the two halves of the
    liquidity realism controls, and are best set together:

    - ``turnover_ratio`` overrides the generated market's liquidity. ``None``
      uses ``DEFAULT_TURNOVER_RATIO`` (4e-4, ~10% annualized —
      frontier-realistic); pass ``1e-4`` for a ~2.7% thin tape. See
      ``synthetic/README.md``.
    - ``max_participation`` caps each behavior order at that fraction of the
      name's trailing ADV value. **Defaults to**
      :data:`DEFAULT_MAX_PARTICIPATION` (0.10).

      Uncapped, institutional archetypes size orders far beyond a name's
      daily volume, the loop fills them in full at the saturated impact cap,
      and over a long horizon trading dies off.

      Pass ``None`` for the uncapped behavior (not for new work). Check
      ``RunResult.health`` --
      ``market_died``, ``impact_saturations`` and ``cost_share`` -- on any run
      you intend to cite.

      Caveat: the cap binds on the institutional seats and not on ``retail``,
      whose orders are small relative to volume, so a liquidity instrument has
      nothing to bind on. Retail's costs come from its configured turnover at
      its own fee tier (see "Returns by archetype in default runs" in
      ``simulation/README.md``).

    ``enable_resting_orders`` (default ``False`` = off, bit-identical) routes
    non-marketable limit orders into the loop's ``PendingOrderLedger``, where
    they rest and later fill at their own limit price — paying no half-spread
    and no impact. Without it every
    fill, including a market maker's, is priced as an aggressor by
    ``_execution_price`` (tape ± half-spread ± impact), so a participant that
    quotes two-sided *pays* the spread on both legs instead of earning it — the
    opposite of market making. Because ``MarketMakerKit`` quotes bid-below /
    ask-above mid, its orders are non-marketable by construction and do rest.
    Resting narrows the seat's loss without making it profitable on every
    seed; simulation/README.md ("Resting orders") gives the measured returns.
    Turn it on for any study whose conclusions involve the ``market_maker``
    archetype. A resting order puts the cash or shares it commits on hold
    when it is placed (see "Holds and limits at order entry" there).
    ``order_tif_days`` sets how long a resting order lives before expiring.

    **The flag alone rests nothing for the directional roster.** Every
    directional behavior quotes at the tape price, which is marketable by
    construction, so with ``enable_resting_orders=True`` and no liquidity
    provider seated the ledger stays empty. Only ``market_maker`` (2014+)
    rests, being the only archetype that quotes away from the mid.

    ``ex_date_order_policy`` says what a corporate action does to the open
    orders in its security. ``"stand"`` (default) leaves them as placed, as the
    trading rules FME follows have it: they neither adjust nor cancel open
    orders at an ex-date (the sources document cites them), so an order placed
    before a dividend can fill after the price falls by it. ``"cancel"`` cancels
    them before the ex-date session, releasing their holds, as some venues do;
    a seat can place new orders the same day.

    ``passive_limit_bps`` (default ``None`` = off) is the other half: it
    re-prices a directional order to sit that many basis points behind the tape
    price (buy below / sell above), which makes it non-marketable and therefore
    rest. It requires ``enable_resting_orders=True`` — without the ledger a
    non-marketable limit has nowhere to go — and raises rather than silently
    doing nothing if you forget. A **full exit is exempt** and stays marketable,
    on the same principle as the odd-lot liquidation carve-out and the
    buys-only event damper: a policy knob may delay or shrink exposure, never
    stand between a seat and the door.

    The run-wide knob can be refined per archetype
    (``InvestorArchetype.passive_limit_bps``); no shipped archetype declares
    one.

    ``cash_interest`` (default ``False``) accrues deposit interest on each
    seat's idle FMU cash at the policy rate, from ``world.policy_rates`` (which
    is generated by default). **This is a large effect, so it is off by
    default**: at ~10 % a year it credits about +1.6 % on idle cash over 40
    trading days. Four caveats a study must
    declare before citing a run with it on:

    - **It rewards inertness, and nothing offsets that.** Measured idle cash is
      enormous — ``fund_manager_1`` holds ~5.0B of its ~5.0B capital in cash —
      so a ~10 % risk-free rate makes *not trading* strongly profitable, and no
      behavior models the cash-versus-equity tradeoff. The flag adds a return
      stream the strategies cannot reason about.
    - **Interest is untaxed.** The dividend path models withholding
      (``dividend_wht_rate``); this does not. An asymmetry, not an oversight to
      fix silently.
    - ``Account.accrue_cash_interest`` hardcodes ``periods_per_year=252`` while
      era-aware runs have era-specific session counts, so accrual is slightly
      off in eras whose calendar is not ~252 days.
    - Only FMU ``cash`` accrues. A foreign seat's repatriated ``home_cash``
      earns nothing, and collateral is excluded (it backs the SLB borrow).

    ``news`` (default ``False``) generates a synthetic news stream and routes
    it to the loop as ``news_by_date``. **It changes the tape**: news impacts
    (jump, decayed drift shift, volatility multiplier) are priced into the
    generated path by ``compute_news_impacts``, so a news world is a different
    world, not the same one with an extra observable. Verified: the tape hash
    moves; 36 events over 40 days x 30 names.

    ``news_config`` (default ``None`` = :class:`~synthetic.news.NewsConfig`
    defaults) configures that stream, including the news-day volume surge
    (``news_volume_beta``) and the widening of the day's high-low range
    (``news_spread_beta``) on the tape. It requires ``news=True``.

    ``news_spread_widening`` (default ``0.0`` = off) widens the half-spread an
    aggressing fill pays on a security's news days: the multiplier is
    ``1 + news_spread_widening * (m - 1)``, where ``m`` is that day's news
    volatility multiplier for the security, from the same news impact path the
    tape uses (``compute_news_impacts`` on the world's bar dates). It requires
    ``news=True``. Off by default because the evidence is mixed. Lee, Mucklow
    and Ready (1993) find spreads widening in anticipation of earnings
    announcements and wider after them, an effect that fades once volume is
    controlled for; Krinsky and Lee (1996) find the adverse-selection part of
    the spread rising as the inventory and order-processing parts fall, so the
    total need not move. The widening here starts on the news day and decays
    with the news; it does not anticipate an announcement.

    ``event_calendar`` (default ``False``) attaches an
    :class:`~simulation.calendar.EventCalendar` built from the world (holidays,
    corporate-action ex-dates, MPC days, news) to every ``MarketView``. Purely
    observational and tape-neutral.

    Both feed :meth:`MarketView.event_severity`, which is what the two
    consumers read. **Methodology note, and it matters for any study
    using these flags:** ``NewsEvent.drift_shift`` decays forward over
    ``decay_days``, so a behavior reading today's news holds genuinely
    predictive information, not merely contemporaneous information. Every
    consumer wired here is therefore **defensive** — entries are
    sized down or refused (``Participant._shape_order``) and the market maker
    widens its spread (Glosten-Milgrom / Copeland-Galai adverse selection) —
    and none is directional. No seat is handed a free alpha edge by the
    wiring. An alpha-extracting news trader is a legitimate archetype and is
    not included: it would make every result a statement about that edge.

    ``warmup_bars`` (default 0 = off) generates that many extra leading days
    and moves them into the tape's history-only prefix, so long-lookback
    signals are live from the run's first step. Without it the balanced (hnwi)
    style's 63-day trend needs 64 bars of accumulated history and that
    archetype sits silently inert for the first 64 bars of every run — long
    enough to cover an entire short study. The run still trades ``n_days``
    bars; the warmup is additional, not subtracted.

    ``maker_taker_policy`` (default ``None``) charges every participant the
    given maker/taker access-fee schedule
    (:class:`frictions.maker_taker.MakerTakerFeePolicy`): passive fills earn the
    maker side, aggressive fills pay the taker side. Pair it with participants
    using the ``adaptive_liquidity`` behavior, given the same schedule, to let
    them choose between posting and taking. ``None`` leaves every fee unchanged.

    ``injected_events`` (default ``None``) adds scheduled shocks to the run, in
    the format :class:`MarketSimulation` takes.

    ``lifecycle_config`` (default ``None``) sets the per-security probabilities
    of a listing or a delisting during the run, and the per-day probability
    that a security does not trade
    (:class:`synthetic.lifecycle.LifecycleConfig`); it requires
    ``dynamic_universe=True``. Without it, ``dynamic_universe=True`` uses the
    eras' listing and delisting rates over the run and no day without a trade
    (``LifecycleConfig.era_default``).
    """
    # Snapshot the resolved configuration before anything mutates it, so the
    # provenance hash describes what was asked for. Keyword-only signature, so
    # locals() here is exactly the caller's arguments.
    _scenario_config = dict(locals())

    # Input guards. Each of these was a documented parameter that
    # a caller could set and be silently ignored, which is worse than an error
    # because the run still produces plausible-looking numbers.
    if n_days <= 0:
        # Checked here, so ``n_days=0`` fails with this message rather than an
        # ``IndexError`` from deep inside the loop.
        raise ValueError(f"n_days must be positive, got {n_days}")
    if n_securities is not None and n_securities <= 0:
        raise ValueError(f"n_securities must be positive, got {n_securities}")

    if news_config is not None and not news:
        raise ValueError("news_config requires news=True")
    if news_spread_widening < 0:
        raise ValueError(
            f"news_spread_widening must be >= 0, got {news_spread_widening}")
    if news_spread_widening > 0 and not news:
        raise ValueError("news_spread_widening requires news=True")

    resolved_start = start_date or date(2024, 1, 2)
    era = get_era_profile(resolved_start)
    want_buybacks = bool(buybacks and era.buybacks_permitted)

    registry = ParticipantRegistry()
    eligible = set(registry.eligible_archetypes(era, on=resolved_start))

    # An unknown name in ``extra_archetypes`` is a typo, not a preference.
    # Skipping it would leave a smaller roster than requested, with no
    # warning, so it raises.
    known = set(registry.list_archetypes())
    unknown = [a for a in extra_archetypes if a not in known]
    if unknown:
        raise ValueError(
            f"unknown extra_archetypes {unknown}; known archetypes are "
            f"{sorted(known)}"
        )
    # ``extra_archetypes`` adds archetypes the default mix omits. One the mix
    # already seats, or one listed twice, would seat a second participant under
    # each of its ids, which the loop refuses; say so in the caller's terms.
    in_mix = [a for a in extra_archetypes if a in _DOMESTIC_ARCHETYPES]
    if in_mix:
        raise ValueError(
            f"extra_archetypes {in_mix} are in the default mix, which seats "
            "them already; set domestic_per_archetype for more seats of each"
        )
    repeated = sorted({a for a in extra_archetypes if extra_archetypes.count(a) > 1})
    if repeated:
        raise ValueError(f"extra_archetypes lists {repeated} more than once")
    # Being ineligible for the era is different from being unknown -- it is a
    # legitimate outcome of asking for a modern archetype in an old era, so it
    # stays a skip rather than an error, but the caller is told rather than
    # left to infer it from a roster count.
    ineligible = [
        a for a in extra_archetypes
        if a in known and a not in eligible and a != "market_maker"
    ]
    if ineligible:
        logger.warning(
            "extra_archetypes %s are not eligible in the %s era (%s) and were "
            "not seated", ineligible, era.era_id, resolved_start.isoformat(),
        )
    want_foreign = bool(n_foreign > 0 and foreign_currencies
                        and "foreign_investor" in eligible)
    # Not named ``simulate_fx``: that is a public parameter, and a local
    # assignment of the same name below the signature would silently
    # overwrite the caller's argument.
    generate_fx = bool(want_foreign or simulate_fx)

    # 1. Tape (synthetic coupled economy).
    world = SyntheticMarket.generate(
        seed=seed, start_date=start_date, n_days=n_days + max(0, warmup_bars),
        n_securities=n_securities, daily_only=True,
        era_aware_universe=era_aware,
        realism_preset=realism_preset,
        vol_clustering=vol_clustering,
        simulate_fx=generate_fx,
        fx_currencies=list(foreign_currencies) if want_foreign else None,
        dynamic_universe=dynamic_universe,
        lifecycle_config=lifecycle_config,
        buybacks=want_buybacks,
        build_indices=(n_securities is None or n_securities >= 25),
        turnover_ratio=turnover_ratio,
        # Tape-changing (verified): news impacts are priced into the generated
        # path via ``compute_news_impacts``, so a world with news is not the
        # same world with an extra observable bolted on. This is why ``news``
        # is a generator flag rather than a loop one, and why it is off by
        # default -- see the docstring.
        news=news,
        news_config=news_config,
    )
    tape = PriceTape.from_synthetic_market(world, warmup_bars=max(0, warmup_bars))
    sector_map = {s.ticker: s.sector for s in world.securities}
    prices_by_ticker = world.prices

    # 2. Era-appropriate roster: domestic mix + optional foreign cohort.
    roster: List[object] = []
    for atype in _DOMESTIC_ARCHETYPES:
        if atype not in eligible:
            continue
        for i in range(domestic_per_archetype):
            roster.append(registry.build_participant(
                participant_id=f"{atype}_{i + 1}", archetype_name=atype,
                sector_map=sector_map))
    if want_foreign:
        opening = {currency_of(p): path[0].rate
                   for p, path in world.fx_rates.items() if path}
        roster.extend(registry.build_foreign_cohort(
            n_foreign, currencies=list(foreign_currencies),
            opening_rates=opening or None, sector_map=sector_map))

    # 2a-bis. Optional liquidity providers + any other archetypes the turnkey
    # default omits (the registry can build all 11 archetypes; the default
    # domestic mix is intentionally a subset). Era-gated like everything else.
    if with_market_makers > 0 and "market_maker" in eligible:
        for j in range(with_market_makers):
            roster.append(registry.build_participant(
                participant_id=f"market_maker_{j + 1}",
                archetype_name="market_maker", sector_map=sector_map))

    for atype in extra_archetypes:
        if atype == "market_maker":
            continue  # use with_market_makers for the MM cohort
        if atype not in eligible:
            continue
        for j in range(domestic_per_archetype):
            roster.append(registry.build_participant(
                participant_id=f"{atype}_{j + 1}",
                archetype_name=atype, sector_map=sector_map))

    # 2b. Issuers running buyback programs. One issuer per programmed
    # ticker (the earliest program per ticker), bound to its BuybackProgram
    # and funded to cover the annual 10 % cap. The same program objects are
    # passed to the loop for treasury / float accounting.
    buyback_programs: dict = {}
    for prog in world.buyback_programs:
        if prog.ticker in buyback_programs:
            continue  # one program per ticker
        buyback_programs[prog.ticker] = prog
        ref_price = _reference_price(
            prices_by_ticker.get(prog.ticker, ()), prog.commencement_date)
        budget = max(prog.annual_limit * ref_price * 1.25, registry.archetype(
            "issuer").default_capital())
        roster.append(registry.build_participant(
            participant_id=f"issuer_{prog.ticker}", archetype_name="issuer",
            capital=budget, sector_map=sector_map,
            behavior=BuybackIssuerKit(prog.ticker, prog)))

    # 2c. Live market-index engine (opt-in). Configured to the simulated universe
    # (the SYN-20/25/10 constituents the world already selected) so INDEX-20 and
    # its 5%-drop circuit breaker are computed from the running
    # tape — not the fixed reference constituents the core index engines default to.
    # Its maintenance keeps the members current through the run (reviews,
    # delistings, listings, capital changes; core/indices/maintenance.py).
    index_engine = (
        _build_index_engine(world, n_securities, tape.dates[0])
        if compute_indices else None
    )

    # 2d. AML/compliance gate (opt-in, era-gated). Active from the statutory AML
    # regime's start (28 June 2010); the monitor re-checks the date each trading day.
    compliance_monitor = (
        ComplianceMonitor.for_date(start_date) if compliance else None
    )

    # 2c. Call-over eras: every seat starts holding an opening portfolio.
    # Must happen before the first step: a seat can only offer settled stock it
    # already owns, so seats that all start flat can only bid and the call
    # never crosses. Shares are booked as SETTLED (they predate the run; there
    # is no trade to settle) at the tape's opening price, with cash reduced
    # accordingly so equity is unchanged -- this endows a portfolio, never
    # additional capital.
    run_tier_map = _build_tier_map(world) if tier_map else None
    if era_aware and era.matching_mode == MatchingMode.CALL_OVER:
        _load_opening_portfolios(
            roster, prices_by_ticker, tape.tickers, run_tier_map,
            _CALL_OVER_OPENING_PORTFOLIO_PCT,
        )

    # Settlement realism, applied to every seat. Validated here
    # because setting an Account attribute after construction bypasses
    # Account.__post_init__, which is where the day-count check lives.
    if settlement_day_count not in SETTLEMENT_DAY_COUNTS:
        raise ValueError(
            f"settlement_day_count must be one of {SETTLEMENT_DAY_COUNTS}, "
            f"got {settlement_day_count!r}"
        )
    if not isinstance(lock_sale_proceeds, bool):
        raise ValueError(
            f"lock_sale_proceeds must be a bool, got {lock_sale_proceeds!r}"
        )
    for _p in roster:
        _p.account.settlement_day_count = settlement_day_count
        _p.account.lock_sale_proceeds = lock_sale_proceeds

    # 3. Wire the loop (FX-by-pair, lifecycle gates, era-aware execution,
    # corporate-action holder effects, buyback programs, live indices).
    sim = MarketSimulation(
        tape, roster, seed=seed, era_aware=era_aware,
        sector_map=sector_map,
        corporate_actions=(world.corporate_actions or None),
        buyback_programs=(buyback_programs or None),
        delistings=world.delistings(), listings=world.listings(),
        active_mask=_shift_mask(world.active_mask, warmup_bars),
        fx_rates=_primary_fx_series(world),
        fx_rates_by_pair=(world.fx_rates or None),
        index_engine=index_engine,
        index_halt_on_breaker=index_halt_on_breaker,
        compliance=compliance_monitor,
        max_participation=max_participation,
        enable_resting_orders=enable_resting_orders,
        order_tif_days=order_tif_days,
        passive_limit_bps=passive_limit_bps,
        ex_date_order_policy=ex_date_order_policy,
        risk_engine=(
            _build_risk_engine(sector_map, event_log=None) if risk_engine else None
        ),
        slb_market=(_build_slb_market(world) if slb_market else None),
        tier_map=run_tier_map,
        spread_model=(_build_spread_model(world) if era_aware else None),
        maker_taker_policy=maker_taker_policy,
        injected_events=injected_events,
        cash_interest_rates=(
            {r.date: r.rate for r in world.policy_rates}
            if cash_interest and world.policy_rates else None
        ),
        news_by_date=(
            news_events_by_date(world.news_events)
            if news and world.news_events else None
        ),
        calendar=(
            EventCalendar.from_world(world) if event_calendar else None
        ),
        endogenous_impact=endogenous_impact,
        settlement_cycle_days=settlement_cycle_days,
        spread_multipliers=(
            _news_spread_multipliers(world, news_spread_widening)
            if news_spread_widening > 0 else None
        ),
    )
    # Passing ``world`` records the CalibrationReport alongside the code
    # version, so a saved artifact carries its own realism caveat rather than
    # depending on whoever writes it up. See RunProvenance.calibration.
    provenance = RunProvenance.capture(_scenario_config, world=world)
    sim.provenance = provenance
    return Scenario(
        world=world,
        tape=tape,
        participants=roster,
        simulation=sim,
        provenance=provenance,
    )


def _primary_fx_series(world: SyntheticMarket):
    """The global/base FX series for the loop's ``fx_rates``, or ``None``.

    Why it is needed. ``MarketView.fx_rate`` and ``fx_history`` come from the
    loop's ``fx_rates``; ``fx_rates_by_pair`` alone leaves them ``None`` and
    empty for every participant without a home currency, so the domestic
    roster would see no exchange rate. ``build_scenario`` passes both.

    Which pair is "the" BASE. The first key of ``world.fx_rates``, because that
    is the generator's own definition of the primary pair: ``SyntheticMarket.
    generate`` builds one engine per requested currency in order and takes the
    first engine's path as ``base_path``, the series that drives the optional
    ``fx_equity_beta`` coupling. Preferring ``fx.DEFAULT_PAIR`` instead would
    be a second opinion -- under ``foreign_currencies=["EUR", "USD"]`` the
    generator couples on FMUEUR while this returned FMUUSD, and the two views
    of "the exchange rate" would disagree silently. Insertion order is the
    requested-currency order, so the choice is deterministic.

    Returns ``None`` when no FX was simulated, which keeps the loop's
    ``fx_rates=None`` default and leaves such runs bit-identical.
    """
    pairs = getattr(world, "fx_rates", None) or {}
    if not pairs:
        return None
    return pairs[next(iter(pairs))] or None


def _build_risk_engine(sector_map, *, event_log=None):
    """The ``risk/`` package, wired for the daily tape loop.

    Imported lazily so the default path never pays for it. Monitors that need
    the order-book Simulator (settlement / counterparty) stay OFF -- the daily
    loop records no buyer and seller for a trade, and no delivery on it can
    fail, so enabling them here would produce signals about a mechanism this
    driver does not have.

    Note the consequence of wiring this: ``Participant.risk_check`` gains its
    caller on the daily path, so ``max_daily_loss_pct`` and
    ``max_drawdown_pct`` become live; without the risk engine both are latent.
    """
    from ..risk.config import RiskConfig
    from ..risk.engine import RiskEngine

    return RiskEngine(
        RiskConfig(),
        sector_map=sector_map,
        event_log=event_log,
    )


def _build_slb_market(world: SyntheticMarket):
    """Securities lending + covered short selling, sourced from the world.

    ``SLBMarket.for_world`` takes eligible tickers from the SYN-20 index and
    issued shares from the securities registry, so both the Index-20
    eligibility rule and the 10 % short position cap have real data to work
    against. Without issued-share data ``validate_short_sale`` refuses every
    short, which would make the wiring look present and behave absent.

    Imported lazily so the default path never pays for it.
    """
    from ..core.slb.market import SLBMarket

    return SLBMarket.for_world(world)


#: Tier labels used by ``ConstraintSet.max_tier_exposure`` and
#: ``InvestorArchetype.tier_preference``. Not
#: ``frictions.bid_ask_spread.LiquidityTier``, whose members are ``tier_1`` ..
#: ``tier_5``: these are two different vocabularies for two different
#: consumers, and the YAML is written against this one
#: (``tier_preference: ["TIER_1", "TIER_2"]``, ``max_tier3_exposure: 0.20``).
#: Conflating them would silently disable every tier rule, because a lookup of
#: "TIER_3" against a map keyed "tier_3" finds nothing and every gate that
#: reads it is written to fall through when the tier is unknown.
_TIER_LABELS = ("TIER_1", "TIER_2", "TIER_3")


def _build_spread_model(world: SyntheticMarket):
    """The era-aware spread model, with tiers ranked by opening market cap."""
    from ..frictions.bid_ask_spread import BidAskSpreadModel, spread_tiers

    return BidAskSpreadModel(liquidity_tiers=spread_tiers(_opening_market_cap(world)))


def _opening_market_cap(world: SyntheticMarket) -> dict:
    """Each security's market capitalization before trading starts.

    Shares outstanding times initial price, both fixed when the world is
    generated, so a ranking by it uses no data from the run itself. The
    synthetic volume of a security is proportional to its shares outstanding (a
    turnover ratio common to all securities, times noise), so this ranking is
    also the ranking of expected traded value.
    """
    return {s.ticker: float(s.outstanding_shares) * float(s.initial_price)
            for s in world.securities}


def _build_tier_map(world: SyntheticMarket) -> dict:
    """Classify each ticker into a participant liquidity tier.

    Methodology. The universe is ranked by opening market capitalization
    (:func:`_opening_market_cap`) and split into terciles: the largest third is
    ``TIER_1``, the smallest third ``TIER_3``. Terciles rather than absolute
    thresholds, because the synthetic universe's scale is set by
    ``turnover_ratio`` and the number of securities, so a fixed currency
    threshold would put every name in one band for some configurations.
    Exchanges publish tiering rules in the same shape: a liquidity or size
    ranking cut into bands. Ties are broken by ticker.

    Two consumers read the map: ``behaviors.base.candidate_universe`` filters a
    behavior's tradable universe to its archetype's ``tier_preference``, and
    ``ConstraintSet.max_tier_exposure`` caps exposure to a tier (from
    ``max_tier3_exposure`` in the archetype configuration).
    """
    from ..frictions.bid_ask_spread import rank_into_bands

    return rank_into_bands(_opening_market_cap(world), _TIER_LABELS)


def _build_index_engine(
    world: SyntheticMarket, requested_securities: Optional[int], start: date,
):
    """Build a :class:`core.indices.IndexEngine` configured to the simulated
    universe. Constituents come from the world's already-selected SYN-20/25/10
    index baskets; shares from the synthetic securities. The all-share index
    starts with the securities listed on ``start`` (the first session);
    later listings join it as they list. An
    :class:`~core.indices.maintenance.IndexMaintenance` keeps all four
    indices current through the run.

    Returns ``None`` — rather than raising — when the world legitimately has no
    baskets because an era-aware universe sized by its era (``requested_securities``
    is ``None``) has fewer than ``MIN_SECURITIES_FOR_FULL_INDEX_SUITE`` names.
    A requested size of 25 or more that still yields no baskets is treated the
    same way.
    Only the pre-1954 OTC era does this (its mean listed count is 3, stylized);
    every era from 1954 lists >= 25 names. An index suite is meaningless in an
    era whose exchange had about 3 listings and no index existed, so a run there
    is valid without one. A caller who asked for too few securities outright
    still gets the ValueError — that is a misconfiguration, not a historical fact.
    """
    from ..core.indices.engine import IndexEngine

    indices = world.indices or {}
    if not indices:
        if (requested_securities is None
                or requested_securities >= MIN_SECURITIES_FOR_FULL_INDEX_SUITE):
            logger.warning(
                "compute_indices=True but the era-aware universe has only %d "
                "listings (< %d), so no index baskets were built; running "
                "without live indices (no INDEX-20 circuit breaker).",
                len(world.securities),
                MIN_SECURITIES_FOR_FULL_INDEX_SUITE,
            )
            return None
        raise ValueError(
            "compute_indices=True requires build_indices (n_securities >= 25); "
            "the synthetic world has no index baskets to seed the IndexEngine."
        )

    from ..core.indices.maintenance import IndexMaintenance

    engine = IndexEngine()
    for key, idx_obj in (("SYN-20", engine.index20),
                         ("SYN-25", engine.index25),
                         ("SYN-10", engine.index10)):
        basket = indices.get(key)
        if basket is not None:
            idx_obj.constituents = list(basket.tickers)
    listed = [
        s for s in world.securities
        if getattr(s, "listing_date", None) is None or s.listing_date <= start
    ]
    shares = {s.ticker: s.outstanding_shares for s in listed}
    ref_prices = {s.ticker: s.initial_price for s in listed}
    engine.initialize(prices=ref_prices, shares=shares)
    engine.maintenance = IndexMaintenance.for_securities(world.securities, start)
    return engine


def _news_spread_multipliers(world: SyntheticMarket, widening: float):
    """``{date: {ticker: 1 + widening * (m - 1)}}`` for every session on
    which a security's news volatility multiplier ``m`` exceeds 1.

    ``m`` comes from :func:`~synthetic.news.compute_news_impacts` on the
    world's bar dates. ``build_scenario`` generates daily-only worlds, whose
    bars sit on the axis the tape's news effects were computed on, so the
    multipliers match the tape's. Date-keyed, so warm-up bars need no shift.
    """
    if not world.news_events or not world.prices:
        return {}
    dates = [bar.date for bar in next(iter(world.prices.values()))]
    path = compute_news_impacts(world.news_events, world.securities, dates)
    out = {}
    for ticker, mults in path.vol_mult.items():
        for d, m in zip(dates, mults):
            if m > 1.0:
                out.setdefault(d, {})[ticker] = 1.0 + widening * (m - 1.0)
    return out


def _shift_mask(active_mask, warmup_bars: int):
    """Drop the leading ``warmup_bars`` entries from a per-Bar-index mask.

    ``world.active_mask`` is indexed by generated-day position, not by date,
    and the loop reads it as ``mask[i]`` against the tape index. When leading
    bars move into the tape's history-only warmup prefix the tape shifts left,
    so the mask must shift with it or every no-trade day lands on the wrong
    bar. (Date-keyed inputs — corporate actions, listings/delistings, FX, news
    — need no adjustment.)
    """
    if not active_mask or warmup_bars <= 0:
        return active_mask
    return {t: list(m)[warmup_bars:] for t, m in active_mask.items()}


def _reference_price(bars, commencement: date) -> float:
    """Reference close for budgeting a buyback: the last close on/before the
    program's commencement (or the first available close, or 1.0)."""
    ref = 0.0
    for b in bars:
        if b.date <= commencement:
            ref = b.close
        else:
            break
    if ref <= 0:
        ref = bars[0].close if bars else 1.0
    return ref


def _load_opening_portfolios(
    roster, prices_by_ticker, tickers, tier_map, fraction: float,
) -> None:
    """Give every seat an opening portfolio: ``fraction`` of its cash, spread
    evenly over the names it trades.

    Deterministic and capital-neutral:

    * names are the ones the seat trades: ``candidate_universe`` over the
      tape's tickers and the run's tier map, first ``max_stocks``. The
      portfolio is a pure function of the universe -- no RNG draw, nothing to
      desynchronize a replay;
    * shares are booked as SETTLED, because they predate the run and there is no
      trade awaiting settlement;
    * ``cost_basis`` is the opening price and cash is reduced by exactly the
      portfolio's value, so the seat's equity is unchanged. This endows a
      portfolio, never extra capital.
    """
    opening = {
        t: bars[0].close
        for t, bars in prices_by_ticker.items()
        if bars and bars[0].close > 0
    }
    if not opening:
        return
    view = SimpleNamespace(
        tickers=list(tickers), prices=opening, tier_map=dict(tier_map or {}),
    )
    for p in roster:
        covered = candidate_universe(view, p.archetype.tier_preference)[
            : p.archetype.max_stocks
        ]
        if not covered:
            continue
        budget = p.account.cash * fraction / len(covered)
        for ticker in covered:
            px = opening[ticker]
            qty = int(budget / px)
            if qty <= 0:
                continue
            p.account.holdings[ticker] = p.account.holdings.get(ticker, 0.0) + qty
            p.account.settled_holdings[ticker] = (
                p.account.settled_holdings.get(ticker, 0.0) + qty
            )
            p.account.cost_basis[ticker] = px
            p.account.cash -= qty * px


__all__ = ["Scenario", "build_scenario"]
