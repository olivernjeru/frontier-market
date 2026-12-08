"""
Investor Archetype
==================

Data-driven description of an FME participant type, parsed from
``frontier_market/config/investor_types_comprehensive.yaml``. Holds the
economic + compliance parameters and builds the :class:`ConstraintSet` and
:class:`RiskLimits` a participant runs under. Behavior (how the archetype
decides) is bespoke and lives in ``participants/behaviors``, selected by
``trading_style``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..frictions.fees import ARCHETYPE_RATE_REFERENCE_DATE, statutory_fee_rate
from .substrate.constraints import ConstraintSet
from .substrate.lifecycle import RiskLimits


@dataclass
class InvestorArchetype:
    """Typed view of one investor type from the YAML taxonomy."""

    name: str
    description: str

    # Economics
    #: The negotiated brokerage rate, expressed against the small-trade cap of
    #: the schedule the rates are set against (1.76 %); the fee engine charges
    #: the same share of the cap in force on the trade date
    #: (``frictions.fees.participant_fee_engine``).
    brokerage_rate: float
    #: A broker's minimum commission per trade, applied to brokerage plus VAT.
    #: 0.0 for every shipped type, because the statutory schedule sets maximum
    #: rates and no minimum for secondary trades (YAML key
    #: ``fee_tier.minimum_commission_fmu``, absent by default). A study can set
    #: one; it then also sets :attr:`minimum_economic_trade_value`.
    minimum_commission_fmu: float
    capital_min_fmu: float
    capital_typical_fmu: float

    # Behavior parameters
    trading_style: str
    rebalancing_frequency_days: float
    avg_holding_period_days: float
    risk_tolerance: str
    tier_preference: List[str] = field(default_factory=list)
    max_stocks: int = 20

    # FX conversion spread applied to every fill's notional (foreign
    # investors transact through FMU/USD; YAML key
    # fee_tier.currency_conversion_spread_pct). 0.0 for domestic archetypes.
    currency_conversion_spread_pct: float = 0.0

    #: Per-archetype passive-limit offset in basis points, overriding the
    #: run-wide ``MarketSimulation(passive_limit_bps=...)`` for seats of this
    #: type (YAML key ``behavior.passive_limit_bps``).
    #:
    #: ``None`` (the default) = "no opinion", and falls through to the global
    #: knob. A declared **0.0** is different: it means "this archetype always
    #: takes liquidity", e.g. an index tracker that must track rather than
    #: wait. That distinction is why the consumer tests ``is not None``
    #: instead of using ``or``; a falsy-or here would silently discard an
    #: intended zero.
    passive_limit_bps: Optional[float] = None

    # Constraints / compliance
    constraints: ConstraintSet = field(default_factory=ConstraintSet)
    risk_limits: RiskLimits = field(default_factory=RiskLimits)

    #: The brokerage rate the minimum economic ticket is measured against,
    #: fixed when the archetype is built. ``None`` means "take
    #: ``brokerage_rate`` at construction", which is what ``from_config`` does.
    #:
    #: Fixed rather than live so that a fee cut cannot raise the threshold.
    #: Changing ``brokerage_rate`` afterwards, in place or through
    #: ``dataclasses.replace`` (which carries this value over), moves the fee
    #: charged but not the ticket rule. Editing the YAML moves the configured
    #: baseline itself. See ``participants/README.md``.
    minimum_ticket_reference_rate: Optional[float] = None

    def __post_init__(self) -> None:
        if self.minimum_ticket_reference_rate is None:
            self.minimum_ticket_reference_rate = self.brokerage_rate

    # ------------------------------------------------------------- economics
    @property
    def minimum_economic_trade_value(self) -> float:
        """Trade value at which the flat commission floor stops dominating.

        ``minimum_commission_fmu / minimum_ticket_reference_rate``. At the
        configured rate this is exactly where the two parts of the broker's
        charge cross: below it the fixed floor exceeds the percentage
        brokerage, so the effective cost rate rises without bound as the ticket
        shrinks -- a 2 FMU order paying a 100 FMU minimum is charged 5,000 % of
        its own notional. It is the natural threshold rather than a tuned one,
        so it needs no calibration. The floor applies to brokerage plus VAT,
        and brokerage carries VAT only from 25 April 2020 to 15 December 2021,
        so the threshold is measured against brokerage alone.

        With a 100 FMU minimum, retail's would be 5,682 FMU (100 / 0.0176).
        No shipped archetype sets a minimum, so every shipped threshold is 0.0
        and the rule is inactive in default runs.

        The rate is fixed when the archetype is built, not read live. Divided
        by the live ``brokerage_rate``, the threshold would move the wrong way
        under a fee cut: with a 100 FMU minimum, a brokerage cut to 1.00 %
        would raise retail's from 5,682 to 10,000 FMU and refuse orders that
        had just become cheaper. Against the fixed reference it depends on the
        minimum commission alone, so the rule is monotone in every fee:

        * a cut to the minimum commission admits smaller tickets, and a rise
          refuses more;
        * a change to the brokerage rate, VAT, a statutory levy, an access fee
          or the FX spread moves the fee charged, never this threshold.

        A cheaper trade is never refused, and a dearer one is never newly
        admitted. Testing the all-in cost rate against a ceiling at the
        configured rate instead would be identical on every cut, but on a hike
        it would refuse every order, sells included.

        Returns 0.0 when the archetype has no floor or no reference rate, which
        disables the check rather than dividing by zero.
        """
        rate = self.minimum_ticket_reference_rate
        if rate is None or rate <= 0 or self.minimum_commission_fmu <= 0:
            return 0.0
        return self.minimum_commission_fmu / rate

    @property
    def implied_annual_cost_drag(self) -> float:
        """Fraction of capital this archetype's own config spends per year.

        ``2 * (brokerage_rate + levies) * (252 / avg_holding_period_days)`` -- a
        round trip per holding period, at the configured brokerage rate plus
        the statutory levies of the schedule the rates are set against (0.34 %
        a side; ``frictions.fees.statutory_fee_rate``). This is arithmetic the
        configuration commits to before any price, signal or execution model
        gets a say, and it is the dominant term in whether a seat can survive:
        10.5 %/yr for ``retail``. Stamp duty on the contract note adds a little
        more, and VAT on brokerage applies only from 25 April 2020 to 15
        December 2021.

        Exposed as a property so
        ``participants/tests/test_archetype_economics.py`` can assert a ceiling
        on it.
        """
        if self.avg_holding_period_days <= 0:
            return 0.0
        per_side = self.brokerage_rate + statutory_fee_rate(ARCHETYPE_RATE_REFERENCE_DATE)
        turns_per_year = 252.0 / self.avg_holding_period_days
        return 2.0 * per_side * turns_per_year

    @classmethod
    def from_config(cls, name: str, cfg: Dict[str, Any]) -> "InvestorArchetype":
        """Build an archetype from one entry of ``investor_types``."""
        fee = cfg.get("fee_tier", {})
        cap = cfg.get("capital_range", {})
        limits = cfg.get("position_limits", {})
        behavior = cfg.get("trading_behavior", {})
        universe = cfg.get("typical_universe", {})
        compliance = cfg.get("compliance", {})

        # Tier exposure cap: YAML carries max_tier3_exposure (illiquid cap).
        max_tier_exposure: Dict[str, float] = {}
        if "max_tier3_exposure" in limits:
            max_tier_exposure["TIER_3"] = float(limits["max_tier3_exposure"])

        constraints = ConstraintSet(
            max_position_pct=float(limits.get("max_position_pct", 1.0)),
            max_sector_pct=float(limits.get("max_sector_pct", 1.0)),
            max_tier_exposure=max_tier_exposure,
            can_short_sell=bool(compliance.get("can_short_sell", False)),
            can_market_make=bool(compliance.get("can_market_make", False)),
            approval_threshold_fmu=compliance.get("requires_approval_threshold_fmu"),
            market_neutral=bool(compliance.get("market_neutral", False)),
        )

        # Optional risk limits (e.g. proprietary_trader: max_daily_loss_pct).
        # Both keys are parsed; either may be absent (-> None disables that limit).
        # RiskLimits and the risk engine both honor ``max_drawdown_pct``.
        risk_cfg = compliance.get("risk_limits", {})
        risk_limits = RiskLimits(
            max_daily_loss_pct=risk_cfg.get("max_daily_loss_pct"),
            max_drawdown_pct=risk_cfg.get("max_drawdown_pct"),
        )

        return cls(
            name=name,
            description=cfg.get("description", name),
            brokerage_rate=float(fee.get("brokerage_rate", 0.0)),
            minimum_commission_fmu=float(fee.get("minimum_commission_fmu", 0.0)),
            currency_conversion_spread_pct=float(
                fee.get("currency_conversion_spread_pct", 0.0)
            ),
            capital_min_fmu=float(cap.get("min_fmu", 0.0)),
            capital_typical_fmu=float(cap.get("typical_fmu", cap.get("min_fmu", 0.0))),
            trading_style=str(behavior.get("trading_style", "buy_hold")),
            rebalancing_frequency_days=float(
                behavior.get("rebalancing_frequency_days", 21)
            ),
            avg_holding_period_days=float(behavior.get("avg_holding_period_days", 60)),
            risk_tolerance=str(behavior.get("risk_tolerance", "medium")),
            tier_preference=list(universe.get("tier_preference", [])),
            passive_limit_bps=(
                None if behavior.get("passive_limit_bps") is None
                else float(behavior["passive_limit_bps"])
            ),
            max_stocks=int(universe.get("max_stocks", 20)),
            constraints=constraints,
            risk_limits=risk_limits,
        )

    def default_capital(self) -> float:
        """Typical starting capital for this archetype."""
        return self.capital_typical_fmu or self.capital_min_fmu
