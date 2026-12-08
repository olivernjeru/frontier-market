"""Tests for the synthetic security lifecycle: IPO/delisting + active mask."""

from __future__ import annotations

from datetime import date

import pytest

# Note: the simulation package's internal ``from ...common`` relative import only
# resolves under the ``frontier_market`` path, so simulation /
# participants are imported with that prefix. They interoperate with the world
# via the duck-typed ``PriceTape.from_synthetic_market``.
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.tape import PriceTape
from frontier_market.synthetic.lifecycle import LifecycleConfig, build_lifecycle
from frontier_market.synthetic.news import NewsConfig
from frontier_market.synthetic.securities import generate_securities
from frontier_market.synthetic.trading_days import trading_days
from frontier_market.synthetic.world import SyntheticMarket

_DATES = trading_days(date(2024, 1, 2), 200)
_SECS = generate_securities(30, seed=8)


# ----- lifecycle module -----


class TestLifecycleModule:
    def test_default_is_empty(self):
        res = build_lifecycle(_SECS, _DATES, seed=8)
        assert all(v is None for v in res.listing_dates.values())
        assert all(v is None for v in res.delisting_dates.values())
        assert all(all(m) for m in res.active_mask.values())  # all active

    def test_reproducible(self):
        cfg = LifecycleConfig(ipo_probability=0.3, delist_probability=0.2,
                              no_trade_probability=0.05)
        a = build_lifecycle(_SECS, _DATES, seed=8, config=cfg)
        b = build_lifecycle(_SECS, _DATES, seed=8, config=cfg)
        assert a == b

    def test_mask_matches_listing_delisting(self):
        cfg = LifecycleConfig(ipo_probability=0.5, delist_probability=0.4)
        res = build_lifecycle(_SECS, _DATES, seed=8, config=cfg)
        for tkr, mask in res.active_mask.items():
            ld = res.listing_dates[tkr]
            dd = res.delisting_dates[tkr]
            for i, d in enumerate(_DATES):
                if ld is not None and d < ld:
                    assert not mask[i]
                if dd is not None and d >= dd:
                    assert not mask[i]

    def test_no_trade_reduces_active_days(self):
        none = build_lifecycle(_SECS, _DATES, seed=8,
                               config=LifecycleConfig(no_trade_probability=0.0))
        some = build_lifecycle(_SECS, _DATES, seed=8,
                               config=LifecycleConfig(no_trade_probability=0.2))
        active_none = sum(sum(m) for m in none.active_mask.values())
        active_some = sum(sum(m) for m in some.active_mask.values())
        assert active_some < active_none

    def test_validation(self):
        with pytest.raises(ValueError):
            LifecycleConfig(ipo_probability=1.5)
        with pytest.raises(ValueError):
            LifecycleConfig(interior_margin=0.6)


# ----- world integration -----


class TestWorldDynamicUniverse:
    def _world(self, **kw):
        cfg = LifecycleConfig(ipo_probability=0.3, delist_probability=0.2,
                              no_trade_probability=0.05)
        return SyntheticMarket.generate(
            seed=8, n_securities=30, n_days=200, daily_only=True,
            dynamic_universe=True, lifecycle_config=cfg, **kw)

    def test_default_off_no_mask(self):
        w = SyntheticMarket.generate(seed=8, n_securities=30, n_days=60, daily_only=True)
        assert w.active_mask == {} and w.listings() == {}

    def test_dynamic_universe_lists_and_delists(self):
        w = self._world()
        assert w.listings() and w.delistings()
        assert len(w.active_mask) == 30

    def test_masked_bars_flat_zero_volume(self):
        w = self._world()
        tk = next(iter(w.listings()))
        for b, m in zip(w.prices[tk], w.active_mask[tk]):
            if not m:
                assert b.volume == 0 and b.open == b.high == b.low == b.close

    def test_reproducible(self):
        a, b = self._world(), self._world()
        tk = next(iter(a.listings()))
        assert a.listings() == b.listings() and a.active_mask == b.active_mask
        assert [x.close for x in a.prices[tk]] == [x.close for x in b.prices[tk]]

    def test_regional_delisting_preserved(self):
        w = SyntheticMarket.generate(
            seed=8, n_days=40, daily_only=True, era_aware_universe=True,
            start_date=date(1965, 1, 4), dynamic_universe=True, build_indices=False)
        assert len(w.delistings()) > 0

    def test_lifecycle_config_requires_dynamic(self):
        with pytest.raises(ValueError):
            SyntheticMarket.generate(seed=8, n_securities=30, n_days=20,
                                     daily_only=True, lifecycle_config=LifecycleConfig())

    def test_index_reconstitution_chain_linked(self):
        import math
        w = self._world()  # IPOs + delistings + no-trade
        assert set(w.index_series) == {"SYN-20", "SYN-25", "SYN-10", "SYN-ASI"}
        for ser in w.index_series.values():
            assert len(ser) == 200 and all(math.isfinite(x) and x > 0 for x in ser)
            # Chain-linking: membership changes must not inject an artificial jump.
            assert max(abs(ser[i] / ser[i - 1] - 1) for i in range(1, len(ser))) < 0.5
        # Default (static) universe carries no reconstituted series.
        w0 = SyntheticMarket.generate(seed=8, n_securities=30, n_days=60, daily_only=True)
        assert w0.index_series == {}


# ----- simulation loop integration -----


class TestLoopLifecycle:
    def test_tape_builds_and_sim_runs_with_lifecycle(self):
        w = SyntheticMarket.generate(
            seed=8, n_securities=30, n_days=120, daily_only=True,
            dynamic_universe=True,
            lifecycle_config=LifecycleConfig(ipo_probability=0.3,
                                             delist_probability=0.2))
        # Uniform-length masked tape builds a PriceTape without error.
        tape = PriceTape.from_synthetic_market(w)
        reg = ParticipantRegistry()
        roster = [
            reg.build_participant("retail_1", "retail", capital=1_000_000),
            reg.build_participant("inst_1", "institutional", capital=50_000_000),
        ]
        sim = MarketSimulation(tape, roster, seed=1,
                               listings=w.listings(), delistings=w.delistings(),
                               active_mask=w.active_mask)
        assert sim._listings and sim._delistings and sim._active_mask
        result = sim.run()
        assert result.steps > 0


class TestF5NewsDrivenLifecycle:
    def _common(self):
        return dict(seed=7, n_securities=40, n_days=252 * 3, daily_only=True,
                    build_indices=False, dynamic_universe=True,
                    lifecycle_config=LifecycleConfig(),  # no random delistings
                    news=True, news_config=NewsConfig(extended_events_per_year=6.0))

    def test_news_drives_delistings_and_reproduces(self):
        on = SyntheticMarket.generate(news_driven_lifecycle=True, **self._common())
        off = SyntheticMarket.generate(news_driven_lifecycle=False, **self._common())
        # With an empty lifecycle config, delistings come only from F5.
        assert len(on.delistings()) > 0 and len(off.delistings()) == 0
        again = SyntheticMarket.generate(news_driven_lifecycle=True, **self._common())
        assert on.delistings() == again.delistings()

    def test_delisting_follows_fraud_or_sanction(self):
        on = SyntheticMarket.generate(news_driven_lifecycle=True, **self._common())
        for tk, dd in on.delistings().items():
            trig = [e for e in on.news_events
                    if e.ticker == tk and e.kind in ("fraud", "sanction")]
            assert trig and min(e.date for e in trig) < dd

    def test_requires_dynamic_universe(self):
        with pytest.raises(ValueError):
            SyntheticMarket.generate(seed=7, n_securities=25, n_days=20,
                                     daily_only=True, news_driven_lifecycle=True)
