"""
Tests for ``frontier_market.synthetic.persistence``.

Properties verified:
    - ``market_to_dict`` is JSON-serializable.
    - Round-trip ``market_to_dict -> market_from_dict`` preserves all
      identifying data (tickers, prices, rates).
    - File-based ``save_market`` / ``load_market`` round-trip.
    - Schema-version mismatch and missing files raise informative errors.
    - Empty rate path round-trips correctly.
    - Indices are rebuilt from constituents on load.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from frontier_market.synthetic.persistence import (
    SCHEMA_VERSION,
    load_market,
    market_from_dict,
    market_to_dict,
    save_market,
)
from frontier_market.synthetic.world import SyntheticMarket


@pytest.fixture
def small_world():
    return SyntheticMarket.generate(
        seed=42, n_securities=30, n_days=20, build_indices=True,
            daily_only=True,)


@pytest.mark.unit
class TestMarketDictRoundTrip:

    def test_to_dict_is_json_serializable(self, small_world):
        d = market_to_dict(small_world)
        # If json.dumps succeeds, every nested type is serializable.
        s = json.dumps(d)
        assert isinstance(s, str)

    def test_to_dict_has_schema_version(self, small_world):
        d = market_to_dict(small_world)
        assert d["schema_version"] == SCHEMA_VERSION

    def test_round_trip_preserves_seed(self, small_world):
        d = market_to_dict(small_world)
        reloaded = market_from_dict(d)
        assert reloaded.seed == small_world.seed

    def test_round_trip_preserves_securities(self, small_world):
        reloaded = market_from_dict(market_to_dict(small_world))
        assert len(reloaded.securities) == len(small_world.securities)
        for orig, recon in zip(small_world.securities, reloaded.securities):
            assert orig.ticker == recon.ticker
            assert orig.name == recon.name
            assert orig.sector == recon.sector
            assert orig.isin == recon.isin
            assert orig.outstanding_shares == recon.outstanding_shares
            assert orig.listing_segment == recon.listing_segment
            assert orig.initial_price == recon.initial_price

    def test_round_trip_preserves_prices(self, small_world):
        reloaded = market_from_dict(market_to_dict(small_world))
        for ticker in small_world.prices:
            for orig, recon in zip(
                small_world.prices[ticker], reloaded.prices[ticker],
            ):
                assert orig.close == recon.close
                assert orig.open == recon.open
                assert orig.high == recon.high
                assert orig.low == recon.low
                assert orig.volume == recon.volume
                assert orig.date == recon.date

    def test_round_trip_preserves_rates(self, small_world):
        reloaded = market_from_dict(market_to_dict(small_world))
        for orig, recon in zip(small_world.policy_rates, reloaded.policy_rates):
            assert orig.date == recon.date
            assert orig.rate == recon.rate
            assert orig.target_rate == recon.target_rate
            assert orig.flight_pressure == recon.flight_pressure

    def test_indices_rebuilt_on_load(self, small_world):
        reloaded = market_from_dict(market_to_dict(small_world))
        # Indices set re-built from constituents.
        assert set(reloaded.indices.keys()) == set(small_world.indices.keys())


@pytest.mark.unit
class TestMarketDictErrors:

    def test_missing_schema_version_raises(self):
        with pytest.raises(ValueError, match="schema_version"):
            market_from_dict({"seed": 0})

    def test_unsupported_schema_version_raises(self):
        with pytest.raises(ValueError, match="Unsupported schema_version"):
            market_from_dict({"schema_version": 999, "seed": 0})


@pytest.mark.unit
class TestSaveLoadFile:

    def test_save_creates_file(self, small_world, tmp_path):
        path = tmp_path / "world.json"
        save_market(small_world, path)
        assert path.exists()
        assert path.stat().st_size > 0

    def test_save_creates_parents(self, small_world, tmp_path):
        path = tmp_path / "subdir" / "deeper" / "world.json"
        save_market(small_world, path)
        assert path.exists()

    def test_load_roundtrips_full_world(self, small_world, tmp_path):
        path = tmp_path / "world.json"
        save_market(small_world, path)
        reloaded = load_market(path)
        assert reloaded.ticker_list() == small_world.ticker_list()
        assert reloaded.latest_prices() == small_world.latest_prices()
        assert reloaded.latest_rate() == small_world.latest_rate()

    def test_load_missing_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_market(tmp_path / "doesnotexist.json")

    def test_save_returns_resolved_path(self, small_world, tmp_path):
        path = tmp_path / "out.json"
        result = save_market(small_world, path)
        assert isinstance(result, Path)
        assert result == path


@pytest.mark.unit
class TestRoundTripWithoutBank:

    def test_world_without_bank_round_trips(self, tmp_path):
        world = SyntheticMarket.generate(
            seed=0, n_securities=30, n_days=10,
            simulate_bank=False, flight_pressure_beta=0.0,
            daily_only=True,)
        assert world.policy_rates == []
        path = tmp_path / "no_bank.json"
        save_market(world, path)
        reloaded = load_market(path)
        assert reloaded.policy_rates == []
        assert reloaded.ticker_list() == world.ticker_list()

    def test_world_without_indices_round_trips(self, tmp_path):
        world = SyntheticMarket.generate(
            seed=0, n_securities=10, n_days=10, build_indices=False,
            daily_only=True,)
        path = tmp_path / "no_indices.json"
        save_market(world, path)
        reloaded = load_market(path)
        # Without indices, the load step should not attempt rebuilds.
        # universe is 10, below the 25 threshold for indices anyway.
        assert reloaded.indices == {}


@pytest.mark.unit
class TestLifecycleAndMacroFields:
    """listing_date + macro_states + active_mask round-trip."""

    def _world(self):
        from frontier_market.synthetic.lifecycle import LifecycleConfig
        return SyntheticMarket.generate(
            seed=9, n_securities=30, n_days=60, daily_only=True,
            simulate_macro=True, macro_couple=True, dynamic_universe=True,
            lifecycle_config=LifecycleConfig(
                ipo_probability=0.3, delist_probability=0.2,
                no_trade_probability=0.05))

    def test_json_round_trip_lifecycle_and_macro_fields(self):
        w = self._world()
        r = market_from_dict(market_to_dict(w))
        assert r.listings() == w.listings()
        assert len(r.macro_states) == 60
        assert [s.date for s in r.macro_states] == [s.date for s in w.macro_states]
        assert r.active_mask == w.active_mask

    def test_parquet_round_trip_lifecycle_and_macro_fields(self, tmp_path):
        pytest.importorskip("pyarrow")  # the optional "parquet" extra
        w = self._world()
        p = save_market(w, tmp_path / "world", format="parquet")
        r = load_market(p)
        assert r.listings() == w.listings()
        assert len(r.macro_states) == 60
        assert r.active_mask == w.active_mask

    def test_an_earlier_schema_version_is_refused(self):
        """Version 7 is the only saved-file format; an earlier file raises."""
        d = market_to_dict(self._world())
        d["schema_version"] = 6
        with pytest.raises(ValueError, match="Unsupported schema_version 6"):
            market_from_dict(d)


def test_a_buyback_programs_resolution_price_round_trips():
    """The price floor's market price on the resolution date (regulation 60(b))
    is set by the generator and survives save and load."""
    from datetime import date as _date
    from frontier_market.synthetic.persistence import (
        _buyback_from_dict, _buyback_to_dict,
    )
    from frontier_market.synthetic.corporate_actions import (
        CorporateActionsConfig,
    )
    w = SyntheticMarket.generate(
        seed=4, n_securities=30, n_days=600, start_date=_date(2024, 1, 2),
        daily_only=True, buybacks=True, build_indices=False,
        # The default probability (1 % a name a year) is too sparse to test.
        corporate_actions_config=CorporateActionsConfig(buyback_prob_per_year=0.5),
    )
    assert w.buyback_programs, "the world scheduled no buyback program"
    for prog in w.buyback_programs:
        bars = w.prices[prog.ticker]
        on_or_before = [b for b in bars if b.date <= prog.commencement_date]
        assert prog.resolution_price == on_or_before[-1].close
        assert _buyback_from_dict(_buyback_to_dict(prog)).resolution_price == prog.resolution_price


def test_dividend_payment_date_and_special_flag_round_trip():
    from datetime import date as _date
    from frontier_market.core.corporate_actions import CashDividend
    from frontier_market.synthetic.persistence import (
        _corp_action_from_dict, _corp_action_to_dict,
    )
    a = CashDividend(ticker="T", action_type=None, ex_date=_date(2024, 4, 2),
                     dividend_per_share=1.25, payment_date=_date(2024, 5, 3), special=True)
    b = _corp_action_from_dict(_corp_action_to_dict(a))
    assert (b.payment_date, b.special, b.dividend_per_share) == (a.payment_date, True, 1.25)


@pytest.fixture(scope="module")
def news_fx_world():
    """One world with news and exchange rates, generated once for the module.

    Module-level, because pytest 10 removes class-scoped fixtures written as
    instance methods; a module-level fixture is the long-standing form.
    """
    return SyntheticMarket.generate(
        seed=3, n_securities=8, n_days=120, build_indices=False, daily_only=True,
        news=True, simulate_fx=True, fx_currencies=["USD", "EUR"],
        require_calibration=False)


@pytest.mark.unit
class TestNewsAndFxRoundTrip:
    """News events (payloads included) and exchange-rate paths survive save and load."""

    def test_the_world_carries_both(self, news_fx_world):
        assert news_fx_world.news_events and any(e.payload for e in news_fx_world.news_events)
        assert any(e.ticker is None for e in news_fx_world.news_events)   # market-wide events
        assert set(news_fx_world.fx_rates) == {"FMUUSD", "FMUEUR"}

    def test_json_round_trip(self, news_fx_world, tmp_path):
        r = load_market(save_market(news_fx_world, tmp_path / "w.json"))
        assert r.news_events == news_fx_world.news_events
        assert r.fx_rates == news_fx_world.fx_rates

    def test_parquet_round_trip(self, news_fx_world, tmp_path):
        pytest.importorskip("pyarrow")  # the optional "parquet" extra
        r = load_market(save_market(news_fx_world, tmp_path / "w", format="parquet"))
        assert r.news_events == news_fx_world.news_events
        assert r.fx_rates == news_fx_world.fx_rates
