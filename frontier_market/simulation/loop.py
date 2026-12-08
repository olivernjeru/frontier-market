"""
Market Simulation Loop
======================

The FME's self-driving loop. Holds a price tape, a roster of participants, and
friction-aware execution, and advances day-by-day:

    settle (T+N) -> start day -> collect participant intents -> execute with
    frictions -> book fills -> mark-to-market -> close day

``run()`` advances until terminal (horizon exhausted, all participants bust, or
a terminal halt). ``fast_forward()`` advances with designated participants idle
(background-only) while *all money-affecting events still fire*. Every step is
recorded to an event log for replay.
"""

from __future__ import annotations

import bisect
import hashlib
import math
import random
from collections import Counter
from dataclasses import dataclass, field, replace as dc_replace
from datetime import date, datetime, time as dt_time, timezone
from typing import Dict, FrozenSet, List, Mapping, Optional, Sequence, Union

from .corporate_actions import actions_by_step, apply_corporate_action
from .events import EventLog, run_id_for_seed
from .market_health import (
    MarketHealth,
    MarketHealthAccumulator,
    build_market_health,
)
from .orders import PendingOrderLedger
from .tape import PriceTape
from ..core.corporate_actions import BuybackProgram, CorporateAction
from ..participants.behaviors import MarketView
from ..frictions.fees import fee_engine_factory as era_fee_engine_factory
from ..frictions.maker_taker import MAKER, TAKER
from ..frictions.registry import get_friction_registry
from ..participants.participant import Participant
from ..participants.substrate.order_intent import OrderAction, OrderIntent
from ..infrastructure.event_store import EventType
from ..core.orderbook.order import OrderSide, OrderStatus, OrderType
from ..core.orderbook.call_over import CallOverIntent, clear_call_over
from ..core.orderbook.dealer_market import DealerBook, dealer_config_for_era
from ..core.regulatory.era_profile import (
    EraProfile,
    MatchingMode,
    dividend_wht_on,
    get_era_profile,
    normal_board_limit_on,
    settlement_cycle_for_date,
)
from ..infrastructure.exact_sum import exact_sum


#: Gaussian consistency factor for the median absolute deviation,
#: ``1 / Phi^-1(0.75)``. Makes ``MAD * this`` an unbiased estimate of sigma for
#: normal data while keeping the MAD's 50 % breakdown point. See
#: :meth:`MarketSimulation._daily_volatility_for`.
_MAD_TO_SIGMA = 1.4826

#: Minimum log returns before a volatility estimate is trusted. Below this the
#: estimator returns None and the impact model uses its documented default
#: sigma, which is honest about having no information rather than reporting a
#: confident number from three observations.
_MIN_VOL_OBSERVATIONS = 8


def _median_sorted(values: Sequence[float]) -> float:
    """Median of an already-sorted sequence (caller sorts; avoids re-sorting
    the same list twice in the MAD, which needs a median of medians)."""
    n = len(values)
    mid = n // 2
    return values[mid] if n % 2 else 0.5 * (values[mid - 1] + values[mid])


def _resting_fill_price(intent, day_open: Optional[float]) -> float:
    """What a resting limit order actually pays when the tape crosses it.

    The limit -- unless the session opened beyond it, in which case the open,
    because a resting order cannot execute at a price the market never printed.

    Which way the error would run
    -----------------------------
    Filling at the limit whatever the session did would not flatter passive
    strategies -- it would understate them. Consider a buy limit at 95 on a
    day that opens at 88. The limit is crossed, so the order fills -- at the
    limit that would be **95**, seven points worse than the price available
    the moment it became marketable, and above every price printed that day.
    The sell side is pessimistic too, not symmetric: a sell limit at 105 on a
    day gapping up to 112 would book 105. Only archetypes that rest orders
    (the market makers) are affected.

    (The famous gap-related backtest bias -- claiming fills the market never
    offered -- lives in the crossing test, not the price. That test is already
    correct here: ``PendingOrderLedger.expire_and_match`` requires
    ``low <= limit`` for a buy, so an order only fills on a day the market
    genuinely reached it.)

    *Methodology:* the standard gap-fill convention in event-driven
    backtesting -- an order resting through a gap becomes marketable at the
    open, so it executes at the open rather than at its limit. The fill is
    therefore weakly better than the limit and never worse, which is the
    defining property of a limit order and is asserted by
    ``TestGapAwareRestingFills``.

    ``day_open is None`` -> the limit. ``PriceTape.opens`` is optional, and a
    hand-built tape without it fills every resting order at its limit.

    A resting fill pays no half-spread and no impact. Those model aggressing
    flow and a resting order is the passive side; that asymmetry is what lets
    a two-sided quoter earn the spread instead of paying it (simulation/README.md,
    "Resting orders", gives the market_maker seat's measured returns).
    """
    limit = intent.price
    if day_open is None or limit is None or day_open <= 0:
        return limit
    # A buy fills at the better (lower) of the two, a sell at the better
    # (higher). Written as min/max rather than a gap test so the no-gap case
    # provably returns the limit unchanged.
    return min(limit, day_open) if intent.is_buy else max(limit, day_open)


def _seed_for(master_seed: int, *parts: object) -> int:
    """SHA-256 sub-seed under the reserved ``"loop|"`` namespace."""
    key = "loop|" + "|".join(str(p) for p in (master_seed, *parts))
    return int.from_bytes(
        hashlib.sha256(key.encode("utf-8")).digest()[:8], "big"
    ) & 0x7FFF_FFFF_FFFF_FFFF


@dataclass
class ExecutionConfig:
    """Friction-aware execution parameters (tape-driven model).

    ``max_impact`` is the ceiling on a single fill's price concession, and the
    only one: ``frictions.market_impact`` returns its estimate uncapped and this
    value truncates it, optionally narrowed per liquidity tier by
    :meth:`MarketSimulation._impact_cap_for`.
    """

    half_spread_bps: float = 10.0   # fixed half-spread applied adversely
    impact_coef: float = 0.1        # impact = coef * participation_rate
    max_impact: float = 0.10        # cap on per-trade impact (fraction)


@dataclass
class EndogenousImpactConfig:
    """Opt-in endogenous price impact: participant flow moves the market.

    A per-ticker persistent offset ``o_t`` is updated at each day's close
    from that day's aggregate net signed notional across all participants
    (permanent square-root impact, decaying toward zero), and every price
    the simulation exposes becomes ``tape * (1 + o_t)``:

        delta = gamma * sign(net_flow) * sqrt(min(|net_flow| / daily_value, 1))

    documented tradeoff: with this enabled, one agent's trades change
    everyone's prices — which is the phenomenon being modeled — so the
    counterfactual background-invariance guarantee is void.
    ``replay.counterfactual`` / ``run_counterfactual_backtest`` refuse to
    run; compare paired full re-runs instead. Determinism given (seed,
    roster, tape) still holds, and offsets are snapshot/restore-safe.

    ``fx_feedback_gamma`` optionally routes net foreign-participant flow
    into a runtime FX offset (net foreign selling depreciates the FMU):
    the offset scales the ``fx_rate`` behaviors see (``fx_history`` stays
    the exogenous series — documented approximation).
    """

    gamma: float = 0.05                 # offset at 100% participation
    decay_half_life_days: float = 10.0
    max_abs_offset: float = 0.50
    max_step: float = 0.10              # per-day offset change cap
    fx_feedback_gamma: float = 0.0

    def __post_init__(self) -> None:
        if self.gamma < 0 or self.fx_feedback_gamma < 0:
            raise ValueError("impact gammas must be non-negative")
        if self.decay_half_life_days <= 0:
            raise ValueError("decay_half_life_days must be positive")
        if not 0 < self.max_abs_offset < 1:
            raise ValueError("max_abs_offset must be in (0, 1)")
        if not 0 < self.max_step <= self.max_abs_offset:
            raise ValueError("max_step must be in (0, max_abs_offset]")


class SimulationCorrupted(RuntimeError):
    """Raised when a simulation is stepped after a step already failed.

    A failed ``step()`` leaves a half-applied trading day. Continuing from it
    would silently re-run part of that day on top of itself, corrupting the
    ledgers. The simulation is therefore poisoned rather than allowed to
    continue, until a snapshot taken before that day is restored into it
    (``simulation.snapshot.restore``). See :meth:`MarketSimulation.step`.
    """


def _snapshot_for_rollback(sim: "MarketSimulation"):
    """Checkpoint for ``atomic_steps``. Imported lazily to avoid a cycle
    (``simulation.snapshot`` imports this module for its type hints)."""
    from .snapshot import snapshot

    return snapshot(sim)


def _restore_for_rollback(sim: "MarketSimulation", checkpoint) -> None:
    from .snapshot import restore

    restore(sim, checkpoint)


@dataclass
class TerminationConfig:
    """When ``run()`` stops (runs to a terminal condition)."""

    bankruptcy_equity_fraction: float = 0.05  # bust below this * initial cash
    stop_when_all_bankrupt: bool = True
    max_steps: Optional[int] = None


@dataclass
class RunResult:
    """Summary of a completed (or stopped) run."""

    steps: int
    reason: str
    final_equity: Dict[str, float]
    #: Market-viability diagnostics (see ``simulation/market_health.py``).
    #: Optional with a ``None`` default so every existing positional
    #: construction of ``RunResult`` keeps working; ``run()`` always fills it.
    #: Read ``health.market_died`` before trusting any number above it -- a run
    #: whose market stopped trading half way through still reports a plausible
    #: ``final_equity``.
    health: Optional[MarketHealth] = None


class MarketSimulation:
    """Self-driving FME market over a daily price tape.

    ``participants`` is the roster. Each participant needs its own
    ``participant_id``: the loop keys its state by id, and a roster that
    repeats one is refused with ``ValueError``.
    """

    def __init__(
        self,
        tape: PriceTape,
        participants: List[Participant],
        *,
        seed: int = 0,
        # 64, not 63: trailing_return(series, w) needs w+1 observations, and
        # the longest behavior signal is the balanced style's 63-day trend —
        # at 63 bars that signal was permanently 0.0 and hnwi never entered.
        history_window: int = 64,
        execution: Optional[ExecutionConfig] = None,
        termination: Optional[TerminationConfig] = None,
        # ``fee_engine_factory(trading_date, participant) -> engine``, called
        # once per participant per bar. ``None`` (the default) builds
        # ``frictions.fees.fee_engine_factory()``: the era-correct statutory
        # schedule with each participant's negotiated brokerage. A custom
        # factory must return an object exposing
        # ``equity_trade_cost(value, side, quantity=...) -> breakdown`` (the
        # share quantity identifies an odd lot) whose ``total`` is the fee
        # charged; never sum the line items. The participant argument matters:
        # the statutory schedule is archetype-blind, and the negotiated
        # brokerage rate lives on the participant's archetype.
        fee_engine_factory=None,
        sector_map: Optional[Mapping[str, str]] = None,
        tier_map: Optional[Mapping[str, str]] = None,
        event_log: Optional[EventLog] = None,
        record_events: bool = True,
        # Roll a failed trading day back instead of poisoning the simulation.
        # Off by default: it snapshots every account on every bar. See ``step``.
        atomic_steps: bool = False,
        slb_market: Optional[object] = None,
        corporate_actions: Optional[Sequence[CorporateAction]] = None,
        buyback_programs: Optional[Mapping[str, BuybackProgram]] = None,
        cash_interest_rates: Optional[Mapping[date, float]] = None,
        news_by_date: Optional[Mapping[date, Sequence[object]]] = None,
        fx_rates: Optional[Sequence[object]] = None,
        fx_rates_by_pair: Optional[Mapping[str, Sequence[object]]] = None,
        calendar: Optional[object] = None,
        injected_events: Optional[Sequence[Mapping[str, object]]] = None,
        enable_resting_orders: bool = False,
        order_tif_days: Optional[int] = 5,
        endogenous_impact: Union[bool, EndogenousImpactConfig] = False,
        spread_model: Optional[object] = None,
        impact_model: Optional[object] = None,
        # Opt-in maker/taker access-fee policy (frictions.maker_taker).
        # None (default) means no access fee is applied anywhere and
        # every fee is bit-identical to a run without it.
        maker_taker_policy: Optional[object] = None,
        risk_engine: Optional[object] = None,
        index_engine: Optional[object] = None,
        index_halt_on_breaker: bool = False,
        compliance: Optional[object] = None,
        era_aware: bool = False,
        delistings: Optional[Mapping[str, date]] = None,
        listings: Optional[Mapping[str, date]] = None,
        active_mask: Optional[Mapping[str, Sequence[bool]]] = None,
        max_participation: Optional[float] = None,
        passive_limit_bps: Optional[float] = None,
        # A per-run T+N override, so a settlement-cycle sweep needs no edit to
        # ``frictions.yaml``'s ``settlement.cycle_days`` (read through the
        # process-wide friction registry). Precedence, highest first: this
        # argument > the registry override >
        # the era table (under era_aware) > the account's constructed lag. None
        # (default) defers to the registry, so nothing moves unless a run asks.
        settlement_cycle_days: Optional[int] = None,
        # Per-session, per-security multipliers on the quoted half-spread an
        # aggressing fill pays: {date: {ticker: multiplier}}. Absent = 1.0.
        # ``build_scenario(news_spread_widening=...)`` derives them from the
        # news stream. None (default) leaves every spread as quoted.
        spread_multipliers: Optional[Mapping[date, Mapping[str, float]]] = None,
        # What a corporate action does to a security's open orders: "stand"
        # (default) leaves them as placed, as the trading rules FME follows
        # have it; "cancel" cancels them before the ex-date session.
        ex_date_order_policy: str = "stand",
    ) -> None:
        # One id per participant: the loop keys its seats, random streams and
        # snapshots by id, so two participants under one id would draw from one
        # stream and, after a restore, hold one account. Checked before anything
        # touches the participants.
        duplicated = [
            (pid, n)
            for pid, n in Counter(p.participant_id for p in participants).items()
            if n > 1
        ]
        if duplicated:
            raise ValueError(
                "participant ids must be unique; duplicated: "
                + ", ".join(f"{pid!r} ({n} participants)" for pid, n in duplicated)
            )
        if settlement_cycle_days is not None:
            if (isinstance(settlement_cycle_days, bool)
                    or not isinstance(settlement_cycle_days, int)
                    or settlement_cycle_days < 0):
                raise ValueError(
                    "settlement_cycle_days must be a non-negative int or None, "
                    f"got {settlement_cycle_days!r}"
                )
        self._settlement_cycle_override: Optional[int] = settlement_cycle_days
        self.tape = tape
        self.participants = participants
        self.seed = seed
        self.history_window = history_window
        # Opt-in liquidity cap on behavior order sizing: a single order may be
        # at most this fraction of the name's trailing ADV value (0.15 = 15%,
        # industry practice 10-20%). None (default) leaves sizing purely
        # capital-/governance-bound, keeping existing runs bit-identical.
        # Published on the MarketView; consumed by behaviors via
        # ``behaviors.base.liquidity_capped``.
        if max_participation is not None and max_participation <= 0:
            raise ValueError(
                f"max_participation must be > 0 or None, got {max_participation}"
            )
        self.max_participation = max_participation
        # Opt-in passive-limit policy: re-price directional orders to sit this
        # many basis points behind the tape price so they rest rather than
        # filling instantly. Published on the MarketView and consumed by
        # ``Participant._shape_order``. Pairs with ``enable_resting_orders``,
        # which without it rests nothing for the default roster, because every
        # directional behavior quotes at the tape price.
        if passive_limit_bps is not None and passive_limit_bps <= 0:
            raise ValueError(
                f"passive_limit_bps must be > 0 or None, got {passive_limit_bps}"
            )
        if passive_limit_bps is not None and enable_resting_orders is False:
            raise ValueError(
                "passive_limit_bps requires enable_resting_orders=True: without "
                "the ledger a non-marketable limit has nowhere to rest, so it "
                "would simply never trade"
            )
        self.passive_limit_bps = passive_limit_bps
        # The ledger rejects a time-in-force below one day; checking it here
        # reports the setting itself and means no order can take a hold that
        # the ledger then refuses (``_rest``).
        if order_tif_days is not None and order_tif_days < 1:
            raise ValueError(
                f"order_tif_days must be >= 1 or None, got {order_tif_days}"
            )
        # Count of fills whose modeled impact exceeded ExecutionConfig.max_impact
        # (i.e. filled larger than the market could absorb). Paired with the
        # IMPACT_CAP_SATURATED event for programmatic run diagnostics.
        self.impact_saturation_count = 0
        # Per-day memo for the realized volatility the square-root impact law
        # needs (see ``_daily_volatility_for``). Cleared each step; keyed by
        # ticker so only names that actually trade are ever computed. Scratch,
        # not state: reconstructed from the tape, so it stays out of snapshots.
        self._vol_cache_day: int = -1
        self._vol_cache: Dict[str, Optional[float]] = {}
        self._history_today: Optional[Mapping[str, Sequence[float]]] = None
        # Previous session's closing marks, carried forward, used only to set
        # each participant's start-of-day equity. Rolled at the end of every
        # step so it works whether the caller drives ``run()`` or ``step()``
        # directly (RL envs and tests do the latter, and ``_last_known_prices``
        # is only refreshed via ``prices()``, which ``step`` never calls).
        # Empty on the first bar -- there is no previous close to mark against.
        # Carried forward rather than replaced, so a name that did not print
        # today keeps its last observed mark instead of vanishing from the
        # start-of-day valuation. Part of run state: snapshotted.
        self._sod_marks: Dict[str, float] = {}
        # Market-viability instrumentation. Pure observation -- it accumulates
        # nothing the simulation reads back, so it cannot move a number. Always
        # on because the defect it exists to catch (a market that stops trading
        # while every seat is ground to zero equity by execution cost) is
        # invisible in RunResult's steps/reason/final_equity. See
        # ``simulation/market_health.py``.
        self.market_health = MarketHealthAccumulator()
        self.execution = execution or ExecutionConfig()
        self.termination = termination or TerminationConfig()
        self.fee_engine_factory = (
            fee_engine_factory if fee_engine_factory is not None
            else era_fee_engine_factory()
        )
        self.sector_map = dict(sector_map or {})
        self.tier_map = dict(tier_map or {})
        # A seed-derived run id and a simulated clock, so an identical-seed run
        # produces an identical event stream -- ids, timestamps and content
        # hashes included -- and a 1935 trade carries a 1935 timestamp. An
        # injected ``event_log`` is left exactly as the caller built it.
        self.event_log = event_log or EventLog(
            run_id=run_id_for_seed(seed), clock=self._simulated_now
        )
        self.record_events = record_events
        # Transaction boundary around a trading day. See ``step``.
        # ``_corrupted`` holds the diagnostic for a failed step and poisons any
        # further stepping; ``atomic_steps`` trades per-bar snapshot cost for
        # rollback on failure. Neither affects a run that does not raise.
        self.atomic_steps = atomic_steps
        self._corrupted: Optional[str] = None
        # Optional SLB market enabling covered short-selling. When provided it is
        # injected into every participant and driven (seed + daily accrual) here.
        self.slb_market = slb_market
        if slb_market is not None:
            for p in participants:
                p.slb_market = slb_market
        # Same injection pattern as slb_market: only touch the roster when a
        # policy is actually supplied, so a default run leaves every
        # participant's maker_taker_policy at None and every fee unchanged.
        if maker_taker_policy is not None:
            for p in participants:
                p.maker_taker_policy = maker_taker_policy
        # Optional corporate-action holder effects (dividend cash, split share
        # adjustments) applied on the same bar the tape was adjusted on. Pure
        # function of (tape, actions) — snapshot/replay-safe with no extra
        # state. Default None keeps the historical no-effect behavior.
        self._ca_by_step: Dict[int, List[CorporateAction]] = (
            actions_by_step(tape, corporate_actions) if corporate_actions else {}
        )
        # Optional share-buyback programs keyed by ticker. The issuer
        # participant (archetype ``issuer``, BuybackIssuerKit) emits the demand;
        # after each issuer buy fills the loop records it against the program
        # (treasury / public-float accounting), gated by the era's
        # ``buybacks_permitted``. The programs are the same mutable objects the
        # issuer kits hold, so record_buyback() updates both views. Buybacks have
        # no ex-date price jump: the price effect emerges from the issuer's flow
        # via the endogenous-impact overlay (like any participant's trades).
        self._buyback_programs: Dict[str, BuybackProgram] = {
            t.upper(): prog for t, prog in (buyback_programs or {}).items()
        }
        # Optional deposit interest on idle cash at the policy rate: pass
        # e.g. {r.date: r.rate for r in world.policy_rates}. Carry-forward
        # lookup (latest rate on/before the day) so the rate axis need not
        # match the tape axis exactly.
        self._cash_rates: Dict[date, float] = dict(cash_interest_rates or {})
        self._cash_rate_dates: List[date] = sorted(self._cash_rates)
        # Optional news exposure: pass news.news_events_by_date(world.news_events).
        # Behaviors see today's events plus the trailing history window.
        self._news_by_date: Dict[date, Sequence[object]] = dict(news_by_date or {})
        # Optional FX exposure: pass world.fx_rates["FMUUSD"] as the global/base
        # series. Carry-forward by date (the FX axis need not match the tape
        # axis exactly). Participants without a home currency see this series.
        fx_sorted = sorted(fx_rates or [], key=lambda s: s.date)
        self._fx_dates: List[date] = [s.date for s in fx_sorted]
        self._fx_levels: List[float] = [s.rate for s in fx_sorted]
        # Optional multi-currency FX: pass world.fx_rates (the full per-pair
        # dict) so each foreign participant sees its own home-currency series
        # (selected by account.home_currency -> "FMU<ccy>"). Carry-forward per
        # pair. When absent, every participant uses the base series above.
        self._fx_by_pair: Dict[str, tuple] = {}
        for pair, snaps in (fx_rates_by_pair or {}).items():
            ss = sorted(snaps or [], key=lambda s: s.date)
            self._fx_by_pair[pair] = (
                [s.date for s in ss], [s.rate for s in ss]
            )
        # Optional read-only EventCalendar surfaced on every MarketView
        # (behaviors can anticipate ex-dates / MPC days).
        self.calendar = calendar
        # Mid-simulation event injection (tier 2: non-tape-rewriting effects
        # only — see simulation/calendar.py). Entries drain on the first bar
        # with date >= the entry's date. Snapshot-safe: the remaining queue
        # and active ticker halts are part of snapshot()/restore().
        # Counterfactual contract: a comparison run must receive the same
        # injection list (constructor arg makes that easy for factories).
        self._injection_queue: List[Dict[str, object]] = []
        self._ticker_halts: Dict[str, int] = {}  # ticker -> last halted index
        for entry in injected_events or []:
            self.inject_event(
                entry["date"], entry["kind"],
                payload=entry.get("payload"), ticker=entry.get("ticker"),
            )
        # Resting-order ledger (opt-in): non-marketable limits rest and fill
        # when the tape's daily range crosses the limit, AT the limit price.
        # Default off = bit-identical instant-fill behavior. See orders.py.
        self.enable_resting_orders = enable_resting_orders
        self.order_tif_days = order_tif_days
        self.order_ledger: Optional[PendingOrderLedger] = (
            PendingOrderLedger() if enable_resting_orders else None
        )
        # Endogenous impact overlay (opt-in): see EndogenousImpactConfig.
        if endogenous_impact is True:
            self._impact: Optional[EndogenousImpactConfig] = EndogenousImpactConfig()
        elif isinstance(endogenous_impact, EndogenousImpactConfig):
            self._impact = endogenous_impact
        else:
            self._impact = None
        self._impact_offsets: Dict[str, float] = {}
        # Last observed mark per ticker, so a bar without a print leaves a
        # held name stale rather than valued at zero. See ``prices``. Part of
        # run state: snapshotted.
        self._last_known_prices: Dict[str, float] = {}
        self._fx_offset: float = 0.0
        # Era-aware execution frictions (opt-in): inject the frictions/
        # models — BidAskSpreadModel (tick- and tier-aware spreads) and/or
        # EnhancedMarketImpactModel (the square-root impact law) — to replace
        # ExecutionConfig's fixed half-spread / linear participation impact
        # in _execution_price. None (default) keeps the flat arithmetic
        # bit-identical; ExecutionConfig.max_impact still caps either model.
        self.spread_model = spread_model
        self.impact_model = impact_model
        # Era-aware: default the calibrated friction models ON when the caller
        # hasn't injected them, so the CONTINUOUS_LOB eras get tier-aware spreads
        # and square-root impact by default (not the flat ExecutionConfig). The
        # era spread/impact multipliers scale these in _execution_price.
        # (CALL_OVER / OTC_DEALER eras clear via their own paths, not these.)
        if era_aware:
            if self.spread_model is None:
                # Built here only when the caller passed none (build_scenario passes
                # tiers ranked by opening market cap). The tape's warmup bars, if
                # any, are history from before the run, so their average traded
                # value ranks the tiers without looking ahead; with no warmup,
                # every security is moderate.
                from ..frictions.bid_ask_spread import BidAskSpreadModel, spread_tiers
                self.spread_model = BidAskSpreadModel(
                    liquidity_tiers=spread_tiers(_warmup_traded_value(tape))
                )
            if self.impact_model is None:
                from ..frictions.market_impact import EnhancedMarketImpactModel
                self.impact_model = EnhancedMarketImpactModel()
        # Optional, driver-agnostic risk engine (frontier_market.risk.RiskEngine).
        # Duck-typed and opt-in: when None the loop runs bit-identically. When
        # present it vets intents pre-trade and assesses/mitigates each EOD.
        self.maker_taker_policy = maker_taker_policy
        self.risk_engine = risk_engine
        # Opt-in live market-index computation (core.indices.IndexEngine). When
        # None the loop runs bit-identically and computes no index. When present,
        # the engine is stepped each EOD from that day's effective closes and the
        # per-day index values are recorded in ``index_history``; if
        # ``index_halt_on_breaker`` is set, a >5% INDEX-20 day-drop (R2025 Rule
        # 9.4.1(ii)) halts the run. The caller configures the engine's constituents
        # to the simulated universe (see ``simulation.scenario.build_scenario``).
        self.index_engine = index_engine
        self.index_halt_on_breaker = bool(index_halt_on_breaker)
        # (ticker, value-dict) per day; empty unless index_engine is provided.
        self.index_history: List = []
        # Deals (booked fills) per ticker in the current session, the deals
        # measure of the index review ranking; cleared after each close and
        # carried by snapshots, so a mid-day rollback drops the failed day's
        # deals. None without an index engine.
        self._deals_today: Optional[Counter] = (
            Counter() if index_engine is not None else None
        )
        # Opt-in AML/compliance gate (era-gated). When None the loop runs
        # bit-identically. When present: pre-trade sanctions/freeze gate,
        # a blocked seat's open orders canceled at the open, and a post-trade
        # check of every booked fill (cash-transaction reports and a
        # daily-total flag). See
        # ``simulation.compliance.ComplianceMonitor``.
        self.compliance = compliance
        # Era-aware frictions (opt-in). When True, the loop resolves the active
        # EraProfile per bar and (a) scales execution spread/impact by the era's
        # friction multipliers, (b) clears with the era's matching mode: a call,
        # or before 1954 the dealer, found with probability one minus the era's
        # no-trade probability, and (c) nets cash dividends by the era's
        # withholding tax.
        # Default False keeps the loop bit-identical to the era-agnostic baseline
        # (mirrors the existing opt-in discipline of impact_model / risk_engine).
        self._era_aware = era_aware
        self._era_profile_today: Optional[EraProfile] = None
        # Optional per-ticker delisting dates (e.g. the 1954-1974 regional names
        # that delist at the regional-market break-up, 1 January 1975 — pass
        # world.delistings()).
        # On/after its delisting date a security is no longer tradable: intents
        # in it are dropped. Default empty = bit-identical.
        self._delistings: Dict[str, date] = dict(delistings or {})
        # Optional per-ticker listing (IPO) dates (pass world.listings()). Before
        # its listing date a security is not yet tradable: intents in it are
        # dropped. Default empty = bit-identical.
        self._listings: Dict[str, date] = dict(listings or {})
        # Optional per-ticker active/printed mask (pass world.active_mask). On a
        # masked (no-trade) day the security did not print: intents are dropped.
        # This generalizes listings/delistings and also honors era no-trade days.
        # Default empty = bit-identical.
        self._active_mask: Dict[str, List[bool]] = {
            t: list(m) for t, m in (active_mask or {}).items()
        }
        # Half-spread multipliers by session and security (see the parameter).
        self._spread_multipliers: Dict[date, Dict[str, float]] = {
            d: dict(m) for d, m in (spread_multipliers or {}).items()
        }
        if any(v < 0 for m in self._spread_multipliers.values() for v in m.values()):
            raise ValueError("spread_multipliers must be non-negative")
        if ex_date_order_policy not in ("stand", "cancel"):
            raise ValueError(
                "ex_date_order_policy must be 'stand' or 'cancel', "
                f"got {ex_date_order_policy!r}"
            )
        self._ex_date_order_policy = ex_date_order_policy
        # Lazily-created OTC dealer book (one inventory-aware dealer per ticker),
        # used only for OTC_DEALER eras. Inventory persists across the run.
        self._dealer_book: Optional[DealerBook] = None

        # Note: ``current_index`` is the tape day cursor (which trading day the
        # loop is on), not a market index value. Live market-index values (when
        # ``index_engine`` is provided) live in ``self.index_history``. The names
        # collide for historical reasons; do not confuse the two.
        self.current_index = 0
        self.halted = False
        # The loop's own stream, drawn by the dealer's search before 1954. Not
        # ``random.Random(seed)``: that is the stream the world's ticker
        # generator shuffles its pool with, and the dealer's draws would replay
        # it.
        self.rng = random.Random(_seed_for(seed))
        # Each participant's own stream (``MarketView.rng``), by participant
        # id; see ``_seat_rng``.
        self._seat_rngs: Dict[str, random.Random] = {}
        self._by_id = {p.participant_id: p for p in participants}

    # ------------------------------------------------------------- properties
    @property
    def at_end(self) -> bool:
        return self.current_index >= len(self.tape)

    @property
    def dealer_book(self) -> Optional[object]:
        """The OTC :class:`~core.orderbook.dealer_market.DealerBook`, or None.

        Read-only view of the pre-electronic dealer state (per-ticker
        inventory, quoted spreads). Created lazily on the first OTC_DEALER
        round, so it stays None in CONTINUOUS_LOB / CALL_OVER eras and in any
        run that never reaches an OTC bar.
        """
        return self._dealer_book

    def _seat_rng(self, participant_id: str) -> random.Random:
        """The participant's own random stream, the ``rng`` on its view.

        Seeded from the run seed and the participant id alone, so one
        participant's draws never change another's, and a participant keeps its
        stream in a counterfactual run that swaps another. Built on first use;
        a stream built later starts where one built at construction would.
        """
        rng = self._seat_rngs.get(participant_id)
        if rng is None:
            rng = random.Random(_seed_for(self.seed, "seat", participant_id))
            self._seat_rngs[participant_id] = rng
        return rng

    def prices(self) -> Dict[str, float]:
        """Marks for this bar, with the last known price carried forward.

        A ticker absent from the tape on a given bar (suspended, delisted, not
        yet listed, or simply not printed) keeps its last known price here.
        Consumers read this mapping as ``prices.get(t, 0.0)``, so without the
        carry a held name with no print would be valued at zero rather than left
        unmarked. That is not a stale mark, it is a claim that the asset became
        worthless: it would drive equity to 0, pin drawdown at -100%, let
        position and concentration limits pass that should block, and could
        gate a participant out
        of the run through ``LifecycleState.check_risk``.

        Carrying the last observed price forward is what a real marking process
        does. Names never priced at all stay absent — genuinely unknown, and
        surfaced by ``Account.unpriced_holdings`` rather than invented.
        """
        idx = min(self.current_index, len(self.tape) - 1)
        raw = self.tape.prices_at(idx)
        live = self._effective_prices(raw) if self._impact is not None else dict(raw)

        if self._last_known_prices:
            merged = dict(self._last_known_prices)
            merged.update(live)
        else:
            merged = live
        self._last_known_prices.update(live)
        return merged

    # --------------------------------------------------- endogenous impact
    def _effective_prices(self, raw: Mapping[str, float]) -> Dict[str, float]:
        if not self._impact_offsets:
            return dict(raw)
        return {
            t: px * (1.0 + self._impact_offsets.get(t, 0.0))
            for t, px in raw.items()
        }

    def _decay_offsets(self) -> None:
        cfg = self._impact
        factor = 0.5 ** (1.0 / cfg.decay_half_life_days)
        self._impact_offsets = {
            t: o * factor
            for t, o in self._impact_offsets.items()
            if abs(o * factor) > 1e-12
        }
        self._fx_offset *= factor
        if abs(self._fx_offset) <= 1e-12:
            self._fx_offset = 0.0

    def _update_offsets(
        self,
        flows: Mapping[str, float],
        foreign_net: float,
        raw_prices: Mapping[str, float],
        volumes: Mapping[str, float],
    ) -> None:
        cfg = self._impact
        for t, net in flows.items():
            if net == 0.0:
                continue
            daily_value = volumes.get(t, 0.0) * raw_prices.get(t, 0.0)
            if daily_value <= 0:
                continue
            participation = min(abs(net) / daily_value, 1.0)
            delta = cfg.gamma * math.copysign(math.sqrt(participation), net)
            delta = max(-cfg.max_step, min(cfg.max_step, delta))
            new = self._impact_offsets.get(t, 0.0) + delta
            self._impact_offsets[t] = max(
                -cfg.max_abs_offset, min(cfg.max_abs_offset, new)
            )
        if cfg.fx_feedback_gamma > 0.0 and foreign_net != 0.0:
            market_value = exact_sum(
                volumes.get(t, 0.0) * px for t, px in raw_prices.items()
            )
            if market_value > 0:
                participation = min(abs(foreign_net) / market_value, 1.0)
                # Net foreign selling (negative) depreciates the FMU.
                delta = cfg.fx_feedback_gamma * math.copysign(
                    math.sqrt(participation), -foreign_net
                )
                self._fx_offset = max(
                    -0.5, min(0.5, self._fx_offset + delta)
                )

    # --------------------------------------------------------------- FX (multi-ccy)
    def _fx_point(self, dates: List[date], levels: List[float], d: date):
        """(rate, history) for an FX series as of date ``d`` (carry-forward).

        The runtime endogenous ``_fx_offset`` (net foreign selling depreciates
        the FMU) scales the current rate of every pair — the FMU leg is shared
        across all FMU/<ccy> pairs — while ``history`` stays the exogenous
        series (the documented endogenous-overlay approximation)."""
        if not dates:
            return None, ()
        idx = bisect.bisect_right(dates, d)
        if idx <= 0:
            return None, ()
        rate = levels[idx - 1]
        if self._impact is not None and self._fx_offset != 0.0:
            rate *= 1.0 + self._fx_offset
        return rate, levels[max(0, idx - self.history_window): idx]

    def _fx_for_participant(self, p: Participant, d: date):
        """Per-participant FX point for a home-currency participant, or None to
        fall back to the shared/base series."""
        hc = getattr(p.account, "home_currency", None)
        if not hc:
            return None
        series = self._fx_by_pair.get(f"FMU{hc.upper()}")
        if series is None:
            return None
        return self._fx_point(series[0], series[1], d)

    def _settle_foreign_fx(self, prices: Mapping[str, float], d: date) -> None:
        """End-of-day FX boundary for home-currency (foreign) participants: when
        a participant flagged ``repatriating`` this bar (its behavior fled to
        home currency), convert its idle FMU cash back to home, charging the
        boundary spread and realizing currency P&L. Re-entry funding (home->FMU)
        is done inside the behavior, which has the live rate."""
        if not self._fx_by_pair:
            return
        for p in self.participants:
            acct = p.account
            if not getattr(acct, "is_foreign", False) or not acct.repatriating:
                continue
            fxp = self._fx_for_participant(p, d)
            rate = fxp[0] if fxp else None
            if rate:
                # A seat leaving the market withdraws its open buys first, so
                # their held cash leaves with the rest of its free cash.
                if self.order_ledger is not None:
                    for order in self.order_ledger.open_orders(p.participant_id):
                        if order.intent.is_buy:
                            self.cancel_order(p.participant_id, order.order_id)
                acct.repatriate(acct.cash, rate)

    # ------------------------------------------------------ open-order holds
    def _hold_amounts(self, p: Participant, intent: OrderIntent) -> tuple:
        """``(cash, shares)`` that a resting order of ``p`` holds.

        A buy holds its limit value plus its fee as a maker, priced without
        recording anything in a maker/taker policy. A sell holds the free
        settled shares it delivers: all of it for a participant that cannot
        short in this run, and as much as is free for one that can, whose
        remainder opens a short at fill.
        """
        if intent.is_buy:
            value = intent.quantity * intent.price
            return value + p.compute_fee(
                value, "buy", MAKER, record=False, quantity=intent.quantity
            ), 0.0
        if p.can_short:
            free = max(0.0, p.account.settled_holdings.get(intent.ticker.upper(), 0.0))
            return 0.0, float(min(intent.quantity, free))
        return 0.0, float(intent.quantity)

    def _rest(
        self,
        p: Participant,
        intent: OrderIntent,
        submit_index: int,
        d: Optional[date] = None,
        mode: str = "full",
    ):
        """Put what ``intent`` commits on hold and rest it on the ledger.

        Returns the order, or None when the account cannot cover the hold.
        A refusal is recorded as ``ORDER_REJECTED`` with the reason
        ``insufficient_free_cash`` (a buy) or ``insufficient_free_shares``
        (a sell). Raises ``ValueError``, holding nothing, for an intent that
        cannot rest (a market order, or no limit price).
        """
        if intent.order_type == OrderType.MARKET or intent.price is None:
            raise ValueError("only limit intents with a price can rest")
        cash, shares = self._hold_amounts(p, intent)
        if not p.account.hold(intent.ticker, cash=cash, shares=shares):
            if self.record_events:
                payload = {
                    "participant": p.participant_id,
                    "ticker": intent.ticker,
                    "side": "buy" if intent.is_buy else "sell",
                    "quantity": intent.quantity,
                    "price": intent.price,
                    "reason": (
                        "insufficient_free_cash" if intent.is_buy
                        else "insufficient_free_shares"
                    ),
                }
                if d is not None:
                    payload["date"] = d.isoformat()
                self.event_log.record(
                    EventType.ORDER_REJECTED, payload,
                    aggregate_id=p.participant_id, mode=mode,
                )
            return None
        order = self.order_ledger.submit(
            p.participant_id, intent, submit_index, self.order_tif_days,
        )
        order.held_cash, order.held_shares = cash, shares
        # A resting order reaches the market when the ledger accepts it.
        self.market_health.record_order(p.participant_id)
        return order

    def _release(self, order) -> tuple:
        """Return an order's holds to its participant's free balances.

        Returns the ``(cash, shares)`` the account actually released.
        """
        released = (0.0, 0.0)
        holder = self._by_id.get(order.participant_id)
        if holder is not None and (order.held_cash or order.held_shares):
            released = holder.account.release(
                order.intent.ticker, cash=order.held_cash, shares=order.held_shares,
            )
        order.held_cash = 0.0
        order.held_shares = 0.0
        return released

    # ------------------------------------------------------ resting orders
    def open_orders(self, participant_id: Optional[str] = None):
        """PENDING resting orders (requires ``enable_resting_orders=True``)."""
        if self.order_ledger is None:
            raise RuntimeError("resting orders are disabled on this simulation")
        return self.order_ledger.open_orders(participant_id)

    def cancel_order(
        self, participant_id: str, order_id: str, *, reason: Optional[str] = None,
    ) -> bool:
        """Cancel an open order and release its holds. False when the order
        is unknown, not open, or not owned by ``participant_id``. ``reason``,
        when given, is recorded on the ``ORDER_CANCELED`` event."""
        if self.order_ledger is None:
            raise RuntimeError("resting orders are disabled on this simulation")
        order = self.order_ledger.get(order_id)
        ok = self.order_ledger.cancel(participant_id, order_id)
        if ok:
            self._release(order)
        if ok and self.record_events:
            payload = {"participant": participant_id, "order_id": order_id}
            if reason is not None:
                payload["reason"] = reason
            self.event_log.record(
                EventType.ORDER_CANCELED, payload, aggregate_id=participant_id,
            )
        return ok

    def amend_order(
        self,
        participant_id: str,
        order_id: str,
        new_price: Optional[float] = None,
        new_quantity: Optional[int] = None,
    ) -> bool:
        """Re-price / re-size a resting order. The amended order must pass the
        participant's archetype constraints (position/sector/tier limits) at
        current prices, jointly with its other open orders, and its holds are
        swapped for the amended order's. Returns False on any rejection and
        leaves the order unchanged."""
        if self.order_ledger is None:
            raise RuntimeError("resting orders are disabled on this simulation")
        order = self.order_ledger.get(order_id)
        participant = self._by_id.get(participant_id)
        if (
            order is None
            or participant is None
            or order.participant_id != participant_id
            or order.status != OrderStatus.PENDING
        ):
            return False
        if new_price is None and new_quantity is None:
            return False
        if new_quantity is not None and new_quantity <= 0:
            return False
        if new_price is not None and new_price <= 0:
            return False
        amended = OrderIntent(
            ticker=order.intent.ticker,
            side=order.intent.side,
            quantity=(
                new_quantity if new_quantity is not None else order.intent.quantity
            ),
            price=new_price if new_price is not None else order.intent.price,
            order_type=order.intent.order_type,
        )
        check = participant.archetype.constraints.check_order(
            amended, participant.account, self.prices(),
            self.sector_map, self.tier_map,
            open_intents=[
                o.intent for o in self.order_ledger.open_orders(participant_id)
                if o.order_id != order_id
            ],
            can_short=participant.can_short,
        )
        reason = None if check.ok else "constraint_check_failed"
        if check.ok:
            # Swap the holds; put the old ones back if the new ones do not fit.
            old_cash, old_shares = self._release(order)
            cash, shares = self._hold_amounts(participant, amended)
            if participant.account.hold(amended.ticker, cash=cash, shares=shares):
                order.held_cash, order.held_shares = cash, shares
            else:
                # Re-holding what was just released fits unless free cash was
                # negative (a borrow fee or a margin call); the order then
                # holds nothing and only the fill-time check applies to it.
                if participant.account.hold(
                    amended.ticker, cash=old_cash, shares=old_shares,
                ):
                    order.held_cash, order.held_shares = old_cash, old_shares
                reason = (
                    "insufficient_free_cash" if amended.is_buy
                    else "insufficient_free_shares"
                )
        if reason is not None:
            if self.record_events:
                payload = {
                    "participant": participant_id,
                    "order_id": order_id,
                    "reason": reason,
                }
                if not check.ok:
                    payload["detail"] = getattr(check, "reason", None)
                self.event_log.record(
                    EventType.ORDER_REJECTED, payload, aggregate_id=participant_id,
                )
            return False
        ok = self.order_ledger.amend(
            participant_id, order_id, new_price=new_price, new_quantity=new_quantity,
        )
        if ok and self.record_events:
            self.event_log.record(
                EventType.ORDER_MODIFIED,
                {
                    "participant": participant_id,
                    "order_id": order_id,
                    "new_price": new_price,
                    "new_quantity": new_quantity,
                },
                aggregate_id=participant_id,
            )
        return ok

    def submit_order(self, participant_id: str, intent: OrderIntent):
        """Entry point for resting a limit order between steps, for scripts
        and external agents. The intent must pass the participant's archetype
        constraints jointly with its open orders (the same gate behaviors
        pass through ``Participant.act``), and its cash or shares go on hold;
        it then rests in the ledger, matching from the next step onward.
        ``sim.order_ledger.submit`` checks and holds nothing. Returns the
        PendingOrder, or None when the constraint check or the hold rejects
        it."""
        if self.order_ledger is None:
            raise RuntimeError("resting orders are disabled on this simulation")
        participant = self._by_id.get(participant_id)
        if participant is None:
            raise KeyError(f"participant '{participant_id}' not in roster")
        check = participant.archetype.constraints.check_order(
            intent, participant.account, self.prices(),
            self.sector_map, self.tier_map,
            open_intents=[
                o.intent for o in self.order_ledger.open_orders(participant_id)
            ],
            can_short=participant.can_short,
        )
        if not check.ok:
            if self.record_events:
                self.event_log.record(
                    EventType.ORDER_REJECTED,
                    {
                        "participant": participant_id,
                        "ticker": intent.ticker,
                        "reason": "constraint_check_failed",
                        "detail": getattr(check, "reason", None),
                    },
                    aggregate_id=participant_id,
                )
            return None
        order = self._rest(participant, intent, max(0, self.current_index - 1))
        if order is None:
            return None
        if self.record_events:
            self.event_log.record(
                EventType.ORDER_ACCEPTED,
                {
                    "participant": participant_id,
                    "order_id": order.order_id,
                    "ticker": intent.ticker,
                    "side": "buy" if intent.is_buy else "sell",
                    "quantity": intent.quantity,
                    "price": intent.price,
                    "expiry_index": order.expiry_index,
                },
                aggregate_id=participant_id,
            )
        return order

    def is_terminal(self) -> bool:
        if self.at_end or self.halted:
            return True
        if self.termination.max_steps is not None and self.current_index >= self.termination.max_steps:
            return True
        if self.termination.stop_when_all_bankrupt and self.participants:
            prices = self.prices()
            if all(
                p.equity(prices)
                < p.account.initial_cash * self.termination.bankruptcy_equity_fraction
                for p in self.participants
            ):
                return True
        return False

    # ------------------------------------------------------------ injection
    INJECTABLE_KINDS = ("cash_dividend", "trading_halt", "market_closure", "halt")

    def inject_event(
        self,
        d: date,
        kind: str,
        payload: Optional[Mapping[str, object]] = None,
        ticker: Optional[str] = None,
    ) -> None:
        """Queue a mid-simulation event, effective on the first bar with
        ``date >= d`` (the corporate-action convention).

        Supported kinds (tape prices are never rewritten — for that, branch
        via ``simulation.calendar.branch_tape_with_action``):

        - ``"cash_dividend"`` — ``ticker`` + ``payload["dividend_per_share"]``:
          credits/debits signed holdings like a scheduled dividend.
        - ``"trading_halt"`` — ``ticker`` + optional ``payload["days"]``
          (default 1): the ticker's order intents are dropped for N bars.
        - ``"market_closure"`` — the whole trading round is skipped that bar
          (settlement, interest, mark-to-market still fire, mirroring
          fast-forward semantics).
        - ``"halt"`` — terminal halt; the run stops after that bar completes.
        """
        payload = dict(payload or {})
        if kind not in self.INJECTABLE_KINDS:
            raise ValueError(
                f"kind must be one of {self.INJECTABLE_KINDS}, got {kind!r}"
            )
        if kind == "cash_dividend":
            if not ticker:
                raise ValueError("cash_dividend requires a ticker")
            if float(payload.get("dividend_per_share", 0.0)) <= 0:
                raise ValueError("cash_dividend requires dividend_per_share > 0")
        if kind == "trading_halt":
            if not ticker:
                raise ValueError("trading_halt requires a ticker")
            if int(payload.get("days", 1)) < 1:
                raise ValueError("trading_halt days must be >= 1")
        self._injection_queue.append(
            {"date": d, "kind": kind, "ticker": ticker, "payload": payload}
        )

    def _drain_injections(self, i: int, d: date, mode: str) -> bool:
        """Apply queued events due on/before ``d``. Returns True when a
        market closure suppresses this bar's trading round."""
        due = [e for e in self._injection_queue if e["date"] <= d]
        if not due:
            return False
        due.sort(key=lambda e: (e["date"], e["kind"], e["ticker"] or ""))
        self._injection_queue = [e for e in self._injection_queue if e["date"] > d]
        market_closed = False
        for entry in due:
            kind, ticker, payload = entry["kind"], entry["ticker"], entry["payload"]
            if kind == "cash_dividend":
                dps = float(payload["dividend_per_share"])
                for p in self.participants:
                    amount = p.account.apply_cash_distribution(ticker, dps)
                    if amount != 0.0 and self.record_events:
                        self.event_log.record(
                            EventType.CORPORATE_ACTION_APPLIED,
                            {
                                "participant": p.participant_id,
                                "ticker": ticker,
                                "action": "INJECTED_CASH_DIVIDEND",
                                "cash_per_share": dps,
                                "amount": amount,
                                "date": d.isoformat(),
                            },
                            aggregate_id=p.participant_id,
                            mode=mode,
                        )
            elif kind == "trading_halt":
                days = int(payload.get("days", 1))
                until = i + days - 1
                self._ticker_halts[ticker] = max(
                    self._ticker_halts.get(ticker, -1), until
                )
                if self.record_events:
                    self.event_log.record(
                        EventType.TRADING_HALTED,
                        {"ticker": ticker, "days": days, "date": d.isoformat()},
                        mode=mode,
                    )
            elif kind == "market_closure":
                market_closed = True
                if self.record_events:
                    self.event_log.record(
                        EventType.TRADING_HALTED,
                        {"scope": "market", "date": d.isoformat()},
                        mode=mode,
                    )
            elif kind == "halt":
                self.halt()
                if self.record_events:
                    self.event_log.record(
                        EventType.TRADING_HALTED,
                        {"scope": "terminal", "date": d.isoformat()},
                        mode=mode,
                    )
        return market_closed

    def _cash_rate_for(self, d: date) -> float:
        """Latest cash-interest rate on/before ``d`` (0.0 when none)."""
        if not self._cash_rate_dates:
            return 0.0
        idx = bisect.bisect_right(self._cash_rate_dates, d) - 1
        if idx < 0:
            return 0.0
        return self._cash_rates[self._cash_rate_dates[idx]]

    # ---------------------------------------------------------------- clock
    def _simulated_now(self) -> Optional[datetime]:
        """The simulated instant for the next event, or ``None`` before start.

        Stamping with ``datetime.now()`` would put today's timestamp on a 1935
        trade and make two identical-seed runs produce different
        ``content_hash`` values. The tape's current date is the only honest
        answer, normalized to midnight UTC so the stamp carries no sub-day
        precision the daily loop does not have.

        ``None`` when the cursor is past the end of the tape (the caller then
        falls back to the wall clock rather than inventing a date).
        """
        i = min(self.current_index, len(self.tape) - 1)
        if i < 0:
            return None
        return datetime.combine(
            self.tape.dates[i], dt_time.min, tzinfo=timezone.utc
        )

    # ------------------------------------------------------------- execution
    def _daily_volatility_for(self, ticker: str) -> Optional[float]:
        """This name's trailing realized daily volatility, or ``None``.

        Feeds the square-root impact law (``Y * sigma_daily * sqrt(Q/V)``, see
        ``frictions.market_impact``), which is volatility-scaled by
        construction — a thin, jumpy name must cost more to trade than a
        steady one at the same participation.

        Algorithm / data structure. A robust scale estimate — the
        median absolute deviation of log returns over the same trailing window
        the behaviors see (``history_window``, default 64 bars), rescaled by
        ``1 / Phi^-1(0.75) = 1.4826`` so it is consistent with the standard
        deviation under normality (Hampel 1974; Rousseeuw & Croux 1993,
        "Alternatives to the median absolute deviation", JASA 88:1273).

        Why not the plain standard deviation. The tape's close series carries
        unadjusted corporate-action ex-date drops — a stock split prints as a
        single large negative log return — because the generator emits raw
        prices and nothing back-adjusts them. A plain sample sigma over a 64-bar
        window turns one such print into 64 consecutive bars of inflated
        volatility, so a name would be charged more to trade purely because it
        paid a scrip dividend. The breakpoint of the MAD is 50 %, so a handful of
        ex-date prints in a window cannot move it.
        The same contamination affects ``synthetic.calibration`` and is fixed
        there at the source by back-adjustment; here the robust estimator is
        both sufficient and cheaper than reconstructing an adjusted series per
        bar.

        Results are memoized in a per-day ``dict`` keyed by ticker and the whole
        dict is dropped when the day index changes: a plain dict rather than an
        LRU because the key space is bounded by the universe size and the
        lifetime is one bar, so eviction policy is irrelevant. Computing lazily
        (on the first fill in a name) rather than eagerly for all tickers
        matters: on a typical bar only a fraction of the universe trades.

        Returns ``None`` when there is no usable history — unit tests call
        ``_execution_price`` directly with no step behind it — and the model
        then falls back to its documented default sigma.
        """
        if self._history_today is None:
            return None
        if self._vol_cache_day != self.current_index:
            self._vol_cache_day = self.current_index
            self._vol_cache = {}
        elif ticker in self._vol_cache:
            return self._vol_cache[ticker]

        series = self._history_today.get(ticker) or ()
        sigma: Optional[float] = None
        if len(series) >= _MIN_VOL_OBSERVATIONS + 1:
            rets = [
                math.log(series[k] / series[k - 1])
                for k in range(1, len(series))
                if series[k] > 0 and series[k - 1] > 0
            ]
            if len(rets) >= _MIN_VOL_OBSERVATIONS:
                rets.sort()
                med = _median_sorted(rets)
                deviations = sorted(abs(r - med) for r in rets)
                mad = _median_sorted(deviations)
                if mad > 0:
                    sigma = _MAD_TO_SIGMA * mad
        self._vol_cache[ticker] = sigma
        return sigma

    def _impact_cap_for(self, ticker: str) -> float:
        """The one ceiling on a single fill's impact, for this name.

        ``ExecutionConfig.max_impact``, narrowed by the name's liquidity tier
        when one is known. Applying the tier table here, not inside
        ``frictions.market_impact``, keeps one owner and makes the narrowing
        explicit and inspectable.

        ``tier_map`` is empty unless the run passes one
        (``build_scenario(tier_map=True)``); without it this returns
        ``max_impact`` unchanged.
        """
        cap = self.execution.max_impact
        tier = self.tier_map.get(ticker) if self.tier_map else None
        if tier is not None:
            from ..frictions.market_impact import TIER_MAX_IMPACT_CAPS

            tier_cap = TIER_MAX_IMPACT_CAPS.get(tier)
            if tier_cap is not None:
                cap = min(cap, float(tier_cap))
        return cap

    def _execution_price(
        self,
        intent,
        prices: Mapping[str, float],
        volumes: Mapping[str, float],
        participant_id: Optional[str] = None,
        d: Optional[date] = None,
        mode: Optional[str] = None,
    ) -> float:
        """Tape price adjusted adversely by half-spread + impact.

        Defaults to ExecutionConfig's fixed half-spread and linear
        participation impact; injected ``spread_model`` / ``impact_model``
        (frictions package) replace either component with the calibrated
        tick/tier-aware versions.
        """
        tape_px = prices.get(intent.ticker, intent.price or 0.0)
        if tape_px <= 0:
            return intent.price or 0.0
        daily_value = volumes.get(intent.ticker, 0.0) * tape_px
        trade_value = intent.quantity * tape_px

        if self.impact_model is not None:
            raw_impact = self.impact_model.calculate_market_impact(
                intent.ticker, trade_value, daily_value,
                volatility=self._daily_volatility_for(intent.ticker),
            )
        else:
            participation = trade_value / daily_value if daily_value > 0 else 1.0
            raw_impact = self.execution.impact_coef * participation
        cap = self._impact_cap_for(intent.ticker)
        impact = min(raw_impact, cap)

        # Cap saturation: the order is larger than the market can absorb, yet it
        # still fills in full at the capped concession. Surface it so the
        # truncation is auditable rather than silent (see the participation cap
        # in ``behaviors.base.liquidity_capped`` for the sizing-side remedy).
        #
        # Two independent triggers. The model returns its estimate uncapped and
        # this is the only cap, so ``raw_impact > cap`` means what it says.
        # Participation > 100% is kept as an independent, model-free trigger:
        # it is the economically meaningful condition (this single fill
        # consumed more than the name's entire daily traded value) and it
        # catches sizing failures that a generous cap would otherwise hide.
        participation_rate = trade_value / daily_value if daily_value > 0 else None
        if raw_impact > cap or (
            participation_rate is not None and participation_rate > 1.0
        ):
            self.impact_saturation_count += 1
            if self.record_events:
                self.event_log.record(
                    EventType.IMPACT_CAP_SATURATED,
                    {
                        "participant": participant_id,
                        "ticker": intent.ticker,
                        "side": "buy" if intent.is_buy else "sell",
                        "quantity": intent.quantity,
                        "trade_value": trade_value,
                        "daily_value": daily_value,
                        "participation": participation_rate,
                        "raw_impact": raw_impact,
                        "capped_impact": impact,
                        "impact_model_capped": self.impact_model is not None,
                        "date": d.isoformat() if d is not None else None,
                    },
                    aggregate_id=participant_id,
                    mode=mode,
                )

        if self.spread_model is not None:
            # The dated tick table (the floor's before 11 September 2006)
            # applies in era-aware runs only.
            quote = self.spread_model.calculate_spread(
                intent.ticker, tape_px, on=d if self._era_aware else None,
            )
            # Note: BidAskQuote.half_spread_pct is in percent — use the
            # fraction directly.
            half_spread = (
                quote.half_spread / quote.mid_price if quote.mid_price > 0 else 0.0
            )
        else:
            half_spread = self.execution.half_spread_bps / 10_000.0

        # Session-specific widening (for example on a security's news days).
        if self._spread_multipliers and d is not None:
            half_spread *= self._spread_multipliers.get(d, {}).get(intent.ticker, 1.0)

        # Era-aware widening: older, thinner eras have wider effective spreads and
        # larger impact. Multipliers default to 1.0 (modern) so this is a no-op
        # unless era_aware is enabled. Applied after the base impact cap so an
        # illiquid era can amplify beyond the modern cap.
        if self._era_aware and self._era_profile_today is not None:
            half_spread *= self._era_profile_today.spread_multiplier
            impact *= self._era_profile_today.impact_multiplier

        sign = 1.0 if intent.is_buy else -1.0
        return tape_px * (1.0 + sign * (impact + half_spread))

    def _count_deal(self, ticker: str) -> None:
        """Count one booked fill toward the session's deals (index reviews)."""
        if self._deals_today is not None:
            self._deals_today[ticker] += 1

    def _record_refused_fill(
        self, p, ticker, is_buy, quantity, price, d, mode,
    ) -> None:
        """Record a fill the participant refused as ``ORDER_REJECTED`` with the
        reason ``refused_at_fill`` and its ``cause`` (``Participant.on_fill``
        books a fill in full or not at all: a buy the free cash cannot pay for,
        a sell whose fee exceeds its proceeds, or a short the lending market
        cannot open)."""
        if not self.record_events:
            return
        self.event_log.record(
            EventType.ORDER_REJECTED,
            {
                "participant": p.participant_id,
                "ticker": ticker,
                "side": "buy" if is_buy else "sell",
                "quantity": quantity,
                "price": price,
                "reason": "refused_at_fill",
                "cause": getattr(p, "last_fill_refusal", None),
                "date": d.isoformat(),
            },
            aggregate_id=p.participant_id,
            mode=mode,
        )

    # --------------------------------------------------- pre-electronic clearing
    def _record_batch_fill(
        self, p, ticker, is_buy, qty, price, d, mode, booked,
        reference_price: float = 0.0,
    ):
        """Book a batch (call-over / OTC) fill and record the trade event.

        Mirrors the continuous-path post-fill bookkeeping. Appends
        ``(ticker, signed_notional, is_foreign)`` to ``booked`` when the
        account accepts the fill (so the caller can update endogenous-impact
        flows).

        ``reference_price`` is the tape price the batch cleared against; it is
        used only for market-health slippage accounting and never for pricing.
        Defaults to 0.0, which the accumulator treats as "no usable reference"
        and skips, so an un-updated caller degrades to no measurement rather
        than to a wrong one.
        """
        side = OrderSide.BUY if is_buy else OrderSide.SELL
        # No role here. This is the call-over batch fill, and a single-price
        # auction has no maker/taker distinction: everything clears at one
        # price, so there is no touch to post behind. The maker role belongs
        # on the resting-order path, which is the one a continuous-LOB era
        # runs.
        if not p.on_fill(ticker, side, qty, price, d):
            self._record_refused_fill(p, ticker, is_buy, qty, price, d, mode)
            return
        self.market_health.record_fill(p.participant_id, reference_price, price, qty)
        if self.compliance is not None:
            self.compliance.record_fill(p.participant_id, qty * price, d)
        self._count_deal(ticker)
        booked.append(
            (ticker, qty * price * (1.0 if is_buy else -1.0),
             p.archetype.name == "foreign_investor")
        )
        if self.record_events:
            self.event_log.record(
                EventType.TRADE_EXECUTED,
                {
                    "participant": p.participant_id,
                    "ticker": ticker,
                    "side": "buy" if is_buy else "sell",
                    "quantity": qty,
                    "price": price,
                    "date": d.isoformat(),
                },
                aggregate_id=p.participant_id,
                mode=mode,
            )

    def _clear_call_over_round(self, collected, prices, d, mode):
        """CALL_OVER: per ticker, cross the day's intents at one clearing price.

        Single-price maximum-volume call auction (see
        ``core/orderbook/call_over.py``). Returns the booked-fill flow list.
        """
        booked: List[tuple] = []
        by_ticker: Dict[str, list] = {}
        for p, intent in collected:
            by_ticker.setdefault(intent.ticker, []).append((p, intent))
        for ticker, items in by_ticker.items():
            ref = prices.get(ticker, 0.0)
            if ref <= 0:
                continue
            co_intents = [
                CallOverIntent(
                    key=(p, intent), is_buy=intent.is_buy,
                    quantity=intent.quantity, price=intent.price,
                )
                for p, intent in items
            ]
            # The band is the day's normal-board limit (15 % in the call-over eras).
            res = clear_call_over(co_intents, reference_price=ref,
                                  price_band=normal_board_limit_on(d))
            for fill in res.fills:
                p, intent = fill.key
                self._record_batch_fill(
                    p, ticker, intent.is_buy, fill.quantity, fill.price, d, mode,
                    booked, reference_price=ref,
                )
        return booked

    def _clear_otc_round(self, collected, prices, d, mode):
        """OTC_DEALER: negotiate each intent against the inventory-aware dealer.

        Inventory + search + bargaining (see
        ``core/orderbook/dealer_market.py``). Returns the booked-fill flow list.
        """
        if self._dealer_book is None:
            self._dealer_book = DealerBook(
                dealer_config_for_era(self._era_profile_today)
            )
        booked: List[tuple] = []
        for p, intent in collected:
            ref = prices.get(intent.ticker, 0.0)
            if ref <= 0:
                continue
            fill = self._dealer_book.negotiate(
                intent.ticker, intent.is_buy, intent.quantity, ref, self.rng,
            )
            if fill is None:  # search failure or inventory cap: no trade today
                if self.record_events:
                    self.event_log.record(
                        EventType.ORDER_REJECTED,
                        {
                            "participant": p.participant_id,
                            "ticker": intent.ticker,
                            "side": "buy" if intent.is_buy else "sell",
                            "quantity": intent.quantity,
                            "reason": "no_dealer_counterparty_otc",
                            "date": d.isoformat(),
                        },
                        aggregate_id=p.participant_id,
                        mode=mode,
                    )
                continue
            self._record_batch_fill(
                p, intent.ticker, intent.is_buy, fill.quantity, fill.price, d,
                mode, booked, reference_price=ref,
            )
        return booked

    # ------------------------------------------------------------ buybacks
    def _record_buyback_fill(
        self, p: Participant, ticker: str, quantity: int, price: float,
        d: date, mode: str,
    ) -> None:
        """Record an issuer's buyback fill against its program.

        Increments the program's treasury / annual counters (the same mutable
        BuybackProgram the issuer kit reads, so the next day's sizing sees the
        reduced remaining capacity) and emits a ``BUYBACK_EXECUTED`` event with
        the new treasury and public float (``shares_class_total - treasury``).
        Gated by the era's ``buybacks_permitted`` — a hard guard on top of the
        issuer's own window / blackout checks and the roster-level era
        eligibility. The share + cash ledger effects are already booked by
        ``Participant.on_fill``; this does only the corporate (treasury / float)
        accounting. Issuer buybacks are era-gated to CONTINUOUS_LOB eras (2021+),
        so this is reached only from the continuous-fill path.
        """
        if (
            self._era_profile_today is not None
            and not self._era_profile_today.buybacks_permitted
        ):
            return
        prog = self._buyback_programs.get(ticker.upper())
        if prog is None:
            return
        prog.record_buyback(int(quantity))
        if self.record_events:
            public_float = prog.shares_class_total - prog.treasury_shares
            self.event_log.record(
                EventType.BUYBACK_EXECUTED,
                {
                    "participant": p.participant_id,
                    "ticker": ticker.upper(),
                    "action": "SHARE_BUYBACK",
                    "quantity": int(quantity),
                    "price": price,
                    "treasury_shares": prog.treasury_shares,
                    "public_float": public_float,
                    "date": d.isoformat(),
                },
                aggregate_id=p.participant_id,
                mode=mode,
            )

    # ------------------------------------------------------------------- step
    def step(self, idle_ids: FrozenSet[str] = frozenset(), mode: str = "full") -> bool:
        """Advance one trading day. Participants in ``idle_ids`` do not trade,
        but all settlement / mark-to-market still occurs. Returns False if the
        tape is already exhausted.

        The transaction boundary
        -------------------------------------
        A trading day mutates every account, the settlement queue, the order
        ledger, the health accumulator and the price offsets, and the body
        below contains no ``try``. If it raises part-way through, the
        simulation is left with a half-applied day: some fills booked, some
        not, and the cursor not yet advanced.

        Calling ``step()`` again after a raise at a late phase would re-run the
        day on top of itself and corrupt the ledgers, conjuring cash out of
        nothing. A fault raised mid-round can happen to be idempotent and a late
        one not, and nothing distinguishes the two from outside.

        Two mechanisms, and the cheap one is the default:

        * **Poisoning (always on).** A ``step()`` that raises marks the
          simulation unusable, and any further ``step()`` raises
          :class:`SimulationCorrupted` naming the day that failed. Retrying a
          partial day is the operation that corrupts, so forbidding it removes
          the corruption at zero cost to a healthy run. Restoring a snapshot
          taken before the failed day lifts the poison.
        * **Atomic steps (opt-in,** ``MarketSimulation(atomic_steps=True)``
          **).** Snapshots before the day and rolls back on failure, leaving
          the simulation usable and where it started: every run state the
          snapshot carries is as it was, so a retried day books what an
          uninterrupted run books. Only per-day scratch that the next day sets
          before reading it keeps the failed day's values; the docstring of
          ``simulation.snapshot`` names it. Reuses ``simulation.snapshot``
          rather than a second serialization path, so the two definitions of
          "all the state" cannot drift. It is opt-in because it snapshots
          every account every bar; the default path is for runs that would
          rather fail loudly than pay that on every day.
        """
        if self._corrupted is not None:
            raise SimulationCorrupted(self._corrupted)
        if self.at_end:
            return False
        # A terminal halt stops step-driven runs too, not just ``run()``.
        #
        # ``halt()`` -- including the market-wide circuit breaker the risk
        # engine trips -- must stop ``step()`` as well as ``run()`` (which
        # consults ``is_terminal()``): driving with ``step()`` is the documented
        # agent interface, and a breaker that stops one driver and not the
        # other is not a breaker.
        if self.halted:
            return False
        if not self.atomic_steps:
            try:
                return self._step_body(idle_ids, mode)
            except BaseException as exc:
                self._corrupted = (
                    f"step() raised on day index {self.current_index} "
                    f"({self.tape.dates[min(self.current_index, len(self.tape) - 1)]}): "
                    f"{type(exc).__name__}: {exc}. The day is HALF-APPLIED and "
                    "retrying it corrupts every ledger (measured: +39,709,137 "
                    "conjured for one seat). Rebuild the simulation, restore a "
                    "snapshot, or construct it with atomic_steps=True."
                )
                raise
        checkpoint = _snapshot_for_rollback(self)
        try:
            return self._step_body(idle_ids, mode)
        except BaseException:
            _restore_for_rollback(self, checkpoint)
            raise

    def _step_body(
        self, idle_ids: FrozenSet[str] = frozenset(), mode: str = "full"
    ) -> bool:
        """One trading day. Call :meth:`step`, not this -- see its docstring
        for why a partial day must never be retried."""
        if self.at_end:
            return False

        i = self.current_index
        d = self.tape.dates[i]
        if self._era_aware:
            self._era_profile_today = get_era_profile(d)
        raw_prices = self.tape.prices_at(i)
        if self._impact is not None:
            # Yesterday's flow imprint decays, then scales today's prices.
            self._decay_offsets()
            prices = self._effective_prices(raw_prices)
        else:
            prices = raw_prices
        volumes = self.tape.volumes_at(i)

        if self.record_events:
            self.event_log.record(
                EventType.MARKET_OPENED, {"date": d.isoformat(), "index": i}, mode=mode
            )

        # Mid-simulation injected events due on this bar (experimenter
        # queue; see inject_event). May suppress the trading round.
        market_closed = self._drain_injections(i, d, mode)

        # Corporate-action holder effects on this bar (the same bar the tape
        # adjuster rescaled): dividend / sold-rights cash, split share ratios.
        for action in self._ca_by_step.get(i, ()):
            prev_close = self.tape.prices_at(i - 1).get(action.ticker, 0.0)
            for p in self.participants:
                # Era-aware dividend withholding tax: longs receive the dividend
                # net of the rate in force on the day (foreign investors at the
                # non-resident rate; ``era_profile.dividend_wht_on``). 0.0 when
                # era_aware is off, so cash distributions stay gross.
                wht = 0.0
                if self._era_profile_today is not None:
                    wht = dividend_wht_on(
                        d, non_resident=p.archetype.name == "foreign_investor"
                    )
                payload = apply_corporate_action(
                    p.account, action, prev_close, dividend_wht_rate=wht
                )
                if payload is not None and self.record_events:
                    self.event_log.record(
                        EventType.CORPORATE_ACTION_APPLIED,
                        {"participant": p.participant_id, **payload},
                        aggregate_id=p.participant_id,
                        mode=mode,
                    )

        # Open orders through a corporate action: under the "cancel" policy a
        # security's open orders are canceled before its ex-date session (their
        # holds return); by default they stand.
        if self._ex_date_order_policy == "cancel" and self.order_ledger is not None:
            going_ex = {a.ticker.upper() for a in self._ca_by_step.get(i, ())}
            for order in self.order_ledger.open_orders():
                if order.intent.ticker.upper() in going_ex:
                    self.cancel_order(
                        order.participant_id, order.order_id, reason="corporate_action",
                    )

        # Index maintenance before the session: capital changes going ex
        # today, delisted members, and a review when one is due. See
        # ``core/indices/maintenance.py``.
        if self.index_engine is not None and self.index_engine.maintenance is not None:
            self.index_engine.maintenance.before_day(
                self.index_engine, d, self._ca_by_step.get(i, ())
            )

        # Deposit interest on idle cash (policy-rate channel; opt-in).
        cash_rate = self._cash_rate_for(d)
        if cash_rate > 0.0:
            for p in self.participants:
                p.account.accrue_cash_interest(cash_rate)

        # Settle, refresh fee engine, start day. Under era_aware the settlement
        # cycle is the one in force on the day (T+14 before 1954, T+7 from 1954,
        # T+5 from 1 August 2000, T+4 from 10 November 2004, T+3 from 4 July
        # 2011; ``era_profile.SETTLEMENT_CYCLE_SCHEDULE``): set each account's lag from the date before this bar's
        # trades book (already-pending lots keep their stored settlement dates, so
        # changing the lag only affects new trades). Default (era-agnostic) keeps
        # the account's constructed lag (T+3).
        # Precedence: an explicit settlement_cycle_days override in
        # frictions/config/frictions.yaml beats the era table, which beats the account's
        # constructed lag. The override exists for settlement-cycle studies
        # (sweeping T+3/T+2/T+1/T+0); it is null by default, so the era table
        # keeps winning and nothing here moves unless a run asks for it.
        era_settle_lag = settlement_cycle_for_date(d) if self._era_aware else None
        override_lag = get_friction_registry().profile.settlement_cycle_days
        if override_lag is not None:
            era_settle_lag = int(override_lag)
        # Per-run argument beats the process-wide registry.
        if self._settlement_cycle_override is not None:
            era_settle_lag = self._settlement_cycle_override
        for p in self.participants:
            if era_settle_lag is not None:
                p.account.settlement_lag_days = era_settle_lag
            p.account.process_settlements(d)
            # (date, participant), not (date) -- see the constructor note.
            p.fee_engine = self.fee_engine_factory(d, p)
            # Start-of-day equity is marked at the previous session's close, so
            # ``max_daily_loss_pct`` measures the overnight move. Passing this
            # bar's ``prices`` would make start-of-day and end-of-day equity
            # differ only by the day's own fees and realized P&L -- a daily bar
            # has one mark per name, so no price move could ever register. See
            # LifecycleState.start_trading_day.
            p.start_trading_day(self._sod_marks or prices)

        # Risk engine: session open (resets per-day market markers).
        if self.risk_engine is not None:
            self.risk_engine.start_day(self.participants, prices)

        # Compliance: follow the AML timeline to today, then reset the day's
        # totals and daily-total flags. A seat sanctioned or frozen since its
        # orders rested cannot trade through them: its open orders are
        # canceled here, before the resting-order pass, and their holds return.
        if self.compliance is not None:
            self.compliance.start_day(d)
            if self.order_ledger is not None:
                for p in self.participants:
                    if self.compliance.blocks(p.participant_id):
                        for order in self.order_ledger.open_orders(p.participant_id):
                            self.cancel_order(
                                p.participant_id, order.order_id,
                                reason="compliance_block",
                            )

        # Replenish lendable inventory for the day's borrowing.
        if self.slb_market is not None:
            self.slb_market.seed_lenders(prices, d)

        # Resting-order pass: expire stale orders, then fill limit
        # crossings against the day's range AT the limit price (the
        # passive side pays no half-spread/impact). Fills execute even for
        # idle participants — the order is already in the market.
        step_flows: Dict[str, float] = {}
        foreign_net = 0.0
        # Era-aware pre-electronic matching: intents for CALL_OVER / OTC_DEALER
        # eras are collected here and cleared in a batch after the participant
        # loop (instead of filling continuously). Empty for CONTINUOUS_LOB eras
        # and when era_aware is off.
        collected: List[tuple] = []
        if self.order_ledger is not None and not market_closed:
            day_highs: Dict[str, float] = {}
            day_lows: Dict[str, float] = {}
            day_opens: Dict[str, float] = {}
            for t in raw_prices:
                mult = (
                    1.0 + self._impact_offsets.get(t, 0.0)
                    if self._impact is not None else 1.0
                )
                if t in self.tape.highs:
                    day_highs[t] = self.tape.highs[t][i] * mult
                if t in self.tape.lows:
                    day_lows[t] = self.tape.lows[t][i] * mult
                # Same impact adjustment as the range: the open is used to
                # price a gap fill, so it has to live on the same scale as the
                # limit it is compared against.
                if t in self.tape.opens:
                    day_opens[t] = self.tape.opens[t][i] * mult
            filled, expired = self.order_ledger.expire_and_match(
                i, prices, day_highs, day_lows,
            )
            for order in expired:
                self._release(order)
                if self.record_events:
                    self.event_log.record(
                        EventType.ORDER_EXPIRED,
                        {
                            "participant": order.participant_id,
                            "order_id": order.order_id,
                            "ticker": order.intent.ticker,
                            "date": d.isoformat(),
                        },
                        aggregate_id=order.participant_id,
                        mode=mode,
                    )
            for order in filled:
                holder = self._by_id.get(order.participant_id)
                intent = order.intent
                fill_price = _resting_fill_price(
                    intent, day_opens.get(intent.ticker)
                )
                # The fill spends what the order held, so the holds return to
                # the free balances the account books it against.
                self._release(order)
                # A resting order that fills IS the passive side of the trade,
                # so it is the maker. This is the site the maker/taker fee policy tags.
                if holder is not None and holder.on_fill(
                    intent.ticker, intent.side, intent.quantity, fill_price, d,
                    role=MAKER,
                ):
                    # A resting order pays no half-spread and no impact -- it
                    # is the passive side, and those frictions model aggressing
                    # flow. That asymmetry is what makes a two-sided quoter
                    # viable at all. A day that gapped straight through the
                    # limit fills at the open, not the limit; see
                    # ``_resting_fill_price``.
                    self.market_health.record_fill(
                        order.participant_id, prices.get(intent.ticker, 0.0),
                        fill_price, intent.quantity,
                    )
                    if self.compliance is not None:
                        self.compliance.record_fill(
                            order.participant_id,
                            intent.quantity * fill_price, d,
                        )
                    self._count_deal(intent.ticker)
                    if self._impact is not None:
                        signed = intent.quantity * fill_price * (
                            1.0 if intent.is_buy else -1.0
                        )
                        step_flows[intent.ticker] = (
                            step_flows.get(intent.ticker, 0.0) + signed
                        )
                        if holder.archetype.name == "foreign_investor":
                            foreign_net += signed
                    if self.record_events:
                        self.event_log.record(
                            EventType.TRADE_EXECUTED,
                            {
                                "participant": order.participant_id,
                                "ticker": intent.ticker,
                                "side": "buy" if intent.is_buy else "sell",
                                "quantity": intent.quantity,
                                # The price actually paid, which is the limit
                                # unless the session gapped through it;
                                # ``limit_price`` carries the limit, so an
                                # event-log consumer sees both.
                                "price": fill_price,
                                "limit_price": intent.price,
                                "date": d.isoformat(),
                                "order_id": order.order_id,
                            },
                            aggregate_id=order.participant_id,
                            mode=mode,
                        )
                else:
                    # The account refused the fill (see the ledger's module
                    # docstring for how that can happen after a hold), so the
                    # order is canceled.
                    order.status = OrderStatus.CANCELED
                    if self.record_events:
                        self.event_log.record(
                            EventType.ORDER_CANCELED,
                            {
                                "participant": order.participant_id,
                                "order_id": order.order_id,
                                "side": "buy" if intent.is_buy else "sell",
                                "reason": "refused_at_fill",
                                "cause": getattr(holder, "last_fill_refusal", None),
                                "date": d.isoformat(),
                            },
                            aggregate_id=order.participant_id,
                            mode=mode,
                        )

        # Trading round (idle participants skipped).
        history = self.tape.history_at(i, self.history_window)
        # Published for ``_daily_volatility_for``, which the square-root impact
        # law reads in ``_execution_price`` further down this same step. Sharing
        # the behaviors' window rather than taking a second tape slice keeps
        # one definition of "recent history" and costs nothing.
        self._history_today = history
        news_today: Sequence[object] = self._news_by_date.get(d, ())
        news_recent: List[object] = (
            [
                e
                for dd in self.tape.dates[max(0, i - self.history_window + 1): i + 1]
                for e in self._news_by_date.get(dd, ())
            ]
            if self._news_by_date
            else []
        )
        # Base/global FX series (participants without a home currency see this).
        fx_rate, fx_history = self._fx_point(self._fx_dates, self._fx_levels, d)
        # Shared by every participant; each gets a copy with its own stream
        # below.
        view = MarketView(
            prices=prices,
            tickers=self.tape.tickers,
            history=history,
            sector_map=self.sector_map,
            tier_map=self.tier_map,
            news_today=news_today,
            news_recent=news_recent,
            fx_rate=fx_rate,
            fx_history=fx_history,
            calendar=self.calendar,
            day_index=i,
            current_date=d,
            era_profile=self._era_profile_today,
            # Only when an override is active, so a default run's view is
            # unchanged.
            settlement_cycle_days=(
                era_settle_lag
                if override_lag is not None
                or self._settlement_cycle_override is not None
                else None
            ),
            volumes=volumes,
            volume_history=self.tape.volume_history_at(i, self.history_window),
            max_participation=self.max_participation,
            passive_limit_bps=self.passive_limit_bps,
        )
        for p in self.participants:
            if market_closed:
                break
            if p.participant_id in idle_ids:
                continue
            # Each participant's view (a cheap copy of the shared one) carries
            # its own random stream and, with resting orders on, its own open
            # orders.
            seat: Dict[str, object] = {"rng": self._seat_rng(p.participant_id)}
            if self.order_ledger is not None:
                seat["open_orders"] = tuple(
                    self.order_ledger.open_orders(p.participant_id)
                )
            p_view = dc_replace(view, **seat)
            # Multi-currency: a home-currency participant sees its own FX series
            # (selected by account.home_currency), so its behavior evaluates
            # returns/repatriation in its home currency. Others keep the base.
            fxp = self._fx_for_participant(p, d)
            if fxp is not None:
                p_view = dc_replace(p_view, fx_rate=fxp[0], fx_history=fxp[1])
                # Keep the account's last known rate current so ``equity`` can
                # translate idle home-currency cash even on bars where no
                # conversion happens. Without a live rate a repatriated seat
                # reported 0.00 FMU while holding its whole balance abroad.
                if fxp[0]:
                    p.account.last_fx_rate = fxp[0]
            acted = p.act(p_view)
            # Surface constraint denials, as the compliance and risk gates below
            # do with ORDER_REJECTED. Without them a permanent freeze-out hides --
            # check_order rejects everything at ``equity <= 0``, so a seat
            # ground to zero goes mute for the rest of the run and looks exactly
            # like one with nothing to do. The loop's bankruptcy termination
            # does not catch it either: that fires only when every seat is below
            # its threshold.
            self.market_health.record_denials(
                p.participant_id, (r for _i, r in p.last_denials)
            )
            if self.record_events:
                for _intent, _reason in p.last_denials:
                    self.event_log.record(
                        EventType.ORDER_REJECTED,
                        {
                            "participant": p.participant_id,
                            "ticker": _intent.ticker,
                            "side": "buy" if _intent.is_buy else "sell",
                            "quantity": _intent.quantity,
                            "reason": "constraint_denied",
                            "detail": _reason,
                            "date": d.isoformat(),
                        },
                        aggregate_id=p.participant_id,
                        mode=mode,
                    )
            for item in acted:
                if isinstance(item, OrderAction):
                    # Behavior-driven cancel/amend of resting orders
                    # (no-op when resting orders are disabled — the ledger
                    # would have nothing to manage).
                    if self.order_ledger is not None:
                        if item.kind == "cancel":
                            self.cancel_order(p.participant_id, item.order_id)
                        else:
                            self.amend_order(
                                p.participant_id, item.order_id,
                                new_price=item.new_price,
                                new_quantity=item.new_quantity,
                            )
                    continue
                intent = item
                if self._ticker_halts.get(intent.ticker, -1) >= i:
                    continue  # injected trading halt: intent dropped
                _dl = self._delistings.get(intent.ticker)
                if _dl is not None and d >= _dl:
                    continue  # delisted (e.g. the regional names, 1 January 1975): no trading
                _ls = self._listings.get(intent.ticker)
                if _ls is not None and d < _ls:
                    continue  # security not yet listed (mid-run IPO): no trading
                _msk = self._active_mask.get(intent.ticker)
                if _msk is not None and 0 <= i < len(_msk) and not _msk[i]:
                    continue  # no-trade day (era no_trade_probability): no trading
                # Compliance pre-trade gate (era-gated AML): a sanctioned or
                # frozen account's intent is refused (its open orders were
                # canceled at the open). No-op when compliance is off
                # or the era predates the AML regime.
                if self.compliance is not None and not self.compliance.vet(
                    p.participant_id
                ):
                    if self.record_events:
                        self.event_log.record(
                            EventType.ORDER_REJECTED,
                            {
                                "participant": p.participant_id,
                                "ticker": intent.ticker,
                                "side": "buy" if intent.is_buy else "sell",
                                "quantity": intent.quantity,
                                "reason": "compliance_block",
                                "date": d.isoformat(),
                            },
                            aggregate_id=p.participant_id,
                            mode=mode,
                        )
                    continue
                # Risk engine pre-trade gate (on top of the participant's own
                # hard ConstraintSet gate). Honors freezes; OBSERVE-policy
                # learners are never blocked here.
                #
                # There is no size-adjusting verdict: this gate runs after the hard
                # gate, on the same max_position_pct, so a downsize could never
                # trigger. See risk/actions.py.
                if self.risk_engine is not None:
                    decision = self.risk_engine.vet_intent(p, intent, prices)
                    if not decision.ok:
                        if self.record_events:
                            self.event_log.record(
                                EventType.ORDER_REJECTED,
                                {
                                    "participant": p.participant_id,
                                    "ticker": intent.ticker,
                                    "side": "buy" if intent.is_buy else "sell",
                                    "quantity": intent.quantity,
                                    "reason": decision.reason,
                                    "date": d.isoformat(),
                                },
                                aggregate_id=p.participant_id,
                                mode=mode,
                            )
                        continue
                # Non-marketable limits rest (buy below / sell above the
                # current price); marketable intents fill instantly as
                # always — the built-in behaviors quote AT the tape price,
                # so their execution is unchanged by the ledger.
                if (
                    self.order_ledger is not None
                    and intent.order_type != OrderType.MARKET
                    and intent.price is not None
                ):
                    px = prices.get(intent.ticker, 0.0)
                    if px > 0 and (
                        (intent.is_buy and intent.price < px)
                        or (not intent.is_buy and intent.price > px)
                    ):
                        order = self._rest(p, intent, i, d, mode)
                        if order is not None and self.record_events:
                            self.event_log.record(
                                EventType.ORDER_ACCEPTED,
                                {
                                    "participant": p.participant_id,
                                    "order_id": order.order_id,
                                    "ticker": intent.ticker,
                                    "side": "buy" if intent.is_buy else "sell",
                                    "quantity": intent.quantity,
                                    "price": intent.price,
                                    "expiry_index": order.expiry_index,
                                    "date": d.isoformat(),
                                },
                                aggregate_id=p.participant_id,
                                mode=mode,
                            )
                        continue
                # Era matching mode: in pre-electronic eras (CALL_OVER /
                # OTC_DEALER) the intent is collected and cleared in a batch
                # after the participant loop, not filled continuously here.
                if (
                    self._era_profile_today is not None
                    and self._era_profile_today.matching_mode
                    != MatchingMode.CONTINUOUS_LOB
                ):
                    self.market_health.record_order(p.participant_id)
                    collected.append((p, intent))
                    continue
                # A continuous-path order reaches the market here, where it is
                # priced; it fills, or the account refuses it at the fill.
                self.market_health.record_order(p.participant_id)
                exec_price = self._execution_price(
                    intent, prices, volumes, p.participant_id, d, mode
                )
                filled_now = p.on_fill(
                    intent.ticker, intent.side, intent.quantity, exec_price, d,
                    role=TAKER,
                )
                if not filled_now:
                    self._record_refused_fill(
                        p, intent.ticker, intent.is_buy, intent.quantity,
                        exec_price, d, mode,
                    )
                else:
                    self._count_deal(intent.ticker)
                    self.market_health.record_fill(
                        p.participant_id, prices.get(intent.ticker, 0.0),
                        exec_price, intent.quantity,
                    )
                    # Compliance post-trade: the AML monitor checks every booked
                    # fill, here and on the maker and batch paths.
                    if self.compliance is not None:
                        self.compliance.record_fill(
                            p.participant_id, intent.quantity * exec_price, d
                        )
                    if self._impact is not None:
                        signed = intent.quantity * exec_price * (
                            1.0 if intent.is_buy else -1.0
                        )
                        step_flows[intent.ticker] = (
                            step_flows.get(intent.ticker, 0.0) + signed
                        )
                        if p.archetype.name == "foreign_investor":
                            foreign_net += signed
                    # an issuer buy of its own ticker reduces the public
                    # float into treasury. Record it against the program (the
                    # issuer's marketable buys never rest, so this is the single
                    # accounting site). The price effect is already captured by
                    # the endogenous-impact flow above.
                    if p.archetype.name == "issuer" and intent.is_buy:
                        self._record_buyback_fill(
                            p, intent.ticker, intent.quantity, exec_price, d, mode
                        )
                    if self.record_events:
                        self.event_log.record(
                            EventType.TRADE_EXECUTED,
                            {
                                "participant": p.participant_id,
                                "ticker": intent.ticker,
                                "side": "buy" if intent.side == OrderSide.BUY else "sell",
                                "quantity": intent.quantity,
                                "price": exec_price,
                                "date": d.isoformat(),
                            },
                            aggregate_id=p.participant_id,
                            mode=mode,
                        )

        # Pre-electronic clearing: batch-clear the day's collected intents
        # (CALL_OVER single-price call auction, or OTC dealer negotiation). The
        # flow bookkeeping mirrors the continuous path so endogenous impact and
        # the foreign-flow FX channel keep working.
        if collected:
            mm = self._era_profile_today.matching_mode
            booked = (
                self._clear_call_over_round(collected, prices, d, mode)
                if mm == MatchingMode.CALL_OVER
                else self._clear_otc_round(collected, prices, d, mode)
            )
            if self._impact is not None:
                for tk, signed, is_foreign in booked:
                    step_flows[tk] = step_flows.get(tk, 0.0) + signed
                    if is_foreign:
                        foreign_net += signed

        # SLB end-of-day: borrow-fee accrual + collateral mark-to-market.
        if self.slb_market is not None:
            self.slb_market.accrue_daily(
                {p.participant_id: p.account for p in self.participants}, prices, d
            )

        # FX boundary for foreign participants who fled to home currency today.
        self._settle_foreign_fx(prices, d)

        # End-of-day mark-to-market.
        for p in self.participants:
            p.on_step(prices)

        # Roll today's closes into the start-of-day marks for the next bar.
        # ``update``, not assignment: a name that did not print today keeps its
        # last observed mark, so tomorrow's opening valuation is not silently
        # missing a held position (the same carry-forward rule ``prices()``
        # applies -- see its docstring on why a missing mark must never be
        # read as a price of zero).
        self._sod_marks.update(prices)

        # Live indices, computed before the risk assess so the risk engine sees
        # the same INDEX-20 the circuit breaker does. ``update()`` computes
        # today's level without rolling the previous close, so evaluating it
        # here and finalizing with ``end_of_day()`` below is the same pair of
        # calls in the same order -- only the risk block sits between them.
        #
        # A market-wide halt is defined on the INDEX-20 -- a geometric,
        # 20-constituent index -- so the risk engine reads that level rather
        # than ``RiskEngine._index``, an equal-weight mean of raw prices, its
        # fallback when no IndexEngine is attached. ``Index.compute`` mutates,
        # so the level cannot simply be read twice; it is computed once here.
        index_values = None
        if self.index_engine is not None:
            index_values = self.index_engine.update(prices)

        # Risk engine: end-of-day assess -> mitigate. Freezes are enacted inside
        # the engine (honored by vet_intent next bar); a market-wide breach sets
        # the engine's halt flag, which terminates the run.
        if self.risk_engine is not None:
            signals = self.risk_engine.assess(
                self.participants, prices,
                history=history, volumes=volumes, day_index=i,
                index_level=(
                    index_values.get("index20") if index_values else None
                ),
            )
            self.risk_engine.mitigate(signals, day_index=i, mode=mode)
            if self.risk_engine.state.market_halted:
                self.halt()

        # Live market indices (opt-in): finalize and roll forward on today's
        # effective closes, and record the values. A >5% INDEX-20 day-drop (R2025
        # Rule 9.4.1(ii)) optionally halts the run — the core IndexEngine's own
        # circuit-breaker rule. The risk engine's market-wide monitor reads the
        # same INDEX-20 (see the ``update()`` call above) rather than a price
        # aggregate, so the two police one series.
        if self.index_engine is not None:
            # ``update()`` already ran above -- it computes today's level
            # without rolling the previous close, so the >5% day-over-day
            # breaker is still evaluated against yesterday's close, and
            # ``end_of_day()`` finalizes and rolls forward exactly as before.
            breaker_tripped = (
                self.index_halt_on_breaker
                and self.index_engine.index20.circuit_breaker_triggered
            )
            values = self.index_engine.end_of_day(prices)
            self.index_history.append((d.isoformat(), values))
            # After the close: the session's activity feeds the next review,
            # and securities that listed today join the all-share index.
            if self.index_engine.maintenance is not None:
                self.index_engine.maintenance.after_day(
                    self.index_engine, d, prices, volumes, self._deals_today
                )
            if self._deals_today is not None:
                self._deals_today.clear()
            if breaker_tripped:
                if self.record_events:
                    self.event_log.record(
                        EventType.MARKET_CLOSED,
                        {"date": d.isoformat(), "index": i,
                         "reason": "index20_circuit_breaker"},
                        mode=mode,
                    )
                self.halt()

        # Endogenous impact: today's net flows imprint on tomorrow's prices
        # (today's marks already happened on today's effective prices).
        if self._impact is not None:
            self._update_offsets(step_flows, foreign_net, raw_prices, volumes)

        if self.record_events:
            self.event_log.record(
                EventType.MARKET_CLOSED, {"date": d.isoformat(), "index": i}, mode=mode
            )

        # Close the market-health day before advancing the cursor, so the
        # per-day trade count aligns with the bar it belongs to even if the
        # caller stops stepping here.
        self.market_health.end_day()

        self.current_index += 1
        return True

    # -------------------------------------------------------------------- run
    def run(self, max_steps: Optional[int] = None) -> RunResult:
        """Step until terminal (or ``max_steps`` reached)."""
        steps = 0
        while not self.is_terminal():
            if not self.step():
                break
            steps += 1
            if max_steps is not None and steps >= max_steps:
                break
        return RunResult(
            steps=steps,
            reason=self._termination_reason(),
            final_equity={p.participant_id: p.equity(self.prices()) for p in self.participants},
            health=build_market_health(
                self.market_health, self.participants, self.impact_saturation_count
            ),
        )

    def _termination_reason(self) -> str:
        if self.at_end:
            return "horizon_exhausted"
        if self.halted:
            return "terminal_halt"
        if self.termination.max_steps is not None and self.current_index >= self.termination.max_steps:
            return "max_steps"
        return "all_bankrupt" if self.is_terminal() else "running"

    def halt(self) -> None:
        """Trigger a terminal halt (stops ``run``)."""
        self.halted = True

    # ------------------------------------------------------------ fast-forward
    def fast_forward(
        self, n_steps: int, idle_ids: FrozenSet[str] = frozenset()
    ) -> int:
        """Advance up to ``n_steps`` days with ``idle_ids`` not trading
        (background-only), while settlement / corporate actions / MTM still
        fire. Returns the number of steps actually advanced."""
        advanced = 0
        for _ in range(n_steps):
            if self.at_end or self.is_terminal():
                break
            if self.step(idle_ids=idle_ids, mode="fast_forward"):
                advanced += 1
        return advanced

def _warmup_traded_value(tape) -> Dict[str, float]:
    """Average daily traded value (close times volume) over the tape's warmup bars.

    Empty when the tape has no warmup: then there is no pre-run history to rank.
    """
    out: Dict[str, float] = {}
    for ticker, closes in (getattr(tape, "warmup_closes", None) or {}).items():
        volumes = tape.warmup_volumes.get(ticker, [])
        pairs = [(c, v) for c, v in zip(closes, volumes) if c is not None and v is not None]
        if pairs:
            out[ticker] = exact_sum(c * v for c, v in pairs) / len(pairs)
    return out
