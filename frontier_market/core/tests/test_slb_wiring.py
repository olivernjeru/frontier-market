"""``slb_market``, wired into the daily loop.

``build_scenario(slb_market=True)`` wires securities lending into
``MarketSimulation``; it is off by default. Without it ``Participant.can_short``
is always ``False``, and the ``long_short_fund`` archetype -- whose premise is a
market-neutral long/short book -- runs long-only, its short leg discarded.

Measured over 250 days with ``long_short_fund`` seated:

    slb_market off:  can_short=False,  0 short positions,   0 SLB transactions
    slb_market on:   can_short=True,  25 short positions, 197 SLB transactions

The tests also pin three properties of the lending market: loan dates come
from the simulated calendar, a sub-minimum cover returns no inventory, and a
check without issuance data is counted rather than read as zero.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.core.slb.core import (
    DEFAULT_SLB_DATE,
    MIN_SLB_QUANTITY,
    SLBRequest,
    SLBRequestSide,
)
from frontier_market.core.slb.market import SLBMarket
from frontier_market.core.slb.matching import SLBMatchingEngine
from frontier_market.core.slb.short_selling import ShortSellingManager
from frontier_market.participants.substrate.account import Account
from frontier_market.simulation.scenario import build_scenario


def _run(**kwargs):
    scenario = build_scenario(
        seed=5, n_days=250, n_securities=30, start_date=date(2022, 1, 4),
        extra_archetypes=("long_short_fund",), **kwargs
    )
    sim = scenario.simulation
    while sim.step():
        pass
    return sim


# ------------------------------------------------------------- reachability


@pytest.mark.unit
def test_default_run_has_no_slb_market():
    assert build_scenario(
        seed=4, n_days=20, n_securities=25
    ).simulation.slb_market is None


@pytest.mark.unit
def test_opt_in_sources_eligibility_and_issuance_from_the_world():
    """Without issued-share data every short is refused, so the wiring would
    look present and behave absent."""
    sim = build_scenario(
        seed=5, n_days=20, n_securities=30, slb_market=True,
        start_date=date(2022, 1, 4),
    ).simulation
    market = sim.slb_market
    assert market is not None
    assert market.eligible_tickers, "no SLB-eligible tickers were sourced"
    assert market.shares_issued, "no issued-share data was sourced"
    assert all(v > 0 for v in market.shares_issued.values())


@pytest.mark.slow
def test_enabling_slb_actually_unlocks_shorting():
    """The point of the wiring."""
    off, on = _run(), _run(slb_market=True)

    def shorts(sim):
        return sum(
            1
            for p in sim.participants
            for q in p.account.holdings.values()
            if q < 0
        )

    hedgers_off = [p for p in off.participants if "long_short" in p.participant_id]
    hedgers_on = [p for p in on.participants if "long_short" in p.participant_id]
    assert hedgers_on, "fixture seated no long_short_fund"

    assert not any(p.can_short for p in hedgers_off)
    assert all(p.can_short for p in hedgers_on)
    assert shorts(off) == 0
    assert shorts(on) > 0
    assert len(on.slb_market.matching.transactions) > 0


# ---------------------------------------------------------- the loan date


@pytest.mark.unit
def test_the_matching_engine_never_reads_the_wall_clock():
    """Loan dates come from the simulated calendar, never `date.today()`,
    which would stamp a 1995 loan with the present and give the same seed
    different dates on different days.

    Asserted behaviorally rather than by scanning the source: a source scan for
    "date.today()" would trip over the explanatory comment that names it.
    """
    assert SLBMatchingEngine().current_date is None
    assert DEFAULT_SLB_DATE == date(2022, 8, 12)

    market = SLBMarket(
        eligible_tickers={"MZIM"}, shares_issued={"MZIM": 1_000_000}
    )
    historical = date(1995, 6, 1)
    market.seed_lenders({"MZIM": 10.0}, historical)
    assert market.matching.current_date == historical, (
        "the simulated date did not reach the matching engine"
    )


@pytest.mark.slow
def test_loan_dates_come_from_the_simulated_calendar():
    sim = _run(slb_market=True)
    txns = list(sim.slb_market.matching.transactions.values())
    assert txns, "fixture produced no SLB transactions"

    tape_dates = set(sim.tape.dates)
    starts = {t.start_date for t in txns if getattr(t, "start_date", None)}
    assert starts, "transactions carry no start date"
    assert starts <= tape_dates, (
        f"loan start dates outside the simulated calendar: {sorted(starts - tape_dates)[:3]}"
    )


@pytest.mark.unit
def test_lender_top_up_ids_follow_the_ticker_order():
    """Ids come from a counter, and the top-up walks the tickers sorted.

    A set's iteration order varies with ``PYTHONHASHSEED``, so without the sort
    the same seed would give each ticker's request a different id in another
    process.
    """
    # Twelve names, so a set that happens to iterate sorted is not a pass.
    tickers = [f"T{n:02d}" for n in range(12)]
    market = SLBMarket(
        eligible_tickers=set(reversed(tickers)),
        shares_issued={t: 100_000 for t in tickers},
    )
    market.seed_lenders({}, date(2022, 1, 4))
    requests = market.matching.lend_requests
    assert [r.ticker for r in requests] == tickers
    assert [r.request_id for r in requests] == [
        f"LEND-{n:08d}" for n in range(1, 13)]


@pytest.mark.unit
def test_a_loan_dated_with_a_non_date_raises():
    """A driver that injects a non-date gets an error, not a loan due the day
    it starts: the loan's return date is the start plus its duration, and a
    failure there must not be swallowed."""
    engine = SLBMatchingEngine(current_date="2022-01-04")  # a string, not a date
    engine.lend_requests.append(SLBRequest(
        request_id="LEND-1", agent_id="L", client_id="L", side=SLBRequestSide.LEND,
        ticker="MZIM", quantity=1_000, fee_rate=0.02, duration_days=365,
    ))
    borrow = SLBRequest(
        request_id="BORROW-1", agent_id="B", client_id="B", side=SLBRequestSide.BORROW,
        ticker="MZIM", quantity=500, fee_rate=0.10, duration_days=30,
    )
    with pytest.raises(TypeError):
        engine.submit_request(borrow, {"MZIM": 10.0})
    assert not engine.transactions


@pytest.mark.slow
def test_two_runs_with_one_seed_issue_the_same_lending_ids():
    """Loan and request ids are part of the run's reproducible state."""
    first, second = _run(slb_market=True), _run(slb_market=True)

    def ids(sim):
        m = sim.slb_market.matching
        return (list(m.transactions),
                [r.request_id for r in m.lend_requests + m.borrow_requests])

    loans, requests = ids(first)
    assert loans, "fixture produced no SLB transactions"
    assert (loans, requests) == ids(second)
    assert loans == [f"SLB-{n:08d}" for n in range(1, len(loans) + 1)]


# ------------------------------------------- returning more than was covered


@pytest.mark.unit
def test_a_sub_minimum_cover_does_not_conjure_inventory():
    """Rounding a 1-share cover up to `MIN_SLB_QUANTITY` would return 100
    shares to the lendable pool, inventing 99 out of nothing."""
    market = SLBMarket(
        eligible_tickers={"MZIM"}, shares_issued={"MZIM": 1_000_000}
    )
    account = Account(participant_id="p1", initial_cash=100_000.0)
    before = market._lendable("MZIM")
    market.on_cover(account, "MZIM", 1, 1.0)
    after = market._lendable("MZIM")
    assert after == before, (
        f"covering 1 share changed lendable supply by {after - before}; a "
        "sub-minimum return must be dropped, not rounded up to "
        f"{MIN_SLB_QUANTITY}"
    )


@pytest.mark.unit
def test_a_full_size_cover_does_return_inventory():
    """The complement: a full-size return reaches the pool."""
    market = SLBMarket(
        eligible_tickers={"MZIM"}, shares_issued={"MZIM": 1_000_000}
    )
    account = Account(participant_id="p1", initial_cash=100_000.0)
    before = market._lendable("MZIM")
    market.on_cover(account, "MZIM", 500, 500.0)
    assert market._lendable("MZIM") == before + 500


# ----------------------------------------------- checks on missing data


@pytest.mark.unit
def test_a_disclosure_check_without_issuance_data_is_counted():
    """It returns False -- "no disclosure required" -- for a ticker whose data
    is simply missing. That is indistinguishable from a genuine pass, so the
    case is counted."""
    mgr = ShortSellingManager(shares_issued={})
    assert mgr.unknown_issuance_checks == 0
    assert mgr.check_disclosure_threshold("p1", "UNKNOWN") is False
    assert mgr.unknown_issuance_checks == 1


@pytest.mark.unit
def test_aggregate_short_pct_distinguishes_zero_from_unknown():
    mgr = ShortSellingManager(shares_issued={"KNOWN": 1_000_000})
    assert mgr.get_aggregate_short_pct("UNKNOWN") == 0.0
    assert mgr.unknown_issuance_checks == 1
    assert mgr.aggregate_short_pct_or_none("UNKNOWN") is None
    assert mgr.aggregate_short_pct_or_none("KNOWN") == 0.0


@pytest.mark.unit
def test_a_short_is_still_refused_without_issuance_data():
    """The gate stays strict -- nothing trades on a vacuous check."""
    mgr = ShortSellingManager(shares_issued={})
    ok, reason = mgr.validate_short_sale("p1", "UNKNOWN", 100, "SLB-1")
    assert not ok
    assert "shares issued" in reason.lower()
