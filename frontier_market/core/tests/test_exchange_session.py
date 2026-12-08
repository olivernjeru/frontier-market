"""The order-book exchange path, driven end to end.

``build_exchange_session`` is the entry point of ``core.Simulator`` and
everything under it. These tests assert that a session trades in all three
matching eras, that the two capabilities the path exists for (bilateral
counterparties, quote presence) are produced, and that a run is reproducible.

They also pin three properties of the path:

* **``Simulator.trades`` is the complete trade log.** ``_submit_dealer`` has no
  book to append to, so walking ``board.trades`` would report no trades for a
  pre-1954 session while its reference prices visibly move; every print goes
  through the single ``_record_trade`` funnel.
* **``_submit_dealer`` never reads the order's limit price.** A limit order in a
  pre-1954 era fills at the dealer's price whatever the caller asked for, with
  no error. Pinned below.
* **The OTC reference price random-walks with ~4 % steps and no bound**,
  because each fill re-anchors it and the dealer path applies no price limit.
  Characterized, not "fixed" -- see the class docstring.
"""

from __future__ import annotations

import statistics
from datetime import date, datetime

import pytest

from frontier_market.core.exchange_session import (
    ExchangeSessionReport,
    MakerAgent,
    TakerAgent,
    build_exchange_session,
)
from frontier_market.core.orderbook.order import OrderSide, OrderType
from frontier_market.core.regulatory import MatchingMode

#: One date per matching mode. The whole point of an era-aware venue is that
#: these three take genuinely different code paths.
CONTINUOUS = date(2024, 6, 19)   # CONTINUOUS_LOB
CALL_OVER = date(1985, 6, 17)    # CALL_OVER
OTC = date(1940, 6, 17)          # OTC_DEALER

SECURITIES = {"MZIM": 100.0, "KIBE": 50.0}


def _run(session_date, **kw):
    return build_exchange_session(
        session_date=session_date, securities=dict(SECURITIES), seed=7, **kw
    ).run()


@pytest.mark.unit
class TestTheSessionActuallyTrades:
    """A driver that produces no trades is not a driver.

    With makers alone, quotes rest, nothing crosses them, and a session looks
    plausible while being inert; these tests require trades in every era.
    """

    @pytest.mark.parametrize(
        "session_date,mode",
        [
            (CONTINUOUS, MatchingMode.CONTINUOUS_LOB),
            (CALL_OVER, MatchingMode.CALL_OVER),
            (OTC, MatchingMode.OTC_DEALER),
        ],
    )
    def test_every_matching_era_prints_trades(self, session_date, mode):
        session = build_exchange_session(
            session_date=session_date, securities=dict(SECURITIES), seed=7
        )
        assert session.simulator._matching_mode == mode
        report = session.run()
        assert report.n_trades > 0, (
            f"{mode.name} produced no trades -- the session is inert in this era"
        )
        assert report.volume > 0
        assert report.ticks > 0

    def test_no_takers_is_refused_rather_than_silently_empty(self):
        """Makers alone rest and never cross, which reads as a broken driver.

        Refusing beats returning an empty session: this is the natural first
        configuration to try.
        """
        with pytest.raises(ValueError, match="no trades"):
            build_exchange_session(
                session_date=CONTINUOUS, securities=dict(SECURITIES),
                n_makers=1, n_takers=0,
            )

    def test_an_empty_universe_is_refused(self):
        with pytest.raises(ValueError, match="at least one security"):
            build_exchange_session(session_date=CONTINUOUS, securities={})


@pytest.mark.unit
class TestBilateralCounterparties:
    """The capability the daily loop cannot provide, and the era topology.

    Measured, one session each: the counterparty structure differs by era in
    exactly the way ``core/intraday_session.py`` predicted in prose, and this is
    the first time anything has checked it.
    """

    def test_continuous_pairs_takers_against_the_maker(self):
        pairs = set(_run(CONTINUOUS).counterparties())
        assert pairs
        assert all("DEALER" not in p for p in pairs)
        assert any("MM_1" in p for p in pairs), "the maker never traded"

    def test_the_call_auction_can_cross_two_takers_directly(self):
        """A single-price batch auction matches whoever crosses, so takers can
        pair with each other -- a pairing the continuous path routes through
        the maker instead."""
        pairs = set(_run(CALL_OVER).counterparties())
        assert pairs
        assert any(
            a.startswith("TK") and b.startswith("TK") for a, b in pairs
        ), f"no taker-to-taker cross in the call auction: {sorted(pairs)}"

    def test_the_otc_era_is_a_star_around_the_dealer(self):
        """Every pre-1954 trade has the DEALER on one side, by construction --
        there is no book, so the dealer is always the counterparty."""
        pairs = set(_run(OTC).counterparties())
        assert pairs
        assert all("DEALER" in p for p in pairs), (
            f"an OTC trade without the dealer as counterparty: {sorted(pairs)}"
        )

    def test_a_trade_never_pairs_a_participant_with_itself(self):
        """Self-trade prevention, asserted through a real session rather than
        on the book in isolation."""
        for session_date in (CONTINUOUS, CALL_OVER):
            for buyer, seller in _run(session_date).counterparties():
                assert buyer != seller, f"self-trade in {session_date}"


@pytest.mark.unit
class TestTradeCollectionCoversEveryPath:
    """``Simulator.trades`` is the only complete view.

    ``_record_trade`` is the single funnel for continuous matching, the
    call-over auction and dealer negotiation. Walking ``board.trades`` -- the
    obvious alternative -- silently misses the third.
    """

    def test_the_dealer_path_is_not_invisible(self):
        session = build_exchange_session(
            session_date=OTC, securities=dict(SECURITIES), seed=7
        )
        report = session.run()
        from_books = sum(
            len(bk.trades)
            for bm in session.simulator.securities.values()
            for bk in bm.boards.values()
        )
        assert from_books == 0, "the OTC era unexpectedly used a book"
        assert report.n_trades > 0, (
            "walking board.trades would report zero here -- this is exactly the "
            "hole Simulator.trades exists to close"
        )

    def test_the_funnel_agrees_with_the_counter(self):
        session = build_exchange_session(
            session_date=CONTINUOUS, securities=dict(SECURITIES), seed=7
        )
        report = session.run()
        assert len(session.simulator.trades) == session.simulator.total_trades
        assert report.n_trades == session.simulator.total_trades


@pytest.mark.unit
class TestQuotePresence:
    """The other capability that needs a clock and a book."""

    def test_a_modern_session_measures_presence(self):
        report = _run(CONTINUOUS)
        assert report.presence is not None
        assert report.presence.eligible_seconds > 0, (
            "no eligible time accrued -- presence would be measured against a "
            "zero denominator"
        )

    @pytest.mark.parametrize("session_date", [CALL_OVER, OTC])
    def test_pre_2014_has_no_presence_to_measure(self, session_date):
        """A modeled absence, not a missing feature.

        ``QuoteObligation`` is a post-2014 instrument; before that the exchange
        had no formal makers to place an obligation on, so a presence report
        would be measuring a rule that did not exist.
        """
        session = build_exchange_session(
            session_date=session_date, securities=dict(SECURITIES), seed=7
        )
        assert not session.simulator.regulatory_engine.timeline.has_formal_market_makers
        assert session.run().presence is None


@pytest.mark.unit
class TestDeterminism:
    """A session is a pure function of its inputs.

    Only possible because the exchange path's identity was made reproducible
    earlier the same day -- order ids, trade ids and every timestamp derived
    rather than uuid4/wall-clock. Before that this test could not have passed.
    """

    @staticmethod
    def _fingerprint(session_date):
        report = _run(session_date)
        return [
            (t.trade_id, t.ticker, t.price, t.quantity,
             t.buyer_trader_id, t.seller_trader_id, t.timestamp.isoformat())
            for t in report.trades
        ]

    @pytest.mark.parametrize("session_date", [CONTINUOUS, CALL_OVER, OTC])
    def test_two_runs_are_identical(self, session_date):
        assert self._fingerprint(session_date) == self._fingerprint(session_date)

    def test_a_different_seed_gives_a_different_session(self):
        """Determinism must not mean the seed is ignored."""
        a = build_exchange_session(
            session_date=CONTINUOUS, securities=dict(SECURITIES), seed=1
        ).run()
        b = build_exchange_session(
            session_date=CONTINUOUS, securities=dict(SECURITIES), seed=2
        ).run()
        assert [t.price for t in a.trades] != [t.price for t in b.trades]

    def test_agent_streams_are_independent_of_roster_size(self):
        """Each agent seeds from ``seed`` plus its own id.

        With one shared stream, adding a fourth taker would silently change
        what the first three do, and every comparison across roster sizes would
        be measuring the wrong thing.
        """
        three = build_exchange_session(
            session_date=CONTINUOUS, securities=dict(SECURITIES), seed=7,
            n_takers=3,
        )
        four = build_exchange_session(
            session_date=CONTINUOUS, securities=dict(SECURITIES), seed=7,
            n_takers=4,
        )
        def draws(session, agent_id):
            agent = next(a for a in session.agents if a.agent_id == agent_id)
            return [agent._rng.random() for _ in range(20)]
        assert draws(three, "TK_1") == draws(four, "TK_1")


@pytest.mark.unit
class TestSettlementAndCloses:
    def test_trades_create_settlement_obligations(self):
        session = build_exchange_session(
            session_date=CONTINUOUS, securities=dict(SECURITIES), seed=7
        )
        report = session.run()
        assert report.n_trades > 0
        engine = session.simulator.settlement_engine
        assert engine.obligations, "no obligation was recorded for any trade"
        # The obligation-identity invariant, asserted through a real session
        # rather than a hand-built pair: counting one thing and storing another
        # would hide a collision.
        assert engine.total_obligations == len(engine.obligations)

    def test_the_settlement_cycle_is_era_correct(self):
        """T+3 from 2011, longer before -- derived from the timeline, not a
        constant."""
        modern = build_exchange_session(
            session_date=CONTINUOUS, securities=dict(SECURITIES), seed=7
        )
        old = build_exchange_session(
            session_date=CALL_OVER, securities=dict(SECURITIES), seed=7
        )
        assert modern.simulator.settlement_engine.settlement_days == 3
        assert old.simulator.settlement_engine.settlement_days > 3

    def test_closes_are_published_for_the_next_session(self):
        report = _run(CONTINUOUS)
        assert set(report.closes) == set(SECURITIES)
        assert all(v > 0 for v in report.closes.values())


@pytest.mark.unit
class TestOtcDealerCaveats:
    """Two properties of the pre-1954 venue, characterized rather than changed.

    "Fixing" either would mean inventing a regulatory fact about a market that
    had no exchange to impose one.
    """

    def test_the_dealer_ignores_the_order_limit_price(self):
        """A limit order pre-1954 fills at the dealer's price, without an error.

        ``_submit_dealer`` prices from ``reference_prices`` and never reads
        ``order.price``, so the order fills at a price the caller did not agree
        to.
        """
        from frontier_market.core.simulator import Simulator

        sim = Simulator.for_date(OTC)
        sim.add_security("MZIM", reference_price=100.0)
        _board, _order, trades = sim.submit_order(
            ticker="MZIM", side=OrderSide.BUY, quantity=100,
            price=1.0,                      # absurdly low limit
            trader_id="T", order_type=OrderType.LIMIT,
        )
        if trades:  # the dealer search is Bernoulli, so a fill is not certain
            assert trades[0].price > 1.0, (
                "if this ever becomes false the dealer has started honoring "
                "the limit, and this test should become the assertion that it "
                "does so always"
            )

    def test_the_otc_reference_price_is_unbounded(self):
        """No price limit is applied on the dealer path, and each fill
        re-anchors the reference -- so it random-walks without bound.

        Measured (1940, one session, seed 7): 62 fills, order flow balanced at
        30 buys, per-fill step **sigma 4.06 %**, giving a random-walk
        expectation of +/-31.7 % over the session against an actual +37.4 %. So
        it is a random walk with wide OTC steps, not a ratchet and not a
        one-sided-flow artifact.

        No band is applied. ``Timeline.normal_board_limit_pct`` reports 0.10 for
        pre-1954, a stylized value with no source (the call-over eras' 15 % is
        the floor's), so it is not a modeled fact about a gentleman's-agreement
        market with no exchange to impose a band.
        Imposing one here would be inventing a regulatory fact.
        """
        report = _run(OTC)
        prices = [t.price for t in report.trades]
        assert len(prices) > 20, "too few fills to characterize the walk"
        steps = [(b / a - 1.0) for a, b in zip(prices, prices[1:])]
        sigma = statistics.pstdev(steps)
        assert sigma > 0.01, (
            "OTC per-fill steps have become narrow; the wide-step "
            "characterization above no longer holds and should be re-measured"
        )
        # The walk is unbounded: the session close is free to sit far outside
        # any daily band. Asserted as a range so it pins the property without
        # pinning one seed's exact path.
        move = abs(report.closes["MZIM"] / 100.0 - 1.0)
        assert move > 0.10, (
            "the OTC close stayed inside a 10% band; if a limit has been "
            "applied to the dealer path, this test documents superseded behavior"
        )


@pytest.mark.unit
class TestBlockTradeReference:
    """The one-month VWAP that bands the Block Trade Board.

    ``Simulator.end_trading_day`` publishes it through
    ``set_block_trade_reference``; without it ``get_limits(BLOCK_TRADE)`` would
    always fall back to the previous close.
    """

    def test_a_session_publishes_a_month_vwap(self):
        from frontier_market.core.boards import BoardType

        session = build_exchange_session(
            session_date=CONTINUOUS, securities={"MZIM": 100.0}, seed=7
        )
        limits = session.simulator.regulatory_engine.price_limits
        assert "MZIM" not in limits.block_trade_reference_prices

        session.run()
        reference = limits.block_trade_reference_prices["MZIM"]
        assert reference > 0
        # It is the traded VWAP, not the closing price -- if these coincide the
        # producer is not doing anything and the fallback is still in force.
        assert reference != pytest.approx(limits.previous_closes["MZIM"])

        low, high = limits.get_limits("MZIM", BoardType.BLOCK_TRADE)
        assert low == pytest.approx(reference * 0.70)
        assert high == pytest.approx(reference * 1.30)

    def test_the_window_is_bounded_to_a_month(self):
        from frontier_market.core.simulator import Simulator

        sim = Simulator.for_date(CONTINUOUS)
        sim.add_security("MZIM", reference_price=100.0)
        for _ in range(sim.BLOCK_TRADE_VWAP_SESSIONS + 10):
            sim._month_window.setdefault("MZIM", __import__("collections").deque(
                maxlen=sim.BLOCK_TRADE_VWAP_SESSIONS
            )).append((100.0, 1.0))
        assert len(sim._month_window["MZIM"]) == sim.BLOCK_TRADE_VWAP_SESSIONS

    def test_a_session_with_no_trades_publishes_nothing(self):
        """No prints means no VWAP. Publishing a zero, or carrying the opening
        reference forward as if it had traded, would be worse than the
        documented fallback."""
        from frontier_market.core.simulator import Simulator

        sim = Simulator.for_date(CONTINUOUS)
        sim.add_security("MZIM", reference_price=100.0)
        sim.start_trading_day()
        sim.end_trading_day()
        assert "MZIM" not in sim.regulatory_engine.price_limits.block_trade_reference_prices

    def test_odd_lots_do_not_move_it(self):
        """Only trades that set the average price count: 100 shares at 100 on
        NORMAL and 50 at 104 on ODD_LOTS give 100.0, not 101.33."""
        from datetime import datetime
        from frontier_market.core.boards import BoardType
        from frontier_market.core.simulator import Simulator

        sim = Simulator.for_date(CONTINUOUS)
        sim.add_security("MZIM", reference_price=100.0)
        sim.start_trading_day()
        boards = []
        for minute, (qty, price) in enumerate(((100, 100.0), (50, 104.0))):
            sim.set_time(datetime(2024, 6, 19, 10, minute))
            sim.submit_order("MZIM", "SELL", qty, price=price, trader_id="S")
            board, _order, trades = sim.submit_order("MZIM", "BUY", qty, price=price,
                                                     trader_id="B")
            assert trades, "the leg must trade, or this test asserts nothing"
            boards.append(board)
        assert boards == [BoardType.NORMAL, BoardType.ODD_LOTS]
        sim.end_trading_day()
        reference = sim.regulatory_engine.price_limits.block_trade_reference_prices["MZIM"]
        assert reference == pytest.approx(100.0)

    def test_it_is_volume_weighted_not_a_mean_of_means(self):
        """A thin day must not carry a heavy day's weight."""
        from frontier_market.core.simulator import Simulator

        sim = Simulator.for_date(CONTINUOUS)
        sim.add_security("MZIM", reference_price=100.0)
        window = __import__("collections").deque(maxlen=sim.BLOCK_TRADE_VWAP_SESSIONS)
        window.append((100.0 * 1_000, 1_000))   # heavy day at 100
        window.append((200.0 * 1, 1))           # one share at 200
        sim._month_window["MZIM"] = window
        sim._accumulate_block_trade_reference()
        reference = sim.regulatory_engine.price_limits.block_trade_reference_prices["MZIM"]
        assert reference == pytest.approx((100_000 + 200) / 1_001)
        assert reference < 101.0, "a mean of means would give 150"


@pytest.mark.unit
def test_the_daily_loop_is_untouched_by_this_module():
    """The standing decision, mechanically.

    ``simulation.MarketSimulation``'s exact-counterfactual property (from 11
    September 2006) depends on participants not moving each other's prices.
    This module is the opposite by
    construction, so it must never appear on the daily path.
    """
    import ast
    import pathlib

    sim_dir = pathlib.Path(__file__).resolve().parents[2] / "simulation"
    offenders = []
    for path in sorted(sim_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module] + [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            if any("exchange_session" in n for n in names):
                offenders.append(path.name)
    assert not offenders, (
        f"simulation/ now imports the exchange session ({offenders}). The two "
        f"execution models are intentionally parallel; see the module docstring."
    )


def test_the_report_totals_and_serializes_its_session():
    from types import SimpleNamespace as T

    trades = [T(quantity=100, value=10_000.0, buyer_trader_id="A", seller_trader_id="B"),
              T(quantity=50, value=5_250.0, buyer_trader_id="B", seller_trader_id="C")]
    report = ExchangeSessionReport(date=date(2024, 6, 19), ticks=72, trades=trades,
                                   settlement={"due": [1, 2, 3], "failed": 0},
                                   closes={"AAA": 104.5})
    assert (report.n_trades, report.volume, report.notional) == (2, 150, 15_250.0)
    assert report.to_dict() == {
        "date": "2024-06-19", "ticks": 72, "n_trades": 2, "volume": 150,
        "notional": 15_250.0, "closes": {"AAA": 104.5},
        "settlement": {"due": 3, "failed": 0},      # lists are reported by length
    }
