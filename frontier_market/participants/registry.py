"""
Participant Registry
====================

Loads the FME investor taxonomy from
``frontier_market/config/investor_types_comprehensive.yaml`` and instantiates
participants — individually, or as whole scenario rosters / market
compositions defined in that file. This is the entry point experiments use to
populate the exchange with a realistic background of scripted archetypes.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

import yaml

from .archetype import InvestorArchetype
from .participant import Participant, build_participant
from ..core.regulatory.era_profile import (
    EraProfile,
    MatchingMode,
    foreign_investors_allowed_on,
)
from ..synthetic.fx import DEFAULT_INITIAL_RATES as _DEFAULT_FX_RATES

_CONFIG_PATH = (
    Path(__file__).resolve().parent.parent
    / "config"
    / "investor_types_comprehensive.yaml"
)


class ParticipantRegistry:
    """Builds participants from the investor-type taxonomy."""

    def __init__(self, config_path: Optional[Path] = None) -> None:
        self._config_path = Path(config_path) if config_path else _CONFIG_PATH
        with open(self._config_path, "r", encoding="utf-8") as f:
            self._raw: Dict[str, Any] = yaml.safe_load(f) or {}
        self._archetypes: Dict[str, InvestorArchetype] = {
            name: InvestorArchetype.from_config(name, cfg)
            for name, cfg in self._raw.get("investor_types", {}).items()
        }

    # ------------------------------------------------------------- archetypes
    @property
    def archetypes(self) -> Dict[str, InvestorArchetype]:
        return dict(self._archetypes)

    def archetype(self, name: str) -> InvestorArchetype:
        if name not in self._archetypes:
            raise KeyError(f"Unknown archetype '{name}'. Known: {list(self._archetypes)}")
        return self._archetypes[name]

    def list_archetypes(self) -> List[str]:
        return list(self._archetypes)

    # --------------------------------------------------------- era eligibility
    def eligible_archetypes(self, era, on: Optional[date] = None) -> List[str]:
        """Archetype names available in ``era`` (a ``Timeline`` or ``EraProfile``)
        on the date ``on`` (default: the era's first day, its last for the
        open-past era).

        Gated by ``EraProfile`` capabilities and the dated access rules, so the
        participant mix matches the era's institutions -- there is no
        per-archetype date table. Rules:

        - retail / hnwi / institutional: all eras (individuals and long-term
          holders always existed).
        - foreign_investor: from 1 January 1995, when foreign portfolio
          investors were admitted (``era_profile.foreign_investors_allowed_on``;
          sources document, section 1.2).
        - market_maker (formal): only when ``has_formal_market_makers``
          (2014+).
        - fund_manager: only once a statutory regulator exists (from 15
          December 1989).
        - proprietary_trader / passive_investor / long_short_fund: electronic era
          only (CONTINUOUS_LOB, from 11 September 2006) -- algorithmic prop
          desks, index/passive products, and long/short hedge funds are
          post-automation. The long/short short leg is further gated by the SLB
          layer (from 29 December 2017), so a long_short_fund built earlier runs
          long-only.
        - crowdfunding_investor: recent only (era starting 2023+).
        - issuer: only when ``buybacks_permitted`` (from 7 October 2021). A
          listed company runs this archetype to execute its own buyback
          program.

        No archetype intermediates the call-over eras: the exchange had no
        jobbers or specialists (sources document, section 10.1), so the
        investors there trade with each other at the call, starting from
        opening portfolios (``build_scenario``).
        """
        profile: EraProfile = era if isinstance(era, EraProfile) else era.profile
        start_year = profile.start.year if profile.start is not None else 1900
        when = on if on is not None else (profile.start or profile.end)
        is_continuous = profile.matching_mode == MatchingMode.CONTINUOUS_LOB
        rules = {
            "retail": True,
            "hnwi": True,
            "institutional": True,
            "foreign_investor": foreign_investors_allowed_on(when),
            "market_maker": profile.has_formal_market_makers,
            "fund_manager": profile.has_statutory_regulator,
            "proprietary_trader": is_continuous,
            "passive_investor": is_continuous,
            "long_short_fund": is_continuous,
            "crowdfunding_investor": start_year >= 2023,
            "issuer": profile.buybacks_permitted,
        }
        return [name for name in self._archetypes if rules.get(name, True)]

    # ------------------------------------------------------------ participants
    def build_participant(
        self,
        participant_id: str,
        archetype_name: str,
        capital: Optional[float] = None,
        settlement_lag_days: int = 3,
        sector_map: Optional[Mapping[str, str]] = None,
        tier_map: Optional[Mapping[str, str]] = None,
        behavior: Optional[object] = None,
        account: Optional[object] = None,
    ) -> Participant:
        """Create one participant of a given archetype. ``behavior`` overrides
        the archetype's default trading-style behavior (strategy registry).
        ``account`` injects a pre-built ledger (e.g. a home-currency-funded
        foreign account)."""
        return build_participant(
            participant_id=participant_id,
            archetype=self.archetype(archetype_name),
            capital=capital,
            settlement_lag_days=settlement_lag_days,
            sector_map=sector_map,
            tier_map=tier_map,
            behavior=behavior,
            account=account,
        )

    # ----------------------------------------------------- foreign cohort (FX)
    def build_foreign_cohort(
        self,
        count: int,
        *,
        currencies: Optional[List[str]] = None,
        opening_rates: Optional[Mapping[str, float]] = None,
        archetype_name: str = "foreign_investor",
        settlement_lag_days: int = 3,
        sector_map: Optional[Mapping[str, str]] = None,
        tier_map: Optional[Mapping[str, str]] = None,
        id_prefix: str = "foreign",
    ) -> List[Participant]:
        """Build ``count`` foreign investors with diverse home currencies, each
        on a home-currency-funded account (full currency cash accounting).

        Currencies are assigned round-robin from ``currencies`` (default
        :data:`DEFAULT_INITIAL_RATES` keys). Each participant funds from its home
        currency at ``opening_rates[ccy]`` (FMU per home unit; defaults to the
        EM-typical opening levels), charging the archetype's
        ``currency_conversion_spread_pct`` at the boundary. The home-currency
        capital is the archetype's typical FMU capital translated at that rate,
        so every cohort member deploys a comparable FMU notional.
        """
        from .substrate.account import build_funded_account

        arch = self.archetype(archetype_name)
        ccys = list(currencies) if currencies else list(_DEFAULT_FX_RATES)
        rates = dict(opening_rates) if opening_rates else dict(_DEFAULT_FX_RATES)
        spread = float(arch.currency_conversion_spread_pct)
        out: List[Participant] = []
        for i in range(count):
            ccy = ccys[i % len(ccys)].upper()
            rate = float(rates.get(ccy, 130.0))
            home_capital = arch.default_capital() / rate
            pid = f"{id_prefix}_{ccy}_{i + 1}"
            acct = build_funded_account(
                pid, home_capital, rate,
                home_currency=ccy, conversion_spread=spread,
                settlement_lag_days=settlement_lag_days,
            )
            out.append(
                self.build_participant(
                    participant_id=pid,
                    archetype_name=archetype_name,
                    settlement_lag_days=settlement_lag_days,
                    sector_map=sector_map,
                    tier_map=tier_map,
                    account=acct,
                )
            )
        return out

    # ------------------------------------------------------------ roster presets
    def list_rosters(self) -> List[str]:
        """Names of the roster presets in the archetype configuration."""
        return list(self._raw.get("roster_presets", {}))

    def build_roster(
        self,
        roster_name: str,
        settlement_lag_days: int = 3,
        sector_map: Optional[Mapping[str, str]] = None,
        tier_map: Optional[Mapping[str, str]] = None,
        era=None,
    ) -> List[Participant]:
        """Instantiate every participant in a roster preset.

        A roster preset (``roster_presets`` in the archetype configuration)
        lists agent groups by archetype, count and capital. When ``era`` (a
        ``Timeline`` / ``EraProfile``) is given, groups whose archetype is not
        available in that era are skipped (see :meth:`eligible_archetypes`), so a
        roster can be replayed across eras with a historically appropriate mix.
        """
        presets = self._raw.get("roster_presets", {})
        if roster_name not in presets:
            raise KeyError(
                f"Unknown roster preset '{roster_name}'. Known: {list(presets)}"
            )
        eligible = set(self.eligible_archetypes(era)) if era is not None else None
        participants: List[Participant] = []
        for group in presets[roster_name].get("agents", []):
            atype = group["type"]
            if eligible is not None and atype not in eligible:
                continue  # archetype not available in this era
            count = int(group.get("count", 1))
            capital = group.get("capital_per_agent_fmu")
            for i in range(count):
                pid = f"{atype}_{i + 1}"
                participants.append(
                    self.build_participant(
                        participant_id=pid,
                        archetype_name=atype,
                        capital=capital,
                        settlement_lag_days=settlement_lag_days,
                        sector_map=sector_map,
                        tier_map=tier_map,
                    )
                )
        return participants

    # ----------------------------------------------------------- composition


@lru_cache(maxsize=1)
def get_participant_registry() -> ParticipantRegistry:
    """Process-wide ParticipantRegistry (cached)."""
    return ParticipantRegistry()
