"""Turnkey driver for the order-book exchange path.

``core.Simulator`` and everything under it -- the boards, the order books, the
matching engine, settlement, the market-maker registry, ``IntradaySession`` --
form the order-book path, and this module is its entry point. It stands to
``core.Simulator`` roughly as ``simulation.build_scenario`` stands to
``simulation.MarketSimulation``: assemble a configured exchange, seat agents
that actually trade, drive a session, and hand back what happened.

Kept separate from the daily loop
---------------------------------
It is separate from ``simulation.MarketSimulation`` and must stay so. The daily
loop's defining property is that, from 11 September 2006 (or with the era off),
participants do not move each other's prices, which is what makes counterfactual
replay exact. An order-book session is the opposite by construction: agents
interact, and that is the point of having one.

Both models are correct; they answer different questions. The daily loop
answers "what does this strategy earn against a fixed background". This answers
"what does the microstructure do when participants meet". ``core/intraday_session.py``
and ``simulation/README.md`` record why both are kept.

What it adds
------------
Two capabilities that cannot exist on the daily path at all:

* **Quote-presence measurement.** ``QuoteObligation`` models a formal maker's
  obligation to be on both sides for a minimum share of the session.
  Measuring it needs a clock and a book; the daily loop has neither.
* **Bilateral counterparty data.** Only a matched book produces a genuine
  (buyer, seller) pair. In continuous eras the daily loop fills against the
  tape, in ``CALL_OVER`` eras a single-price auction has no pairing at all, and
  in ``OTC_DEALER`` eras the counterparty is always the dealer. Compliance
  ring-detection therefore has exactly one honest source, and it is this one.

Determinism
-----------
A session is a pure function of ``(seed, date, securities, roster, tick_minutes)``.
Agents are seeded from ``seed`` plus their own id, act in registration order
(guaranteed by ``IntradaySession``), and order ids, trade ids and every
timestamp are derived rather than random or wall-clock. ``test_exchange_session.py``
asserts that two runs agree byte-for-byte.

Algorithm and data structures
-----------------------------
The driver is a tick loop, not a solver. ``IntradaySession`` advances the clock
by ``tick_minutes``, and on each tick every agent is offered the simulator and
the active phase. Agents hold their own state (inventory, resting quote ids)
and submit through the simulator, so no order abstraction is duplicated here.
Cost is O(ticks x agents), and the per-agent work is O(1) -- a maker cancels at
most two orders and posts at most two, a taker submits at most one. A trading
day at the default 1-minute cadence is ~390 ticks.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .agents.formal import FormalMarketMaker
from .agents.presence_harness import PresenceHarness
from .intraday_session import IntradaySession, IntradaySessionResult
from .market_making.quote_core import QuoteParams, compute_quote, update_fair_value
from .boards import BoardType
from .orderbook.order import OrderSide, OrderType
from .regulatory import MatchingMode, RegulatoryEngine
from .regulatory.trading_sessions import OrderValidity, TradingSession
from .simulator import Simulator
from ..infrastructure.exact_sum import exact_sum

#: Quoting settings for the session maker: the values the daily loop's
#: market-maker kit is calibrated to (coef 1.5 / cap 0.10), reused so the two
#: paths share one notion of a reasonable spread. Below roughly a 2 %
#: round trip the maker loses money.
DEFAULT_QUOTE_PARAMS = QuoteParams(
    inventory_skew_coef=0.0001,
    spread_vol_coef=1.5,
    max_inventory=50_000.0,
)
DEFAULT_MAX_SPREAD_PCT = 0.10

#: Fraction of ticks on which a taker sends an order. Kept low: a taker
#: firing every tick makes the maker's inventory the only thing that matters
#: and drowns out the microstructure the session exists to show.
DEFAULT_TAKER_INTENSITY = 0.08


@dataclass
class ExchangeSessionReport:
    """What one driven session produced."""

    date: date
    ticks: int
    trades: List[Any] = field(default_factory=list)
    presence: Optional[Any] = None
    settlement: Dict[str, Any] = field(default_factory=dict)
    #: Per-ticker closing reference price after ``end_trading_day``. This is
    #: what feeds the next session's price limits, so it is the number a
    #: multi-day driver carries forward.
    closes: Dict[str, float] = field(default_factory=dict)
    #: ``Simulator.end_trading_day``'s own summary (order/trade/volume totals
    #: and the expired-order map).
    session_stats: Dict[str, Any] = field(default_factory=dict)
    phases: List[Any] = field(default_factory=list)

    @property
    def n_trades(self) -> int:
        return len(self.trades)

    @property
    def volume(self) -> int:
        return sum(t.quantity for t in self.trades)

    @property
    def notional(self) -> float:
        return exact_sum(t.value for t in self.trades)

    def counterparties(self) -> List[Tuple[str, str]]:
        """Every (buyer, seller) pair the session produced.

        The reason this path exists: no other execution model in the package
        can answer this: the daily loop fills against the tape, a call auction
        clears at one price with no pairing, and an OTC dealer is always the
        counterparty.
        """
        return [(t.buyer_trader_id, t.seller_trader_id) for t in self.trades]

    def to_dict(self) -> dict:
        return {
            "date": self.date.isoformat(),
            "ticks": self.ticks,
            "n_trades": self.n_trades,
            "volume": self.volume,
            "notional": self.notional,
            "closes": dict(self.closes),
            "settlement": {
                k: (len(v) if isinstance(v, list) else v)
                for k, v in self.settlement.items()
            },
        }


@dataclass
class MakerAgent:
    """Posts a two-sided quote and refreshes it as the market moves.

    Reuses ``core.market_making.quote_core.compute_quote`` -- the same
    primitive the daily loop's ``MarketMakerKit`` uses -- so the two execution
    models quote by identical arithmetic. Writing a second quoting rule here
    would have been the ``LiquidityTier`` mistake in a new place: two
    vocabularies for one idea, drifting apart quietly.
    """

    agent_id: str
    tickers: Sequence[str]
    quantity: int = 1_000
    params: QuoteParams = field(default_factory=lambda: DEFAULT_QUOTE_PARAMS)
    max_spread_pct: float = DEFAULT_MAX_SPREAD_PCT
    vol_estimate: float = 0.01

    inventory: Dict[str, float] = field(default_factory=dict)
    _fair_value: Dict[str, float] = field(default_factory=dict, repr=False)
    _resting: Dict[str, List[str]] = field(default_factory=dict, repr=False)

    def on_tick(
        self, simulator: Any, current_time: datetime, phase: TradingSession
    ) -> None:
        rules = simulator.regulatory_engine.trading_sessions
        # Quote only when the venue can actually execute. Gated on the
        # era-aware predicate, never on ``allows_continuous_execution``: that
        # one is ``self == REGULAR``, and REGULAR exists only in CONTINUOUS_LOB
        # eras, so gating on it would mute the maker in every call-over or OTC run
        # without an error.
        if rules.effective_matching_mode(phase) == "NONE":
            self._resting.clear()
            return

        for ticker in self.tickers:
            self._quote_one(simulator, ticker)

    def _quote_one(self, simulator: Any, ticker: str) -> None:
        # Note: ``Simulator.get_order_book`` returns a depth-snapshot dict, not
        # an ``OrderBook``. The book itself lives on the BoardManager.
        board_mgr = simulator.get_security(ticker)
        if board_mgr is None:
            return
        book = board_mgr.get_board(BoardType.NORMAL)
        if book is None:
            return
        mid = book.mid_price or simulator.reference_prices.get(ticker) or 0.0
        if mid <= 0:
            return

        prev = self._fair_value.get(ticker, mid)
        fair = update_fair_value(prev, mid, self.params.fair_value_smoothing)
        self._fair_value[ticker] = fair

        quote = compute_quote(
            fair_value=fair,
            fallback_mid=mid,
            inventory=self.inventory.get(ticker, 0.0),
            vol_estimate=self.vol_estimate * mid,
            tick_rules=simulator.regulatory_engine.tick_sizes,
            max_spread_pct=self.max_spread_pct,
            params=self.params,
            toxic=False,
        )

        # Pull the previous quote before posting the new one, or the book fills
        # with stale layers and the maker's own orders become the depth it is
        # quoting against.
        for order_id in self._resting.pop(ticker, []):
            simulator.cancel_order(ticker, order_id)

        live: List[str] = []
        for side, price, allowed in (
            (OrderSide.BUY, quote.bid_price, quote.allow_bid),
            (OrderSide.SELL, quote.ask_price, quote.allow_ask),
        ):
            if not allowed or price <= 0:
                continue
            _board, order, trades = simulator.submit_order(
                ticker=ticker, side=side, quantity=self.quantity, price=price,
                trader_id=self.agent_id, order_type=OrderType.LIMIT,
                validity=OrderValidity.DAY,
            )
            self._book_fills(ticker, trades)
            if order.is_active and order.remaining_quantity > 0:
                live.append(order.order_id)
        if live:
            self._resting[ticker] = live

    def _book_fills(self, ticker: str, trades: Sequence[Any]) -> None:
        for trade in trades:
            signed = trade.quantity if trade.buyer_trader_id == self.agent_id else -trade.quantity
            self.inventory[ticker] = self.inventory.get(ticker, 0.0) + signed


@dataclass
class TakerAgent:
    """Sends marketable orders at a seeded intensity.

    The counterparty the maker needs. Without one the book is two-sided and
    inert: quotes rest, nothing crosses, and a session reports zero trades.
    """

    agent_id: str
    tickers: Sequence[str]
    seed: int = 0
    quantity: int = 500
    intensity: float = DEFAULT_TAKER_INTENSITY
    #: How far through the spread to reach. A limit AT the touch can miss when
    #: the maker has just re-quoted, so the taker crosses by a margin; it is a
    #: limit rather than a MARKET order so the fill price stays bounded and the
    #: run remains interpretable.
    aggression_pct: float = 0.02

    _rng: random.Random = field(default=None, repr=False)

    def __post_init__(self) -> None:
        # Seeded per agent, so adding or removing one agent cannot reorder
        # another's draws. A single shared stream would make the roster's
        # composition silently change every agent's behavior.
        self._rng = random.Random(f"{self.seed}:{self.agent_id}")

    def on_tick(
        self, simulator: Any, current_time: datetime, phase: TradingSession
    ) -> None:
        rules = simulator.regulatory_engine.trading_sessions
        if rules.effective_matching_mode(phase) == "NONE":
            return

        for ticker in self.tickers:
            if self._rng.random() >= self.intensity:
                continue
            board_mgr = simulator.get_security(ticker)
            if board_mgr is None:
                continue
            book = board_mgr.get_board(BoardType.NORMAL)
            if book is None:
                continue
            mid = book.mid_price or simulator.reference_prices.get(ticker) or 0.0
            if mid <= 0:
                continue
            buy = self._rng.random() < 0.5
            side = OrderSide.BUY if buy else OrderSide.SELL

            if simulator._matching_mode == MatchingMode.OTC_DEALER:
                # Ask the dealer for a price; do not send a limit through him.
                # That is what an OTC market is: there is no book to cross, the
                # dealer's Ho-Stoll quote is the price, and the counterparty
                # bargains around it.
                #
                # ``Simulator._submit_dealer`` prices every fill from
                # ``reference_prices`` and never reads the order's limit, so a
                # limit order in a pre-1954 era fills at the dealer's price
                # whatever limit the caller set, without an error. A MARKET order
                # here gives the same fills and states what the venue does.
                simulator.submit_order(
                    ticker=ticker, side=side, quantity=self.quantity,
                    trader_id=self.agent_id, order_type=OrderType.MARKET,
                )
                continue

            price = (
                mid * (1.0 + self.aggression_pct) if buy
                else mid * (1.0 - self.aggression_pct)
            )
            simulator.submit_order(
                ticker=ticker,
                side=side,
                quantity=self.quantity,
                price=simulator.regulatory_engine.tick_sizes.round_to_tick(price),
                trader_id=self.agent_id,
                order_type=OrderType.LIMIT,
                validity=OrderValidity.DAY,
            )


@dataclass
class ExchangeSession:
    """A configured exchange plus its roster. Build with :func:`build_exchange_session`."""

    simulator: Simulator
    agents: List[Any]
    session: IntradaySession
    presence: Optional[PresenceHarness] = None
    market_makers: List[FormalMarketMaker] = field(default_factory=list)

    def run(
        self,
        start: Optional[datetime] = None,
        end: Optional[datetime] = None,
        max_ticks: int = 10_000,
    ) -> ExchangeSessionReport:
        """Drive one trading day and report what happened."""
        sim = self.simulator
        rules = sim.regulatory_engine.trading_sessions

        # The full published session: pre-trading through the post-close
        # correction window. Taken from ``TradingSessionRules`` rather than
        # hardcoded, so an era with a different schedule drives its own hours.
        day = sim.current_time.date()
        begin = start or datetime.combine(day, rules.PRE_TRADING_START)
        finish = end or datetime.combine(day, rules.AFTER_HOURS_START)

        sim.set_time(begin)
        sim.start_trading_day()
        if self.presence is not None:
            self.presence.start_session(begin)

        result: IntradaySessionResult = self.session.run(
            start=begin, end=finish, max_ticks=max_ticks
        )

        # CALL_OVER eras accumulate rather than matching on submit, so the day
        # only produces trades if something actually calls the book. Without
        # this the call-over eras report a session of zero trades and look
        # broken when they are merely mis-driven.
        if sim._matching_mode == MatchingMode.CALL_OVER:
            sim.run_call(label="closing")

        closing = sim.end_trading_day()
        settlement = sim.process_settlements()

        # ``end_trading_day`` reports session statistics, not prices -- the
        # closes it computes are written into ``Simulator.reference_prices``
        # (and into the regulatory engine's previous-close table, which is what
        # tomorrow's price limits read). Take them from the authoritative
        # place rather than expecting a key the method does not return.
        closes = dict(sim.reference_prices)

        # From the simulator's own log, not by walking ``board.trades``: the
        # OTC dealer path never touches a book, so a board walk reports zero
        # trades for every pre-1954 session while its prices visibly move.
        trades = list(sim.trades)
        return ExchangeSessionReport(
            date=begin.date(),
            ticks=result.ticks,
            trades=trades,
            presence=(
                self.presence.report(begin.date()) if self.presence is not None else None
            ),
            settlement=settlement if isinstance(settlement, dict) else {},
            closes=closes,
            session_stats=closing if isinstance(closing, dict) else {},
            phases=result.phases,
        )


def build_exchange_session(
    *,
    session_date: date,
    securities: Dict[str, float],
    seed: int = 0,
    n_makers: int = 1,
    n_takers: int = 3,
    tick_minutes: int = 5,
    maker_quantity: int = 1_000,
    taker_quantity: int = 500,
    taker_intensity: float = DEFAULT_TAKER_INTENSITY,
    measure_presence: bool = True,
    reference_price_engine: Optional[object] = None,
    risk_engine: Optional[object] = None,
    index_engine: Optional[object] = None,
) -> ExchangeSession:
    """Assemble an exchange, seat a roster, and return a runnable session.

    Args:
        session_date: The day to simulate. Selects the era, and with it the
            matching mode, board set, settlement cycle and session schedule.
        securities: ``{ticker: opening_reference_price}``. Take these from a
            generated world (``{s.ticker: s.initial_price for s in
            world.securities}``) to study a realistic universe, or hand-pick a
            couple to study the mechanism.
        seed: Master seed. Agents derive their own streams from it, so a run is
            reproducible and adding an agent does not reorder another's draws.
        n_makers / n_takers: Roster size. A session with **no takers produces
            no trades** -- the makers' quotes rest and nothing crosses.
        tick_minutes: Clock granularity. Presence measurement is
            exposure-weighted and therefore insensitive to this; trade counts
            are not, since agents act per tick.
        measure_presence: Attach a :class:`PresenceHarness`. Only meaningful
            from 2014, when formal makers and their quote obligations exist --
            see below.
        reference_price_engine / risk_engine: Passed straight through to
            ``Simulator``; both opt-in and off.
        index_engine: An initialized ``core.indices.IndexEngine`` over the
            session's securities, attached with ``Simulator.attach_index_engine``:
            the session's first INDEX-20 fall of more than 5 % then halts
            trading for 30 minutes. Opt-in and off.

    Era gating, and why presence is often ``None``
    ----------------------------------------------
    ``QuoteObligation`` is a post-2014 instrument: before that the exchange had
    no formal market makers to place an obligation on, so a presence report for
    a 1985 session would be measuring a rule that did not exist. The harness is
    therefore attached only when ``timeline.has_formal_market_makers``, and
    ``report.presence`` is ``None`` otherwise. That is a modeled absence, not
    a missing feature.

    The maker and taker agents themselves are era-agnostic and self-gate on
    ``effective_matching_mode``, so they trade in call-over and dealer eras too
    -- through the mechanism those eras actually used.
    """
    if not securities:
        raise ValueError("build_exchange_session needs at least one security")
    if n_takers <= 0 and n_makers > 0:
        # Stated rather than silently returning an empty session: this exact
        # configuration is the natural first thing to try and it produces zero
        # trades, which reads as a broken driver rather than a one-sided book.
        raise ValueError(
            "n_takers=0 with makers seated produces no trades: the makers' "
            "quotes rest and nothing crosses them. Seat at least one taker, or "
            "set n_makers=0 if you intend an empty book."
        )

    sim = Simulator.for_date(session_date)
    sim.reference_price_engine = reference_price_engine
    sim.risk_engine = risk_engine
    if index_engine is not None:
        sim.attach_index_engine(index_engine)

    tickers = sorted(securities)
    for ticker in tickers:
        sim.add_security(ticker, reference_price=securities[ticker])

    agents: List[Any] = []
    makers: List[FormalMarketMaker] = []
    formal = sim.regulatory_engine.timeline.has_formal_market_makers

    for i in range(n_makers):
        agent_id = f"MM_{i + 1}"
        agents.append(MakerAgent(
            agent_id=agent_id, tickers=tickers, quantity=maker_quantity,
        ))
        if formal:
            # Registered with the simulator's own MM engine so the obligation
            # machinery -- and therefore presence -- has something real to
            # measure, rather than a parallel bookkeeping of our own.
            # ``register_market_maker`` dispatches on the era: it returns a
            # ``FormalMarketMaker`` only from 2014, a ``BrokerDrivenMM``
            # before, and only the former carries quote obligations.
            maker = sim.register_market_maker(
                agent_id, assigned_securities=list(tickers),
            )
            if isinstance(maker, FormalMarketMaker):
                makers.append(maker)

    for i in range(n_takers):
        agents.append(TakerAgent(
            agent_id=f"TK_{i + 1}", tickers=tickers, seed=seed,
            quantity=taker_quantity, intensity=taker_intensity,
        ))

    harness = (
        PresenceHarness(simulator=sim, market_makers=makers)
        if (measure_presence and makers) else None
    )
    session = IntradaySession(
        simulator=sim,
        agents=agents,
        observers=[harness] if harness is not None else [],
        tick_minutes=tick_minutes,
    )
    return ExchangeSession(
        simulator=sim, agents=agents, session=session,
        presence=harness, market_makers=makers,
    )


__all__ = [
    "DEFAULT_MAX_SPREAD_PCT",
    "DEFAULT_QUOTE_PARAMS",
    "DEFAULT_TAKER_INTENSITY",
    "ExchangeSession",
    "ExchangeSessionReport",
    "MakerAgent",
    "TakerAgent",
    "build_exchange_session",
]
