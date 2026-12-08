"""Tests of EventCalendar, pre-generation injection, mid-simulation
injection (cash dividend / trading halt / market closure / terminal halt),
and tape branching."""

from __future__ import annotations

from datetime import date, timedelta
from typing import List

import pytest

from frontier_market.infrastructure.event_store import EventType
from frontier_market.core.corporate_actions import CashDividend
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.calendar import (
    CalendarEntry,
    EventCalendar,
    branch_tape_with_action,
)
from frontier_market.simulation.loop import MarketSimulation
from frontier_market.simulation.snapshot import restore, snapshot
from frontier_market.simulation.tape import PriceTape
from frontier_market.synthetic.news import NewsEvent
from frontier_market.synthetic.world import SyntheticMarket

TICKER = "MZIM"


@pytest.fixture(scope="module")
def registry() -> ParticipantRegistry:
    return ParticipantRegistry()


@pytest.fixture(scope="module")
def rich_world() -> SyntheticMarket:
    """Daily-only world with bank + CA + news spanning holidays and MPC days."""
    return SyntheticMarket.generate(
        seed=11, n_securities=8, n_days=300, daily_only=True,
        build_indices=False, news=True, start_date=date(2023, 12, 1),
    )


def _flat_tape(n: int = 12, px: float = 100.0) -> PriceTape:
    dates = [date(2024, 3, 4) + timedelta(days=i) for i in range(n)]
    return PriceTape(
        dates=dates, closes={TICKER: [px] * n}, volumes={TICKER: [1e7] * n},
    )


class _AlwaysBuy:
    """Buys 100 shares of TICKER every day (probe for halts/closures)."""

    name = "always_buy"

    def decide(self, archetype, account, portfolio, view):
        from frontier_market.participants.behaviors.base import buy
        return [buy(TICKER, 100, view.prices[TICKER])]


def _buyer(registry):
    return registry.build_participant(
        "buyer", "institutional", capital=50_000_000, behavior=_AlwaysBuy(),
    )


def _fill_dates(sim) -> List[str]:
    return [e.payload["date"] for e in sim.event_log.fills]


# --------------------------------------------------------------- calendar


class TestEventCalendar:
    def test_from_world_aggregates_all_sources(self, rich_world):
        cal = EventCalendar.from_world(rich_world)
        kinds = {e.kind for e in cal._entries}
        by_kind = {
            k: len([e for e in cal._entries if e.kind == k]) for k in kinds
        }
        assert by_kind["corporate_action"] == len(rich_world.corporate_actions)
        assert by_kind["news"] == len(rich_world.news_events)
        assert by_kind["mpc"] == sum(
            r.is_mpc_date for r in rich_world.policy_rates
        ) > 0
        # Window spans Christmas / Boxing Day / New Year at minimum.
        assert by_kind["holiday"] >= 3

    def test_queries(self):
        cal = EventCalendar([
            CalendarEntry(date(2024, 1, 10), "custom", payload={"n": 1}),
            CalendarEntry(date(2024, 1, 20), "news", ticker="AAA"),
            CalendarEntry(date(2024, 1, 20), "corporate_action", ticker="BBB"),
            CalendarEntry(date(2024, 2, 5), "mpc"),
        ])
        assert len(cal.events_on(date(2024, 1, 20))) == 2
        assert len(cal.events_on(date(2024, 1, 20), kind="news")) == 1
        assert [e.kind for e in cal.events_between(date(2024, 1, 1), date(2024, 1, 31))] == [
            "custom", "corporate_action", "news",
        ]
        nxt = cal.next_event(date(2024, 1, 10))
        assert nxt.date == date(2024, 1, 20)
        assert cal.next_event(date(2024, 1, 10), ticker="BBB").kind == "corporate_action"
        assert cal.next_event(date(2024, 2, 5)) is None
        assert [e.kind for e in cal.upcoming(date(2024, 1, 20), 30)] == [
            "corporate_action", "news", "mpc",
        ]

    def test_schedule_event_and_records(self):
        cal = EventCalendar()
        entry = cal.schedule_event(
            date(2024, 3, 1), "custom", payload={"note": "marker"}, ticker="AAA",
        )
        assert entry in cal.events_on(date(2024, 3, 1))
        rec = cal.to_records()[0]
        assert rec == {
            "date": "2024-03-01", "kind": "custom", "ticker": "AAA",
            "payload": {"note": "marker"}, "source": "user",
        }
        with pytest.raises(ValueError):
            cal.schedule_event(date(2024, 3, 1), "not_a_kind")


# ------------------------------------------------- pre-generation injection


class TestPreGenerationInjection:
    KW = dict(
        seed=11, n_securities=4, n_days=40, daily_only=True,
        build_indices=False, corporate_actions=False,
    )

    def test_extra_corporate_action_is_first_class(self):
        base = SyntheticMarket.generate(**self.KW)
        ticker = base.ticker_list()[0]
        div = CashDividend(
            ticker=ticker, action_type=None,
            ex_date=date(2024, 2, 7), dividend_per_share=2.0,
        )
        w = SyntheticMarket.generate(**self.KW, extra_corporate_actions=[div])
        assert w.corporate_actions == [div]
        # The tape adjustment matches the generator's own factor math.
        base_closes = [b.close for b in base.prices[ticker]]
        inj_closes = [b.close for b in w.prices[ticker]]
        ex_idx = next(
            i for i, b in enumerate(base.prices[ticker])
            if b.date >= div.ex_date
        )
        assert inj_closes[:ex_idx] == base_closes[:ex_idx]
        prev = base_closes[ex_idx - 1]
        factor = div.adjusted_reference_price(prev) / prev
        assert inj_closes[ex_idx] == pytest.approx(base_closes[ex_idx] * factor)
        # Visible on the calendar like any generated action.
        cal = EventCalendar.from_world(w)
        assert cal.events_on(div.ex_date, kind="corporate_action")

    def test_extra_news_event_without_news_flag(self):
        base = SyntheticMarket.generate(**self.KW)
        ticker = base.ticker_list()[0]
        shock = NewsEvent(
            event_id="inj1", date=date(2024, 2, 14), scope="firm",
            kind="custom_shock", ticker=ticker, surprise=-1.0,
            drift_shift=0.0, vol_mult=1.0, jump=-0.10, decay_days=5,
            headline="Injected shock",
        )
        w = SyntheticMarket.generate(**self.KW, extra_news_events=[shock])
        assert w.news_events == [shock]
        ex_idx = next(
            i for i, b in enumerate(base.prices[ticker])
            if b.date >= shock.date
        )
        base_closes = [b.close for b in base.prices[ticker]]
        inj_closes = [b.close for b in w.prices[ticker]]
        assert inj_closes[:ex_idx] == base_closes[:ex_idx]
        assert inj_closes[ex_idx] < base_closes[ex_idx]  # negative jump

    def test_empty_extras_are_identity(self):
        a = SyntheticMarket.generate(**self.KW)
        b = SyntheticMarket.generate(
            **self.KW, extra_corporate_actions=(), extra_news_events=(),
        )
        for t in a.prices:
            assert [x.close for x in a.prices[t]] == [x.close for x in b.prices[t]]


# ---------------------------------------------------- mid-sim injection


class TestMidSimInjection:
    def test_cash_dividend_credits_holders(self, registry):
        tape = _flat_tape()
        p = _buyer(registry)
        sim = MarketSimulation(tape, [p], seed=1)
        sim.inject_event(
            tape.dates[6], "cash_dividend",
            payload={"dividend_per_share": 5.0}, ticker=TICKER,
        )
        for _ in range(6):
            sim.step()
        qty = p.account.holdings[TICKER]
        cash_before = p.account.cash
        sim.step()  # the ex bar
        assert p.account.cash == pytest.approx(
            cash_before + qty * 5.0
            - 100 * 100.0  # the day's buy notional...
            - p.compute_fee(100 * 100.0, "buy"),  # ...plus its fee
            rel=1e-6,
        )
        events = sim.event_log.of_type(EventType.CORPORATE_ACTION_APPLIED)
        assert len(events) == 1
        assert events[0].payload["action"] == "INJECTED_CASH_DIVIDEND"

    def test_trading_halt_drops_intents(self, registry):
        tape = _flat_tape()
        sim = MarketSimulation(tape, [_buyer(registry)], seed=1)
        sim.inject_event(
            tape.dates[3], "trading_halt", payload={"days": 2}, ticker=TICKER,
        )
        sim.run()
        fills = _fill_dates(sim)
        assert tape.dates[3].isoformat() not in fills
        assert tape.dates[4].isoformat() not in fills
        assert tape.dates[2].isoformat() in fills
        assert tape.dates[5].isoformat() in fills

    def test_market_closure_skips_round_but_settles(self, registry):
        tape = _flat_tape()
        p = _buyer(registry)
        sim = MarketSimulation(tape, [p], seed=1)
        sim.inject_event(tape.dates[4], "market_closure")
        sim.run()
        fills = _fill_dates(sim)
        assert tape.dates[4].isoformat() not in fills
        assert tape.dates[3].isoformat() in fills and tape.dates[5].isoformat() in fills
        # The day-1 buy (T+3) settled on the closure day regardless.
        assert p.account.settled_holdings.get(TICKER, 0) > 0

    def test_terminal_halt(self, registry):
        tape = _flat_tape()
        sim = MarketSimulation(tape, [_buyer(registry)], seed=1)
        sim.inject_event(tape.dates[5], "halt")
        result = sim.run()
        assert result.steps == 6  # the halt bar completes, then the run stops
        assert result.reason == "terminal_halt"

    def test_constructor_list_equals_runtime_calls(self, registry):
        tape = _flat_tape()
        spec = [
            {
                "date": tape.dates[6], "kind": "cash_dividend",
                "ticker": TICKER, "payload": {"dividend_per_share": 5.0},
            },
        ]
        a = MarketSimulation(tape, [_buyer(registry)], seed=1, injected_events=spec)
        a.run()
        b = MarketSimulation(tape, [_buyer(registry)], seed=1)
        b.inject_event(
            tape.dates[6], "cash_dividend",
            payload={"dividend_per_share": 5.0}, ticker=TICKER,
        )
        b.run()
        assert (
            a.participants[0].account.snapshot()
            == b.participants[0].account.snapshot()
        )

    def test_validation(self, registry):
        sim = MarketSimulation(_flat_tape(), [_buyer(registry)], seed=1)
        with pytest.raises(ValueError):
            sim.inject_event(date(2024, 3, 5), "tape_rewrite")
        with pytest.raises(ValueError):
            sim.inject_event(date(2024, 3, 5), "cash_dividend")  # no ticker
        with pytest.raises(ValueError):
            sim.inject_event(
                date(2024, 3, 5), "cash_dividend", ticker=TICKER,
                payload={"dividend_per_share": 0.0},
            )
        with pytest.raises(ValueError):
            sim.inject_event(
                date(2024, 3, 5), "trading_halt", ticker=TICKER,
                payload={"days": 0},
            )

    def test_snapshot_restore_with_pending_injections(self, registry):
        tape = _flat_tape()

        def build():
            sim = MarketSimulation(tape, [_buyer(registry)], seed=1)
            sim.inject_event(
                tape.dates[6], "cash_dividend",
                payload={"dividend_per_share": 5.0}, ticker=TICKER,
            )
            sim.inject_event(
                tape.dates[8], "trading_halt", payload={"days": 1}, ticker=TICKER,
            )
            return sim

        def run_out(sim):
            while not sim.is_terminal():
                if not sim.step():
                    break
            return sim.participants[0].account.snapshot()

        straight = run_out(build())

        interrupted = build()
        interrupted.step()
        interrupted.step()
        snap = snapshot(interrupted)
        interrupted.step()
        restore(interrupted, snap)  # rewind: pending queue restored too
        assert run_out(interrupted) == straight


# --------------------------------------------------------- tape branching


class TestBranchTape:
    def test_branch_applies_factor_from_index(self):
        tape = _flat_tape(px=100.0)
        div = CashDividend(
            ticker=TICKER, action_type=None,
            ex_date=tape.dates[5], dividend_per_share=10.0,
        )
        branched = branch_tape_with_action(tape, div, from_index=5)
        assert branched.closes[TICKER][:5] == [100.0] * 5
        assert branched.closes[TICKER][5:] == pytest.approx([90.0] * 7)
        # Original untouched; dates/volumes carried over.
        assert tape.closes[TICKER] == [100.0] * 12
        assert branched.dates == tape.dates
        assert branched.volumes[TICKER] == tape.volumes[TICKER]

    @staticmethod
    def _ohlc_tape():
        base = _flat_tape(px=100.0)
        return PriceTape(
            dates=list(base.dates),
            closes={t: list(s) for t, s in base.closes.items()},
            volumes={t: list(s) for t, s in base.volumes.items()},
            highs={t: [c * 1.01 for c in s] for t, s in base.closes.items()},
            lows={t: [c * 0.99 for c in s] for t, s in base.closes.items()},
            opens={t: list(s) for t, s in base.closes.items()},
        ).with_warmup(3)

    def test_branch_carries_every_series(self):
        # The branch must carry every series: rebuilt from dates/closes/volumes
        # alone it would silently drop highs/lows — which the resting-order
        # ledger uses to detect limit crossings — and the history-only warmup
        # prefix.
        tape = self._ohlc_tape()
        div = CashDividend(
            ticker=TICKER, action_type=None,
            ex_date=tape.dates[5], dividend_per_share=10.0,
        )
        branched = branch_tape_with_action(tape, div, from_index=5)
        for series in ("highs", "lows", "opens"):
            assert TICKER in getattr(branched, series), f"{series} dropped"
        assert branched.warmup_bars == 3
        assert branched.warmup_closes[TICKER] == tape.warmup_closes[TICKER]
        # The original is never mutated (9 bars: 12 less the 3 warmup).
        assert tape.highs[TICKER] == [101.0] * len(tape)

    def test_branch_scales_every_price_series_not_just_closes(self):
        """The branch scales highs and lows with the closes.

        Scaling ``closes`` by the action's adjustment factor while carrying
        ``highs``/``lows`` through unscaled would make the branched tape
        internally impossible: on a 2:1 split of a flat 98/100/102 bar, close
        100.0 -> 50.0 while the low stayed 98.0 -- **the session low above its
        own close**.

        Not cosmetic, and it lands on this module's own subject: the
        resting-order ledger detects crossings from ``highs``/``lows``, so on
        such a tape every resting sell would look crossed and no resting buy
        ever would.
        """
        tape = self._ohlc_tape()
        div = CashDividend(
            ticker=TICKER, action_type=None,
            ex_date=tape.dates[5], dividend_per_share=10.0,
        )
        branched = branch_tape_with_action(tape, div, from_index=5)
        factor = branched.closes[TICKER][5] / tape.closes[TICKER][5]
        assert factor == pytest.approx(0.9)

        for series in ("highs", "lows", "opens"):
            before = getattr(tape, series)[TICKER]
            after = getattr(branched, series)[TICKER]
            assert after[:5] == before[:5], f"{series} scaled before the ex-date"
            assert after[5:] == pytest.approx(
                [v * factor for v in before[5:]]
            ), f"{series} not scaled from the ex-date"

        # The invariant that makes it checkable without knowing the factor:
        # low <= close <= high must survive the branch.
        for i in range(len(branched)):
            lo = branched.lows[TICKER][i]
            hi = branched.highs[TICKER][i]
            close = branched.closes[TICKER][i]
            assert lo <= close <= hi, (
                f"bar {i} is impossible after the branch: "
                f"low={lo} close={close} high={hi}"
            )

    def test_branch_validation(self):
        tape = _flat_tape()
        div = CashDividend(
            ticker=TICKER, action_type=None,
            ex_date=tape.dates[5], dividend_per_share=10.0,
        )
        with pytest.raises(ValueError):
            branch_tape_with_action(tape, div, from_index=0)
        with pytest.raises(ValueError):
            branch_tape_with_action(tape, div, from_index=len(tape))
        bad = CashDividend(
            ticker="NOPE", action_type=None,
            ex_date=tape.dates[5], dividend_per_share=10.0,
        )
        with pytest.raises(ValueError):
            branch_tape_with_action(tape, bad, from_index=5)
