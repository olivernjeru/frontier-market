"""Structural invariants of the era table.

``ERA_PROFILES`` is a hand-maintained list of ten records with twenty-odd
fields each, and two classes of error are invisible in a per-era test because
each record is individually valid:

* **A missing friction triple reads as a perfect market.** An era that never
  declares ``spread_multiplier`` / ``impact_multiplier`` /
  ``no_trade_probability`` inherits the dataclass defaults 1.0 / 1.0 / 0.0 --
  as liquid as the modern market, so a pre-ATS floor call could be priced
  cheaper to trade than the automated era that replaced it.
* **Ids that disagree with their own date ranges**: an id names the years
  its range spans (see the test below).

These assert relationships between records, which is where such errors live.
"""

from __future__ import annotations

import pytest

from frontier_market.core.regulatory.era_profile import (
    ERA_PROFILES,
    MatchingMode,
)


@pytest.fixture(scope="module")
def eras():
    return sorted(
        ERA_PROFILES,
        key=lambda p: p.start or __import__("datetime").date.min,
    )


class TestFrictionsImproveOverTime:
    """The whole point of the era mechanism: older markets cost more."""

    def test_spread_multiplier_never_increases(self, eras):
        breaches = [
            (a.era_id, a.spread_multiplier, b.era_id, b.spread_multiplier)
            for a, b in zip(eras, eras[1:])
            if b.spread_multiplier > a.spread_multiplier
        ]
        assert not breaches, f"spread got WIDER in a later era: {breaches}"

    def test_impact_multiplier_never_increases(self, eras):
        breaches = [
            (a.era_id, a.impact_multiplier, b.era_id, b.impact_multiplier)
            for a, b in zip(eras, eras[1:])
            if b.impact_multiplier > a.impact_multiplier
        ]
        assert not breaches, f"impact got LARGER in a later era: {breaches}"

    def test_a_manual_market_is_never_cheaper_than_an_electronic_one(self, eras):
        """The specific shape of the 2002_2006 era's defect, asserted directly.

        Monotonicity alone would not have caught it if the table had been
        ordered differently; this states the economics.
        """
        electronic = [p for p in eras if p.matching_mode == MatchingMode.CONTINUOUS_LOB]
        manual = [p for p in eras if p.matching_mode != MatchingMode.CONTINUOUS_LOB]
        assert electronic and manual
        cheapest_manual = min(p.spread_multiplier for p in manual)
        dearest_electronic = max(p.spread_multiplier for p in electronic)
        assert cheapest_manual >= dearest_electronic, (
            f"a manual-matching era ({cheapest_manual}) is cheaper to trade "
            f"than an electronic one ({dearest_electronic})"
        )

    def test_every_era_declares_its_frictions(self, eras):
        """A default-valued triple is indistinguishable from a chosen one.

        Only the most modern era may sit at the 1.0 / 1.0 / 0.0 baseline; any
        other era carrying it has almost certainly just not been filled in,
        which is precisely how the 2002_2006 era went wrong.
        """
        baseline = [
            p.era_id for p in eras
            if p.spread_multiplier == 1.0
            and p.impact_multiplier == 1.0
            and p.no_trade_probability == 0.0
        ]
        assert baseline == [eras[-1].era_id], (
            f"eras sitting at the untouched default triple: {baseline}; only "
            f"{eras[-1].era_id} should"
        )


class TestTheTableTilesTheTimeline:
    def test_no_gaps_and_no_overlaps(self, eras):
        for a, b in zip(eras, eras[1:]):
            assert a.end is not None, f"{a.era_id} has no end but is not last"
            assert b.start is not None
            gap = (b.start - a.end).days
            assert gap == 1, (
                f"{a.era_id} ends {a.end} and {b.start} starts {b.start}: "
                f"{'gap' if gap > 1 else 'overlap'} of {gap - 1} days"
            )

    def test_only_the_last_era_is_open_ended(self, eras):
        assert eras[-1].end is None
        assert all(p.end is not None for p in eras[:-1])


def test_era_ids_name_the_years_of_their_ranges():
    """An id ``"<first>_<last>"`` names the first and last years its date range
    spans, so a reader of an id, a saved world or a test is never told the
    wrong years. The open-ended eras are named for their boundary."""
    from datetime import date

    for p in ERA_PROFILES:
        if p.era_id == "pre_1954":
            assert p.start is None and p.end == date(1953, 12, 31)
            continue
        if p.era_id == "post_july_2025":
            assert p.end is None and p.start == date(2025, 8, 8)
            continue
        first, last = (int(y) for y in p.era_id.split("_"))
        assert (p.start.year, p.end.year) == (first, last), (
            f"era {p.era_id} spans {p.start} to {p.end}"
        )
