"""Unit tests for the BuybackIssuerKit behavior."""

from __future__ import annotations

from datetime import date, timedelta

from frontier_market.core.corporate_actions import BuybackProgram
from frontier_market.participants.behaviors.base import MarketView
from frontier_market.participants.kits.buyback_issuer.kit import (
    BuybackIssuerKit,
)
from frontier_market.participants.registry import get_participant_registry
from frontier_market.participants.substrate.account import Account
from frontier_market.participants.substrate.portfolio import Portfolio

TICKER = "ABC"
ARCH = get_participant_registry().archetype("issuer")


def _program(commencement=date(2024, 1, 1), adv=100_000, shares=10_000_000):
    return BuybackProgram(
        ticker=TICKER,
        commencement_date=commencement,
        shares_class_total=shares,
        nominal_value=5.0,
        avg_daily_volume_4w=adv,
    )


def _view(d, price=50.0, history=None):
    return MarketView(
        prices={TICKER: price},
        tickers=[TICKER],
        history={TICKER: history or [price] * 30},
        current_date=d,
    )


def _decide(kit, account, view):
    return kit.decide(ARCH, account, Portfolio(account), view)


def test_inert_without_program():
    kit = BuybackIssuerKit()  # no ticker / program bound
    acct = Account(participant_id="x", initial_cash=1e9)
    assert _decide(kit, acct, _view(date(2024, 6, 1))) == []


def test_emits_capped_marketable_buy_in_window():
    prog = _program()
    kit = BuybackIssuerKit(TICKER, prog)
    acct = Account(participant_id="issuer_ABC", initial_cash=1e9)
    intents = _decide(kit, acct, _view(date(2024, 6, 1), price=50.0))
    assert len(intents) == 1
    oi = intents[0]
    assert oi.is_buy and oi.ticker == TICKER
    # Daily cap (25% of 100k ADV) binds since cash is ample.
    assert oi.quantity == prog.daily_volume_limit == 25_000
    # Marketable but capped by (<= 10% above 30-day VWAP of 50 -> 55).
    assert 50.0 <= oi.price <= prog.max_buyback_price(50.0)


def test_no_buy_in_blackout():
    prog = _program()
    prog.add_blackout(date(2024, 6, 30))  # 14-day window before 2024-06-30
    kit = BuybackIssuerKit(TICKER, prog)
    acct = Account(participant_id="i", initial_cash=1e9)
    assert _decide(kit, acct, _view(date(2024, 6, 20))) == []  # inside blackout
    assert _decide(kit, acct, _view(date(2024, 6, 1))) != []   # outside blackout


def test_no_buy_outside_window():
    prog = _program(commencement=date(2024, 1, 1))
    kit = BuybackIssuerKit(TICKER, prog)
    acct = Account(participant_id="i", initial_cash=1e9)
    assert _decide(kit, acct, _view(date(2023, 12, 31))) == []          # before start
    assert _decide(kit, acct, _view(prog.expiry_date + timedelta(days=1))) == []  # after expiry


def test_no_buy_without_date():
    kit = BuybackIssuerKit(TICKER, _program())
    acct = Account(participant_id="i", initial_cash=1e9)
    view = MarketView(prices={TICKER: 50.0}, tickers=[TICKER], history={TICKER: [50.0] * 30})
    assert _decide(kit, acct, view) == []  # current_date is None


def test_respects_treasury_cap():
    prog = _program()
    # Drive treasury to one daily-cap below the 10% limit: only that remainder buyable.
    prog.treasury_shares = prog.treasury_limit - 1_000
    kit = BuybackIssuerKit(TICKER, prog)
    acct = Account(participant_id="i", initial_cash=1e9)
    intents = _decide(kit, acct, _view(date(2024, 6, 1)))
    assert intents and intents[0].quantity == 1_000


def test_affordability_limits_quantity():
    prog = _program()
    kit = BuybackIssuerKit(TICKER, prog)
    # Only enough cash for ~100 shares at ~50 (well under the 25k daily cap).
    acct = Account(participant_id="i", initial_cash=5_050.0)
    intents = _decide(kit, acct, _view(date(2024, 6, 1), price=50.0))
    assert intents and 0 < intents[0].quantity < 200


def test_deterministic():
    prog = _program()
    acct = Account(participant_id="i", initial_cash=1e9)
    a = _decide(BuybackIssuerKit(TICKER, prog), acct, _view(date(2024, 6, 1)))
    b = _decide(BuybackIssuerKit(TICKER, _program()), Account(participant_id="i", initial_cash=1e9),
                _view(date(2024, 6, 1)))
    assert [(o.ticker, o.quantity, o.price) for o in a] == [(o.ticker, o.quantity, o.price) for o in b]
