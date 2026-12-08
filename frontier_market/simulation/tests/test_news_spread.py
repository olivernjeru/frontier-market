"""News-day effects reachable from build_scenario: the tape's news settings
(``news_config``) and the half-spread widening on a security's news days
(``news_spread_widening`` -> ``MarketSimulation.spread_multipliers``)."""

from __future__ import annotations

import pytest

from frontier_market.core.orderbook.order import OrderSide
from frontier_market.participants.substrate.order_intent import OrderIntent
from frontier_market.simulation.scenario import build_scenario
from frontier_market.synthetic.news import NewsConfig

_SMALL = dict(seed=3, n_days=40, n_securities=30, domestic_per_archetype=1, news=True)


def test_widening_applies_on_the_news_day_of_that_security_only():
    sim = build_scenario(news_spread_widening=1.0, **_SMALL).simulation
    mults = sim._spread_multipliers
    assert mults and all(v > 1.0 for m in mults.values() for v in m.values())
    i = next(k for k, d in enumerate(sim.tape.dates) if d in mults)
    d = sim.tape.dates[i]
    ticker = next(iter(mults[d]))
    other = next(t for t in sim.tape.tickers if t not in mults[d])
    prices, volumes = sim.tape.prices_at(i), sim.tape.volumes_at(i)

    def buy_price(t, table):
        sim._spread_multipliers = table
        return sim._execution_price(
            OrderIntent(ticker=t, side=OrderSide.BUY, quantity=100), prices, volumes, d=d)

    widened, plain = buy_price(ticker, mults), buy_price(ticker, {})
    assert widened > plain
    assert buy_price(other, mults) == buy_price(other, {})
    # The half-spread alone scales: widened - plain = px * hs * (mult - 1).
    hs = (plain - buy_price(ticker, {d: {ticker: 0.0}})) / prices[ticker]
    assert widened - plain == pytest.approx(prices[ticker] * hs * (mults[d][ticker] - 1.0))


def test_off_by_default_and_identical_tape():
    a = build_scenario(**_SMALL)
    b = build_scenario(news_spread_widening=1.0, **_SMALL)
    assert a.simulation._spread_multipliers == {}
    assert a.tape.closes == b.tape.closes


def test_news_config_reaches_the_tape():
    plain = build_scenario(**_SMALL).tape
    surge = build_scenario(news_config=NewsConfig(news_volume_beta=3.0), **_SMALL).tape
    assert plain.closes == surge.closes
    days = range(len(plain.dates))
    assert any(surge.volumes_at(i) != plain.volumes_at(i) for i in days)
    assert all(
        surge.volumes_at(i)[t] >= plain.volumes_at(i)[t]
        for i in days for t in plain.tickers
    )


@pytest.mark.parametrize("kw, msg", [
    (dict(news_config=NewsConfig()), "news_config requires news=True"),
    (dict(news_spread_widening=1.0), "news_spread_widening requires news=True"),
    (dict(news=True, news_spread_widening=-0.5), "must be >= 0"),
])
def test_invalid_settings_raise(kw, msg):
    with pytest.raises(ValueError, match=msg):
        build_scenario(seed=1, n_days=10, n_securities=10, **kw)
