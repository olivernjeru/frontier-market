"""Opt-in intraday L2 books + market-maker streams.

The two properties that matter
------------------------------
1. **Tape neutrality.** Both generators are pure functions of an
   already-simulated path and volume profile, so enabling this cannot move a
   price. Asserted on full tape hashes.
2. **The budget guard.** L2 is enormous -- measured **773.8 KB resident per
   ticker-day** at the defaults, an estimated **~11,400 MB** for a default
   60x252 world. An unscoped request must be refused: an exception naming the
   fix is a better failure than a generator that exhausts memory.
"""

from __future__ import annotations

import hashlib

import pytest

from frontier_market.synthetic.microstructure import (
    DEFAULT_MAX_MEGABYTES,
    L2_KB_PER_TICKER_DAY,
    MicrostructureConfig,
    MicrostructureStreams,
)
from frontier_market.synthetic.world import SyntheticMarket

_KW = dict(seed=3, n_securities=25, n_days=3, build_indices=False)


def _tape_hash(world) -> str:
    payload = repr({
        t: [(b.open, b.high, b.low, b.close, b.volume) for b in bars]
        for t, bars in sorted(world.prices.items())
    })
    return hashlib.sha256(payload.encode()).hexdigest()


@pytest.fixture(scope="module")
def baseline():
    return SyntheticMarket.generate(**_KW)


@pytest.fixture(scope="module")
def scoped(baseline):
    cfg = MicrostructureConfig(
        tickers=[s.ticker for s in baseline.securities][:2], max_days=2
    )
    return SyntheticMarket.generate(**_KW, microstructure=cfg), cfg


@pytest.mark.slow
class TestTapeNeutrality:
    """The whole feature rests on this."""

    def test_enabling_it_does_not_move_the_tape(self, baseline, scoped):
        world, _cfg = scoped
        assert _tape_hash(world) == _tape_hash(baseline), (
            "generating microstructure changed the price tape -- it must be a "
            "pure read of the already-simulated path"
        )

    def test_it_is_off_by_default(self, baseline):
        assert not baseline.microstructure
        assert baseline.microstructure.summary()["l2_snapshots"] == 0


@pytest.mark.slow
class TestStreamsAreActuallyProduced:
    """A wired-but-empty feature is the failure this repository keeps finding."""

    def test_l2_snapshots_exist_and_align_to_the_days(self, scoped):
        world, cfg = scoped
        assert set(world.microstructure.l2) == set(cfg.tickers)
        assert len(world.microstructure.days) == 2
        for ticker in cfg.tickers:
            streams = world.microstructure.l2[ticker]
            assert len(streams) == 2, "one L2 stream per materialized day"
            assert all(s.n_snapshots > 0 for s in streams)

    def test_the_book_has_two_sides_with_a_positive_spread(self, scoped):
        world, cfg = scoped
        stream = world.microstructure.l2[cfg.tickers[0]][0]
        traded = [
            s for s in stream.snapshots
            if getattr(s, "bids", None) and getattr(s, "asks", None)
        ]
        assert traded, "no snapshot had both sides populated"
        snap = traded[0]
        assert snap.bids[0].price < snap.asks[0].price
        assert snap.bids[0].size > 0 and snap.asks[0].size > 0

    def test_the_market_maker_quotes(self, scoped):
        world, cfg = scoped
        quotes = [
            q for day in world.microstructure.mm_quotes[cfg.tickers[0]]
            for q in day if q is not None
        ]
        assert quotes, "the MM produced no quotes at all"
        assert all(q.ask.price > q.bid.price for q in quotes)
        assert all(q.spread > 0 for q in quotes)
        assert all(q.bid.price < q.mid < q.ask.price for q in quotes)
        assert all(q.mid == pytest.approx((q.bid.price + q.ask.price) / 2) for q in quotes)

    def test_the_maker_only_quotes_in_continuous(self, scoped):
        """It is not obligated to quote through the auctions, and a stream that
        quoted everywhere would be modeling a rule that does not exist."""
        world, cfg = scoped
        day = world.microstructure.mm_quotes[cfg.tickers[0]][0]
        assert any(q is None for q in day), "the MM quoted in every phase"
        assert any(q is not None for q in day)

    def test_status_is_reported_per_day(self, scoped):
        world, cfg = scoped
        statuses = world.microstructure.mm_status[cfg.tickers[0]]
        assert len(statuses) == 2
        assert all(0.0 <= s.presence_ratio <= 1.0 for s in statuses)

    def test_the_summary_counts_what_was_built(self, scoped):
        world, _cfg = scoped
        summary = world.microstructure.summary()
        assert summary["tickers"] == 2 and summary["days"] == 2
        assert summary["l2_snapshots"] > 0 and summary["mm_quotes"] > 0


@pytest.mark.unit
class TestTheBudgetGuard:
    """Scoping is mandatory, not advisory."""

    def test_a_default_world_is_refused(self):
        """~11.4 GB. The number is in the message so the caller knows the cost
        rather than just being told no."""
        with pytest.raises(ValueError, match="MB resident"):
            MicrostructureConfig().check_budget(60, 252)

    def test_the_refusal_names_the_way_out(self):
        with pytest.raises(ValueError) as excinfo:
            MicrostructureConfig().check_budget(60, 252)
        message = str(excinfo.value)
        for hint in ("tickers=", "max_days=", "l2=False", "max_megabytes"):
            assert hint in message, f"the error does not mention {hint}"

    def test_a_scoped_request_is_allowed(self):
        estimate = MicrostructureConfig().check_budget(2, 20)
        assert 0 < estimate < DEFAULT_MAX_MEGABYTES
        assert estimate == pytest.approx(2 * 20 * L2_KB_PER_TICKER_DAY / 1024.0)

    def test_dropping_l2_costs_nothing(self):
        """The MM stream is one quote pair per bar rather than 2 x n_levels
        price levels, so it is not what blows the budget."""
        assert MicrostructureConfig(l2=False).check_budget(60, 252) == 0.0

    def test_the_budget_can_be_raised_deliberately(self):
        assert MicrostructureConfig(max_megabytes=50_000).check_budget(60, 252) > 0

    def test_an_unknown_ticker_is_refused(self):
        with pytest.raises(ValueError, match="not in this world"):
            MicrostructureConfig(tickers=["NOPE"]).selected(["AAA", "BBB"])

    def test_none_means_every_ticker(self):
        assert MicrostructureConfig().selected(["AAA", "BBB"]) == ["AAA", "BBB"]


@pytest.mark.unit
class TestItRefusesTheWrongPath:
    def test_daily_only_is_refused_not_silently_empty(self):
        """The daily path has no PricePath or VolumeProfile to read.

        Returning an empty result would read as "this world had no
        microstructure" rather than "you asked for it on the wrong path": a
        no-op without an error.
        """
        with pytest.raises(ValueError, match="requires the intraday-up path"):
            SyntheticMarket.generate(
                seed=1, n_securities=25, n_days=2, daily_only=True,
                build_indices=False,
                microstructure=MicrostructureConfig(max_days=1),
            )


@pytest.mark.slow
class TestDeterminism:
    def test_two_generations_agree(self, baseline):
        cfg = MicrostructureConfig(
            tickers=[s.ticker for s in baseline.securities][:1], max_days=1
        )

        def fingerprint():
            world = SyntheticMarket.generate(**_KW, microstructure=cfg)
            stream = world.microstructure.l2[cfg.tickers[0]][0]
            return [
                (
                    s.timestamp.isoformat(),
                    tuple((b.price, b.size) for b in getattr(s, "bids", ())),
                    tuple((a.price, a.size) for a in getattr(s, "asks", ())),
                )
                for s in stream.snapshots
            ]

        assert fingerprint() == fingerprint()


@pytest.mark.unit
def test_the_world_docstring_no_longer_claims_l2_unconditionally():
    """``SyntheticMarket``'s docstring must say that L2 books and MM behavior are
    opt-in (``microstructure=``): the intraday path does not produce them by
    default, and the wording is pinned so the documentation cannot drift from
    the behavior.
    """
    doc = SyntheticMarket.__doc__ or ""
    assert "are opt-in" in doc
    assert "microstructure=" in doc
