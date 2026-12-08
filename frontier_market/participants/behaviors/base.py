"""
Behavior Base
==============

A participant's bespoke decision logic. Each archetype has its own behavior
(momentum, value, market-neutral, ...) — they are genuinely different and not
forced through one template. They all consume the same :class:`MarketView`
and emit :class:`OrderIntent` lists, composing the shared substrate.

Behaviors are intentionally simple, deterministic-from-seed scripted flow:
they provide a plausible, distinct *background market* for a study's own
participants to trade against. Correctness (cash, settlement, limits) is enforced by the
substrate + exchange, so behaviors may size approximately.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Mapping, Optional, Protocol, Sequence

from ..substrate.account import Account
from ..substrate.order_intent import OrderIntent
from ..substrate.portfolio import Portfolio
from ...core.orderbook.order import OrderSide, OrderType
from ...infrastructure.exact_sum import exact_sum


#: Severity attributed to a scheduled event (a dated corporate action, an MPC
#: meeting day) by :meth:`MarketView.event_severity`. Below any material news
#: surprise: the market knows a dated event is coming, so it carries
#: anticipated rather than surprise information. Used by the event-risk
#: consumers (``Participant._shape_order``).
SCHEDULED_EVENT_SEVERITY = 0.25


@dataclass
class MarketView:
    """What a behavior sees when it decides.

    Attributes:
        prices: ticker -> current price.
        history: ticker -> recent close series (oldest..newest), optional.
        tickers: tradeable universe.
        rng: the acting participant's own seeded random stream, for
            stochastic behaviors. The loop gives each participant its own,
            seeded from the run seed and the participant's id, so one
            participant's draws never change another's. A view built without
            one gets an unseeded ``random.Random()``.
        sector_map / tier_map: optional metadata for universe selection.
        news_today / news_recent: synthetic NewsEvent streams (today's
            events / the trailing history window), populated when the loop
            receives ``news_by_date``; empty otherwise.
        fx_rate / fx_history: FMU/USD level and trailing series
            (oldest..newest), populated when the loop receives FX rates;
            ``None`` / empty otherwise. Rising = FMU depreciating.
        volumes / volume_history: today's share volume per ticker and the
            trailing volume series (oldest..newest), populated by the loop.
            These are what make liquidity-aware sizing possible — see
            :func:`liquidity_capped` and :meth:`MarketView.adv_value`.
        max_participation: opt-in cap on a single order's value as a fraction
            of the name's ADV value (e.g. 0.15 = 15% of ADV). ``None``
            (default) disables the cap entirely, keeping legacy runs
            bit-identical.
    """

    prices: Mapping[str, float]
    tickers: Sequence[str]
    history: Mapping[str, Sequence[float]] = field(default_factory=dict)
    rng: random.Random = field(default_factory=random.Random)
    sector_map: Mapping[str, str] = field(default_factory=dict)
    tier_map: Mapping[str, str] = field(default_factory=dict)
    news_today: Sequence[object] = ()
    news_recent: Sequence[object] = ()
    fx_rate: Optional[float] = None
    fx_history: Sequence[float] = ()
    # Read-only EventCalendar (simulation.calendar) when the loop carries
    # one — lets behaviors anticipate ex-dates / MPC days. None otherwise.
    calendar: Optional[object] = None
    # The acting participant's own resting orders (simulation.orders
    # PendingOrder items) when the loop runs with
    # enable_resting_orders=True; empty otherwise. Behaviors may manage
    # them by returning OrderAction items from decide().
    open_orders: Sequence[object] = ()
    # Current step/day index on the tape-driven loop (0 where unset, e.g. unit
    # tests). Behaviors use it for per-participant rebalance cadence.
    day_index: int = 0
    # Current calendar date on the tape-driven loop (None where unset). Set by
    # the loop from ``tape.dates[i]``. Used by date-aware behaviors (e.g. the
    # buyback issuer's program window / blackout checks).
    current_date: Optional[date] = None
    # Active EraProfile for ``current_date`` (None where unset). Set by the loop
    # from its per-day era profile so behaviors can self-gate on era
    # capabilities (e.g. the market maker withdraws when the era has no formal
    # market makers). Typed as object to keep this module import-light.
    era_profile: Optional[object] = None
    # The settlement cycle actually in force when the run overrides the era
    # table (per-run ``settlement_cycle_days`` or the frictions registry), None
    # otherwise. Without it an agent observing ``era_profile`` sees the era's
    # cycle while settling on the override. No built-in behavior reads it; it
    # is there for custom behaviors.
    settlement_cycle_days: Optional[int] = None
    # Liquidity: today's share volume and the trailing volume window, plus the
    # opt-in participation cap. Empty / None where unset (unit tests, callers
    # that build their own view), which disables liquidity-aware sizing without
    # changing behavior.
    volumes: Mapping[str, float] = field(default_factory=dict)
    volume_history: Mapping[str, Sequence[float]] = field(default_factory=dict)
    max_participation: Optional[float] = None
    #: Opt-in passive-limit offset in basis points, read by
    #: ``Participant._shape_order``. When set, a directional order is re-priced
    #: to sit this far behind the tape price (buy below / sell above), which is
    #: what makes it non-marketable and therefore rest in the pending-order
    #: ledger. ``None`` (default) leaves prices untouched.
    #:
    #: It exists because every built-in directional behavior quotes at the
    #: tape price, so without it ``enable_resting_orders=True`` would rest
    #: nothing for the default roster. Only ``market_maker`` quotes away from
    #: the mid.
    #:
    #: A policy knob rather than a per-behavior decision: where an order sits
    #: relative to the touch is an execution choice, and ``_shape_order`` is
    #: where the other three execution rules live.
    passive_limit_bps: Optional[float] = None
    #: Per-Bar memo for :meth:`event_severity`, ticker -> severity. Shared by
    #: reference across the per-participant ``dataclasses.replace`` copies the
    #: loop makes, so a name is scored at most once per bar however many seats
    #: ask. It has to be a memo rather than a recomputation: ``EventCalendar.
    #: events_on`` is a linear scan of every entry over the whole horizon
    #: (holidays + corporate actions + MPC days + news), so scoring per ticker
    #: per seat per bar would be quadratic in the run length. Scratch, not
    #: state: rebuilt with the view each bar and never snapshotted.
    _event_cache: Dict[str, float] = field(
        default_factory=dict, repr=False, compare=False
    )

    def event_severity(self, ticker: str) -> float:
        """Information-event intensity for ``ticker`` today, in ``[0, 1]``.

        What it is for. ``news_today`` / ``news_recent`` / ``calendar`` are
        published on this view, and no built-in behavior reads them directly.
        This is the one derived signal the consumers share, so "how loud is the
        news on this name" has a single definition rather than one per caller.

        Scope mapping. A ``NewsEvent`` reaches a ticker when it is
        ``scope="firm"`` on that ticker, ``scope="sector"`` on that ticker's
        sector (resolved through :attr:`sector_map`), or ``scope="macro"`` /
        ``"regulatory"``, which reach every name. The score is the worst
        (maximum) severity reaching the name, not a sum: two unrelated events
        do not make a name twice as uncertain, and a max keeps the result in
        ``[0, 1]`` without an arbitrary normalizer.

        Scheduled events contribute :data:`SCHEDULED_EVENT_SEVERITY`, below any
        material surprise, because a dated corporate action or MPC meeting is
        anticipated information: the market knows it is coming, which is
        precisely why it is less dangerous than an unscheduled surprise.
        Holidays are not information and are ignored; calendar entries of kind
        ``"news"`` are ignored too, because they mirror ``news_today``, which is
        authoritative here and carries the actual surprise magnitude.

        Returns ``0.0`` when no news and no calendar are carried — which is the
        default — so every consumer is a strict no-op on an existing run.
        """
        cached = self._event_cache.get(ticker)
        if cached is not None:
            return cached

        worst = 0.0
        for ev in self.news_today:
            scope = getattr(ev, "scope", None)
            if scope == "firm":
                if getattr(ev, "ticker", None) != ticker:
                    continue
            elif scope == "sector":
                sector = self.sector_map.get(ticker)
                if not sector or getattr(ev, "sector", None) != sector:
                    continue
            # macro / regulatory (and anything unscoped) reach every name.
            severity = getattr(ev, "severity", None)
            if severity is None:
                severity = abs(getattr(ev, "surprise", 0.0) or 0.0)
            worst = max(worst, min(1.0, abs(float(severity))))
            if worst >= 1.0:
                break

        if (
            worst < SCHEDULED_EVENT_SEVERITY
            and self.calendar is not None
            and self.current_date is not None
        ):
            try:
                entries = self.calendar.events_on(self.current_date)
            except Exception:       # duck-typed: a caller may pass any object
                entries = ()
            for entry in entries:
                kind = getattr(entry, "kind", None)
                if kind == "mpc":                       # market-wide
                    worst = SCHEDULED_EVENT_SEVERITY
                    break
                if kind == "corporate_action" and getattr(
                    entry, "ticker", None
                ) == ticker:
                    worst = SCHEDULED_EVENT_SEVERITY
                    break

        self._event_cache[ticker] = worst
        return worst

    def adv_value(self, ticker: str) -> float:
        """Average daily traded value (FMU) for ``ticker`` over the trailing
        volume window, or 0.0 when volume is unknown.

        Falls back to today's volume when no trailing window is carried, so a
        caller with only ``volumes`` still gets a usable liquidity estimate.
        """
        series = self.volume_history.get(ticker) or ()
        if series:
            avg_shares = exact_sum(series) / len(series)
        else:
            avg_shares = self.volumes.get(ticker, 0.0)
        return max(0.0, avg_shares) * max(0.0, self.prices.get(ticker, 0.0))

    def today_value(self, ticker: str) -> float:
        """Today's traded value (FMU) for ``ticker``, or 0.0 when unknown."""
        return max(0.0, self.volumes.get(ticker, 0.0)) * max(
            0.0, self.prices.get(ticker, 0.0)
        )

    def tradable_value(self, ticker: str) -> float:
        """The liquidity a participation cap should be measured against:
        ``min(trailing ADV, today's traded value)``, 0.0 when neither is known.

        Why the minimum. ``simulation.loop._execution_price`` prices the fill
        against today's volume, so sizing against the trailing ADV alone would,
        on a day whose volume collapsed relative to its own trailing average,
        let a fully compliant order consume more than the entire day's traded
        value.

        Taking the minimum makes the sizing denominator never larger than the
        pricing denominator. It is
        also the conservative reading of the same industry practice the cap
        encodes: you do not get to trade 10 % of a normal day when today is not
        a normal day. Either input alone is used when only one is known, so a
        caller carrying just ``volumes`` (unit tests) still gets a cap.
        """
        adv = self.adv_value(ticker)
        today = self.today_value(ticker)
        if adv > 0 and today > 0:
            return min(adv, today)
        return adv or today


class Behavior(Protocol):
    """Bespoke decision logic for an archetype.

    Most behaviors are stateless: they derive every decision from the
    ``account`` and ``view`` each step, so a :class:`MarketSimulation` snapshot
    captures them fully by capturing the account. A behavior that accumulates
    its own mutable decision state across steps (e.g. ``MarketMakerKit``'s
    per-name fair-value tracker) must expose that state to the snapshot, or a
    restored run silently diverges from the original. It does so with two
    optional methods, duck-typed by ``simulation.snapshot``:

    - ``snapshot_state() -> dict`` — a serializable copy of the mutable state.
    - ``restore_state(state: dict) -> None`` — reinstate it in place.

    Behaviors without these methods are skipped by the snapshot.
    """

    name: str

    def decide(
        self,
        archetype: "object",
        account: Account,
        portfolio: Portfolio,
        view: MarketView,
    ) -> List[OrderIntent]:
        """Return desired orders for this step (may be empty)."""
        ...


# --------------------------------------------------------------------- helpers

def trailing_return(series: Sequence[float], window: int) -> float:
    """Fractional return over the last ``window`` observations (0 if N/A)."""
    if series is None or len(series) <= window:
        return 0.0
    past, now = series[-window - 1], series[-1]
    return (now / past - 1.0) if past else 0.0


def approval_capped(
    target_value: float,
    archetype: "object",
    pers: "Optional[Personality]" = None,
) -> float:
    """Cap a per-order target value just under the archetype's single-order
    approval threshold (``constraints.approval_threshold_fmu``).

    Without this, a large book sizes every order over its own threshold and
    the constraint gate silently drops all of them — the participant is
    permanently inert (e.g. fund_manager at its 5B default capital against a
    500M threshold). Chunking under the threshold
    lets it deploy across names/steps; no effect when the target is already
    below the threshold or no threshold is configured.

    Pass ``pers``. Without it the headroom is a flat 0.95, and any two seats
    whose raw target exceeds the threshold clamp to the same constant, so the
    per-id size jitter — and every other difference between them — vanishes
    before it reaches the book. With a per-seat headroom the ceiling cannot
    pin them.
    """
    approval = getattr(
        getattr(archetype, "constraints", None), "approval_threshold_fmu", None
    )
    if approval is not None and approval > 0:
        headroom = pers.headroom if pers is not None else 0.95
        return min(target_value, approval * headroom)
    return target_value


def liquidity_capped(
    target_value: float,
    ticker: str,
    view: MarketView,
    pers: "Optional[Personality]" = None,
) -> float:
    """Cap a per-order target value at a fraction of the name's ADV value, then
    apply the seat's own appetite.

    The approval threshold capped by :func:`approval_capped` is a governance
    limit, not a liquidity one: at frontier-market turnover a compliance-legal
    order can still be thousands of times a name's daily traded value, and the
    tape-driven loop fills it in full (impact saturates at
    ``ExecutionConfig.max_impact``). This cap is the liquidity counterpart —
    industry practice is 10-20% of ADV.

    Opt-in: the ADV cap returns ``target_value`` unchanged unless the loop was
    constructed with ``max_participation`` and volume is known, so default runs
    are unaffected.

    Pass ``pers``. This is the last cap applied before sizing, and every cap
    upstream of it is a value two same-archetype seats share: the ADV ceiling
    is a per-ticker constant, so any seat whose target exceeds it clamps to the
    identical number and every difference between seats vanishes — the same
    failure a flat approval headroom causes one level up. Applying the
    seat's appetite here, after the ceiling rather than before it, is what
    makes heterogeneity survive to the book. The factor is <= 1.0, so the ADV
    ceiling still holds.
    """
    cap = view.max_participation
    capped = target_value
    if cap is not None and cap > 0:
        # min(trailing ADV, today's value) -- see MarketView.tradable_value for
        # why the trailing average alone let compliant orders still exceed 100%
        # of the day the fill was actually priced against.
        liquidity = view.tradable_value(ticker)
        if liquidity > 0:
            capped = min(target_value, cap * liquidity)
    if pers is not None:
        capped *= pers.appetite
    return capped


def sellable_capped(
    sellable: int,
    ticker: str,
    price: float,
    view: MarketView,
    pers: "Optional[Personality]" = None,
) -> int:
    """Throttle an exit to the day's liquidity, in shares.

    The sell-side counterpart of :func:`liquidity_capped`. Without it a seat
    leaving a position offers the whole settled holding in a single order, and
    the tape-driven loop fills it in full at a capped concession: unlimited
    liquidity on demand, the opposite of the frictional market the rest of the
    package models.

    When not to use it — two cases.

    1. **The residue would break a structural invariant.** The flattening leg
       of ``market_neutral_long_short``: a stranded long breaks the net-zero
       exposure that defines the strategy. Pinned by
       ``test_liquidity_sizing.TestExitsAreNotTrapped``.

    2. **The position occupies a scarce slot.** ``momentum`` and
       ``quantitative`` hold at most
       ``archetype.max_stocks`` names and only enter names they do not already
       hold, so a partially-exited name keeps its slot and blocks every new
       entry queued behind it. Throttling their exits to 10 % of ADV therefore
       throttles the entire strategy, not one order, and can stop a seat
       trading altogether at ``max_stocks``.

    ``matured_exits`` is safe on both counts: the exit is time-driven rather
    than signal-driven, so the residue is re-offered every subsequent bar, and
    those behaviors already scale into names they hold, so a slot held a few
    bars longer does not block them.

    Opt-in like the buy-side cap: with no ``max_participation`` on the view
    this returns ``sellable`` unchanged, so default runs are unaffected.
    """
    if sellable <= 0 or price <= 0:
        return 0
    allowed_value = liquidity_capped(sellable * price, ticker, view, pers)
    return max(0, min(sellable, int(allowed_value / price)))


def target_buy_quantity(
    account: Account,
    price: float,
    target_value: float,
    fee_rate: float,
) -> int:
    """Largest whole share count buyable for ~``target_value``, fee-buffered,
    and affordable from current cash."""
    if price <= 0 or target_value <= 0:
        return 0
    affordable = account.cash / (price * (1.0 + max(fee_rate, 0.0)))
    qty = int(min(target_value / price, affordable))
    return max(qty, 0)


def candidate_universe(view: MarketView, tier_preference: Sequence[str]) -> List[str]:
    """Tickers with a positive price, optionally filtered to preferred tiers."""
    base = [t for t in view.tickers if view.prices.get(t, 0.0) > 0]
    if tier_preference and view.tier_map:
        pref = set(tier_preference)
        filtered = [t for t in base if view.tier_map.get(t) in pref]
        if filtered:
            return filtered
    return base


def buy(ticker: str, qty: int, price: float) -> OrderIntent:
    return OrderIntent(ticker, OrderSide.BUY, qty, price=price, order_type=OrderType.LIMIT)


def sell(ticker: str, qty: int, price: float) -> OrderIntent:
    return OrderIntent(ticker, OrderSide.SELL, qty, price=price, order_type=OrderType.LIMIT)


def matured_exits(
    archetype,
    account: Account,
    view: MarketView,
    pers: "Optional[Personality]" = None,
) -> List[OrderIntent]:
    """Exit SETTLED long positions older than the archetype's holding period.

    Why this exists
    -----------------------------
    ``InvestorArchetype.avg_holding_period_days`` is declared for every
    archetype (institutional 180, hnwi 90, retail 30), and this helper is where
    it is enforced. ``value`` and ``balanced`` have no other sell path: without
    it an ``institutional`` or ``hnwi`` seat would accumulate monotonically and,
    because both also skip any ticker they already hold, go **permanently
    inert** once it holds ``max_stocks`` names.

    It also matters market-wide. A single-price call auction clears only where
    the same name has both buyers and sellers, and without these exits the
    accumulating archetypes never sell.

    The per-seat holding period is jittered by ``Personality.horizon_mult`` so
    two same-archetype seats do not exit in lockstep -- the same reason
    ``liquidity_capped`` applies appetite after the ADV ceiling. Without it,
    every seat holding a name would sell it on precisely the same bar, which is
    a worse artifact than never selling at all.

    Only settled shares are offered, matching the exchange rule the rest of the
    package enforces: unsettled stock cannot be sold.

    Exits are throttled, not blocked
    --------------------------------
    The maturity exit is sliced by :func:`liquidity_capped` like every buy
    path: a fund liquidating five times a name's ADV works the order over
    days; it does not get one print at a 3 % concession.

    This is not the same rule as the flattening carve-out in
    ``market_neutral_long_short`` (see
    ``test_liquidity_sizing.TestExitsAreNotTrapped``), which stays uncapped.
    The distinction is whether the exit is guaranteed to be re-offered. A
    matured position is still matured tomorrow, so the residue comes back to
    the book on the next bar automatically and the throttle only spreads the
    exit over time — it cannot strand anyone. A signal-driven flatten has no
    such guarantee: if the signal flips while the order is throttled, the seat
    is left holding a position it had decided to leave. Removing that carve-out
    would need a re-offer guarantee in that behavior first.

    The cap is also opt-in: with no ``max_participation`` on the view,
    ``liquidity_capped`` is the identity and the whole position is offered at
    once.
    """
    out: List[OrderIntent] = []
    today = view.current_date
    if today is None:
        # No clock (unit tests, a caller's own view): age is undefined, so
        # nothing matures, rather than guessing an age.
        return out

    base_days = float(getattr(archetype, "avg_holding_period_days", 0.0) or 0.0)
    if base_days <= 0:
        return out
    horizon = base_days * (pers.horizon_mult if pers is not None else 1.0)

    prices = view.prices
    for ticker, qty in list(account.holdings.items()):
        if qty <= 0:
            continue
        opened = account.opened_on.get(ticker)
        if opened is None or (today - opened).days < horizon:
            continue
        px = prices.get(ticker, 0.0)
        # Slice the exit to the day's liquidity. The remainder matures again
        # tomorrow, so nothing is stranded -- see the docstring.
        sellable = sellable_capped(
            int(account.settled_holdings.get(ticker, 0)), ticker, px, view, pers
        )
        if sellable > 0 and px > 0:
            out.append(sell(ticker, sellable, px))
    return out


# --------------------------------------------------------------- heterogeneity

@dataclass(frozen=True)
class Personality:
    """A participant's deterministic, per-id 'personality' — the lever that makes
    same-archetype background traders diverse rather than identical.

    Derived purely from the participant id + archetype params (no ``view.rng``
    draw), so it is stable across runs (replay-safe) and cannot perturb other
    participants (counterfactual-safe — swapping one agent leaves every other
    agent's personality unchanged).
    """

    size_mult: float        # per-name target-value multiplier in (0, 1]; never amplifies
    rebalance_every: int    # rebalance cadence in steps
    phase: int              # per-participant cadence offset
    headroom: float = 0.95  # fraction of the approval threshold this seat will use
    conviction: float = 1.0 # per-name concentration tilt around 1.0
    appetite: float = 1.0   # post-cap size factor in (0, 1]; survives every ceiling
    # Multiplier on ``avg_holding_period_days`` for this seat, so two
    # same-archetype seats do not age out of a position on the same bar. A
    # shared exit date would concentrate all supply onto one day, which is a
    # worse artifact than the no-selling it replaced. See ``matured_exits``.
    horizon_mult: float = 1.0

    def acts_today(self, day_index: int, account: "Account") -> bool:
        """Whether this participant rebalances on ``day_index``.

        A participant always acts while it is still forming its initial portfolio
        (no positions yet) and on day 0; once invested it rebalances only once per
        ``rebalance_every`` steps, offset by ``phase``. This makes participants
        diverse in how often they churn without delaying their initial entry."""
        invested = any(q > 0 for q in account.holdings.values())
        if not invested or day_index <= 0 or self.rebalance_every <= 1:
            return True
        return (day_index + self.phase) % self.rebalance_every == 0


_TOLERANCE_SCALE = {"low": 0.6, "medium": 0.8, "high": 1.0}


def _slice(digest: str, start: int, modulus: int) -> float:
    """A 0..1 draw from an independent 8-hex-digit slice of ``digest``.

    An md5 hexdigest is exactly 32 characters, so ``start`` must be one of
    0/8/16/24 -- four independent draws and no more. Asserted rather than left
    to ``int("", 16)``, which raises a ValueError far from the real mistake.
    Need a fifth draw? Derive a second digest (see ``_digest2``), do not widen
    the slice: overlapping slices are correlated, which silently weakens the
    heterogeneity these draws exist to create.
    """
    if start + 8 > len(digest):
        raise ValueError(
            f"_slice start={start} runs past the end of a {len(digest)}-char "
            f"digest; only 0/8/16/24 are valid. Use _digest2() for more draws."
        )
    return (int(digest[start:start + 8], 16) % modulus) / float(modulus - 1)


def _digest2(participant_id: str) -> str:
    """A second independent md5 digest, for draws beyond the first four.

    Salted with a fixed suffix so it is uncorrelated with the primary digest
    while staying a pure function of the participant id -- replay-safe, no RNG
    draw, no dependence on iteration order.
    """
    return hashlib.md5(f"{participant_id}:horizon".encode()).hexdigest()


def personality(account: Account, archetype: "object") -> Personality:
    """Build a participant's :class:`Personality` from its id + archetype.

    - ``risk_tolerance`` sets a base size (low < medium < high).
    - a stable per-id jitter spreads same-archetype participants apart.
    - ``avg_holding_period_days`` nudges size (longer horizon -> a touch larger,
      more concentrated).
    - ``rebalancing_frequency_days`` sets the rebalance cadence.

    ``size_mult`` is capped at 1.0 so it only ever shrinks a behavior's existing
    per-name target (preserving its position-limit headroom — no new rejections).
    """
    digest = hashlib.md5(account.participant_id.encode()).hexdigest()
    h = int(digest[:8], 16)
    tol = _TOLERANCE_SCALE.get(
        str(getattr(archetype, "risk_tolerance", "medium")).lower(), 0.8
    )
    jitter = 0.85 + 0.15 * ((h % 997) / 996.0)               # 0.85 .. 1.0
    hold = float(getattr(archetype, "avg_holding_period_days", 60) or 60)
    hold_factor = 0.9 + 0.1 * min(hold, 365.0) / 365.0       # 0.9 .. 1.0
    size_mult = min(1.0, tol * jitter * hold_factor)

    base_rebalance = max(
        1, int(round(float(getattr(archetype, "rebalancing_frequency_days", 5) or 5)))
    )
    # Cadence length varies per seat, not just its offset. Phase alone shifts
    # which days a seat acts but never how many — measured across seven
    # same-archetype pairs, phase changed the number of acting days in exactly
    # one pair, by one day. Varying the period itself is what actually
    # separates two seats' schedules.
    span = max(1, int(round(base_rebalance * 0.25)))
    rebalance_every = max(1, base_rebalance + int(round((_slice(digest, 24, 977) - 0.5) * 2 * span)))

    # Governance headroom, drawn per seat: with one shared fraction, any two
    # seats whose raw target exceeded the threshold would clamp to the same
    # constant and every other difference between them would vanish. A
    # per-seat fraction keeps a shared ceiling from pinning them together.
    headroom = 0.80 + 0.18 * _slice(digest, 8, 991)          # 0.80 .. 0.98
    conviction = 0.85 + 0.30 * _slice(digest, 16, 983)       # 0.85 .. 1.15
    # Applied after every cap, so no shared ceiling can erase it. Bounded at
    # 1.0 so it only ever shrinks a target and cannot breach a limit.
    appetite = 0.82 + 0.18 * _slice(digest, 0, 967)          # 0.82 .. 1.00
    # +/-40% around the archetype's declared holding period. Wide on purpose:
    # a narrow band would still cluster exits into a few bars, which is the
    # artifact this exists to avoid. Drawn from a second digest because the
    # primary one has only four independent 8-hex slices and all four are taken.
    horizon_mult = 0.60 + 0.80 * _slice(
        _digest2(account.participant_id), 0, 971
    )                                                        # 0.60 .. 1.40

    return Personality(
        size_mult,
        rebalance_every,
        h % rebalance_every if rebalance_every > 1 else 0,
        headroom,
        conviction,
        appetite,
        horizon_mult,
    )
