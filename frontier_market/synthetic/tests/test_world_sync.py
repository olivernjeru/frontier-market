"""Synchronization tests: golden bit-identity, unified date axis, intraday
coupling, volume-return coupling, realism preset, is_mpc_date."""

from __future__ import annotations

import hashlib
from datetime import date

import pytest

from frontier_market.synthetic.bank import SyntheticCentralBank
from frontier_market.synthetic.persistence import _rate_from_dict, _rate_to_dict
from frontier_market.synthetic.prices import PriceSimulator
from frontier_market.synthetic.securities import SyntheticSecuritiesFactory
from frontier_market.synthetic.trading_days import trading_days
from frontier_market.synthetic.world import SyntheticMarket

# Golden checksums for default-config generation. If a default changed on
# purpose, update the expected value and record why in the commit message.
#
# ``_checksum`` folds in ``b.volume``, so a turnover change moves all three even
# when the OHLC path does not (with the default ``volume_return_coupling=0``
# volume does not feed back into prices). The intraday golden alone covers what
# only the intraday path produces: the high/low bracket of continuous bars
# (scaled by the path's own realized volatility via the Parkinson relation and
# drawn from a hash of (ticker, timestamp), no RNG) and integer volumes in the
# daily bars aggregated from intraday. Ex-date adjustments reach every golden;
# generating with ``corporate_actions=False`` separates them from the rest.
GOLDEN_DAILY_ONLY = "ea8ee947b433e582a8a90cff19012cc9ac3bc503c195a292ccba7ec7b2d63a3d"
GOLDEN_INTRADAY_DEFAULT = "e417fbfefb449bd064b437dc44fd7b8e0394e27af8a11644149188df65fa9bf6"
GOLDEN_DAILY_COUPLED = "7d24948f495e57c2c1958d75ffec40f57227e21bb4ff6e18433df5dd91b01c22"


def _checksum(world: SyntheticMarket) -> str:
    h = hashlib.sha256()
    for t in sorted(world.prices):
        for b in world.prices[t]:
            h.update(
                f"{t}|{b.date.isoformat()}|{b.open:.10f}|{b.high:.10f}"
                f"|{b.low:.10f}|{b.close:.10f}|{b.volume}".encode()
            )
    for r in world.policy_rates:
        h.update(
            f"{r.date.isoformat()}|{r.rate:.12f}|{r.target_rate:.12f}"
            f"|{r.flight_pressure:.12f}".encode()
        )
    for a in world.corporate_actions:
        h.update(f"{a.ticker}|{a.ex_date.isoformat()}|{a.action_type.name}".encode())
    return h.hexdigest()


class TestGoldenBitIdentity:
    def test_daily_only_defaults(self):
        w = SyntheticMarket.generate(
            seed=11, n_securities=10, n_days=300, daily_only=True, build_indices=False,
        )
        assert _checksum(w) == GOLDEN_DAILY_ONLY

    def test_intraday_defaults(self):
        w = SyntheticMarket.generate(
            seed=11, n_securities=4, n_days=12, build_indices=False,
        )
        assert _checksum(w) == GOLDEN_INTRADAY_DEFAULT

    def test_daily_coupled_unchanged(self):
        w = SyntheticMarket.generate(
            seed=11, n_securities=10, n_days=300, daily_only=True,
            build_indices=False, flight_pressure_beta=0.10,
        )
        assert _checksum(w) == GOLDEN_DAILY_COUPLED


class TestTradingDays:
    def test_skips_weekends_and_holidays(self):
        # 2024-01-01 is New Year's Day (Monday): first business day is Jan 2.
        days = trading_days(date(2024, 1, 1), 10)
        assert days[0] == date(2024, 1, 2)
        assert len(days) == 10
        assert all(d.weekday() < 5 for d in days)
        assert date(2024, 1, 1) not in days
        assert sorted(days) == days

    def test_n_days_zero_and_negative(self):
        assert trading_days(date(2024, 1, 1), 0) == []
        with pytest.raises(ValueError):
            trading_days(date(2024, 1, 1), -1)


class TestUnifiedAxis:
    def test_all_series_share_one_business_day_axis(self):
        w = SyntheticMarket.generate(
            seed=11, n_securities=4, n_days=15, build_indices=False,
            holiday_aware_dates=True, start_date=date(2023, 12, 20),
        )
        price_dates = [b.date for b in next(iter(w.prices.values()))]
        rate_dates = [r.date for r in w.policy_rates]
        assert price_dates == rate_dates
        assert all(d.weekday() < 5 for d in price_dates)
        # Christmas, Boxing Day, New Year fall inside this window: all skipped.
        for holiday in (date(2023, 12, 25), date(2023, 12, 26), date(2024, 1, 1)):
            assert holiday not in price_dates
        # Intraday streams (default path) follow the same axis.
        streams = next(iter(w.intraday.values()))
        assert [s.trading_date for s in streams] == price_dates

    def test_daily_only_axis_also_unified(self):
        w = SyntheticMarket.generate(
            seed=11, n_securities=4, n_days=15, daily_only=True,
            build_indices=False, holiday_aware_dates=True,
            start_date=date(2023, 12, 20),
        )
        price_dates = [b.date for b in next(iter(w.prices.values()))]
        assert price_dates == [r.date for r in w.policy_rates]
        assert date(2023, 12, 25) not in price_dates


class TestIntradayCoupling:
    def test_flight_pressure_now_reaches_default_path_prices(self):
        # Large beta so the accumulated drag clears tick-size granularity
        # within a short, fast test window (realistic betas need longer
        # horizons / MPC surprises to surface through tick snapping).
        kwargs = dict(seed=11, n_securities=2, n_days=15, build_indices=False)
        base = SyntheticMarket.generate(**kwargs)
        coupled = SyntheticMarket.generate(**kwargs, flight_pressure_beta=100.0)
        assert _checksum(base) != _checksum(coupled)
        # Drag is non-positive: coupled terminal closes never exceed base.
        for t in base.prices:
            assert coupled.prices[t][-1].close <= base.prices[t][-1].close


class TestVolumeReturnCoupling:
    def test_prices_unchanged_volumes_respond_to_moves(self):
        secs = SyntheticSecuritiesFactory(seed=5).generate(3)
        plain = PriceSimulator(seed=5).simulate(secs, n_days=120)
        coupled = PriceSimulator(seed=5, volume_return_coupling=0.5).simulate(
            secs, n_days=120,
        )
        for t in plain:
            assert [b.close for b in plain[t]] == [b.close for b in coupled[t]]
            assert all(c.volume >= p.volume for p, c in zip(plain[t], coupled[t]))
        # Bigger |return| days get bigger multipliers.
        import math
        t = secs[0].ticker
        ratios, moves = [], []
        for i in range(1, 120):
            p, c = plain[t][i], coupled[t][i]
            if p.volume > 0:
                ratios.append(c.volume / p.volume)
                moves.append(abs(math.log(p.close / plain[t][i - 1].close)))
        big = [r for r, m in zip(ratios, moves) if m >= sorted(moves)[len(moves) // 2]]
        small = [r for r, m in zip(ratios, moves) if m < sorted(moves)[len(moves) // 2]]
        assert sum(big) / len(big) > sum(small) / len(small)


class TestRealismPreset:
    def test_coupled_equals_manual_settings(self):
        kwargs = dict(
            seed=11, n_securities=10, n_days=60, daily_only=True, build_indices=False,
        )
        preset = SyntheticMarket.generate(**kwargs, realism_preset="coupled")
        manual = SyntheticMarket.generate(
            **kwargs, flight_pressure_beta=0.10,
            holiday_aware_dates=True, volume_return_coupling=0.5,
        )
        assert _checksum(preset) == _checksum(manual)

    def test_unknown_preset_rejected(self):
        with pytest.raises(ValueError):
            SyntheticMarket.generate(seed=1, n_securities=0, realism_preset="bogus")

    def test_coupled_requires_bank(self):
        with pytest.raises(ValueError):
            SyntheticMarket.generate(
                seed=1, n_securities=0, simulate_bank=False, realism_preset="coupled",
            )

    def test_decoupled_is_identity(self):
        kwargs = dict(
            seed=11, n_securities=10, n_days=60, daily_only=True, build_indices=False,
        )
        assert _checksum(
            SyntheticMarket.generate(**kwargs, realism_preset="decoupled")
        ) == _checksum(SyntheticMarket.generate(**kwargs))


class TestMpcDates:
    def test_meeting_days_flagged(self):
        rates = SyntheticCentralBank(seed=3).simulate(n_days=130)
        flagged = [i for i, r in enumerate(rates) if r.is_mpc_date]
        assert flagged == [60, 120]  # every 60 steps, day 0 excluded

    def test_persistence_round_trip_and_legacy_tolerance(self):
        rates = SyntheticCentralBank(seed=3).simulate(n_days=70)
        snap = rates[60]
        assert snap.is_mpc_date
        assert _rate_from_dict(_rate_to_dict(snap)) == snap
        # Schema-version-1 dicts lack the key: defaults to False.
        legacy = _rate_to_dict(snap)
        legacy.pop("is_mpc_date")
        assert _rate_from_dict(legacy).is_mpc_date is False

    def test_bank_accepts_shared_axis(self):
        axis = trading_days(date(2024, 1, 1), 70)
        rates = SyntheticCentralBank(seed=3).simulate(n_days=70, dates=axis)
        assert [r.date for r in rates] == axis
        # Same RNG stream: values identical to the default-axis run.
        legacy = SyntheticCentralBank(seed=3).simulate(n_days=70)
        assert [r.rate for r in rates] == [r.rate for r in legacy]
