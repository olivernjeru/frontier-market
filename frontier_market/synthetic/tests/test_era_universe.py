"""
Tests for the opt-in era-aware synthetic universe (SyntheticMarket.generate).

When ``era_aware_universe=True``, the universe size comes from the era's
``listings_count_regime``. Default off is bit-identical.
"""

from __future__ import annotations

import math
import statistics
from datetime import date

import pytest

from frontier_market.synthetic.world import SyntheticMarket


def _realized_vol(world) -> float:
    vols = []
    for bars in world.prices.values():
        rs = [math.log(bars[i].close / bars[i - 1].close)
              for i in range(1, len(bars)) if bars[i - 1].close > 0]
        if len(rs) > 2:
            vols.append(statistics.pstdev(rs))
    return statistics.mean(vols) if vols else 0.0


def _avg_volume(world) -> float:
    vs = [b.volume for bars in world.prices.values() for b in bars]
    return statistics.mean(vs) if vs else 0.0


def _gen(d: date, era_aware: bool = True) -> SyntheticMarket:
    return SyntheticMarket.generate(
        seed=1, start_date=d, n_days=20, daily_only=True,
        intraday_bar_interval_seconds=None, corporate_actions=False,
        era_aware_universe=era_aware,
    )


@pytest.mark.unit
class TestEraUniverse:
    def test_pre_1954_few_illiquid_listings_no_indices(self):
        w = _gen(date(1940, 1, 2))
        assert len(w.securities) <= 6              # PRE_1954 listings regime
        assert len(w.indices) == 0                 # too few to build the index suite

    def test_regional_era_more_listings(self):
        w = _gen(date(1965, 1, 4))                 # ERA_1954_1974 (regional)
        assert len(w.securities) >= 20

    def test_modern_era_full_universe_and_indices(self):
        w = _gen(date(2024, 1, 2))
        assert len(w.securities) >= 25
        assert len(w.indices) > 0

    def test_regional_era_tags_and_delistings(self):
        w = _gen(date(1965, 1, 4))  # ERA_1954_1974 (regional)
        # Some listings are non-domestic neighbors; they delist when the regional
        # bloc dissolves, 1 January 1975.
        assert {s.region for s in w.securities} - {"FRONTIER"}
        dl = w.delistings()
        assert len(dl) > 0
        assert set(dl.values()) == {date(1975, 1, 1)}
        # A modern universe is single-country, nothing delists.
        wm = _gen(date(2024, 1, 2))
        assert {s.region for s in wm.securities} == {"FRONTIER"}
        assert wm.delistings() == {}

    def test_default_universe_bit_identical(self):
        w = SyntheticMarket.generate(
            seed=1, n_days=20, daily_only=True,
            intraday_bar_interval_seconds=None, corporate_actions=False,
        )
        assert len(w.securities) == 60


@pytest.mark.unit
class TestEraDynamics:
    """era_aware_dynamics scales tape vol up / turnover down in older eras."""

    def test_off_is_bit_identical(self):
        a = SyntheticMarket.generate(seed=7, n_securities=25, n_days=60,
                                     daily_only=True, start_date=date(1960, 1, 4))
        b = SyntheticMarket.generate(seed=7, n_securities=25, n_days=60,
                                     daily_only=True, start_date=date(1960, 1, 4),
                                     era_aware_dynamics=False)
        tk = a.ticker_list()[0]
        assert [x.close for x in a.prices[tk]] == [x.close for x in b.prices[tk]]

    def test_old_era_more_volatile_and_thinner(self):
        old = SyntheticMarket.generate(seed=7, n_securities=25, n_days=120,
                                       daily_only=True, start_date=date(1960, 1, 4),
                                       era_aware_dynamics=True)
        new = SyntheticMarket.generate(seed=7, n_securities=25, n_days=120,
                                       daily_only=True, start_date=date(2024, 1, 2),
                                       era_aware_dynamics=True)
        assert _realized_vol(old) > _realized_vol(new)
        assert _avg_volume(old) < _avg_volume(new)

    def test_unit_multiplier_era_equals_default(self):
        # The post-July-2025 era has multipliers 1.0 -> dynamics ON == default.
        on = SyntheticMarket.generate(seed=7, n_securities=25, n_days=60,
                                      daily_only=True, start_date=date(2026, 6, 2),
                                      era_aware_dynamics=True)
        off = SyntheticMarket.generate(seed=7, n_securities=25, n_days=60,
                                       daily_only=True, start_date=date(2026, 6, 2))
        tk = on.ticker_list()[0]
        assert [x.close for x in on.prices[tk]] == [x.close for x in off.prices[tk]]

    def test_intraday_microstructure_is_era_correct(self):
        # The intraday path is era-correct by trading date (via
        # sessions.schedule_for_date) — no flag needed. Pre-2006 eras use the
        # CALL_OVER batch-auction schedule (opening + closing calls, NO
        # continuous bars); 2006+ uses the dense continuous schedule.
        kw = dict(seed=5, n_securities=2, n_days=2, build_indices=False)
        co = SyntheticMarket.generate(start_date=date(1980, 1, 2), **kw)  # CALL_OVER
        tk = co.ticker_list()[0]
        phases = {b.phase.value for s in co.intraday[tk] for b in s.bars}
        assert "continuous" not in phases           # batch auctions only
        assert co.intraday[tk][0].n_bars < 10        # sparse
        cont = SyntheticMarket.generate(start_date=date(2026, 6, 2), **kw)  # CONTINUOUS
        assert cont.intraday[cont.ticker_list()[0]][0].n_bars > 50


@pytest.mark.unit
@pytest.mark.parametrize(
    "start,count",
    [(date(1965, 1, 4), 58), (date(1985, 3, 4), 57), (date(1995, 3, 6), 58),
     (date(2003, 3, 3), 50), (date(2010, 3, 1), 56), (date(2024, 3, 4), 66)],
)
def test_the_default_universe_is_the_eras_mean_listed_count(start, count):
    # Company-years over years for the source period of the era's listing
    # rates (sources document, section 7.3).
    w = SyntheticMarket.generate(
        seed=1, n_days=5, daily_only=True, start_date=start,
        era_aware_universe=True, corporate_actions=False,
    )
    assert len(w.securities) == count
