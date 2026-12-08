"""Tests for the synthetic news engine (news.py) and its price coupling."""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.synthetic.bank import RateSnapshot, SyntheticCentralBank
from frontier_market.synthetic.corporate_actions import (
    CorporateActionsConfig,
    generate_corporate_actions,
)
from frontier_market.synthetic.news import (
    NewsConfig,
    NewsEvent,
    SyntheticNewsEngine,
    compute_news_impacts,
    earnings_surprises_from_events,
    news_events_by_date,
)
from frontier_market.synthetic.prices import PriceSimulator
from frontier_market.synthetic.securities import SyntheticSecuritiesFactory
from frontier_market.synthetic.trading_days import trading_days
from frontier_market.synthetic.world import SyntheticMarket

AXIS = trading_days(date(2024, 1, 1), 300)  # spans FY (Feb 5) + H1 (Aug 5)


@pytest.fixture(scope="module")
def securities():
    return SyntheticSecuritiesFactory(seed=5).generate(8)


class TestEngine:
    def test_deterministic(self, securities):
        rates = SyntheticCentralBank(seed=5).simulate(n_days=300, dates=AXIS)
        a = SyntheticNewsEngine(seed=5).generate(securities, AXIS, policy_rates=rates)
        b = SyntheticNewsEngine(seed=5).generate(securities, AXIS, policy_rates=rates)
        assert a == b
        assert len(a) > 0
        assert all(e.event_id for e in a)
        assert len({e.event_id for e in a}) == len(a)  # ids unique

    def test_kinds_and_scopes(self, securities):
        events = SyntheticNewsEngine(seed=5).generate(securities, AXIS)
        kinds = {e.kind for e in events}
        assert "earnings_fy" in kinds and "earnings_h1" in kinds
        # The 300-weekday axis spans Feb 2024 and Feb 2025 (two FY events
        # per security) but only Aug 2024 (one H1 per security).
        assert sum(e.kind == "earnings_fy" for e in events) == 2 * len(securities)
        assert sum(e.kind == "earnings_h1" for e in events) == len(securities)
        for e in events:
            assert -1.0 <= e.surprise <= 1.0
            assert e.vol_mult >= 1.0
            if e.scope == "firm":
                assert e.ticker is not None

    def test_mpc_narration_zero_impact(self, securities):
        rates = SyntheticCentralBank(seed=5).simulate(n_days=300, dates=AXIS)
        n_mpc = sum(r.is_mpc_date for r in rates)
        events = SyntheticNewsEngine(seed=5).generate(
            securities, AXIS, policy_rates=rates,
        )
        mpc = [e for e in events if e.kind == "mpc_decision"]
        assert len(mpc) == n_mpc > 0
        for e in mpc:
            assert not e.has_price_impact
            assert "Central bank MPC" in e.headline

    def test_narration_off(self, securities):
        rates = SyntheticCentralBank(seed=5).simulate(n_days=300, dates=AXIS)
        events = SyntheticNewsEngine(
            seed=5, config=NewsConfig(narrate_mpc=False),
        ).generate(securities, AXIS, policy_rates=rates)
        assert not any(e.kind == "mpc_decision" for e in events)


class TestImpacts:
    def _firm_event(self, ticker: str, when: date, **kw) -> NewsEvent:
        defaults = dict(
            event_id="x", date=when, scope="firm", kind="earnings_fy",
            ticker=ticker, surprise=1.0, drift_shift=0.3, vol_mult=1.5,
            jump=0.04, decay_days=5, headline="t",
        )
        defaults.update(kw)
        return NewsEvent(**defaults)

    def test_firm_event_hits_one_ticker_with_decay(self, securities):
        t = securities[0].ticker
        ev = self._firm_event(t, AXIS[10])
        imp = compute_news_impacts([ev], securities, AXIS)
        assert set(imp.drift_add) == {t}
        assert imp.jump[t][10] == pytest.approx(0.04)
        assert imp.drift_add[t][10] == pytest.approx(0.3)
        # Exponential decay, monotone toward zero.
        assert imp.drift_add[t][11] < imp.drift_add[t][10]
        assert imp.drift_add[t][10 + 20] == 0.0  # past 3 decay constants
        assert imp.vol_mult[t][10] == pytest.approx(1.5)

    def test_sector_and_macro_fanout(self, securities):
        sector = securities[0].sector
        members = [s.ticker for s in securities if s.sector == sector]
        ev_sector = self._firm_event(None, AXIS[10], scope="sector", sector=sector)
        imp = compute_news_impacts([ev_sector], securities, AXIS)
        assert set(imp.drift_add) == set(members)
        ev_macro = self._firm_event(None, AXIS[10], scope="macro")
        imp2 = compute_news_impacts([ev_macro], securities, AXIS)
        assert set(imp2.drift_add) == {s.ticker for s in securities}

    def test_event_past_axis_dropped(self, securities):
        ev = self._firm_event(securities[0].ticker, AXIS[-1].replace(year=2999))
        imp = compute_news_impacts([ev], securities, AXIS)
        assert imp.drift_add == {}


class TestPriceCoupling:
    def test_daily_path_shared_shocks_and_directional_jump(self, securities):
        t = securities[0].ticker
        ev = NewsEvent(
            event_id="x", date=AXIS[40], scope="firm", kind="earnings_fy",
            ticker=t, surprise=1.0, drift_shift=0.0, vol_mult=1.0,
            jump=0.08, decay_days=5, headline="t",
        )
        imp = compute_news_impacts([ev], securities, AXIS)
        base = PriceSimulator(seed=5).simulate(securities, n_days=100, dates=AXIS)
        with_news = PriceSimulator(seed=5).simulate(
            securities, n_days=100, dates=AXIS, news_impact=imp,
        )
        # Unaffected tickers: bit-identical (zero extra RNG draws).
        for s in securities[1:]:
            assert [b.close for b in base[s.ticker]] == [
                b.close for b in with_news[s.ticker]
            ]
        # Affected ticker: identical before the effective bar, up on it.
        b_closes = [b.close for b in base[t]]
        n_closes = [b.close for b in with_news[t]]
        assert b_closes[:40] == n_closes[:40]
        assert n_closes[40] > b_closes[40]

    def test_world_news_changes_prices_intraday_path(self):
        # Crank jump size so the move clears intraday tick snapping.
        cfg = NewsConfig(
            jump_per_unit_surprise=0.5, earnings_surprise_std=2.0,
            sector_events_per_year=0.0, macro_events_per_year=0.0,
            regulatory_events_per_year=0.0, narrate_mpc=False,
        )
        kwargs = dict(
            seed=11, n_securities=3, n_days=30, build_indices=False,
            start_date=date(2024, 1, 20),  # window spans Feb 5 earnings
        )
        base = SyntheticMarket.generate(**kwargs)
        with_news = SyntheticMarket.generate(**kwargs, news=True, news_config=cfg)
        assert with_news.news_events
        changed = any(
            [b.close for b in base.prices[t]]
            != [b.close for b in with_news.prices[t]]
            for t in base.prices
        )
        assert changed


class TestEarningsDividendLink:
    def test_positive_surprise_scales_dividend(self, securities):
        base = generate_corporate_actions(
            securities, start_date=date(2024, 1, 1), n_days=300, seed=5,
        )
        t = securities[0].ticker
        biased = generate_corporate_actions(
            securities, start_date=date(2024, 1, 1), n_days=300, seed=5,
            earnings_surprises={(t, 2024): 1.0},
        )
        def dps(actions, ticker):
            return {
                a.ex_date: a.dividend_per_share
                for a in actions
                if a.ticker == ticker and hasattr(a, "dividend_per_share")
            }
        base_d, biased_d = dps(base, t), dps(biased, t)
        # Fiscal 2024's dividend goes ex 90-180 days after 31 December 2024.
        ex_2024 = next(d for d in base_d if date(2025, 3, 31) <= d <= date(2025, 6, 29))
        sens = CorporateActionsConfig().dividend_surprise_sensitivity
        assert biased_d[ex_2024] == pytest.approx(
            round(base_d[ex_2024] * (1 + sens), 4), abs=1e-3,
        )
        # Other tickers / years unchanged.
        for ticker in (s.ticker for s in securities[1:]):
            assert dps(base, ticker) == dps(biased, ticker)


class TestHelpers:
    def test_by_date_and_surprise_maps(self, securities):
        events = SyntheticNewsEngine(seed=5).generate(securities, AXIS)
        grouped = news_events_by_date(events)
        assert sum(len(v) for v in grouped.values()) == len(events)
        surprises = earnings_surprises_from_events(events)
        fy = [e for e in events if e.kind == "earnings_fy"]
        assert len(surprises) == len(fy)
        for e in fy:
            assert surprises[(e.ticker, e.payload["fiscal_year"])] == e.surprise


class TestF3ExtendedTaxonomy:
    def test_default_has_no_extended(self, securities):
        events = SyntheticNewsEngine(seed=5).generate(securities, AXIS)
        assert not any(e.payload.get("extended") for e in events)

    def test_extended_reproducible_firm_scoped(self, securities):
        cfg = NewsConfig(extended_events_per_year=6.0)
        a = SyntheticNewsEngine(seed=5, config=cfg).generate(securities, AXIS)
        b = SyntheticNewsEngine(seed=5, config=cfg).generate(securities, AXIS)
        assert a == b
        ext = [e for e in a if e.payload.get("extended")]
        assert ext  # some generated
        assert all(e.scope == "firm" and e.ticker and e.headline for e in ext)

    def test_enabling_extended_only_adds(self, securities):
        # The legacy (non-extended) stream is unchanged when extended is on.
        base = SyntheticNewsEngine(seed=5).generate(securities, AXIS)
        ext = SyntheticNewsEngine(
            seed=5, config=NewsConfig(extended_events_per_year=6.0)
        ).generate(securities, AXIS)
        assert [e for e in ext if not e.payload.get("extended")] == base

    def test_sentiment_and_severity(self, securities):
        ext = [e for e in SyntheticNewsEngine(
            seed=5, config=NewsConfig(extended_events_per_year=8.0)
        ).generate(securities, AXIS) if e.payload.get("extended")]
        for e in ext:
            assert -1.0 <= e.sentiment <= 1.0
            assert e.severity == pytest.approx(abs(e.sentiment))

    def test_news_volume_surge_raises_volume(self):
        S = dict(seed=7, n_securities=25, n_days=252, daily_only=True, news=True)
        off = SyntheticMarket.generate(news_config=NewsConfig(news_volume_beta=0.0), **S)
        on = SyntheticMarket.generate(news_config=NewsConfig(news_volume_beta=3.0), **S)

        def tv(w):
            return sum(b.volume for bars in w.prices.values() for b in bars)
        assert tv(on) > tv(off)
        # beta=0 is identical to a plain news world (no direct volume effect).
        plain = SyntheticMarket.generate(**S)
        assert tv(off) == tv(plain)

    def test_news_spread_widens_daily_range(self):
        S = dict(seed=7, n_securities=25, n_days=252, daily_only=True, news=True)
        off = SyntheticMarket.generate(news_config=NewsConfig(news_spread_beta=0.0), **S)
        on = SyntheticMarket.generate(news_config=NewsConfig(news_spread_beta=2.0), **S)

        def mean_range(w):
            rs = [(b.high - b.low) / b.close
                  for bars in w.prices.values() for b in bars if b.close > 0]
            return sum(rs) / len(rs)
        assert mean_range(on) > mean_range(off)
        # beta=0 identical to a plain news world.
        plain = SyntheticMarket.generate(**S)
        assert mean_range(off) == mean_range(plain)

    def test_stress_clustering_raises_intensity(self, securities):
        # High, constant flight pressure -> the clustering scaler clearly lifts
        # the extended-event count vs no clustering (same seed + rates).
        stressed = [
            RateSnapshot(date=d, rate=0.10, target_rate=0.10, flight_pressure=0.5)
            for d in AXIS
        ]
        cfg0 = NewsConfig(extended_events_per_year=4.0)
        cfg1 = NewsConfig(extended_events_per_year=4.0, stress_clustering_beta=3.0)
        n0 = sum(e.payload.get("extended", False) for e in
                 SyntheticNewsEngine(seed=5, config=cfg0).generate(
                     securities, AXIS, policy_rates=stressed))
        n1 = sum(e.payload.get("extended", False) for e in
                 SyntheticNewsEngine(seed=5, config=cfg1).generate(
                     securities, AXIS, policy_rates=stressed))
        assert n1 > n0
