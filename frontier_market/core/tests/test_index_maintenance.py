"""Index maintenance (core/indices/maintenance.py): rankings, reviews,
replacements, listings, capital changes, continuity and snapshots, plus one
loop run in which index members delist."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

import pytest

from frontier_market.core.corporate_actions.base import CorporateActionType
from frontier_market.core.corporate_actions.dividends import CashDividend
from frontier_market.core.corporate_actions.splits import StockSplit
from frontier_market.core.indices.engine import IndexEngine
from frontier_market.core.indices.maintenance import (
    MIN_QUOTED_DAYS,
    IndexMaintenance,
    rank_by_market_cap,
    rank_by_mix,
)
from frontier_market.simulation.scenario import build_scenario

D0 = date(2024, 1, 2)


@dataclass
class _Sec:
    ticker: str
    outstanding_shares: int
    listing_date: Optional[date] = None
    delisting_date: Optional[date] = None


def _universe(n=30, **dates):
    """n securities T00..; T00 is the largest (shares fall with the index)."""
    return [
        _Sec(f"T{i:02d}", 1000 * (n - i), *dates.get(f"T{i:02d}", (None, None)))
        for i in range(n)
    ]


def _engine(secs, prices, start=D0, **kw):
    listed = [s for s in secs if s.listing_date is None or s.listing_date <= start]
    eng = IndexEngine()
    eng.index20.constituents = [s.ticker for s in listed[:20]]
    eng.index25.constituents = [s.ticker for s in listed[:25]]
    eng.index10.constituents = [s.ticker for s in listed[:10]]
    eng.initialize(
        prices={s.ticker: prices[s.ticker] for s in listed},
        shares={s.ticker: s.outstanding_shares for s in listed},
    )
    eng.maintenance = IndexMaintenance.for_securities(secs, start, **kw)
    eng.end_of_day(prices)
    eng.maintenance.after_day(eng, start, prices, {})
    return eng


def _value(idx, prices):
    """A weighted index's value at ``prices`` (without rolling it)."""
    raw = idx._raw_cap(prices) if hasattr(idx, "_raw_cap") else (
        idx._float_adjusted_cap(prices) if hasattr(idx, "_float_adjusted_cap")
        else sum(prices[t] * s for t, s in idx.shares_outstanding.items())
    )
    return raw / idx.divisor


class TestRankings:
    def test_market_cap_largest_first_ties_by_ticker(self):
        assert rank_by_market_cap(["B", "A", "C", "Z"], {"A": 5, "B": 5, "C": 9, "Z": 0}) == [
            "C", "A", "B"]

    def test_mix_uses_shares_of_total_and_weights(self):
        m = {"float_cap": {"A": 1.0, "B": 3.0}, "turnover": {"A": 3.0, "B": 1.0},
             "volume": {"A": 3.0, "B": 1.0}, "deals": {"A": 3.0, "B": 1.0}}
        # A: 0.4*0.25 + 0.6*0.75 = 0.55; B: 0.4*0.75 + 0.6*0.25 = 0.45
        assert rank_by_mix(["A", "B"], m) == ["A", "B"]

    def test_mix_without_deals_keeps_the_other_proportions(self):
        m = {"float_cap": {"A": 1.0, "B": 0.0}, "turnover": {"A": 0.0, "B": 1.0},
             "volume": {"A": 0.0, "B": 1.0}, "deals": None}
        # Without deals: A = 0.4/0.9 = 0.444, B = 0.5/0.9 = 0.556.
        assert rank_by_mix(["A", "B"], m) == ["B", "A"]


class TestSessions:
    def test_review_takes_the_top_names_and_keeps_level(self):
        secs = _universe()
        prices = {s.ticker: 10.0 for s in secs}
        eng = _engine(secs, prices)
        m = eng.maintenance
        # T29 becomes the largest by market cap before the July review.
        prices["T29"] = 10_000.0
        eng.end_of_day(prices)
        m.after_day(eng, date(2024, 6, 28), prices, {})
        before = {k: _value(getattr(eng, k), prices) for k in ("index25", "index10")}
        asi_before = _value(eng.all_share, prices)
        m.before_day(eng, date(2024, 7, 1))
        assert "T29" in eng.index20.constituents and "T19" not in eng.index20.constituents
        assert "T29" in eng.index25.constituents and len(eng.index25.constituents) == 25
        assert len(m.reserve["index20"]) == 5 and "T19" in m.reserve["index20"]
        for k, v in before.items():
            assert _value(getattr(eng, k), prices) == pytest.approx(v)
        assert _value(eng.all_share, prices) == pytest.approx(asi_before)
        assert any(c["reason"] == "review" and c["index"] == "index20" for c in m.changes)

    def test_delisted_member_is_replaced_from_the_reserve_by_market_cap(self):
        secs = _universe(T05=(None, date(2024, 3, 4)))
        prices = {s.ticker: 10.0 for s in secs}
        eng = _engine(secs, prices)
        m = eng.maintenance
        m.reserve["index20"] = ["T22", "T21"]          # T21 is the larger
        level = eng.index20.value
        m.before_day(eng, date(2024, 3, 4))
        assert "T05" not in eng.index20.constituents
        assert "T21" in eng.index20.constituents and m.reserve["index20"] == ["T22"]
        assert "T05" not in eng.all_share.shares_outstanding
        assert eng.index20.previous_prices["T21"] == 10.0
        assert eng.index20.value == level
        # Without a reserve, the best-ranked eligible non-member replaces.
        assert "T25" in eng.index25.constituents and len(eng.index25.constituents) == 25

    def test_listing_joins_the_all_share_index_after_its_first_close(self):
        secs = _universe(T29=(date(2024, 2, 1), None))
        prices = {s.ticker: 10.0 for s in secs}
        eng = _engine(secs, prices)
        assert "T29" not in eng.all_share.shares_outstanding
        prices["T29"] = 50.0
        eng.end_of_day(prices)
        v = eng.all_share.previous_close
        eng.maintenance.after_day(eng, date(2024, 2, 1), prices, {})
        assert "T29" in eng.all_share.shares_outstanding
        assert _value(eng.all_share, prices) == pytest.approx(v)

    def test_split_is_adjusted_and_an_ordinary_dividend_is_not(self):
        secs = _universe()
        prices = {s.ticker: 10.0 for s in secs}
        eng = _engine(secs, prices)
        d = date(2024, 3, 4)
        eng.maintenance.before_day(eng, d, [StockSplit(ticker="T00", action_type=CorporateActionType.STOCK_SPLIT, ex_date=d)])
        assert eng.all_share.shares_outstanding["T00"] == 2 * 30_000
        prices["T00"] = 5.0                          # the split halves the price
        vals = eng.end_of_day(prices)
        assert vals["index20"] == pytest.approx(1000.0)
        assert vals["all_share"] == pytest.approx(eng.all_share.base_value)
        eng.maintenance.after_day(eng, d, prices, {})
        d2 = date(2024, 3, 5)
        eng.maintenance.before_day(
            eng, d2, [CashDividend(ticker="T01", action_type=CorporateActionType.CASH_DIVIDEND,
                          ex_date=d2, dividend_per_share=1.0)])
        prices["T01"] = 9.0                          # falls by the dividend
        assert eng.end_of_day(prices)["index20"] < 1000.0

    def test_a_year_of_quotation_is_needed_for_the_20_and_25_name_indices(self):
        recent = date(2024, 1, 2)
        secs = _universe(T29=(recent, None))
        prices = {s.ticker: 10.0 for s in secs}
        prices["T29"] = 1e6
        eng = _engine(secs, prices, start=date(2023, 12, 1))
        m = eng.maintenance
        d = date(2024, 7, 1)
        assert d.toordinal() - recent.toordinal() < MIN_QUOTED_DAYS
        assert "T29" not in m.eligible("index20", d, prices)
        assert "T29" in m.eligible("index10", d, prices)

    def test_snapshot_carries_the_maintenance_state(self):
        secs = _universe()
        prices = {s.ticker: 10.0 for s in secs}
        eng = _engine(secs, prices)
        eng.maintenance.reserve["index20"] = ["T25"]
        snap = eng.snapshot_state()
        eng.maintenance.reserve["index20"] = []
        eng.restore_state(snap)
        assert eng.maintenance.reserve["index20"] == ["T25"]


def test_no_index_holds_a_delisted_security_in_a_run():
    """1 January 1975: regional listings delist mid-run; each index replaces them."""
    sim = build_scenario(
        seed=1, n_days=120, n_securities=40, domestic_per_archetype=1,
        start_date=date(1974, 11, 4), compute_indices=True,
    ).simulation
    m = sim.index_engine.maintenance
    assert m.delisted_on, "the run must contain delistings"
    while sim.step():
        d = sim.tape.dates[sim.current_index - 1]
        for key in ("index20", "index25", "index10"):
            assert all(m.is_listed(t, d) for t in getattr(sim.index_engine, key).constituents)
        assert all(m.is_listed(t, d) for t in sim.index_engine.all_share.shares_outstanding)
    assert any(c["reason"] == "delisting" for c in m.changes)


def test_a_special_dividend_is_adjusted_and_an_ordinary_one_is_not():
    secs = _universe()
    prices = {s.ticker: 10.0 for s in secs}
    eng = _engine(secs, prices)
    d = date(2024, 3, 4)
    special = CashDividend(ticker="T00", action_type=CorporateActionType.CASH_DIVIDEND,
                           ex_date=d, dividend_per_share=1.0, special=True)
    eng.maintenance.before_day(eng, d, [special])
    prices["T00"] = 9.0                              # falls by the special dividend
    vals = eng.end_of_day(prices)
    assert vals["index20"] == pytest.approx(1000.0)
    assert vals["all_share"] == pytest.approx(eng.all_share.base_value)
