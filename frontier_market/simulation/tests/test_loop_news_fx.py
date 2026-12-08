"""Loop tests: news + FX exposure on the MarketView, and the
foreign investor's FX-aware behavior end-to-end."""

from __future__ import annotations

from datetime import date, timedelta
from typing import List

import pytest

from frontier_market.frictions.fees import participant_fee_engine
from frontier_market.participants.behaviors import MarketView
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.scenario import build_scenario
from frontier_market.simulation.tape import PriceTape
from frontier_market.synthetic.fx import FXSnapshot
from frontier_market.synthetic.news import NewsEvent

TICKER = "MZIM"
N = 12
DATES = [date(2024, 3, 4) + timedelta(days=i) for i in range(N)]


@pytest.fixture(scope="module")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


def _tape() -> PriceTape:
    return PriceTape(
        dates=list(DATES),
        closes={TICKER: [100.0] * N},
        volumes={TICKER: [1e7] * N},
    )


def _event(d: date) -> NewsEvent:
    return NewsEvent(
        event_id="e1", date=d, scope="firm", kind="earnings_fy", ticker=TICKER,
        surprise=0.5, drift_shift=0.1, vol_mult=1.2, jump=0.02,
        decay_days=5, headline="MZIM beats",
    )


def _fx(rates: List[float]) -> List[FXSnapshot]:
    return [
        FXSnapshot(
            date=DATES[i], pair="FMUUSD", rate=r, regime="calm",
            depreciation_1d=0.0,
        )
        for i, r in enumerate(rates)
    ]


class _ViewProbe:
    """Behavior that records every MarketView it sees and never trades."""

    name = "probe"

    def __init__(self):
        self.views: List[MarketView] = []

    def decide(self, archetype, account, portfolio, view):
        self.views.append(view)
        return []


def _run_with_probe(registry, **sim_kwargs):
    probe = _ViewProbe()
    p = registry.build_participant("p1", "retail", capital=1e6, behavior=probe)
    MarketSimulation(_tape(), [p], seed=1, **sim_kwargs).run()
    return probe


class TestViewExposure:
    def test_defaults_empty(self, registry):
        probe = _run_with_probe(registry)
        for v in probe.views:
            assert v.news_today == () and v.news_recent == []
            assert v.fx_rate is None and v.fx_history == ()

    def test_news_today_and_recent(self, registry):
        ev = _event(DATES[3])
        probe = _run_with_probe(registry, news_by_date={DATES[3]: [ev]})
        assert list(probe.views[3].news_today) == [ev]
        assert probe.views[2].news_today == ()
        # Recent window includes the event on later days.
        assert ev in probe.views[5].news_recent
        assert ev not in probe.views[2].news_recent

    def test_fx_carry_forward_and_history(self, registry):
        # FX series only covers the first 5 days: later days carry forward.
        fx = _fx([130.0, 131.0, 132.0, 133.0, 134.0])
        probe = _run_with_probe(registry, fx_rates=fx)
        assert probe.views[0].fx_rate == 130.0
        assert probe.views[4].fx_rate == 134.0
        assert probe.views[9].fx_rate == 134.0      # carry-forward
        assert list(probe.views[4].fx_history) == [130.0, 131.0, 132.0, 133.0, 134.0]


class TestForeignInvestorEndToEnd:
    def test_repatriation_exit_under_depreciation(self, registry):
        # Rising equity tape, sharply depreciating FMU: the foreign investor
        # buys early, then exits once 21d depreciation crosses the threshold.
        n = 60
        dates = [date(2024, 3, 4) + timedelta(days=i) for i in range(n)]
        closes = {TICKER: [100.0 * (1.0 + 0.005 * i) for i in range(n)]}
        tape = PriceTape(
            dates=dates, closes=closes, volumes={TICKER: [1e7] * n},
        )
        # Stable FX for 30 days (buys happen), then 0.4%/day depreciation.
        fx = [
            FXSnapshot(
                date=dates[i], pair="FMUUSD",
                rate=130.0 if i < 30 else 130.0 * (1.004 ** (i - 30 + 1)),
                regime="calm", depreciation_1d=0.0,
            )
            for i in range(n)
        ]
        p = registry.build_participant(
            "fii_1", "foreign_investor", capital=1_000_000_000,
            tier_map={TICKER: "TIER_1"},
        )
        sim = MarketSimulation(tape, [p], seed=1, fx_rates=fx)
        held_mid = False
        while not sim.is_terminal():
            if not sim.step():
                break
            # The 21-day trend gate needs warmup; probe after it opens but
            # before the depreciation leg starts at day 30.
            if sim.current_index == 28:
                held_mid = p.account.holdings.get(TICKER, 0.0) > 0
        assert held_mid, "foreign investor should buy under stable FX"
        assert p.account.holdings.get(TICKER, 0.0) == 0.0, (
            "foreign investor should have repatriated under heavy depreciation"
        )

    def test_fx_spread_fee_charged(self, registry):
        fii = registry.archetype("foreign_investor")
        assert fii.currency_conversion_spread_pct == pytest.approx(0.005)
        p = registry.build_participant("f", "foreign_investor", capital=1e9)
        notional = 1_000_000.0
        on = date(2024, 6, 3)
        base = participant_fee_engine(on, fii).equity_trade_cost(notional, "buy").total
        assert p.compute_fee(notional, "buy", on=on) == pytest.approx(
            base + notional * 0.005
        )

    def test_domestic_archetypes_unchanged(self, registry):
        retail = registry.archetype("retail")
        assert retail.currency_conversion_spread_pct == 0.0


class TestMultiCurrencyForeignParticipants:
    """Diverse foreign investors with different home currencies, full currency
    cash accounting (funding/repatriation FX) over a per-currency depreciation."""

    def _scenario(self, registry):
        n = 60
        dates = [date(2024, 3, 4) + timedelta(days=i) for i in range(n)]
        closes = {TICKER: [100.0 * (1.0 + 0.004 * i) for i in range(n)]}
        tape = PriceTape(dates=dates, closes=closes, volumes={TICKER: [1e7] * n})

        def series(pair, start, dep_from=30, daily=1.004):
            return [
                FXSnapshot(
                    date=dates[i], pair=pair,
                    rate=start if i < dep_from else start * (daily ** (i - dep_from + 1)),
                    regime="calm", depreciation_1d=0.0,
                )
                for i in range(n)
            ]

        fx_by_pair = {
            # USD stays flat; EUR depreciates sharply from day 30.
            "FMUUSD": series("FMUUSD", 130.0, dep_from=n, daily=1.0),
            "FMUEUR": series("FMUEUR", 140.0),
        }
        cohort = registry.build_foreign_cohort(
            2, currencies=["USD", "EUR"],
            sector_map={TICKER: "BANKING"}, tier_map={TICKER: "TIER_1"},
        )
        sim = MarketSimulation(
            tape, cohort, seed=1, fx_rates_by_pair=fx_by_pair,
            sector_map={TICKER: "BANKING"}, tier_map={TICKER: "TIER_1"},
        )
        sim.run()
        return {p.account.home_currency: p for p in cohort}, closes[TICKER][-1], fx_by_pair

    def test_per_participant_fx_series_injected(self, registry):
        # A probe per currency records the FX rate each sees.
        n = 8
        dates = [date(2024, 3, 4) + timedelta(days=i) for i in range(n)]
        tape = PriceTape(dates=dates, closes={TICKER: [100.0] * n},
                         volumes={TICKER: [1e7] * n})
        fx_by_pair = {
            "FMUUSD": [FXSnapshot(date=dates[i], pair="FMUUSD", rate=130.0,
                                  regime="calm", depreciation_1d=0.0) for i in range(n)],
            "FMUEUR": [FXSnapshot(date=dates[i], pair="FMUEUR", rate=145.0,
                                  regime="calm", depreciation_1d=0.0) for i in range(n)],
        }
        usd = registry.build_foreign_cohort(1, currencies=["USD"])[0]
        eur = registry.build_foreign_cohort(1, currencies=["EUR"])[0]

        # Distinct per-participant probe instances (the macro built-in is a
        # shared singleton, so we must not monkeypatch its method).
        class _Probe:
            name = "probe"
            def __init__(self):
                self.rates = []
            def decide(self, a, ac, pf, v):
                self.rates.append(v.fx_rate)
                return []

        usd.behavior, eur.behavior = _Probe(), _Probe()
        MarketSimulation(tape, [usd, eur], seed=1, fx_rates_by_pair=fx_by_pair).run()
        assert set(usd.behavior.rates) == {130.0}, "USD sees its own pair"
        assert set(eur.behavior.rates) == {145.0}, "EUR sees its own pair"

    def test_repatriation_books_fx_loss_for_depreciating_currency(self, registry):
        by_ccy, _last_px, _fx = self._scenario(registry)
        eur = by_ccy["EUR"].account
        assert eur.repatriating is True
        assert eur.realized_fx_pnl < 0.0, "EUR investor realizes a currency loss on flight"
        assert eur.home_cash > 0.0, "EUR investor holds home cash after repatriating"
        assert eur.cash == pytest.approx(0.0, abs=1.0)

    def test_home_currency_returns_differ_by_currency(self, registry):
        by_ccy, last_px, _fx = self._scenario(registry)
        usd, eur = by_ccy["USD"].account, by_ccy["EUR"].account
        ret_usd = usd.total_return_home({TICKER: last_px}, 130.0)
        ret_eur = eur.total_return_home({TICKER: last_px}, 140.0 * (1.004 ** 30))
        # The depreciating-currency investor fares materially worse.
        assert ret_eur < ret_usd

    def test_no_per_trade_fx_spread_for_home_currency_account(self, registry):
        # A funded foreign account charges FX at the boundary, not per trade.
        p = registry.build_foreign_cohort(1, currencies=["USD"])[0]
        assert p.account.is_foreign
        fii = p.archetype
        notional = 1_000_000.0
        on = date(2024, 6, 3)
        base = participant_fee_engine(on, fii).equity_trade_cost(notional, "buy").total
        assert p.compute_fee(notional, "buy", on=on) == pytest.approx(base)  # no +FX spread


class TestBuildScenarioWiresTheBaseSeries:
    """The turnkey path must populate the global/base FX series.

    Until this wiring ``build_scenario`` passed only ``fx_rates_by_pair``, so
    ``MarketView.fx_rate`` / ``fx_history`` were permanently ``None`` / empty
    for every participant without a home currency -- the entire domestic
    roster -- while the field's own docstring promised otherwise. Found by
    ``test_reachability.py``.
    """

    _BASE = dict(n_days=40, n_securities=30, domestic_per_archetype=2, seed=5)

    @staticmethod
    def _probe_a_domestic_seat(sc):
        """Attach a view probe to one seat without a home currency and run."""
        domestic = [
            p for p in sc.participants
            if not getattr(p.account, "home_currency", None)
        ]
        assert domestic, "no domestic seat in the roster; test would be vacuous"
        probe = _ViewProbe()
        domestic[0].behavior = probe
        sc.simulation.run()
        assert probe.views, "probe never ran; test would be vacuous"
        return probe

    def test_domestic_seat_sees_a_rate_when_foreign_seats_exist(self):
        sc = build_scenario(**self._BASE, n_foreign=2, foreign_currencies=["USD"])
        probe = self._probe_a_domestic_seat(sc)
        assert probe.views[-1].fx_rate is not None
        assert probe.views[-1].fx_history, "base FX history is empty"

    def test_simulate_fx_alone_gives_a_domestic_only_run_an_fx_series(self):
        # The new flag's whole purpose: FX without a foreign investor seated.
        sc = build_scenario(**self._BASE, simulate_fx=True)
        assert not any(
            getattr(p.account, "home_currency", None) for p in sc.participants
        ), "expected a domestic-only roster"
        probe = self._probe_a_domestic_seat(sc)
        assert probe.views[-1].fx_rate is not None

    def test_negative_control_no_flag_no_foreign_no_series(self):
        """The guard must be able to FAIL: with FX off, the field stays None."""
        sc = build_scenario(**self._BASE)
        probe = self._probe_a_domestic_seat(sc)
        assert all(v.fx_rate is None for v in probe.views)
        assert all(v.fx_history == () for v in probe.views)

    def test_the_base_series_reaches_no_reader_so_it_moves_no_number(self):
        """Wiring ``fx_rates`` is a truthfulness fix, not a behavior change.

        ``macro`` is the only FX-reading behavior and only ``foreign_investor``
        uses it -- and foreign seats are served by ``fx_rates_by_pair``, which
        was already wired. So the base series reaches exactly the seats that do
        not read it, and the run fingerprint must be byte-identical with and
        without the base series.
        """
        from .test_run_fingerprint import run_fp

        kw = dict(self._BASE, n_foreign=2, foreign_currencies=["USD"])

        wired = build_scenario(**kw)
        assert wired.simulation._fx_levels, "base series not wired; test is vacuous"
        fp_wired = run_fp(wired.simulation, wired.simulation.run())

        unwired = build_scenario(**kw)
        unwired.simulation._fx_dates = []
        unwired.simulation._fx_levels = []
        fp_unwired = run_fp(unwired.simulation, unwired.simulation.run())

        assert fp_wired == fp_unwired, (
            "wiring the base FX series moved a number -- some behavior now "
            "reads MarketView.fx_rate on a seat without a home currency, so "
            "a default changed; record why in the commit message"
        )
