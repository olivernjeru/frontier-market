"""
Maker/Taker Fee Policy with a Targeted Retail Micro-Rebate
==========================================================

The exchange-access fee layer: maker and taker fees, and a retail rebate. It sits ON TOP OF the base
statutory/brokerage cost (``frictions.fees.FeeEngine``): for each fill it charges
a maker or a taker fee (either may be a rebate, i.e. negative) and, optionally, a
capped micro-rebate targeted at retail participants to lower their cost-to-trade.

Why this design (and why it is the right unit to study)
-------------------------------------------------------
Make-take fee theory says the maker/taker split is economically neutral unless a
minimum tick binds (Colliard & Foucault 2012; Angel-Harris-Spatt 2011), because
traders otherwise neutralize the split through their limit prices; with a binding
tick the split becomes real (Foucault-Kadan-Kandel 2013; Chao-Yao-Ye 2019). This
simulator has a tick ladder (Rule 5.9) and a resting-order path, so the split is
economically meaningful and agents can (partly) neutralize it up to the tick.

Liquidity role, from the tape-driven loop's two fill paths (see simulation/loop
and simulation/orders):
    - MAKER: a resting limit order that fills when the tape range crosses it
      (passive; no half-spread / impact is charged on the fill itself).
    - TAKER: a marketable order that fills instantly at tape price +/- half-spread
      +/- participation impact (aggressive).

Data structures
---------------
- ``MakerTakerSchedule``: the immutable mechanism vector theta the designer
  optimizes. Basis points of trade value; maker_fee_bps may be negative
  (a maker rebate). ``retail_rebate_bps`` is an extra credit to retail fills,
  capped in FMU per fill (``rebate_cap_fmu``) to bound budget and limit gaming.
- ``MakerTakerFeePolicy``: applies the schedule per fill and accumulates the
  exchange budget (fees collected minus rebates paid). One instance per
  simulation run; a run's price path is unaffected by it (tape-driven), so paired
  runs under theta_A vs theta_B share an identical exogenous price background --
  the counterfactual identification a paired comparison relies on.

Algorithm (per fill)
--------------------
    bps        = maker_fee_bps if role == MAKER else taker_fee_bps
    access_fee = trade_value * bps / 10_000            # may be < 0 (rebate)
    rebate     = min(trade_value * retail_rebate_bps / 10_000, rebate_cap_fmu)
                 if participant is retail else 0
    adjustment = access_fee - rebate                   # participant pays this (may be < 0)
The participant's total fee becomes base_fee + adjustment (+ fx spread). The
exchange budget accrues +adjustment (positive = revenue, negative = subsidy).

Budget accounting convention: one-sided
---------------------------------------
``exchange_budget`` accrues the participant side of each fill only. On the
tape-driven path every participant's counterparty is the exogenous tape, which
is never charged, so the figure is the modeled population's net access-fee
flow, not the exchange's budget. On a single venue every execution has one
maker and one taker, so the exchange nets the total fee per trade whoever posts
(Colliard & Foucault 2012). Charging each counterparty the opposite role's fee:

    two_sided = exchange_budget
                + (taker_fee_bps * maker_volume + maker_fee_bps * taker_volume) / 10_000
              = (maker_fee_bps + taker_fee_bps) / 10_000 * (maker_volume + taker_volume)
                - retail_rebates_paid

This assumes no counterparty earns the retail rebate (the tape's composition is
not modeled). A post-vs-take shift therefore moves the one-sided figure and
leaves the two-sided one unchanged: the two-sided figure depends on the total
volume, not on its maker/taker split, so agents that adapt from taking to
posting can turn the one-sided figure from surplus to deficit while the
two-sided figure stays where it was. A claim about the exchange's budget needs
the two-sided figure. A learning layer that reads ``exchange_budget`` as a
leader's payoff inherits the one-sided convention.

The two-sided figure is available read-only as
``MakerTakerFeePolicy.exchange_budget_two_sided`` (with
``is_budget_balanced_two_sided``; ``summary()`` reports both conventions).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import FrozenSet, Optional


MAKER = "maker"
TAKER = "taker"

# Archetype names treated as "retail" for the targeted micro-rebate. Configurable
# per experiment via MakerTakerFeePolicy(retail_archetypes=...).
DEFAULT_RETAIL_ARCHETYPES: FrozenSet[str] = frozenset({"retail"})


@dataclass(frozen=True)
class MakerTakerSchedule:
    """The mechanism vector theta the designer optimizes.

    All fees are basis points (1 bps = 0.01%) of trade value. ``maker_fee_bps``
    negative == a maker rebate. Defaults (all zero) reproduce the no-maker/taker
    baseline exactly, so attaching a policy with a zero schedule is a no-op.
    """

    maker_fee_bps: float = 0.0        # negative => maker rebate
    taker_fee_bps: float = 0.0
    retail_rebate_bps: float = 0.0    # extra credit to retail fills (>= 0)
    rebate_cap_fmu: float = float("inf")  # per-fill cap on the retail rebate

    def __post_init__(self) -> None:
        if self.retail_rebate_bps < 0:
            raise ValueError("retail_rebate_bps must be >= 0 (it is a credit)")
        if self.rebate_cap_fmu < 0:
            raise ValueError("rebate_cap_fmu must be >= 0")


@dataclass
class MakerTakerFeePolicy:
    """Applies a :class:`MakerTakerSchedule` per fill and tracks the exchange budget."""

    schedule: MakerTakerSchedule
    retail_archetypes: FrozenSet[str] = DEFAULT_RETAIL_ARCHETYPES

    # --- accumulated budget accounting (per run) ---
    exchange_budget: float = 0.0       # sum of participant payments to exchange
    fees_collected: float = 0.0        # positive adjustments
    rebates_paid: float = 0.0          # magnitude of negative adjustments
    retail_rebates_paid: float = 0.0   # magnitude of the targeted retail credit
    n_maker_fills: int = 0
    n_taker_fills: int = 0
    maker_volume: float = 0.0          # FMU trade value filled as maker
    taker_volume: float = 0.0

    def is_retail(self, archetype) -> bool:
        return str(getattr(archetype, "name", "")).lower() in self.retail_archetypes

    def _access_and_rebate(self, trade_value: float, role: str, archetype) -> tuple:
        """``(access_fee, rebate)`` for one fill of a valid role and value."""
        bps = self.schedule.maker_fee_bps if role == MAKER else self.schedule.taker_fee_bps
        access_fee = trade_value * bps / 10_000.0

        rebate = 0.0
        if self.schedule.retail_rebate_bps > 0 and self.is_retail(archetype):
            rebate = min(trade_value * self.schedule.retail_rebate_bps / 10_000.0,
                         self.schedule.rebate_cap_fmu)
        return access_fee, rebate

    def quote(self, trade_value: float, role: str, archetype) -> float:
        """The adjustment :meth:`adjustment` would return, without recording it.

        Prices a fill that has not happened, such as the fee a resting buy's
        cash hold covers. The budget and the fill counters do not change.
        """
        if role not in (MAKER, TAKER) or trade_value <= 0:
            return 0.0
        access_fee, rebate = self._access_and_rebate(trade_value, role, archetype)
        return access_fee - rebate

    def adjustment(self, trade_value: float, role: str, archetype) -> float:
        """Return the per-fill fee adjustment (may be negative) and accrue budget.

        Called once per real fill (from Participant.compute_fee). ``role`` is
        MAKER or TAKER; anything else is treated as a no-op (e.g. auction/dealer
        batch fills that are not part of the maker/taker experiment).
        """
        if role not in (MAKER, TAKER) or trade_value <= 0:
            return 0.0

        access_fee, rebate = self._access_and_rebate(trade_value, role, archetype)
        adjustment = access_fee - rebate

        # budget + diagnostics
        self.exchange_budget += adjustment
        if adjustment > 0:
            self.fees_collected += adjustment
        else:
            self.rebates_paid += -adjustment
        self.retail_rebates_paid += rebate
        if role == MAKER:
            self.n_maker_fills += 1
            self.maker_volume += trade_value
        else:
            self.n_taker_fills += 1
            self.taker_volume += trade_value
        return adjustment

    # ------------------------------------------------------------- snapshot
    #: The per-run totals ``adjustment`` accrues; the schedule and the retail
    #: set are configuration.
    _RUN_TOTALS = (
        "exchange_budget", "fees_collected", "rebates_paid", "retail_rebates_paid",
        "n_maker_fills", "n_taker_fills", "maker_volume", "taker_volume",
    )

    def snapshot_state(self) -> dict:
        """The run totals, for ``simulation.snapshot``: without them a restore
        or an ``atomic_steps`` rollback counts the fills after the snapshot
        twice, or a fresh restore counts none before it."""
        return {name: getattr(self, name) for name in self._RUN_TOTALS}

    def restore_state(self, state: dict) -> None:
        """Reinstate :meth:`snapshot_state`."""
        for name in self._RUN_TOTALS:
            setattr(self, name, state[name])

    # ------------------------------------------------------------------ budget
    def is_budget_balanced(self, tol: float = 1e-9) -> bool:
        """True if the exchange did not run a deficit (rebates funded by fees)."""
        return self.exchange_budget >= -tol

    @property
    def exchange_budget_two_sided(self) -> float:
        """The access-fee budget counting both sides of each fill.

        ``exchange_budget`` charges the participant side only; this also charges
        each fill's counterparty (the tape) the opposite role's fee, so every
        trade nets ``maker_fee_bps + taker_fee_bps`` whoever posts. Algebraically
        ``exchange_budget + (taker_fee_bps * maker_volume + maker_fee_bps *
        taker_volume) / 10_000``. Assumes no counterparty earns the retail rebate:
        the tape's composition is not modeled. Read-only and derived from the
        accumulators, so ``exchange_budget`` and every result built on it are
        unchanged.
        """
        s = self.schedule
        return ((s.maker_fee_bps + s.taker_fee_bps) / 10_000.0
                * (self.maker_volume + self.taker_volume) - self.retail_rebates_paid)

    def is_budget_balanced_two_sided(self, tol: float = 1e-9) -> bool:
        """True if the two-sided budget shows no deficit (rebates fee-funded)."""
        return self.exchange_budget_two_sided >= -tol

    def summary(self) -> dict:
        return {
            "maker_fee_bps": self.schedule.maker_fee_bps,
            "taker_fee_bps": self.schedule.taker_fee_bps,
            "retail_rebate_bps": self.schedule.retail_rebate_bps,
            "rebate_cap_fmu": self.schedule.rebate_cap_fmu,
            "exchange_budget": self.exchange_budget,
            "fees_collected": self.fees_collected,
            "rebates_paid": self.rebates_paid,
            "retail_rebates_paid": self.retail_rebates_paid,
            "budget_balanced": self.is_budget_balanced(),
            "exchange_budget_two_sided": self.exchange_budget_two_sided,
            "budget_balanced_two_sided": self.is_budget_balanced_two_sided(),
            "n_maker_fills": self.n_maker_fills,
            "n_taker_fills": self.n_taker_fills,
            "maker_volume": self.maker_volume,
            "taker_volume": self.taker_volume,
        }

    def reset(self) -> None:
        """Zero the accumulators (reuse the same schedule across runs)."""
        self.exchange_budget = 0.0
        self.fees_collected = 0.0
        self.rebates_paid = 0.0
        self.retail_rebates_paid = 0.0
        self.n_maker_fills = 0
        self.n_taker_fills = 0
        self.maker_volume = 0.0
        self.taker_volume = 0.0
