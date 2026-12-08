"""
Tests for era-gated participant eligibility (ParticipantRegistry).

The participant mix is gated by EraProfile capabilities so each era has a
era-appropriate roster (thin broker-club in the pre-exchange eras, the full
modern ecosystem today).
"""

from __future__ import annotations

from datetime import date

import pytest

from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.core.regulatory import Timeline


@pytest.mark.unit
class TestEraGating:
    def setup_method(self):
        self.r = ParticipantRegistry()

    def test_pre_statutory_eras_thin_set(self):
        """Pre-statutory rosters carry only individuals and long-term holders.

        No archetype intermediates the call-over: the exchange had no jobbers or
        specialists, so its investors trade with each other at the call, from
        opening portfolios (``build_scenario``). The OTC era is intermediated by
        ``core/orderbook/dealer_market.DealerBook`` rather than by a roster seat.
        """
        base = {"retail", "hnwi", "institutional"}
        assert set(self.r.eligible_archetypes(Timeline.PRE_1954)) == base
        for era in (Timeline.ERA_1954_1974, Timeline.ERA_1975_1989):
            assert set(self.r.eligible_archetypes(era)) == base

    def test_no_jobber_in_any_era(self):
        for era in Timeline:
            assert "jobber" not in self.r.eligible_archetypes(era)

    def test_foreign_investor_gated_on_liberalization(self):
        """Foreign portfolio investors are admitted from 1 January 1995, inside
        the 1989-2001 era, so eligibility follows the date, not the era."""
        assert "foreign_investor" not in self.r.eligible_archetypes(Timeline.ERA_1975_1989)
        era = Timeline.ERA_1989_2001
        assert "foreign_investor" not in self.r.eligible_archetypes(era)  # its first day
        assert "foreign_investor" not in self.r.eligible_archetypes(era, on=date(1994, 12, 30))
        assert "foreign_investor" in self.r.eligible_archetypes(era, on=date(1995, 1, 2))

    def test_formal_market_maker_only_2014_plus(self):
        assert "market_maker" not in self.r.eligible_archetypes(Timeline.ERA_2006_2013)
        assert "market_maker" in self.r.eligible_archetypes(Timeline.ERA_2014_2021)

    def test_electronic_only_archetypes(self):
        # Proprietary / passive / long_short are post-automation (continuous LOB).
        assert "proprietary_trader" not in self.r.eligible_archetypes(Timeline.ERA_2002_2006)
        assert "proprietary_trader" in self.r.eligible_archetypes(Timeline.ERA_2006_2013)
        assert "passive_investor" not in self.r.eligible_archetypes(Timeline.ERA_2002_2006)
        assert "long_short_fund" not in self.r.eligible_archetypes(Timeline.ERA_2002_2006)
        assert "long_short_fund" in self.r.eligible_archetypes(Timeline.ERA_2014_2021)

    def test_crowdfunding_recent_only(self):
        assert "crowdfunding_investor" not in self.r.eligible_archetypes(Timeline.ERA_2014_2021)
        assert "crowdfunding_investor" in self.r.eligible_archetypes(Timeline.POST_JULY_2025)

    def test_build_scenario_era_filters_roster(self):
        pre = self.r.build_roster("full_ecosystem", era=Timeline.ERA_1975_1989)
        assert {p.archetype.name for p in pre} <= {"retail", "hnwi", "institutional"}
        modern = self.r.build_roster("full_ecosystem", era=Timeline.POST_JULY_2025)
        assert len(modern) > 0
        assert len(modern) >= len(pre)

    def test_build_scenario_without_era_is_unfiltered(self):
        full = self.r.build_roster("full_ecosystem")
        modern = self.r.build_roster("full_ecosystem", era=Timeline.POST_JULY_2025)
        # POST_JULY_2025 enables every archetype, so the roster matches unfiltered.
        assert len(full) == len(modern)
