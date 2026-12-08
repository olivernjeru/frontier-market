"""
Participant
===========

A market participant: composes the shared substrate (Account, Portfolio,
ConstraintSet, lifecycle) with a bespoke Behavior selected from its
archetype's ``trading_style``. The unified model — retail, market maker,
or a strategy under study — is all the same ``Participant``; only the
behavior differs.

- ``act(view)`` asks the behavior for order intents, then drops any that
  violate the archetype's constraints (the exchange enforces them too, but
  a well-behaved participant doesn't emit illegal orders).
- ``on_fill(...)`` books a fill into the ledger, priced by the era-correct
  ``FeeEngine`` the simulation assigns to the participant each session.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace as dc_replace
from datetime import date
from typing import List, Mapping, Optional, Tuple

from ..core.orderbook.order import OrderType
from ..frictions.fees import participant_fee_engine
from .archetype import InvestorArchetype
from .behaviors import MarketView, get_behavior
from .behaviors.base import Behavior

#: Event severity at or above which an entry is refused outright rather than
#: merely sized down (:meth:`Participant._shape_order`). 0.60 on the
#: ``MarketView.event_severity`` scale, i.e. a large firm-specific surprise;
#: below it the order is scaled by ``(1 - severity)``. Chosen so a scheduled
#: event (``SCHEDULED_EVENT_SEVERITY`` = 0.25) never refuses an order — an
#: anticipated ex-date must not halt participation, it should only shrink it.
EVENT_RISK_REFUSE_ABOVE = 0.60
from .substrate.account import Account
from .substrate.constraints import CheckResult
from .substrate.lifecycle import LifecycleState
from .substrate.order_intent import OrderAction, OrderIntent
from .substrate.portfolio import Portfolio
from ..core.orderbook.order import OrderSide


@dataclass
class Participant:
    """A single FME participant."""

    participant_id: str
    archetype: InvestorArchetype
    account: Account
    behavior: Behavior
    lifecycle: LifecycleState = field(default_factory=LifecycleState)
    sector_map: Mapping[str, str] = field(default_factory=dict)
    tier_map: Mapping[str, str] = field(default_factory=dict)
    # The fee engine for the current session (frictions.FeeEngine), assigned by
    # the simulation at the start of each session and again by a restore (for
    # the last day that opened). A fee cannot be priced without one.
    fee_engine: Optional[object] = None
    # Optional SLB market (core.slb.SLBMarket); injected by the loop/env. When
    # present and the archetype permits, sells beyond settled holdings open
    # covered short positions and buys cover them.
    slb_market: Optional[object] = None
    #: Optional maker/taker access-fee policy (``frictions.maker_taker``),
    #: injected by the loop. When present, ``on_fill``'s ``role`` selects a
    #: per-fill access fee or rebate added on top of the base fee. ``None``
    #: (default) adds no access fee or rebate.
    maker_taker_policy: Optional[object] = None
    #: ``(intent, reason)`` for every intent :meth:`act` denied on the most
    #: recent bar. Replaced each call, so it never grows without bound. Exists
    #: so the loop can surface constraint denials -- see :meth:`act`. Not part
    #: of the snapshot: it is per-bar scratch, reconstructed on the next
    #: ``act``.
    last_denials: List[tuple] = field(default_factory=list, repr=False)
    #: Why the most recent :meth:`on_fill` booked nothing (None after a fill
    #: that booked). Per-bar scratch for the loop's ``refused_at_fill`` events;
    #: not snapshotted.
    last_fill_refusal: Optional[str] = field(default=None, repr=False)
    #: Number of order intents the behavior proposed on the most recent bar,
    #: before shaping and the constraint gate (``OrderAction`` cancel/amend
    #: items are not counted -- they are order management, not new demand).
    #: Per-bar scratch like :attr:`last_denials`, and not snapshotted.
    #:
    #: Without it the denial rate is not computable: a caller has the
    #: denominator only for behaviors that expose their own action, and
    #: approximating it by the numerator reports a rate of exactly 1.0 whenever
    #: a single intent is denied, flagging a seat with one refused ticket as
    #: fully blocked.
    last_proposed: int = field(default=0, repr=False)

    # ------------------------------------------------------------------ views
    @property
    def portfolio(self) -> Portfolio:
        return Portfolio(self.account, self.sector_map, self.tier_map)

    def equity(self, prices: Mapping[str, float]) -> float:
        return self.account.equity(prices)

    # ------------------------------------------------------------------- fees
    def compute_fee(
        self,
        trade_value: float,
        side: str,
        role: Optional[str] = None,
        *,
        record: bool = True,
        quantity: Optional[int] = None,
        on: Optional[date] = None,
    ) -> float:
        """Total fee for a trade, from the participant's fee engine.

        The simulation assigns the engine at the start of each session, and a
        restore assigns the one of the last day that opened (see
        ``frictions.fees.fee_engine_factory``). A participant with no engine,
        used outside a simulation, is priced by the engine that factory would
        assign for the trade date ``on``
        (``frictions.fees.participant_fee_engine``); with neither an engine
        nor a date this raises ``RuntimeError``.

        ``quantity`` is the number of shares in the fill. The fee engine uses
        it to recognize an odd lot.

        The archetype's FX conversion spread (foreign investors transacting
        through FMU/<ccy>) is added as a broker-side currency cost. It is
        skipped for accounts running full currency accounting
        (``account.is_foreign``): those charge the FX spread at the funding /
        repatriation boundary (:meth:`Account.fund_from_home` /
        :meth:`Account.repatriate`) instead, so adding it per trade would
        double-count.

        ``role`` ("maker" / "taker" / None) selects the exchange-access fee from
        an injected :attr:`maker_taker_policy`, added on top of the base fee. It
        may be negative (a net rebate), which the account books as a credit.
        With no policy attached or ``role=None`` -- both defaults -- ``access``
        is exactly 0.0 and the fee is bit-identical to the base, which is what
        keeps every frozen fingerprint unchanged.

        ``record=False`` prices a fill that has not happened: the policy
        quotes the access fee without adding it to the exchange budget. The
        loop uses it to size the cash a resting buy holds.
        """
        engine = self.fee_engine
        if engine is None:
            if on is None:
                raise RuntimeError(
                    f"{self.participant_id}: no fee engine and no trade date. "
                    "The simulation assigns each participant its fee engine at "
                    "the start of every session (MarketSimulation("
                    "fee_engine_factory=...)); outside one, pass the trade date."
                )
            engine = participant_fee_engine(on, self.archetype)
        fx_spread = (
            0.0
            if getattr(self.account, "is_foreign", False)
            else trade_value * self.archetype.currency_conversion_spread_pct
        )
        policy = self.maker_taker_policy
        if policy is None or role is None:
            access = 0.0
        elif record:
            access = policy.adjustment(trade_value, role, self.archetype)
        else:
            access = policy.quote(trade_value, role, self.archetype)
        total = engine.equity_trade_cost(trade_value, side, quantity=quantity).total
        return total + access + fx_spread

    # ------------------------------------------------------------------- decide
    def act(self, view: MarketView) -> List[object]:
        """Behavior-proposed orders, filtered to those satisfying constraints.

        The returned list may also contain :class:`OrderAction` items
        (cancel/amend of resting orders): they pass through unchecked —
        managing an existing order needs no constraint gate, and ownership
        is validated by the loop's pending-order ledger.

        Denials are recorded on :attr:`last_denials` for the caller to surface;
        an intent that fails ``check_order`` is otherwise dropped, with no
        event, return value or counter. Two things the record shows —

        * ordinary limit breaches, which the compliance and risk gates a few
          lines later in the loop report as ``ORDER_REJECTED``; and
        * **a seat frozen out permanently**. ``check_order`` rejects everything
          at ``equity <= 0``, so a participant ground to zero stops trading for
          the rest of the run while looking indistinguishable from one that
          simply had nothing to do. The loop's bankruptcy termination does not
          catch it either, firing only when every seat is below its threshold.

        Intents are shaped before they are checked -- see :meth:`_shape_order`
        for the exchange board-lot and broker minimum-ticket rules. Shaping
        happens here rather than in each behavior because this is the one choke
        point every intent passes through, so the kits and any new behavior get
        it too.

        The list is replaced (not appended to) on every call, so it reflects the
        most recent bar only and cannot grow without bound.

        Each intent is checked jointly with the participant's open orders: its
        resting orders (``view.open_orders``) and the intents already allowed
        on this bar. A sell must be covered by free settled shares unless the
        participant can short in this run (:attr:`can_short`).
        """
        proposed = self.behavior.decide(self.archetype, self.account, self.portfolio, view)
        allowed: List[object] = []
        denials: List[tuple] = []
        open_intents: List[OrderIntent] = [
            order.intent for order in getattr(view, "open_orders", ())
        ]
        self.last_proposed = sum(
            1 for item in proposed if not isinstance(item, OrderAction)
        )
        for item in proposed:
            if isinstance(item, OrderAction):
                allowed.append(item)
                continue
            shaped, reason = self._shape_order(item, view)
            if shaped is None:
                denials.append((item, reason or "unplaceable"))
                continue
            check = self.archetype.constraints.check_order(
                shaped, self.account, view.prices, self.sector_map, self.tier_map,
                open_intents=open_intents, can_short=self.can_short,
            )
            if not check.ok:
                denials.append((shaped, getattr(check, "reason", "constraint_denied")))
                continue
            why = self._borrow_refusal(shaped, allowed, view)
            if why is not None:
                denials.append((shaped, f"no borrow: {why}"))
                continue
            allowed.append(shaped)
            open_intents.append(shaped)
        self.last_denials = denials
        return allowed

    def _borrow_refusal(self, intent, allowed, view) -> Optional[str]:
        """Why the short part of a sell cannot be borrowed now, or None.

        The short part is what the sell asks beyond the free settled shares
        left after the sells already allowed on this bar. The lending market
        answers for its rules and today's supply (:meth:`SLBMarket.locate`);
        collateral is checked at fill. Buys, sells covered by free shares, and
        participants that cannot short pass (a seat that cannot short is
        refused such a sell by ``check_order``). A view without a date skips
        the check.
        """
        if intent.is_buy or not self.can_short or view.current_date is None:
            return None
        ticker = intent.ticker.upper()
        pending = sum(
            i.quantity for i in allowed
            if isinstance(i, OrderIntent) and not i.is_buy and i.ticker.upper() == ticker
        )
        free = max(0.0, self.account.settled_holdings.get(ticker, 0.0) - pending)
        short_qty = int(max(0.0, intent.quantity - free))
        if short_qty <= 0:
            return None
        ok, why = self.slb_market.locate(
            self.participant_id, ticker, short_qty, view.current_date
        )
        return None if ok else why

    def _shape_order(
        self, item: OrderIntent, view: MarketView
    ) -> Tuple[Optional[OrderIntent], Optional[str]]:
        """Apply the rules a broker's order-entry system applies.

        Returns ``(shaped_intent, None)`` or ``(None, reason)``.

        Four rules.

        1. **Board lots.** The era's ``min_board_lot`` (100 shares from 1954
           until 7 August 2025, 1 either side of that) is a hard
           exchange rule. Without this rule a large share of retail orders
           would sit below one board lot. Quantities round down to a whole lot;
           an order that rounds to nothing is refused.

        2. **Minimum economic ticket.** Below
           ``archetype.minimum_economic_trade_value`` a minimum commission
           exceeds the ad-valorem fee at the configured rates, and the
           effective cost rate rises without bound as the ticket shrinks. The
           threshold is measured against a reference rate fixed when the
           archetype is built, so a fee cut never raises it. Where the
           participation cap allows less than the threshold, the threshold
           falls to the minimum commission itself. The rule is inactive for an
           archetype without a minimum commission, which is every shipped
           archetype.

        The odd-lot liquidation carve-out. A SELL that disposes of a whole
        remaining holding is exempt from both rules whenever the era has an odd
        lots board (``EraProfile.has_odd_lots_board``), which is precisely what
        that board exists for. Without the exemption a seat left holding 37
        shares after a bonus issue could never dispose of them and the position
        would be permanently stranded -- the trapping failure that
        ``test_liquidity_sizing.TestExitsAreNotTrapped`` guards against on the
        liquidity side, in a different guise.

        3. **Event risk.** Scale an entry down by ``MarketView.
           event_severity(ticker)`` and refuse it above
           ``EVENT_RISK_REFUSE_ABOVE``. Buys only — see the inline note: a seat
           that cannot exit during bad news is worse off than one that never
           sized in. Inert unless the loop carries ``news_by_date`` or a
           ``calendar``, neither of which a default run has.

        4. **Passive limit policy.** Re-price an order to sit
           ``MarketView.passive_limit_bps`` behind the tape price, making it
           non-marketable so it rests. Opt-in and ``None`` by default. Without
           it every directional behavior quotes at the tape price, which is
           marketable by construction, so ``enable_resting_orders`` would rest
           nothing for the default roster. A full exit is exempt.

        All four rules are inert when the view carries no ``era_profile``
        (unit tests, a bare ``MarketView``), so nothing that constructs one
        directly changes behavior.
        """
        era = getattr(view, "era_profile", None)
        if era is None:
            return item, None

        price = view.prices.get(item.ticker) or item.price or 0.0
        if price <= 0:
            return item, None

        # Odd-lot liquidation: disposing of the entire remaining holding.
        if not item.is_buy and getattr(era, "has_odd_lots_board", False):
            held = int(self.account.holdings.get(item.ticker, 0) or 0)
            if held > 0 and item.quantity >= held:
                return item, None

        quantity = item.quantity

        # 3. Event-risk damper. Size down into an information
        # event on the name, and refuse an entry outright once the event is
        # severe enough. Applied before the board-lot rounding below so the
        # damped quantity is still rounded to a whole lot.
        #
        # Buys only. Throttling exits is the trapping failure
        # ``sellable_capped`` documents at length: a seat that cannot leave a
        # position during bad news is worse off than one that never sized down
        # into it. Risk management reduces exposure; it does not lock the door.
        #
        # A strict no-op when the view carries no news and no calendar -- which
        # is every run without ``build_scenario(news=...)`` or
        # ``event_calendar=True`` -- because ``event_severity`` returns 0.0.
        if item.is_buy:
            severity = view.event_severity(item.ticker)
            if severity >= EVENT_RISK_REFUSE_ABOVE:
                return None, "event_risk"
            if severity > 0.0:
                quantity = int(quantity * (1.0 - severity))
                if quantity <= 0:
                    return None, "event_risk"

        lot = int(getattr(era, "min_board_lot", 1) or 1)
        if lot > 1:
            quantity = (quantity // lot) * lot
            if quantity <= 0:
                return None, "below_board_lot"

        # The floor yields to the liquidity ceiling, down to the minimum
        # commission. In a thin name the participation cap can allow less than
        # the minimum economic ticket, and the full floor would then bar the
        # name outright, because an order at the cap is the largest the seat
        # may place. Where the cap allows less than the floor, the floor falls
        # to the minimum commission rather than to the cap: ``liquidity_capped``
        # scales by the seat's appetite, which is below 1, so an order lands
        # just under the cap. The minimum commission is the lower bound because
        # a position worth less than it cannot be sold for more than the
        # commission on the sale (``Account.apply_sell`` refuses that sale), so
        # buying one would strand it.
        #
        # The floor reads the archetype's fixed reference rate, not the live
        # fee rate, so a fee cut never refuses an order (see
        # ``InvestorArchetype.minimum_economic_trade_value``).
        floor = self.archetype.minimum_economic_trade_value
        cap = getattr(view, "max_participation", None)
        if floor > 0 and cap:
            liquidity = view.tradable_value(item.ticker)
            if 0 < cap * liquidity < floor:
                floor = self.archetype.minimum_commission_fmu
        if floor > 0 and quantity * price < floor:
            return None, "below_minimum_ticket"

        # 4. Passive limit policy, opt-in and default-off.
        #
        # Every directional behavior quotes AT the tape price, which is
        # marketable by construction, so its orders fill on arrival and never
        # rest, whatever ``enable_resting_orders`` says. Only a quote away from
        # the mid rests, as the market maker's do.
        #
        # ``view.passive_limit_bps`` re-prices an entry to sit behind the tape
        # price by that many basis points, which is what makes it rest. The
        # behavior keeps deciding what and how much; this decides only where,
        # which is exactly the split ``_shape_order`` exists for.
        #
        # ``None`` (the default) leaves the intent untouched, so this is a
        # strict no-op for every run that does not ask for it.
        # The global knob is the master switch. A per-archetype value only
        # refines a policy the run has already asked for; on its own it must
        # not turn passive quoting on, or declaring one in YAML would silently
        # move every default run and bypass the ``enable_resting_orders``
        # requirement (which is validated against the run-wide setting, not the
        # archetype's).
        run_bps = getattr(view, "passive_limit_bps", None)
        if run_bps is not None:
            # Per-archetype override. One knob alone models every seat as
            # having the same execution style, which is unrealistic: a retail
            # investor works a limit, an index tracker sends the order and
            # takes the print.
            #
            # A declared **0.0** is meaningful and distinct from ``None``: it
            # means "this archetype always takes liquidity". ``x or default``
            # would silently discard an intended zero, hence ``is not None``.
            archetype_bps = getattr(self.archetype, "passive_limit_bps", None)
            passive_bps = archetype_bps if archetype_bps is not None else run_bps

            # Only re-price an order that would otherwise aggress. The rule's
            # job is to make marketable orders passive, not to impose one
            # price on every seat.
            #
            # Without this test it would overwrite quotes that are already
            # passive: a market maker's inventory-skewed bid of 97.00 against
            # a mid of 100.00 would become 99.75 at 25 bp -- discarding the
            # entire output of ``compute_quote`` and, with it, the inventory
            # control that makes the archetype work. A behavior that already
            # quotes away from the touch knows something this rule does not.
            already_passive = (
                (item.is_buy and item.price is not None and item.price < price)
                or ((not item.is_buy) and item.price is not None and item.price > price)
            )

            # A full exit is never made passive. Same principle as the odd-lot
            # liquidation carve-out above and the buys-only event damper: a
            # policy knob may reduce or delay exposure, it may not stand
            # between a seat and the door. A partial trim is fair game -- the
            # seat is not trying to leave.
            held = int(self.account.holdings.get(item.ticker, 0) or 0)
            full_exit = (not item.is_buy) and held > 0 and quantity >= held

            if passive_bps and not already_passive and not full_exit:
                offset = float(passive_bps) / 10_000.0
                limit = price * (1.0 - offset) if item.is_buy else price * (1.0 + offset)
                if limit > 0:
                    return dc_replace(
                        item, quantity=quantity, price=limit,
                        order_type=OrderType.LIMIT,
                    ), None

        if quantity == item.quantity:
            return item, None
        return dc_replace(item, quantity=quantity), None

    # -------------------------------------------------------------------- book
    @property
    def can_short(self) -> bool:
        """Whether this participant may open covered shorts."""
        return bool(self.archetype.constraints.can_short_sell) and self.slb_market is not None

    def on_fill(
        self,
        ticker: str,
        side: OrderSide,
        quantity: int,
        price: float,
        trade_date: date,
        role: Optional[str] = None,
    ) -> bool:
        """Book a fill into the ledger.

        ``role`` ("maker" / "taker" / None) is the liquidity role, forwarded to
        :meth:`compute_fee` for the maker/taker access fee. ``None`` -- the
        default -- leaves fees bit-identical.

        BUY covers any short first (releasing collateral), then goes long. SELL
        sells settled long shares first; any remainder opens a covered short
        through the SLB market when the participant can short.

        A fill books in full or not at all. Every condition of both parts of a
        sell is checked before anything is booked; when one fails, nothing is
        booked, :attr:`last_fill_refusal` says why, and the result is False.

        Each part of a sell is charged on its own value. Whether the fill is an
        odd lot depends on the whole fill's quantity, so both parts pass it.
        """
        ticker = ticker.upper()
        self.last_fill_refusal = None
        if side == OrderSide.BUY:
            short_before = max(0.0, -self.account.holdings.get(ticker, 0.0))
            fee = self.compute_fee(
                quantity * price, "buy", role, quantity=quantity, on=trade_date
            )
            booked = self.account.apply_buy(ticker, quantity, price, fee, trade_date)
            if not booked:
                self.last_fill_refusal = "insufficient cash"
            elif short_before > 0 and self.slb_market is not None:
                covered = int(min(quantity, short_before))
                if covered > 0:
                    self.slb_market.on_cover(self.account, ticker, covered, short_before)
            return booked

        # SELL: long-sell settled shares first, then short the remainder.
        settled = int(max(0.0, self.account.settled_holdings.get(ticker, 0.0)))
        long_qty = min(quantity, settled)
        short_qty = quantity - long_qty
        notional_long = long_qty * price
        fee_long = (
            self.compute_fee(
                notional_long, "sell", role, record=False, quantity=quantity,
                on=trade_date,
            )
            if long_qty else 0.0
        )
        if long_qty and fee_long > notional_long:
            self.last_fill_refusal = "fee exceeds proceeds"
            return False
        if short_qty:
            if not self.can_short:
                self.last_fill_refusal = "cannot short without a lending market"
                return False
            fee_short = self.compute_fee(
                short_qty * price, "sell", role, record=False, quantity=quantity,
                on=trade_date,
            )
            cash_after_long = self.account.cash + (
                0.0 if self.account.lock_sale_proceeds else notional_long - fee_long
            )
            ok, why = self.slb_market.can_open_short(
                self.account, ticker, short_qty, price, fee_short, trade_date,
                long_sold=long_qty, cash=cash_after_long,
            )
            if not ok:
                self.last_fill_refusal = why
                return False

        if long_qty:
            fee_long = self.compute_fee(
                notional_long, "sell", role, quantity=quantity, on=trade_date
            )
            if not self.account.apply_sell(ticker, long_qty, price, fee_long, trade_date):
                raise RuntimeError(
                    f"{self.participant_id}: the long sale of {long_qty} {ticker} "
                    "failed after its checks passed"
                )
        if short_qty:
            fee_short = self.compute_fee(
                short_qty * price, "sell", role, quantity=quantity, on=trade_date
            )
            ok, why = self.slb_market.open_short(
                self.account, ticker, short_qty, price, fee_short, trade_date,
                can_short_sell=True,
            )
            if not ok:
                raise RuntimeError(
                    f"{self.participant_id}: the short of {short_qty} {ticker} failed "
                    f"after its checks passed ({why}); the long part was booked"
                )
        return True

    # --------------------------------------------------------------- lifecycle
    def start_trading_day(self, prices: Mapping[str, float]) -> None:
        self.lifecycle.start_trading_day(self.account, prices)

    def on_step(self, prices: Mapping[str, float]) -> None:
        self.lifecycle.update(self.account, prices)

    def risk_check(self, prices: Mapping[str, float]) -> CheckResult:
        return self.lifecycle.check_risk(self.account, prices, self.archetype.risk_limits)

    # ------------------------------------------------------------- reporting
    def statistics(self, prices: Mapping[str, float]) -> dict:
        return {
            "participant_id": self.participant_id,
            "archetype": self.archetype.name,
            "trading_style": self.archetype.trading_style,
            "cash": self.account.cash,
            "equity": self.account.equity(prices),
            "total_return": self.account.total_return(prices),
            "realized_pnl": self.account.realized_pnl,
            "unrealized_pnl": self.account.unrealized_pnl(prices),
            "cumulative_fees": self.account.cumulative_fees,
            "cumulative_interest": self.account.cumulative_interest,
            "num_positions": self.portfolio.num_positions(),
            "max_drawdown": self.lifecycle.max_drawdown,
        }


def build_participant(
    participant_id: str,
    archetype: InvestorArchetype,
    capital: Optional[float] = None,
    settlement_lag_days: int = 3,
    sector_map: Optional[Mapping[str, str]] = None,
    tier_map: Optional[Mapping[str, str]] = None,
    behavior: Optional[Behavior] = None,
    account: Optional[Account] = None,
) -> Participant:
    """Construct a Participant for an archetype with a fresh account + behavior.

    ``behavior`` overrides the archetype's default ``trading_style`` lookup —
    used by the strategy registry to run a named/parameterized behavior on an
    archetype's substrate (constraints, fees, capital) without a new archetype.

    ``account`` injects a pre-built ledger (e.g. a home-currency-funded foreign
    account from :func:`...substrate.account.build_funded_account`); when absent
    a fresh FMU account is created from ``capital``.
    """
    if account is None:
        cap = capital if capital is not None else archetype.default_capital()
        account = Account(
            participant_id=participant_id,
            initial_cash=cap,
            settlement_lag_days=settlement_lag_days,
        )
    return Participant(
        participant_id=participant_id,
        archetype=archetype,
        account=account,
        behavior=behavior if behavior is not None else get_behavior(archetype.trading_style),
        sector_map=dict(sector_map or {}),
        tier_map=dict(tier_map or {}),
    )
