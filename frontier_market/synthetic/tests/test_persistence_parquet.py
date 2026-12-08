"""Tests for parquet-format persistence + round-trip parity with JSON."""

from __future__ import annotations

import pytest

pytest.importorskip("pyarrow")  # parquet path requires pyarrow

from frontier_market.synthetic.persistence import (
    load_market,
    save_market,
)
from frontier_market.synthetic.world import SyntheticMarket


@pytest.fixture(scope="module")
def world_daily_only():
    return SyntheticMarket.generate(
        seed=11, n_securities=25, n_days=15, daily_only=True,
    )


@pytest.fixture(scope="module")
def world_intraday():
    return SyntheticMarket.generate(
        seed=11, n_securities=25, n_days=3,
        intraday_bar_interval_seconds=60.0,
    )


# ---------------------------------------------------------------------------
# Daily-only world: parquet directory layout
# ---------------------------------------------------------------------------


class TestDailyOnlyParquet:
    def test_save_creates_directory(self, world_daily_only, tmp_path):
        out = tmp_path / "world"
        result = save_market(world_daily_only, out, format="parquet")
        assert result.is_dir()
        assert (result / "manifest.json").exists()
        assert (result / "prices.parquet").exists()

    def test_no_intraday_subdir_when_daily_only(self, world_daily_only, tmp_path):
        out = tmp_path / "world"
        save_market(world_daily_only, out, format="parquet")
        assert not (out / "intraday").exists()

    def test_round_trip_securities(self, world_daily_only, tmp_path):
        out = tmp_path / "world"
        save_market(world_daily_only, out, format="parquet")
        loaded = load_market(out)
        assert {s.ticker for s in loaded.securities} == {
            s.ticker for s in world_daily_only.securities
        }

    def test_round_trip_prices(self, world_daily_only, tmp_path):
        out = tmp_path / "world"
        save_market(world_daily_only, out, format="parquet")
        loaded = load_market(out)
        for ticker, bars in world_daily_only.prices.items():
            loaded_bars = loaded.prices[ticker]
            assert len(loaded_bars) == len(bars)
            for a, b in zip(bars, loaded_bars):
                assert a.date == b.date
                assert a.close == pytest.approx(b.close)

    def test_round_trip_corporate_actions(self, world_daily_only, tmp_path):
        out = tmp_path / "world"
        save_market(world_daily_only, out, format="parquet")
        loaded = load_market(out)
        assert len(loaded.corporate_actions) == len(world_daily_only.corporate_actions)
        for a, b in zip(world_daily_only.corporate_actions, loaded.corporate_actions):
            assert a.ticker == b.ticker
            assert a.ex_date == b.ex_date
            assert a.action_type == b.action_type

    def test_round_trip_seed_preserved(self, world_daily_only, tmp_path):
        out = tmp_path / "world"
        save_market(world_daily_only, out, format="parquet")
        assert load_market(out).seed == world_daily_only.seed


# ---------------------------------------------------------------------------
# Intraday world: parquet round-trip
# ---------------------------------------------------------------------------


class TestIntradayParquet:
    def test_intraday_subdir_created(self, world_intraday, tmp_path):
        out = tmp_path / "intraday_world"
        save_market(world_intraday, out, format="parquet")
        assert (out / "intraday").exists()
        # One parquet file per ticker
        files = list((out / "intraday").glob("*.parquet"))
        assert len(files) == len(world_intraday.intraday)

    def test_round_trip_intraday_bar_count(self, world_intraday, tmp_path):
        out = tmp_path / "intraday_world"
        save_market(world_intraday, out, format="parquet")
        loaded = load_market(out)
        assert loaded.has_intraday()
        for ticker, streams in world_intraday.intraday.items():
            assert len(loaded.intraday[ticker]) == len(streams)
            for orig, rt in zip(streams, loaded.intraday[ticker]):
                assert orig.n_bars == rt.n_bars

    def test_round_trip_bar_interval_preserved(self, world_intraday, tmp_path):
        out = tmp_path / "intraday_world"
        save_market(world_intraday, out, format="parquet")
        loaded = load_market(out)
        assert loaded.intraday_bar_interval_seconds == 60.0

    def test_round_trip_intraday_prices_match(self, world_intraday, tmp_path):
        out = tmp_path / "intraday_world"
        save_market(world_intraday, out, format="parquet")
        loaded = load_market(out)
        # Check first ticker's first day, first bar
        ticker = next(iter(world_intraday.intraday.keys()))
        orig = world_intraday.intraday[ticker][0]
        rt = loaded.intraday[ticker][0]
        for ob, rb in zip(orig.bars, rt.bars):
            assert ob.timestamp == rb.timestamp
            assert ob.phase == rb.phase
            assert ob.close == pytest.approx(rb.close)
            assert ob.volume == pytest.approx(rb.volume)

    def test_round_trip_intraday_is_exact_for_every_bar(
        self, world_intraday, tmp_path
    ):
        """Exact equality, every ticker, every day, every field.

        The three tests above check bar count, the bar interval, and four
        fields of one ticker's first day under ``pytest.approx``. None of them
        would catch ``open``/``high``/``low``/``is_auction`` being dropped or
        reordered, a single ticker serializing wrongly, or a float losing
        precision in the parquet round-trip -- which is the whole point of
        persisting a world rather than regenerating it.

        Dataclass equality compares every field, so this asserts the property
        directly instead of enumerating fields that can later be added without
        the test noticing.
        """
        out = tmp_path / "intraday_world"
        save_market(world_intraday, out, format="parquet")
        loaded = load_market(out)

        assert set(loaded.intraday) == set(world_intraday.intraday)
        total_bars = 0
        for ticker, streams in world_intraday.intraday.items():
            rt_streams = loaded.intraday[ticker]
            assert len(rt_streams) == len(streams)
            for orig, rt in zip(streams, rt_streams):
                assert rt.trading_date == orig.trading_date
                assert rt.bar_interval_seconds == orig.bar_interval_seconds
                assert rt.bars == orig.bars, (
                    f"{ticker} {orig.trading_date}: bars differ after a "
                    "parquet round-trip"
                )
                total_bars += len(orig.bars)

        assert total_bars > 0, "fixture generated no intraday bars"


# ---------------------------------------------------------------------------
# Auto-force parquet at sub-minute intervals
# ---------------------------------------------------------------------------


class TestSubMinuteAutoForce:
    def test_sub_minute_intraday_forces_parquet_when_json_requested(self, tmp_path):
        # Small world — 25 securities × 1 day at 30-second bars
        world = SyntheticMarket.generate(
            seed=1, n_securities=25, n_days=1,
            intraday_bar_interval_seconds=30.0,
        )
        # Caller asked for JSON but should be auto-promoted to parquet
        out = tmp_path / "subminute_world"
        result = save_market(world, out, format="json")
        # Parquet directory layout, not a JSON file
        assert result.is_dir()
        assert (result / "manifest.json").exists()
        assert (result / "intraday").exists()


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


class TestValidation:
    def test_unknown_format_rejected(self, world_daily_only, tmp_path):
        with pytest.raises(ValueError, match="Unknown format"):
            save_market(world_daily_only, tmp_path / "x", format="csv")

    def test_load_missing_path_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_market(tmp_path / "no_such_world")

    def test_parquet_with_missing_manifest_raises(self, tmp_path):
        d = tmp_path / "broken"
        d.mkdir()
        with pytest.raises(FileNotFoundError, match="manifest.json"):
            load_market(d)
