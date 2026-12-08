"""Order-book exchange path: behaviors only a live order-book path shows.

``core.Simulator`` and the machinery below it -- the order books, boards,
settlement and regulatory rules -- are used by the order-book path, never by the
daily tape loop, so a defect there produces no symptom in a daily run. Each
class pins one behavior:

* ``TestBlockTradeRouting`` -- the Block Trade Board is reachable when the
  caller supplies ``pct_of_shares``, a routed block trade is validated by its
  own criteria, and ``force_board`` cannot bypass the block rules.
* ``TestAmendmentPreservesTheOrder`` -- an amendment re-prices the remaining
  quantity and keeps every descriptive field.
* ``TestMissingReferencePriceFailsClosed`` -- a ticker with no reference price
  is refused; a newly listed one is exempt.
* ``TestObligationIdentity`` -- trade and obligation ids are unique across the
  venue and reproducible.
* ``TestAgeGtcOrders`` -- the GTC aging helper agrees with the live expiry
  mechanism.
* ``TestBuyInNeedsSellers`` -- a buy-in with no sellers fails and rolls, a
  bounded number of times.
* ``TestGtdIsSubmittable`` -- GTD orders carry their target date.
* ``TestMarketOrdersCannotCarryALimit`` -- MARKET and MITO orders refuse a
  price. MITO is "Market or Inhibit Trade, fill all at market or cancel
  entirely", a market type with no limit, so filling at the best available
  price is correct.
* ``TestTheExchangePathIsReproducible`` -- ids and timestamps are derived, not
  random or wall-clock.

Scope
-----
Nothing here can move a ``FROZEN_DEFAULTS`` fingerprint: ``simulation/loop.py``
never imports ``core.Simulator``, verified by
``test_the_daily_loop_does_not_import_the_exchange_path`` below.
"""

from __future__ import annotations

import dataclasses
from datetime import date, datetime

import pytest

from frontier_market.core.boards import BoardType
from frontier_market.core.orderbook.book import OrderBook
from frontier_market.core.orderbook.order import (
    Order,
    OrderSide,
    OrderType,
    OrderValidity,
)
from frontier_market.core.regulatory import RegulatoryEngine
from frontier_market.core.regulatory.board_lots import (
    BLOCK_TRADE_MAX_PCT,
)
from frontier_market.core.settlement.buyin import BuyInProcessor
from frontier_market.core.settlement.obligation import (
    SettlementObligation,
)
from frontier_market.core.simulator import Simulator


@pytest.fixture
def sim():
    """A 2024 simulator with one security -- Normal + Odd Lots + Block Trade."""
    s = Simulator.for_date("2024-06-19")
    s.add_security("MZIM", reference_price=100.0)
    return s


@pytest.fixture
def book():
    """A standalone book with a regulatory engine and a previous close."""
    eng = RegulatoryEngine.for_date("2024-06-19")
    eng.current_datetime = datetime(2024, 6, 19, 10, 0)
    eng.set_previous_close("AAAA", 50.0)
    b = OrderBook(ticker="AAAA", regulatory_engine=eng)
    b.set_time(datetime(2024, 6, 19, 10, 0))
    return b


# =============================================================================
# Block trades
# =============================================================================


@pytest.mark.unit
class TestBlockTradeRouting:
    """``pct_of_shares`` reaches the routing rules, and the board binds.

    Guards against a genuine path-(ii) block trade (20 % of outstanding, under
    3B FMU) routing to ``NORMAL``: ``pct_of_shares`` must reach the router
    through ``Simulator.submit_order``, ``BoardManager.submit_order`` and
    ``OrderBook.submit_order``, or the Block Trade Board that exists from Feb
    2023 is unreachable.
    """

    def test_path_ii_low_value_large_stake_routes_to_block_board(self, sim):
        """< 3B FMU and > 15 % of outstanding."""
        board, order, _ = sim.submit_order(
            ticker="MZIM", side=OrderSide.SELL, quantity=200_000, price=100.0,
            trader_id="S", pct_of_shares=0.20,
        )
        assert board == BoardType.BLOCK_TRADE
        assert order.status.name != "REJECTED", order.rejection_reason

    def test_path_i_high_value_smaller_stake_routes_to_block_board(self, sim):
        """>= 3B FMU and >= 5 % of outstanding."""
        board, order, _ = sim.submit_order(
            ticker="MZIM", side=OrderSide.SELL, quantity=40_000_000, price=100.0,
            trader_id="S", pct_of_shares=0.06,
        )
        assert board == BoardType.BLOCK_TRADE
        assert order.status.name != "REJECTED", order.rejection_reason

    def test_a_routed_block_trade_is_not_rejected_by_its_own_criteria(self, sim):
        """``validate_order`` routes with ``pct_of_shares`` and re-validates with
        it too; without it the two-path test would re-run at 0 % and reject
        the block trade it had just routed.
        """
        _, order, _ = sim.submit_order(
            ticker="MZIM", side=OrderSide.SELL, quantity=200_000, price=100.0,
            trader_id="S", pct_of_shares=0.20,
        )
        assert "block trade criteria" not in (order.rejection_reason or "")

    def test_force_board_cannot_smuggle_a_five_share_order_onto_the_block_board(
        self, sim
    ):
        """The escape hatch was a bypass of every block rule.

        ``validate_order`` re-derived the board internally and validated that.
        A 5-share order forced onto ``BLOCK_TRADE`` was validated as an odd lot
        (5 < 100 is a perfectly valid odd lot) and accepted. The board an order
        is validated against must be the board it lands on.
        """
        board, order, _ = sim.submit_order(
            ticker="MZIM", side=OrderSide.BUY, quantity=5, price=100.0,
            trader_id="B", force_board=BoardType.BLOCK_TRADE,
        )
        assert board == BoardType.BLOCK_TRADE
        assert order.status.name == "REJECTED"

    def test_over_the_2499_percent_cap_reports_the_cap(self, sim):
        """And reports the cap, not the size thresholds.

        ``is_block_trade`` returns False above the cap too, so with the checks
        the other way round the cap branch would be unreachable and an over-cap
        order would be told it "does not meet block trade criteria" -- pointing
        the reader at the wrong rule.
        """
        rules = sim.regulatory_engine.board_lots
        ok, reason = rules.validate_order_for_board(
            BoardType.BLOCK_TRADE, 300_000, 30_000_000.0, 0.30,
        )
        assert ok is False
        assert "cap" in reason and f"{BLOCK_TRADE_MAX_PCT:.2%}" in "24.99%"

    def test_pre_2023_has_no_block_board_at_all(self):
        """Era gate still binds -- the wiring did not make the board timeless."""
        s = Simulator.for_date("2015-06-17")
        s.add_security("MZIM", reference_price=100.0)
        assert not s.regulatory_engine.timeline.has_block_trade_board
        board, _, _ = s.submit_order(
            ticker="MZIM", side=OrderSide.SELL, quantity=200_000, price=100.0,
            trader_id="S", pct_of_shares=0.20,
        )
        assert board == BoardType.NORMAL

    def test_default_routing_is_unchanged_when_no_stake_is_supplied(self, sim):
        """The negative control for the whole block.

        ``pct_of_shares`` defaults to 0.0, at which neither path of the
        two-path test can be satisfied at any size or value -- so a caller that
        does not pass it sees exactly the behavior it saw before.
        """
        board, order, _ = sim.submit_order(
            ticker="MZIM", side=OrderSide.SELL, quantity=200_000, price=100.0,
            trader_id="S",
        )
        assert board == BoardType.NORMAL
        assert order.status.name != "REJECTED"


# =============================================================================
# Amendments
# =============================================================================


@pytest.mark.unit
class TestAmendmentPreservesTheOrder:
    """An amendment re-prices what is left and keeps every descriptive flag."""

    def test_amend_does_not_re_expose_filled_quantity(self):
        """Guards against a re-price putting filled shares back into the market:
        1,000 ordered with 400 filled must amend to 600, not to a fresh 1,000.
        """
        o = Order(
            ticker="AAAA", side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=1000, price=50.0, trader_id="X",
        )
        o.fill(400, 50.0)
        assert o.remaining_quantity == 600
        assert o.amend(new_price=51.0).quantity == 600

    def test_an_explicit_new_quantity_still_wins(self):
        """The default changed; the explicit path did not."""
        o = Order(
            ticker="AAAA", side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=1000, price=50.0, trader_id="X",
        )
        o.fill(400, 50.0)
        assert o.amend(new_quantity=250).quantity == 250

    def test_amend_keeps_omnibus_status(self):
        """Guards against an omnibus account rejoining self-trade prevention on a
        re-price."""
        o = Order(
            ticker="AAAA", side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=1000, price=50.0, trader_id="X", is_omnibus=True,
        )
        assert o.amend(new_price=51.0).is_omnibus is True

    def test_amend_keeps_iceberg_disclosure(self):
        """Guards against a 50 %-disclosed iceberg becoming 25 %-disclosed on a
        re-price, halving what the market can see."""
        o = Order(
            ticker="AAAA", side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=1000, price=50.0, trader_id="X",
            is_iceberg=True, min_visible_pct=0.50,
        )
        assert o.amend(new_price=51.0).min_visible_pct == 0.50

    def test_amend_carries_every_descriptive_field(self):
        """The general form, so a NEW field cannot be forgotten the way two were.

        Splits ``Order``'s fields into those describing the order (must
        survive) and those describing its execution or identity (must not), and
        asserts the partition is exhaustive. A field added to ``Order`` and not
        classified here fails this test rather than silently going uncarried.
        """
        descriptive = {
            "ticker", "side", "order_type", "price", "trader_id", "broker_id",
            "validity", "stop_price", "is_iceberg", "min_visible_pct",
            "is_omnibus", "expiry_time", "gtd_date",
        }
        # Execution state belongs to the canceled original; identity and
        # timestamps are new because an amendment loses time priority.
        not_carried = {
            "quantity",             # becomes remaining_quantity (tested above)
            "filled_quantity", "average_fill_price", "hidden_quantity",
            "order_id", "status", "submit_time", "last_update_time",
            "rejection_reason", "is_amendment", "original_order_id",
            # An MFMO/MFLO's stated minimum applies on entry only; a resting
            # order (the only kind amended) is a limit order and carries none.
            "min_quantity",
        }
        all_fields = {f.name for f in dataclasses.fields(Order)}
        unclassified = all_fields - descriptive - not_carried
        assert not unclassified, (
            f"new Order field(s) {sorted(unclassified)} are neither classified "
            f"as descriptive (carry them in Order.amend) nor as execution/"
            f"identity state (dropped on purpose). Decide, then add to the "
            f"right set here."
        )

        original = Order(
            ticker="AAAA", side=OrderSide.SELL, order_type=OrderType.LIMIT,
            quantity=800, price=60.0, trader_id="X", broker_id="BRK",
            validity=OrderValidity.GTD, gtd_date=datetime(2024, 6, 28, 10, 0),
            is_iceberg=True, min_visible_pct=0.40, is_omnibus=True,
        )
        amended = original.amend(new_price=61.0)
        for name in descriptive:
            if name == "price":
                continue  # explicitly changed by this amendment
            assert getattr(amended, name) == getattr(original, name), (
                f"Order.amend dropped {name!r}"
            )

    def test_amend_through_the_book_preserves_them_too(self, book):
        """``OrderBook.amend_order`` re-submits rather than re-inserting.

        So it rebuilds the order from ``submit_order``'s parameters, and any
        flag ``submit_order`` cannot express would be lost one layer above
        ``Order.amend``.
        """
        order, _ = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=1000,
            price=48.0, trader_id="X", is_iceberg=True, min_visible_pct=0.50,
            is_omnibus=True,
        )
        amended, _ = book.amend_order(order.order_id, new_price=47.0)
        assert amended is not None
        assert amended.is_omnibus is True
        assert amended.min_visible_pct == 0.50
        assert amended.is_iceberg is True


# =============================================================================
# Price limits without a reference
# =============================================================================


@pytest.mark.unit
class TestMissingReferencePriceFailsClosed:
    """See also ``test_regulatory_validation.TestPriceLimitRules``."""

    def test_validate_order_refuses_a_ticker_with_no_reference(self):
        """Guards against a fail-open default: ``get_limits`` returns
        ``(0.0, inf)`` for an unknown ticker, and a price of 1,000,000 must
        still be refused."""
        eng = RegulatoryEngine.for_date("2024-06-19")
        eng.current_datetime = datetime(2024, 6, 19, 10, 0)
        result = eng.validate_order(ticker="UNKNOWN", quantity=100, price=1e6)
        assert result.is_valid is False
        assert any("reference price" in e for e in result.errors)

    def test_a_newly_listed_security_is_still_exempt(self):
        """The legitimate no-reference case, which is why this can fail closed."""
        eng = RegulatoryEngine.for_date("2024-06-19")
        eng.current_datetime = datetime(2024, 6, 19, 10, 0)
        eng.price_limits.add_newly_listed("IPO")
        assert eng.validate_order(ticker="IPO", quantity=100, price=1e6).is_valid

    def test_add_security_seeds_the_reference_so_normal_flow_is_unaffected(
        self, sim
    ):
        """Control: every security added through ``Simulator`` has a close."""
        _, order, _ = sim.submit_order(
            ticker="MZIM", side=OrderSide.BUY, quantity=1000, price=100.0,
            trader_id="B",
        )
        assert order.status.name != "REJECTED", order.rejection_reason


# =============================================================================
# Settlement obligation identity
# =============================================================================


@pytest.mark.unit
class TestObligationIdentity:
    """Trade ids must be unique across the venue, not per book."""

    def _cross(self, sim, qty):
        sim.submit_order(ticker="MZIM", side=OrderSide.SELL, quantity=qty,
                         price=100.0, trader_id=f"S{qty}")
        sim.submit_order(ticker="MZIM", side=OrderSide.BUY, quantity=qty,
                         price=100.0, trader_id=f"B{qty}")

    def test_two_boards_of_one_ticker_do_not_overwrite_each_other(self, sim):
        """The ordinary case: a 1,000-share Normal-board trade and a 50-share
        Odd-Lots trade in one session record four distinct obligations.

        ``obligation_id`` is ``OBL-<trade_id>-<party>``, so trade ids scoped to
        one ``OrderBook`` would collide across the two boards and the
        1,000-share pair would be overwritten. Every security before July 2025
        has both boards, so this is the ordinary case, not an exotic one.
        """
        self._cross(sim, 1000)   # Normal board
        self._cross(sim, 50)     # Odd Lots board
        se = sim.settlement_engine
        assert se.total_obligations == 4
        assert len(se.obligations) == 4
        tickers_and_sizes = sorted(
            (o.quantity, o.party_type) for o in se.obligations.values()
        )
        assert tickers_and_sizes == [
            (50, "BUYER"), (50, "SELLER"), (1000, "BUYER"), (1000, "SELLER"),
        ]

    def test_the_counter_and_the_dict_agree(self, sim):
        """``total_obligations == len(obligations)`` is the invariant.

        It can only hold because ``_store_obligation`` raises on a duplicate;
        counting one thing and storing another would hide a lost obligation
        behind a statistic that still said 4.
        """
        self._cross(sim, 1000)
        self._cross(sim, 50)
        se = sim.settlement_engine
        assert se.total_obligations == len(se.obligations)

    def test_every_index_entry_resolves_to_a_distinct_obligation(self, sim):
        """Four index entries, four distinct ids.

        Colliding ids would not dangle: the index would list the same two ids
        twice, all four entries would resolve, and walking it would yield the
        50-share obligation twice and the 1,000-share obligation never -- a
        settlement run would process one trade twice and lose the larger one
        without an error.
        """
        self._cross(sim, 1000)
        self._cross(sim, 50)
        se = sim.settlement_engine
        for name, index in (("by_date", se.obligations_by_date),):
            for key, ids in index.items():
                for oid in ids:
                    assert oid in se.obligations, f"{name}[{key}] dangling {oid}"
                assert len(set(ids)) == len(ids), (
                    f"{name}[{key}] lists an obligation more than once: {ids}"
                )
        # And every obligation is reachable from the date index exactly once.
        indexed = [i for ids in se.obligations_by_date.values() for i in ids]
        assert sorted(indexed) == sorted(se.obligations)

    def test_two_tickers_do_not_collide(self):
        """The originally-filed form of the defect."""
        s = Simulator.for_date("2024-06-19")
        for t in ("AAAA", "BBBB"):
            s.add_security(t, reference_price=100.0)
            s.submit_order(ticker=t, side=OrderSide.SELL, quantity=1000,
                           price=100.0, trader_id="S")
            s.submit_order(ticker=t, side=OrderSide.BUY, quantity=1000,
                           price=100.0, trader_id="B")
        assert len(s.settlement_engine.obligations) == 4

    def test_trade_ids_are_reproducible_across_identical_runs(self):
        """Counter-derived, not uuid/timestamp.

        See ``TestTheExchangePathIsReproducible`` below for the rest of the
        identity story -- order ids and every timestamp were fixed the same
        way, and for the same reason.
        """
        def run():
            s = Simulator.for_date("2024-06-19")
            s.add_security("MZIM", reference_price=100.0)
            s.submit_order(ticker="MZIM", side=OrderSide.SELL, quantity=1000,
                           price=100.0, trader_id="S")
            s.submit_order(ticker="MZIM", side=OrderSide.BUY, quantity=1000,
                           price=100.0, trader_id="B")
            return sorted(s.settlement_engine.obligations)
        assert run() == run()

    def test_clear_does_not_re_issue_trade_ids(self, sim):
        """The second collision vector.

        ``OrderBook.clear()`` reset the counter to 0 while ``SettlementEngine``
        -- which ``clear_all`` does not touch -- kept the obligations keyed off
        the ids already issued.
        """
        self._cross(sim, 1000)
        first = sorted(sim.settlement_engine.obligations)
        sim.get_security("MZIM").clear_all()
        self._cross(sim, 1000)
        assert len(sim.settlement_engine.obligations) == 4
        assert sorted(sim.settlement_engine.obligations)[:2] == first[:2]


# =============================================================================
# Aging orders
# =============================================================================


@pytest.mark.unit
class TestAgeGtcOrders:
    """It probed ``order.expiry``; ``Order`` has ``expiry_time``."""

    @staticmethod
    def _order(expiry):
        o = Order(
            ticker="AAAA", side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=100, price=10.0, trader_id="X",
            validity=OrderValidity.GTC,
        )
        o.expiry_time = expiry
        return o

    def test_an_expired_order_is_returned(self):
        """Guards against a sweep that cannot sweep: the helper must read
        ``Order.expiry_time``, the attribute orders carry."""
        eng = RegulatoryEngine.for_date("2024-06-19")
        stale = self._order(datetime(2024, 1, 1, 15, 0))
        expired = eng.trading_sessions.age_gtc_orders(
            [stale], datetime(2024, 6, 19, 10, 0)
        )
        assert expired == [stale]

    def test_a_live_order_is_not_returned(self):
        eng = RegulatoryEngine.for_date("2024-06-19")
        live = self._order(datetime(2025, 1, 1, 15, 0))
        assert eng.trading_sessions.age_gtc_orders(
            [live], datetime(2024, 6, 19, 10, 0)
        ) == []

    def test_the_old_attribute_name_exists_nowhere(self):
        """The control. If ``Order`` ever grows an ``expiry``, the original
        implementation would start working and this test loses its meaning."""
        assert "expiry" not in {f.name for f in dataclasses.fields(Order)}

    def test_it_agrees_with_the_live_expiry_mechanism(self):
        """``OrderBook.expire_orders`` is the real sweep; this helper must not
        disagree with it about what "expired" means."""
        eng = RegulatoryEngine.for_date("2024-06-19")
        at = datetime(2024, 6, 19, 10, 0)
        exactly_now = self._order(at)
        assert eng.trading_sessions.age_gtc_orders([exactly_now], at) == [
            exactly_now
        ], "expiry is inclusive (current_time >= expiry_time), as in the book"


# =============================================================================
# Buy-ins
# =============================================================================


@pytest.mark.unit
class TestBuyInNeedsSellers:
    """A buy-in needs sellers; one that cannot execute is rescinded (Rule 6.4.1.6)."""

    @staticmethod
    def _obligation():
        return SettlementObligation(
            trade_id="T1", ticker="AAAA", party_id="S", party_type="SELLER",
            quantity=100, price=10.0, trade_date=date(2024, 6, 19),
            settlement_days=3,
        )

    @staticmethod
    def _processor():
        p = BuyInProcessor()
        p.set_previous_average("AAAA", 10.0)
        return p

    def test_no_sellers_fails_and_rescinds(self):
        """An empty seller list fails the buy-in, and the depository rescinds
        the transaction (Rule 6.4.1.6): terminal, never retried."""
        obl, proc = self._obligation(), self._processor()
        before = obl.settlement_date
        result = proc.execute_buyin(obl, datetime(2024, 6, 24, 11, 30), [])
        assert result.success is False
        assert obl.status.name == "RESCINDED"
        assert obl.rescind_reason == "no_sellers_available"
        assert obl.settlement_date == before
        assert not obl.is_buyin_eligible(datetime(2024, 6, 25, 11, 30))

    def test_sellers_present_executes_at_the_premium(self):
        obl, proc = self._obligation(), self._processor()
        result = proc.execute_buyin(obl, datetime(2024, 6, 24, 11, 30), ["P1"])
        assert result.success is True
        assert result.buyin_price == pytest.approx(10.0 * 1.02)

    def test_the_premium_is_on_the_higher_of_average_and_market(self):
        """Rule 6.4.1.4: 2 % above the previous average price or the prevailing
        market price, whichever is higher."""
        proc = self._processor()
        assert proc.get_buyin_price("AAAA", market_price=12.0) == pytest.approx(12.0 * 1.02)
        assert proc.get_buyin_price("AAAA", market_price=9.0) == pytest.approx(10.0 * 1.02)
        assert proc.get_buyin_price("AAAA") == pytest.approx(10.0 * 1.02)

    def test_an_unmodeled_seller_pool_keeps_the_previous_behavior(self):
        """``None`` vs ``[]`` is the whole contract.

        Making the absent case fail would have turned every existing caller's
        buy-ins into failures overnight.
        """
        obl, proc = self._obligation(), self._processor()
        assert proc.execute_buyin(
            obl, datetime(2024, 6, 24, 11, 30), None
        ).success is True

    def test_statistics_count_buyins_by_ticker(self):
        obl, proc = self._obligation(), self._processor()
        proc.execute_buyin(obl, datetime(2024, 6, 24, 11, 30), ["P1"])
        stats = proc.get_buyin_statistics()
        assert (stats["total_buyins"], stats["successful"]) == (1, 1)
        assert stats["buyins_by_ticker"] == {"AAAA": 1}

    def test_the_simulator_supplies_the_prevailing_price(self):
        """Rule 6.4.1.4 compares with the prevailing market price; for a
        security trading without the daily limit, Rule 6.4.1.5 takes the best
        bid on the normal board instead."""
        from frontier_market.core.simulator import Simulator

        sim = Simulator.for_date("2024-06-19")
        sim.add_security("AAAA", reference_price=10.0)
        sim.start_trading_day()
        sim.set_time(datetime(2024, 6, 19, 10, 0))
        assert sim._buyin_market_prices()["AAAA"] == pytest.approx(10.0)
        sim.submit_order("AAAA", "BUY", 100, price=9.5, trader_id="B")
        sim.regulatory_engine.price_limits.exempt_from_limits("AAAA", "test")
        assert sim._buyin_market_prices()["AAAA"] == pytest.approx(9.5)

    def test_a_rescinded_obligation_is_not_bought_in_again(self):
        """Rescission is terminal: a later buy-in pass leaves it alone."""
        obl, proc = self._obligation(), self._processor()
        proc.execute_buyin(obl, datetime(2024, 6, 24, 11, 30), [])
        results = proc.process_buyins([obl], datetime(2024, 6, 25, 11, 30), {})
        assert results == []
        assert obl.status.name == "RESCINDED"

    def test_process_buyins_threads_the_pool_per_ticker(self):
        """A ticker MISSING from a supplied map means no sellers for it --
        which is the point of supplying the map at all."""
        obl, proc = self._obligation(), self._processor()
        results = proc.process_buyins(
            [obl], datetime(2024, 6, 24, 11, 30), available_sellers={},
        )
        assert len(results) == 1 and results[0].success is False


# =============================================================================
# GTD
# =============================================================================


@pytest.mark.unit
class TestGtdIsSubmittable:
    """GTD orders carry their target, so they can be submitted.

    ``calculate_order_expiry(validity=GTD)`` needs a target date; ``Order``
    carries one (``gtd_date``) and ``OrderBook.submit_order`` passes it.
    """

    def test_a_gtd_order_submits_and_expires_at_its_target(self, book):
        order, _ = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=1000,
            price=48.0, trader_id="X", validity=OrderValidity.GTD,
            gtd_date=datetime(2024, 6, 28, 10, 0),
        )
        assert order.status.name != "REJECTED", order.rejection_reason
        assert order.expiry_time.date() == date(2024, 6, 28)

    def test_a_gtd_without_a_target_is_rejected_not_raised(self, book):
        """A bad order is a REJECTED order, like every other invalid order on
        this path -- not an exception escaping the book from three frames down.
        """
        order, trades = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=1000,
            price=48.0, trader_id="X", validity=OrderValidity.GTD,
        )
        assert order.status.name == "REJECTED"
        assert "target date" in order.rejection_reason
        assert trades == []

    def test_a_non_trading_target_rolls_forward(self, book):
        """2024-06-29 is a Saturday. An order must live at least as long as
        the caller asked, so the target rolls to the next session."""
        order, _ = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=1000,
            price=48.0, trader_id="X", validity=OrderValidity.GTD,
            gtd_date=datetime(2024, 6, 29, 10, 0),
        )
        assert order.status.name != "REJECTED", order.rejection_reason
        assert order.expiry_time.date() > date(2024, 6, 29)

    def test_a_past_target_is_rejected(self, book):
        order, _ = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=1000,
            price=48.0, trader_id="X", validity=OrderValidity.GTD,
            gtd_date=datetime(2024, 6, 10, 10, 0),
        )
        assert order.status.name == "REJECTED"

    def test_amending_a_gtd_keeps_its_target(self, book):
        """``amend_order`` re-submits, and ``submit_order`` recomputes
        ``expiry_time``, so the target must travel with the amendment or every
        amendment of a GTD order would be rejected for having no target."""
        order, _ = book.submit_order(
            side=OrderSide.BUY, order_type=OrderType.LIMIT, quantity=1000,
            price=48.0, trader_id="X", validity=OrderValidity.GTD,
            gtd_date=datetime(2024, 6, 28, 10, 0),
        )
        amended, _ = book.amend_order(order.order_id, new_price=47.0)
        assert amended is not None and amended.status.name != "REJECTED"
        assert amended.gtd_date == datetime(2024, 6, 28, 10, 0)
        assert amended.expiry_time.date() == date(2024, 6, 28)


# =============================================================================
# Market-type orders and prices
# =============================================================================


@pytest.mark.unit
class TestMarketOrdersCannotCarryALimit:
    """A market-type order that fills through a supplied price is correct.

    A ``MITO`` (market if touched, Rule 5.8) is entered as a market order once
    its trigger is touched, so it has no limit either. A buy filling at an ask
    of 200 against a supplied price of 100 is correct. Accepting the price and
    discarding it would read as a limit that does not bind, so the price is
    refused.
    """

    @pytest.mark.parametrize("order_type", [OrderType.MARKET, OrderType.MITO])
    def test_a_price_on_a_pure_market_order_is_refused(self, order_type):
        with pytest.raises(ValueError, match="cannot carry a limit"):
            Order(
                ticker="AAAA", side=OrderSide.BUY, order_type=order_type,
                quantity=100, price=100.0, trader_id="X",
            )

    @pytest.mark.parametrize("order_type", [OrderType.MARKET, OrderType.MITO])
    def test_without_a_price_they_are_fine(self, order_type):
        trigger = {"stop_price": 95.0} if order_type == OrderType.MITO else {}
        assert Order(
            ticker="AAAA", side=OrderSide.BUY, order_type=order_type,
            quantity=100, trader_id="X", **trigger,
        ).price is None

    def test_a_mito_needs_its_trigger(self):
        with pytest.raises(ValueError, match="trigger price"):
            Order(
                ticker="AAAA", side=OrderSide.BUY, order_type=OrderType.MITO,
                quantity=100, trader_id="X",
            )

    def test_the_other_market_family_types_still_take_a_price(self):
        """The asymmetry is real, not an oversight, which is why the rule above
        is narrow: ``MFLO`` requires a price (its remainder rests there),
        and ``MARKET_TO_LIMIT`` reads ``price`` in its no-execution fallback.
        "Market type" does not uniformly mean "price is ignored".
        """
        for order_type in (
            OrderType.MFLO, OrderType.MARKET_TO_LIMIT, OrderType.MFMO,
        ):
            assert Order(
                ticker="AAAA", side=OrderSide.BUY, order_type=order_type,
                quantity=100, price=100.0, trader_id="X",
            ).price == 100.0


# =============================================================================
# The premise this whole module rests on
# =============================================================================


@pytest.mark.unit
def test_the_daily_loop_does_not_import_the_exchange_path():
    """Why none of the above can move a ``FROZEN_DEFAULTS`` fingerprint.

    ``simulation.MarketSimulation`` is tape-driven and shares none of this
    machinery -- a design decision (the daily loop's exact-counterfactual
    property, from 11 September 2006, depends on participants not moving each
    other's prices). Asserted
    rather than assumed, because the day it stops being true every test in
    this file changes meaning.
    """
    import ast
    import pathlib

    loop = pathlib.Path(__file__).resolve().parents[2] / "simulation" / "loop.py"
    tree = ast.parse(loop.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module)
            for alias in node.names:
                imported.add(f"{node.module}.{alias.name}")
        elif isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)

    forbidden = {"simulator", "Simulator", "boards", "BoardManager", "settlement"}
    hits = sorted(
        name for name in imported
        if any(part in forbidden for part in name.split("."))
    )
    assert not hits, (
        f"simulation/loop.py now imports the order-book exchange path ({hits}). "
        f"The two execution models are intentionally separate; see "
        f"core/intraday_session.py's SCOPE note."
    )


# =============================================================================
# Reproducibility
# =============================================================================


@pytest.mark.unit
class TestTheExchangePathIsReproducible:
    """Two identical scripted runs must produce identical everything.

    Order ids, ``Order.last_update_time`` and ``SettlementObligation``'s
    ``created_at`` / ``settled_at`` are derived, not ``uuid4()`` or
    ``datetime.now()``. The ids are not private -- they propagate into
    ``Trade.buyer_order_id`` / ``seller_order_id`` -- so with random ids
    nothing downstream of a fill could be diffed against another run. As for
    ``EventLog``'s ``run_id`` / ``event_id``: **derive, do not randomize**.
    """

    @staticmethod
    def _run():
        sim = Simulator.for_date("2024-06-19")
        for t in ("MZIM", "KIBE"):
            sim.add_security(t, reference_price=100.0)
            sim.submit_order(ticker=t, side=OrderSide.SELL, quantity=1000,
                             price=100.0, trader_id="S")
            sim.submit_order(ticker=t, side=OrderSide.BUY, quantity=600,
                             price=100.0, trader_id="B")
            sim.submit_order(ticker=t, side=OrderSide.BUY, quantity=50,
                             price=99.0, trader_id="B2")
        return sim

    @staticmethod
    def _identity(sim):
        books = [bk for bm in sim.securities.values() for bk in bm.boards.values()]
        return {
            "orders": sorted(o.order_id for bk in books for o in bk.orders.values()),
            "trades": sorted(t.trade_id for bk in books for t in bk.trades),
            "updates": sorted(
                str(o.last_update_time) for bk in books for o in bk.orders.values()
            ),
            "obligations": sorted(
                (k, str(v.created_at))
                for k, v in sim.settlement_engine.obligations.items()
            ),
        }

    def test_two_identical_runs_agree_on_every_identity(self):
        assert self._identity(self._run()) == self._identity(self._run())

    def test_order_ids_are_readable_and_book_scoped(self):
        ids = self._identity(self._run())["orders"]
        assert ids, "no orders were registered"
        assert all(i.startswith("O-") for i in ids)
        # Book-scoped, so two boards of one ticker cannot collide -- the same
        # property the trade-id fix established.
        assert len(set(ids)) == len(ids)
        assert any(":NORMAL-" in i for i in ids)

    def test_no_stamp_comes_from_the_wall_clock(self):
        """Every timestamp must sit on the simulated date: a 1935 order must not
        carry a present-day update time.
        """
        sim = self._run()
        books = [bk for bm in sim.securities.values() for bk in bm.boards.values()]
        stamps = [o.last_update_time for bk in books for o in bk.orders.values()]
        assert stamps, "no orders were touched"
        for stamp in stamps:
            if stamp is not None:
                assert stamp.date() == date(2024, 6, 19), stamp
        for obligation in sim.settlement_engine.obligations.values():
            assert obligation.created_at.date() == date(2024, 6, 19)

    def test_a_pre_electronic_era_is_stamped_in_its_own_era(self):
        """The control that would catch a wall clock hiding behind a default."""
        sim = Simulator.for_date("1935-06-17")
        sim.add_security("MZIM", reference_price=100.0)
        sim.submit_order(ticker="MZIM", side=OrderSide.BUY, quantity=100,
                         price=100.0, trader_id="B")
        for obligation in sim.settlement_engine.obligations.values():
            assert obligation.created_at.year == 1935, obligation.created_at

    def test_for_date_seeds_the_engine_clock(self):
        """``RegulatoryEngine.for_date`` seeds ``current_datetime`` from its
        date, so an engine built for 1954 runs 1954's rules on a 1954 date."""
        eng = RegulatoryEngine.for_date("1954-06-17")
        assert eng.current_datetime.date() == date(1954, 6, 17)

    def test_an_order_built_outside_a_book_is_still_deterministic(self):
        """The OTC dealer path and tests construct orders directly, so the
        default must not fall back to randomness either."""
        def mk():
            return Order(
                ticker="AAAA", side=OrderSide.BUY, order_type=OrderType.LIMIT,
                quantity=100, price=10.0, trader_id="X",
                submit_time=datetime(2024, 6, 19, 10, 0),
            )
        assert mk().order_id == mk().order_id

    def test_different_orders_still_get_different_ids(self):
        """Determinism must not collapse into collision."""
        def mk(qty):
            return Order(
                ticker="AAAA", side=OrderSide.BUY, order_type=OrderType.LIMIT,
                quantity=qty, price=10.0, trader_id="X",
                submit_time=datetime(2024, 6, 19, 10, 0),
            )
        assert mk(100).order_id != mk(200).order_id

    def test_the_dealer_path_is_reproducible_too(self):
        """OTC_DEALER builds its Order directly rather than through a book."""
        def run():
            sim = Simulator.for_date("1935-06-17")
            sim.add_security("MZIM", reference_price=100.0)
            _, order, trades = sim.submit_order(
                ticker="MZIM", side=OrderSide.BUY, quantity=100,
                price=100.0, trader_id="B",
            )
            return order.order_id, [t.trade_id for t in trades]
        assert run() == run()

    def test_no_wall_clock_remains_in_the_orderbook_package(self):
        """The general guard. A single reintroduced ``datetime.now()`` undoes
        every assertion above, and would be invisible until someone diffed two
        runs."""
        import pathlib

        pkg = pathlib.Path(__file__).resolve().parents[1] / "orderbook"
        offenders = [
            f"{path.name}:{n}"
            for path in sorted(pkg.glob("*.py"))
            for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
            if "datetime.now()" in line and not line.strip().startswith("#")
            and "default_factory" not in line
        ]
        assert not offenders, (
            f"wall-clock reads reintroduced in core/orderbook: {offenders}"
        )
