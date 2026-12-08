"""The call-over eras' daily limit, market orders after a session without trades,
and the intraday call-over day.

On the trading floor a quotation moved at most 15 % from the opening bid or offer in
a day; FME applies 15 % in every call-over era (sources document, section 2.1).
Rules 5.10.3 and 5.10.7: where no trade was concluded in the previous session, the
trading system accepts no market order. A call-over day has no continuous phase, so
its price moves at the calls.
"""

from __future__ import annotations

import math
from datetime import date

import pytest

from frontier_market.core.regulatory.board_lots import BoardType
from frontier_market.core.regulatory.engine import RegulatoryEngine
from frontier_market.core.regulatory.era_profile import normal_board_limit_on
from frontier_market.core.regulatory.price_limits import PriceLimitRules
from frontier_market.core.regulatory.timeline import get_timeline
from frontier_market.synthetic.intraday.bars import build_intraday_bars
from frontier_market.synthetic.intraday.price_path import simulate_intraday_path
from frontier_market.synthetic.intraday.sessions import SessionPhase
from frontier_market.synthetic.intraday.volume_profile import make_volume_profile
from frontier_market.synthetic.news import NewsEvent, NewsImpactPath
from frontier_market.synthetic.prices import PriceSimulator
from frontier_market.synthetic.securities import SyntheticSecuritiesFactory
from frontier_market.synthetic.world import SyntheticMarket

_CALL_OVER_DAY = date(1985, 3, 5)
_CONTINUOUS_DAY = date(2024, 6, 19)


@pytest.fixture(scope="module")
def security():
    return SyntheticSecuritiesFactory(seed=3).generate(1)[0]


@pytest.mark.unit
class TestTheCallOverErasLimit:
    @pytest.mark.parametrize(
        "on,limit",
        [
            (date(1953, 12, 31), 0.10),   # the dealer era (stylized)
            (date(1954, 1, 1), 0.15),     # the first call-over era
            (date(1991, 11, 1), 0.15),    # the open-outcry floor
            (date(2006, 9, 10), 0.15),    # the last call-over day
            (date(2006, 9, 11), 0.10),    # continuous trading (Rule 5.10.1)
            (date(2024, 6, 19), 0.10),
        ],
    )
    def test_the_limit_by_date(self, on, limit):
        assert normal_board_limit_on(on) == limit
        assert get_timeline(on).normal_board_limit_pct == limit

    def test_the_order_book_band_follows_the_era(self):
        for on, inside, outside in ((date(1985, 3, 5), 114.0, 116.0),
                                    (date(2024, 6, 19), 109.0, 111.0)):
            rules = PriceLimitRules(timeline=get_timeline(on))
            rules.previous_closes["AAA"] = 100.0
            assert rules.check_price("AAA", inside, BoardType.NORMAL)[0], on
            assert not rules.check_price("AAA", outside, BoardType.NORMAL)[0], on

    @pytest.mark.parametrize("on,clears", [(date(1985, 6, 17), True),
                                           (date(2024, 6, 19), False)])
    def test_the_order_book_call_clears_inside_the_eras_limit(self, on, clears):
        """The auction's price search takes the band validation applies.

        The only crossing lies 12 to 13 % above the reference: inside a call-over
        era's 15 %, outside the continuous eras' 10 %. Where it clears, the tie
        between 112 and 113 goes to the price nearer the reference.
        """
        from datetime import datetime

        from frontier_market.core.orderbook.matching import MatchingEngine
        from frontier_market.core.orderbook.order import OrderSide, OrderType

        eng = MatchingEngine()
        eng.set_time(datetime(on.year, on.month, on.day, 10, 0))
        eng.start_auction()
        eng.submit_order(ticker="AAA", side=OrderSide.SELL, order_type=OrderType.LIMIT,
                         quantity=1000, price=112.0, trader_id="S")
        eng.submit_order(ticker="AAA", side=OrderSide.BUY, order_type=OrderType.LIMIT,
                         quantity=1000, price=113.0, trader_id="B")
        result = eng.run_call_over(["AAA"], reference_prices={"AAA": 100.0})["AAA"]
        if clears:
            assert result.matched_quantity == 1000
            assert result.equilibrium_price == pytest.approx(112.0)
        else:
            assert result.matched_quantity == 0
            assert result.equilibrium_price is None

    def test_the_daily_path_clamps_at_the_eras_limit(self, security):
        n, day = 20, 8
        jump = [0.0] * n
        jump[day] = math.log(1.35)
        impact = NewsImpactPath(
            n_days=n, drift_add={security.ticker: [0.0] * n},
            vol_mult={security.ticker: [1.0] * n}, jump={security.ticker: jump},
        )
        for start, limit in ((date(1985, 3, 4), 0.15), (date(2024, 1, 2), 0.10)):
            bars = PriceSimulator(seed=3).simulate(
                [security], n_days=n, start_date=start, news_impact=impact,
            )[security.ticker]
            assert bars[day].close / bars[day - 1].close - 1.0 == pytest.approx(limit, abs=1e-9)


@pytest.mark.unit
class TestNoMarketOrderAfterASessionWithoutTrades:
    def test_the_rule_needs_a_previous_session(self):
        rules = PriceLimitRules()
        assert not rules.market_orders_refused("AAA")
        rules.start_new_session(date(2024, 6, 18))
        assert not rules.market_orders_refused("AAA")

    def test_a_security_untraded_in_the_previous_session_is_refused(self):
        rules = PriceLimitRules()
        rules.start_new_session(date(2024, 6, 18))
        rules.record_trade("AAA", date(2024, 6, 18))
        rules.start_new_session(date(2024, 6, 19))
        assert not rules.market_orders_refused("AAA")
        assert rules.market_orders_refused("BBB")

    def test_a_new_listing_is_not_refused(self):
        rules = PriceLimitRules()
        rules.start_new_session(date(2024, 6, 18))
        rules.start_new_session(date(2024, 6, 19))
        rules.add_newly_listed("NEW")
        assert not rules.market_orders_refused("NEW")

    def _engine(self, on):
        engine = RegulatoryEngine.for_date(on)
        engine.price_limits.previous_closes["AAA"] = 100.0
        engine.price_limits.start_new_session(date(on.year, on.month, on.day - 1))
        engine.price_limits.start_new_session(on)
        return engine

    def test_validation_refuses_a_market_order_only(self):
        engine = self._engine(date(2024, 6, 19))
        market = engine.validate_order("AAA", 100, 0.0, is_market_order=True, check_session=False)
        limit = engine.validate_order("AAA", 100, 100.0, check_session=False)
        assert not market.is_valid
        assert any("Rule 5.10.7" in e for e in market.errors)
        assert limit.is_valid, limit.errors

    def test_the_rule_is_the_trading_systems(self):
        # No trading system before 11 September 2006: the call-over takes the order.
        engine = self._engine(date(1985, 3, 6))
        result = engine.validate_order("AAA", 100, 0.0, is_market_order=True, check_session=False)
        assert not any("Rule 5.10.7" in e for e in result.errors)


@pytest.mark.unit
class TestTheCallOverDay:
    def test_the_calls_move_the_price(self, security):
        moved = 0
        for seed in range(20):
            path = simulate_intraday_path(security, _CALL_OVER_DAY, previous_close=50.0, seed=seed)
            calls = [b for b in path.bars if b.phase in (SessionPhase.OPENING_AUCTION,
                                                         SessionPhase.CLOSING_AUCTION)]
            assert len(calls) == 2
            assert not any(b.phase == SessionPhase.CONTINUOUS for b in path.bars)
            moved += calls[-1].mid != 50.0
        assert moved >= 15

    def test_a_call_over_day_carries_a_days_variance(self, security):
        # The path's default annual volatility, 18 %; at 19 the floor's tick is
        # 0.05, small against a day's move.
        sigma_day = 0.18 / math.sqrt(252)
        rets = []
        for seed in range(400):
            path = simulate_intraday_path(security, _CALL_OVER_DAY, previous_close=19.0, seed=seed)
            rets.append(math.log(path.bars[-1].mid / 19.0))
        mean = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - mean) ** 2 for r in rets) / (len(rets) - 1))
        assert sd == pytest.approx(sigma_day, rel=0.15)

    def test_a_continuous_days_auctions_do_not_draw(self, security):
        path = simulate_intraday_path(security, _CONTINUOUS_DAY, previous_close=50.0, seed=1)
        first_cont = next(i for i, b in enumerate(path.bars) if b.phase == SessionPhase.CONTINUOUS)
        opening = [b for b in path.bars[:first_cont] if b.phase == SessionPhase.OPENING_AUCTION]
        assert opening and all(b.mid == 50.0 for b in opening)

    def test_the_announcement_exemption_reaches_the_auction_prints(self, security):
        day = _CONTINUOUS_DAY
        path = simulate_intraday_path(security, day, previous_close=50.0, seed=2,
                                      jump=math.log(1.40), price_limit_applies=False)
        vol = make_volume_profile(security, day, daily_volume=10_000, seed=2)
        free = build_intraday_bars(path, vol, previous_close=50.0, price_limit_applies=False)
        held = build_intraday_bars(path, vol, previous_close=50.0)
        close = [b for b in free.bars if b.phase == SessionPhase.CLOSING_AUCTION][0].close
        held_close = [b for b in held.bars if b.phase == SessionPhase.CLOSING_AUCTION][0].close
        assert close > 50.0 * 1.10 + 1e-9
        assert held_close == pytest.approx(55.0)


@pytest.mark.slow
def test_an_intraday_world_trades_the_daily_paths_days():
    kw = dict(seed=0, n_securities=30, n_days=15, start_date=date(1985, 3, 1))
    intraday = SyntheticMarket.generate(**kw)
    daily = SyntheticMarket.generate(daily_only=True, **kw)
    days = [b.date for b in next(iter(intraday.prices.values()))]
    assert days == [b.date for b in next(iter(daily.prices.values()))]
    assert all(d.weekday() < 5 for d in days)


@pytest.mark.slow
def test_an_intraday_worlds_close_takes_the_announcement_exemption():
    """The issuer's own announcement lifts the limit for the whole session, the
    closing print included (Rule 5.10.5(i)); the same jump as sector news does not."""
    kw = dict(seed=0, n_securities=6, n_days=6, start_date=date(2024, 6, 3),
              build_indices=False)
    base = SyntheticMarket.generate(**kw)
    sec = base.securities[0]
    day = [b.date for b in base.prices[sec.ticker]][3]

    def move(scope):
        event = NewsEvent(
            event_id="test", date=day, scope=scope, kind="material_information", surprise=1.0,
            drift_shift=0.0, vol_mult=1.0, jump=math.log(1.40), decay_days=1,
            headline="results", ticker=sec.ticker if scope == "firm" else None,
            sector=sec.sector if scope == "sector" else None,
        )
        bars = SyntheticMarket.generate(extra_news_events=[event], **kw).prices[sec.ticker]
        i = [b.date for b in bars].index(day)
        return bars[i].close / bars[i - 1].close - 1.0

    assert move("firm") > 0.20
    assert move("sector") <= 0.10 + 1e-9

