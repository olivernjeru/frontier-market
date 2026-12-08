"""Consumers of the news and calendar feeds.

Why this exists
---------------
``MarketView.news_today`` / ``news_recent`` / ``calendar`` are published on the
view, and two consumers read them, both through one derived signal,
``MarketView.event_severity``:

1. ``Participant._shape_order`` -- entries are sized down by ``(1 - severity)``
   and refused above ``EVENT_RISK_REFUSE_ABOVE``. Buys only.
2. ``MarketMakerKit`` -- drives ``compute_quote(toxic=...)``, the
   adverse-selection widener.

The shared signal means "how loud is the news here" has one definition rather
than one per caller.

Methodology
-----------
Glosten & Milgrom (1985), Copeland & Galai (1983): a maker quoting against
possibly-informed flow widens the spread to price that risk; an information
event is the canonical trigger.

``NewsEvent.drift_shift`` decays forward over ``decay_days``, so a behavior
reading today's news holds genuinely predictive information. Every consumer
here is therefore defensive -- size down, widen -- and never
directional, so the wiring hands no seat a free alpha edge. Asserted by
``TestConsumersAreDefensiveOnly``.
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.participants.behaviors.base import (
    SCHEDULED_EVENT_SEVERITY,
    MarketView,
)
from frontier_market.participants.participant import (
    EVENT_RISK_REFUSE_ABOVE,
)
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.core.regulatory.era_profile import get_era_profile
from frontier_market.synthetic.news import NewsEvent

D = date(2024, 3, 4)
TICKERS = ["MZIM", "KIBE"]
PRICES = {"MZIM": 100.0, "KIBE": 50.0}
SECTORS = {"MZIM": "banking", "KIBE": "telecom"}


# Class-scoped, one instance per test class, and defined at module level: pytest
# 9.1 deprecates class-scoped fixtures written as instance methods, and pytest 10
# removes them (seen in the release gate).
@pytest.fixture(scope="class")
def registry():
    return ParticipantRegistry()


def _news(scope: str, surprise: float, *, ticker=None, sector=None) -> NewsEvent:
    return NewsEvent(
        event_id=f"{scope}-{surprise}", date=D, scope=scope, kind="k",
        surprise=surprise, drift_shift=0.0, vol_mult=1.0, jump=0.0,
        decay_days=5, headline="h", ticker=ticker, sector=sector,
    )


def _view(**kw) -> MarketView:
    base = dict(
        prices=PRICES, tickers=list(TICKERS), sector_map=SECTORS,
        current_date=D, era_profile=get_era_profile(D),
    )
    base.update(kw)
    return MarketView(**base)


class TestEventSeverityScopeMapping:
    def test_zero_without_news_or_calendar(self):
        """The universal no-op that keeps every existing run bit-identical."""
        v = _view()
        assert v.event_severity("MZIM") == 0.0
        assert v.event_severity("KIBE") == 0.0

    def test_firm_news_reaches_only_its_own_ticker(self):
        v = _view(news_today=[_news("firm", 0.4, ticker="MZIM")])
        assert v.event_severity("MZIM") == pytest.approx(0.4)
        assert v.event_severity("KIBE") == 0.0

    def test_sector_news_reaches_the_sector_through_sector_map(self):
        v = _view(news_today=[_news("sector", 0.5, sector="banking")])
        assert v.event_severity("MZIM") == pytest.approx(0.5)   # banking
        assert v.event_severity("KIBE") == 0.0                  # telecom

    @pytest.mark.parametrize("scope", ["macro", "regulatory"])
    def test_market_wide_news_reaches_every_name(self, scope):
        v = _view(news_today=[_news(scope, 0.3)])
        assert v.event_severity("MZIM") == pytest.approx(0.3)
        assert v.event_severity("KIBE") == pytest.approx(0.3)

    def test_severity_is_the_worst_not_the_sum(self):
        """Two events must not make a name twice as uncertain."""
        v = _view(news_today=[
            _news("firm", 0.3, ticker="MZIM"),
            _news("firm", 0.5, ticker="MZIM"),
            _news("macro", 0.2),
        ])
        assert v.event_severity("MZIM") == pytest.approx(0.5)

    def test_negative_surprise_counts_by_magnitude(self):
        v = _view(news_today=[_news("firm", -0.7, ticker="MZIM")])
        assert v.event_severity("MZIM") == pytest.approx(0.7)

    def test_severity_is_bounded_to_one(self):
        v = _view(news_today=[_news("firm", 3.0, ticker="MZIM")])
        assert v.event_severity("MZIM") == 1.0


class TestCalendarContribution:
    class _Cal:
        """Minimal duck-typed calendar (EventCalendar is exercised end-to-end
        by the turnkey tests; this isolates the scoring rule)."""

        def __init__(self, entries):
            self._e = entries

        def events_on(self, d, kind=None):
            return [e for e in self._e if e["date"] == d]

    @staticmethod
    def _entry(kind, ticker=None):
        return type("E", (), {"kind": kind, "ticker": ticker, "date": D})()

    def _cal(self, *entries):
        class C:
            def events_on(_s, d, kind=None):
                return list(entries)
        return C()

    def test_scheduled_corporate_action_scores_the_floor(self):
        v = _view(calendar=self._cal(self._entry("corporate_action", "MZIM")))
        assert v.event_severity("MZIM") == pytest.approx(SCHEDULED_EVENT_SEVERITY)
        assert v.event_severity("KIBE") == 0.0

    def test_mpc_day_is_market_wide(self):
        v = _view(calendar=self._cal(self._entry("mpc")))
        assert v.event_severity("MZIM") == pytest.approx(SCHEDULED_EVENT_SEVERITY)
        assert v.event_severity("KIBE") == pytest.approx(SCHEDULED_EVENT_SEVERITY)

    def test_holidays_are_not_information(self):
        v = _view(calendar=self._cal(self._entry("holiday")))
        assert v.event_severity("MZIM") == 0.0

    def test_a_bigger_surprise_beats_the_scheduled_floor(self):
        v = _view(
            news_today=[_news("firm", 0.8, ticker="MZIM")],
            calendar=self._cal(self._entry("corporate_action", "MZIM")),
        )
        assert v.event_severity("MZIM") == pytest.approx(0.8)

    def test_scheduled_floor_never_refuses_an_order(self):
        """A known ex-date must shrink participation, not halt it."""
        assert SCHEDULED_EVENT_SEVERITY < EVENT_RISK_REFUSE_ABOVE


class TestSeverityMemo:
    def test_the_memo_is_shared_across_per_participant_view_copies(self):
        """The loop copies the view per seat with ``dataclasses.replace``.

        If the memo were not shared by reference, ``EventCalendar.events_on``
        -- a linear scan of every entry over the whole horizon -- would run
        once per ticker per seat per bar.
        """
        from dataclasses import replace as dc_replace

        v = _view(news_today=[_news("firm", 0.4, ticker="MZIM")])
        v.event_severity("MZIM")
        copy = dc_replace(v, open_orders=())
        assert copy._event_cache is v._event_cache
        assert copy._event_cache["MZIM"] == pytest.approx(0.4)


class TestShapeOrderDamper:
    def _seat(self, registry):
        return registry.build_participant(
            "p1", "institutional", capital=1e9, sector_map=SECTORS
        )

    def _shape(self, p, view, *, buy=True, qty=10_000):
        from frontier_market.participants.behaviors.base import buy as _b, sell as _s

        intent = (_b if buy else _s)("MZIM", qty, PRICES["MZIM"])
        return p._shape_order(intent, view)

    def test_no_news_leaves_the_order_untouched(self, registry):
        p = self._seat(registry)
        shaped, reason = self._shape(p, _view())
        assert reason is None and shaped.quantity == 10_000

    def test_moderate_news_sizes_the_entry_down(self, registry):
        p = self._seat(registry)
        v = _view(news_today=[_news("firm", 0.4, ticker="MZIM")])
        shaped, reason = self._shape(p, v)
        assert reason is None
        assert shaped.quantity == 6_000, "expected 10,000 * (1 - 0.4)"

    def test_severe_news_refuses_the_entry(self, registry):
        p = self._seat(registry)
        v = _view(news_today=[_news("firm", 0.9, ticker="MZIM")])
        shaped, reason = self._shape(p, v)
        assert shaped is None and reason == "event_risk"

    def test_exits_are_never_damped(self, registry):
        """The trapping failure ``sellable_capped`` documents, in a new guise.

        A seat that cannot leave a position during bad news is worse off than
        one that never sized into it.
        """
        p = self._seat(registry)
        p.account.holdings["MZIM"] = 10_000
        p.account.settled_holdings["MZIM"] = 10_000
        v = _view(news_today=[_news("firm", 0.95, ticker="MZIM")])
        shaped, reason = self._shape(p, v, buy=False)
        assert reason is None and shaped.quantity == 10_000

    def test_the_damped_quantity_is_still_a_whole_board_lot(self, registry):
        """The damper runs before lot rounding; this proves the ordering."""
        p = self._seat(registry)
        era = get_era_profile(D)
        lot = int(getattr(era, "min_board_lot", 1) or 1)
        assert lot > 1, "era has no board lot; this test would be vacuous"
        v = _view(news_today=[_news("firm", 0.333, ticker="MZIM")])
        shaped, reason = self._shape(p, v, qty=10_000)
        assert reason is None
        assert shaped.quantity % lot == 0, (
            f"damped quantity {shaped.quantity} is not a whole lot of {lot}"
        )

    def test_a_name_without_news_is_unaffected_while_another_is_hit(self, registry):
        p = self._seat(registry)
        from frontier_market.participants.behaviors.base import buy as _b

        v = _view(news_today=[_news("firm", 0.5, ticker="MZIM")])
        hit, _ = p._shape_order(_b("MZIM", 10_000, 100.0), v)
        clean, _ = p._shape_order(_b("KIBE", 10_000, 50.0), v)
        assert hit.quantity == 5_000
        assert clean.quantity == 10_000


class TestConsumersAreDefensiveOnly:
    """The methodology guard: no consumer may take a directional news bet.

    ``drift_shift`` decays forward, so a directional reader would hold a real
    predictive edge and every downstream result would become a statement about
    that edge rather than about the market. A change that makes a behavior
    trade the sign of the news must be a decision recorded with its reason,
    not a side effect.
    """

    def test_news_never_increases_an_order(self, registry):
        from frontier_market.participants.behaviors.base import buy as _b

        p = registry.build_participant(
            "p1", "institutional", capital=1e9, sector_map=SECTORS
        )
        clean, _ = p._shape_order(_b("MZIM", 10_000, 100.0), _view())
        for surprise in (0.1, 0.3, 0.5, -0.5, -0.9):
            v = _view(news_today=[_news("firm", surprise, ticker="MZIM")])
            shaped, _reason = p._shape_order(_b("MZIM", 10_000, 100.0), v)
            got = 0 if shaped is None else shaped.quantity
            assert got <= clean.quantity, (
                f"surprise {surprise} INCREASED the order ({got} > "
                f"{clean.quantity}) -- that is a directional bet, not risk "
                "management"
            )

    def test_severity_ignores_the_sign(self, registry):
        """Good news and bad news of equal magnitude damp identically."""
        good = _view(news_today=[_news("firm", 0.5, ticker="MZIM")])
        bad = _view(news_today=[_news("firm", -0.5, ticker="MZIM")])
        assert good.event_severity("MZIM") == bad.event_severity("MZIM")


class TestMarketMakerWidensOnInformation:
    def _quote(self, *, severity: float):
        from frontier_market.participants.kits.market_maker.kit import (
            MarketMakerKit,
        )

        kit = MarketMakerKit()
        registry = ParticipantRegistry()
        p = registry.build_participant(
            "mm", "market_maker", capital=1e9, sector_map=SECTORS, behavior=kit
        )
        news = [_news("firm", severity, ticker="MZIM")] if severity else []
        # A history with enough bars for the realized-vol estimate.
        hist = {t: [PRICES[t]] * 12 for t in TICKERS}
        v = _view(news_today=news, history=hist,
                  volumes={t: 1e7 for t in TICKERS})
        intents = kit.decide(p.archetype, p.account, p.portfolio, v)
        by_side = {}
        for i in intents:
            if i.ticker == "MZIM":
                by_side["buy" if i.is_buy else "sell"] = i.price
        return by_side

    def test_spread_widens_under_news(self):
        calm = self._quote(severity=0.0)
        toxic = self._quote(severity=0.9)
        assert calm and toxic, "the maker quoted nothing; test would be vacuous"
        calm_spread = calm["sell"] - calm["buy"]
        toxic_spread = toxic["sell"] - toxic["buy"]
        assert toxic_spread > calm_spread, (
            f"news did not widen the quote ({toxic_spread} <= {calm_spread}) "
            "-- the toxic widener is being absorbed by max_spread_pct again"
        )

    def test_no_news_no_widening(self):
        """Negative control: the widener must not fire on a quiet name."""
        a = self._quote(severity=0.0)
        b = self._quote(severity=0.0)
        assert a == b
