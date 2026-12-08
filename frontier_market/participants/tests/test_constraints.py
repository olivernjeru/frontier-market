"""Unit tests for ConstraintSet pre-trade checks."""

from __future__ import annotations

from datetime import date

from frontier_market.participants.substrate.account import Account
from frontier_market.participants.substrate.constraints import ConstraintSet
from frontier_market.participants.substrate.order_intent import OrderIntent
from frontier_market.core.orderbook.order import OrderSide


def _acct(cash: float = 1_000_000.0) -> Account:
    return Account(participant_id="p", initial_cash=cash)


def test_position_limit_rejects_oversized_buy():
    cs = ConstraintSet(max_position_pct=0.05)
    a = _acct()
    big = OrderIntent("MZIM", OrderSide.BUY, 2000, price=50.0)  # 100k = 10%
    assert not cs.check_order(big, a, {"MZIM": 50.0})
    small = OrderIntent("MZIM", OrderSide.BUY, 500, price=50.0)  # 25k = 2.5%
    assert cs.check_order(small, a, {"MZIM": 50.0})


def test_short_sell_gate():
    a = _acct()
    intent = OrderIntent("MZIM", OrderSide.SELL, 100, price=50.0)
    no_short = ConstraintSet(can_short_sell=False)
    assert not no_short.check_order(intent, a, {"MZIM": 50.0})  # nothing settled
    yes_short = ConstraintSet(can_short_sell=True, max_position_pct=1.0)
    assert yes_short.check_order(intent, a, {"MZIM": 50.0})


def test_approval_threshold():
    cs = ConstraintSet(max_position_pct=1.0, approval_threshold_fmu=10_000)
    a = _acct()
    big = OrderIntent("MZIM", OrderSide.BUY, 1000, price=50.0)  # 50k > 10k
    assert not cs.check_order(big, a, {"MZIM": 50.0})


def test_sector_limit():
    cs = ConstraintSet(max_position_pct=1.0, max_sector_pct=0.30)
    a = _acct()
    a.apply_buy("MZIM", 5000, 50.0, fee=0.0, trade_date=date(2024, 1, 2))  # 250k banking
    sector_map = {"MZIM": "BANKING", "KIBE": "BANKING"}
    # Adding 100k more banking -> 350k = 35% > 30%
    intent = OrderIntent("KIBE", OrderSide.BUY, 2000, price=50.0)
    assert not cs.check_order(intent, a, {"MZIM": 50.0, "KIBE": 50.0}, sector_map=sector_map)


def test_tier_exposure_limit():
    cs = ConstraintSet(max_position_pct=1.0, max_tier_exposure={"TIER_3": 0.20})
    a = _acct()
    tier_map = {"SIMB": "TIER_3"}
    # 300k in a TIER_3 name -> 30% > 20%
    intent = OrderIntent("SIMB", OrderSide.BUY, 6000, price=50.0)
    assert not cs.check_order(intent, a, {"SIMB": 50.0}, tier_map=tier_map)
    small = OrderIntent("SIMB", OrderSide.BUY, 2000, price=50.0)  # 100k = 10%
    assert cs.check_order(small, a, {"SIMB": 50.0}, tier_map=tier_map)


# ------------------------------------------------- limits with open orders
# Each open order is assumed to fill: orders that fit a limit one at a time
# must not exceed it together.
PX = {"MZIM": 50.0, "KIBE": 50.0, "SIMB": 50.0, "KAPA": 50.0}


def test_open_buys_count_toward_the_position_limit():
    cs = ConstraintSet(max_position_pct=0.05)                   # 50k on 1M
    a = _acct()
    buy = OrderIntent("MZIM", OrderSide.BUY, 600, price=50.0)  # 30k
    assert cs.check_order(buy, a, PX)
    assert not cs.check_order(buy, a, PX, open_intents=[buy])  # 60k together
    # Open sells in the name and buys in other names do not count.
    others = [OrderIntent("MZIM", OrderSide.SELL, 600, price=50.0),
              OrderIntent("KIBE", OrderSide.BUY, 600, price=50.0)]
    assert cs.check_order(buy, a, PX, open_intents=others)


def test_open_sells_count_toward_a_short_position_limit():
    cs = ConstraintSet(can_short_sell=True, max_position_pct=0.05)
    a = _acct()
    sell = OrderIntent("MZIM", OrderSide.SELL, 600, price=50.0)  # 30k short
    assert cs.check_order(sell, a, PX)
    assert not cs.check_order(sell, a, PX, open_intents=[sell])


def test_open_buys_count_toward_sector_and_tier_limits():
    a = _acct()
    open_buy = [OrderIntent("KIBE", OrderSide.BUY, 4000, price=50.0)]   # 200k
    new = OrderIntent("MZIM", OrderSide.BUY, 2400, price=50.0)          # 120k
    sectors = ConstraintSet(max_position_pct=1.0, max_sector_pct=0.30)
    sector_map = {"MZIM": "BANKING", "KIBE": "BANKING"}
    assert sectors.check_order(new, a, PX, sector_map=sector_map)
    assert not sectors.check_order(new, a, PX, sector_map=sector_map,
                                   open_intents=open_buy)               # 320k > 300k
    tiers = ConstraintSet(max_position_pct=1.0, max_tier_exposure={"TIER_3": 0.30})
    tier_map = {"MZIM": "TIER_3", "KIBE": "TIER_3"}
    assert tiers.check_order(new, a, PX, tier_map=tier_map)
    assert not tiers.check_order(new, a, PX, tier_map=tier_map, open_intents=open_buy)


def test_can_short_false_overrides_the_archetype():
    # The archetype may short, but the run has no securities-lending market.
    a = _acct()
    sell = OrderIntent("MZIM", OrderSide.SELL, 100, price=50.0)
    cs = ConstraintSet(can_short_sell=True)
    assert cs.check_order(sell, a, PX)
    assert not cs.check_order(sell, a, PX, can_short=False)


def test_sell_gate_counts_only_free_settled_shares():
    a = _acct()
    a.apply_buy("MZIM", 1000, 50.0, fee=0.0, trade_date=date(2024, 1, 2))
    a.process_settlements(date(2024, 1, 5))
    a.hold("MZIM", shares=700)                    # an open sell holds 700
    cs = ConstraintSet(max_position_pct=1.0)
    assert not cs.check_order(OrderIntent("MZIM", OrderSide.SELL, 400, price=50.0), a, PX)
    assert cs.check_order(OrderIntent("MZIM", OrderSide.SELL, 300, price=50.0), a, PX)


# ------------------------------------------- sector and tier totals with shorts
# Gross by default: every position counts at its absolute value. Net for a
# market-neutral book: longs and shorts offset, as the concentration monitor
# measures them.
LS_PX = {"AAA": 100.0, "BBB": 100.0}
LS_SECTORS = {"AAA": "BANK", "BBB": "BANK"}


def _long_short_book() -> Account:
    """Long 2,000 AAA and short 2,000 BBB, one sector; equity exactly 1,000,000."""
    a = _acct()
    assert a.apply_buy("AAA", 2000, 100.0, fee=0.0, trade_date=date(2024, 1, 2))
    assert a.apply_short_open("BBB", 2000, 100.0, fee=0.0, collateral=220_000.0)
    assert a.equity(LS_PX) == 1_000_000.0
    return a


def _limits(cap: float, market_neutral: bool = False) -> ConstraintSet:
    return ConstraintSet(max_position_pct=1.0, max_sector_pct=cap,
                         can_short_sell=True, market_neutral=market_neutral)


BUY_AAA = OrderIntent("AAA", OrderSide.BUY, 1000, price=100.0)
SHORT_BBB = OrderIntent("BBB", OrderSide.SELL, 1000, price=100.0)


def test_gross_counts_both_legs_whichever_is_traded():
    a = _long_short_book()
    for order in (BUY_AAA, SHORT_BBB):          # 300,000 + 200,000 either way
        assert not _limits(0.25).check_order(order, a, LS_PX, sector_map=LS_SECTORS)
        assert _limits(0.55).check_order(order, a, LS_PX, sector_map=LS_SECTORS)


def test_a_market_neutral_book_nets_its_legs():
    a = _long_short_book()
    for order in (BUY_AAA, SHORT_BBB):          # |300,000 - 200,000| either way
        assert _limits(0.25, market_neutral=True).check_order(
            order, a, LS_PX, sector_map=LS_SECTORS)
    big = OrderIntent("AAA", OrderSide.BUY, 3000, price=100.0)   # 500,000 - 200,000
    assert not _limits(0.25, market_neutral=True).check_order(
        big, a, LS_PX, sector_map=LS_SECTORS)


def test_open_short_sells_in_other_names_count():
    """Shorts placed one at a time cannot exceed the cap together."""
    a = _acct()
    short_aaa = OrderIntent("AAA", OrderSide.SELL, 1500, price=100.0)   # 150,000
    short_bbb = OrderIntent("BBB", OrderSide.SELL, 1500, price=100.0)
    gross = _limits(0.25)
    assert gross.check_order(short_bbb, a, LS_PX, sector_map=LS_SECTORS)
    assert not gross.check_order(short_bbb, a, LS_PX, sector_map=LS_SECTORS,
                                 open_intents=[short_aaa])              # 300,000
    # Net, two shorts add up, while an open buy against the short offsets it.
    net = _limits(0.25, market_neutral=True)
    assert not net.check_order(short_bbb, a, LS_PX, sector_map=LS_SECTORS,
                               open_intents=[short_aaa])
    buy_aaa = OrderIntent("AAA", OrderSide.BUY, 1500, price=100.0)
    assert net.check_order(short_bbb, a, LS_PX, sector_map=LS_SECTORS,
                           open_intents=[buy_aaa])
    assert not gross.check_order(short_bbb, a, LS_PX, sector_map=LS_SECTORS,
                                 open_intents=[buy_aaa])


def test_tier_totals_follow_the_same_rule():
    a = _long_short_book()
    tiers = {"AAA": "TIER_1", "BBB": "TIER_1"}
    gross = ConstraintSet(max_position_pct=1.0, can_short_sell=True,
                          max_tier_exposure={"TIER_1": 0.25})
    net = ConstraintSet(max_position_pct=1.0, can_short_sell=True, market_neutral=True,
                        max_tier_exposure={"TIER_1": 0.25})
    assert not gross.check_order(BUY_AAA, a, LS_PX, tier_map=tiers)
    assert net.check_order(BUY_AAA, a, LS_PX, tier_map=tiers)
