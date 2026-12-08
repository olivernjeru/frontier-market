"""
Sophisticated Synthetic Market Maker
====================================

Era-aware market maker that quotes two-sided liquidity, manages
inventory, tracks adverse selection, and handles auction obligations,
modeled on FME's market-making rules and market-maker requirements.

Rule-grounded behavior
----------------------
- **Era gating** (Timeline.has_formal_market_makers):
  active only from 2014 onward, FME's stylized date for formal market
  makers (sources document, section 1.2). Pre-2014 falls through to the
  broker-driven informal-liquidity model in
  :mod:`frontier_market.core.agents.broker_driven`.
- **Capital constraint**:
  share capital ≥ 100M FMU, liquid capital ≥ 30M FMU. The MM
  withdraws when working capital falls below the liquid floor (a
  termination trigger in the requirements).
- **Two-sided continuous quotes**:
  during the CONTINUOUS phase the MM publishes a bid + ask around its
  inventory-skewed fair value, the half-spread capped at
  ``max_spread_pct / 2`` of the quote mid before rounding to the tick.
  Presence (the share of eligible continuous bars quoted) is measured in
  ``status().presence_ratio``; no minimum is enforced.
- **Auction obligations**:
  at OPENING_AUCTION and CLOSING_AUCTION the MM provides liquidity to
  reduce / eliminate order imbalances.
- **Pre-trading and post-close**: no quoting (order entry
  only / corrections only, MM not required to maintain executable
  quotes outside continuous trading).

Numeric quoting parameters
--------------------------
The trading rules FME follows leave a market maker's quoting obligations to
separate rules of the exchange (R2025 Rule 5.11), which FME does not model, so
the maximum spread and the minimum quantity are FME's own values (stylized):

    Max spread:      100 bps
    Min quantity:    1,000 shares

Both are configurable via :class:`MarketMakerConfig`; a study whose result
depends on them should sweep them.

Inventory + adverse-selection model
-----------------------------------
The MM tracks a running inventory ``I`` (signed share count) and
computes a fair-value mid ``v``. Quote midpoint is skewed toward
mean-zero inventory:

    skew (FMU)   = - inventory_skew_coef × I
    quote_mid    = v + skew
    half_spread  = max(min_half_spread, vol_estimate × spread_vol_coef)
    bid          = round_to_tick(quote_mid - half_spread)
    ask          = round_to_tick(quote_mid + half_spread)

Adverse-selection proxy: the MM widens its spread when one-sided fill
flow is detected (toxic-flow heuristic). The simplest version tracks
recent realized PnL on inventory; a sustained negative PnL widens
``half_spread`` by a multiplier.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import List, Optional, Tuple

from ...core.market_making import (
    QuoteParams,
    compute_quote,
    is_toxic,
    update_fair_value,
)
# Aliased: the local variable and MMStatus field are also called presence_ratio.
from ...core.market_making.presence import presence_ratio as compute_presence_ratio
from ...core.regulatory.tick_sizes import TickSizeRules
from ...core.regulatory.timeline import Timeline
from .sessions import SessionPhase
from ..securities import SyntheticSecurity


# ---------------------------------------------------------------------------
# Default quoting parameters (stylized; see the module docstring)
# ---------------------------------------------------------------------------

DEFAULT_MAX_SPREAD_PCT = 0.01         # 100 bps
DEFAULT_MIN_QUANTITY = 1_000          # shares
DEFAULT_INVENTORY_SKEW_COEF = 0.0001  # FMU per share of inventory
DEFAULT_SPREAD_VOL_COEF = 2.0         # half-spread = vol × this
DEFAULT_INITIAL_CAPITAL_FMU = 100_000_000.0
DEFAULT_LIQUID_CAPITAL_FLOOR_FMU = 30_000_000.0
DEFAULT_MAX_INVENTORY = 1_000_000.0
DEFAULT_TOXIC_FLOW_WINDOW = 30        # bars
DEFAULT_TOXIC_WIDEN_MULTIPLIER = 2.0


class MMQuoteSide(Enum):
    BID = "bid"
    ASK = "ask"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


@dataclass
class MarketMakerConfig:
    """The market maker's quoting parameters (stylized; see the module
    docstring)."""

    max_spread_pct: float = DEFAULT_MAX_SPREAD_PCT
    min_quantity: int = DEFAULT_MIN_QUANTITY

    inventory_skew_coef: float = DEFAULT_INVENTORY_SKEW_COEF
    spread_vol_coef: float = DEFAULT_SPREAD_VOL_COEF
    max_inventory: float = DEFAULT_MAX_INVENTORY

    initial_capital_fmu: float = DEFAULT_INITIAL_CAPITAL_FMU
    liquid_capital_floor_fmu: float = DEFAULT_LIQUID_CAPITAL_FLOOR_FMU

    toxic_flow_window_bars: int = DEFAULT_TOXIC_FLOW_WINDOW
    toxic_widen_multiplier: float = DEFAULT_TOXIC_WIDEN_MULTIPLIER

    require_formal_mm_era: bool = True

    def __post_init__(self) -> None:
        if not (0 < self.max_spread_pct < 1):
            raise ValueError("max_spread_pct must be in (0, 1)")
        if self.min_quantity < 1:
            raise ValueError("min_quantity must be >= 1")
        if self.initial_capital_fmu < self.liquid_capital_floor_fmu:
            raise ValueError(
                "initial_capital_fmu must be >= liquid_capital_floor_fmu "
                "( share capital ≥ liquid capital floor)"
            )
        if self.max_inventory <= 0:
            raise ValueError("max_inventory must be > 0")
        if self.toxic_flow_window_bars < 1:
            raise ValueError("toxic_flow_window_bars must be >= 1")
        if self.toxic_widen_multiplier < 1.0:
            raise ValueError("toxic_widen_multiplier must be >= 1.0")


# ---------------------------------------------------------------------------
# State + quote types
# ---------------------------------------------------------------------------


@dataclass
class MMQuote:
    """A single side of a two-sided quote."""

    side: MMQuoteSide
    price: float
    size: int


@dataclass
class MMQuotePair:
    """A two-sided quote pair at a single moment."""

    bid: MMQuote
    ask: MMQuote

    @property
    def mid(self) -> float:
        return (self.bid.price + self.ask.price) / 2.0

    @property
    def spread(self) -> float:
        return self.ask.price - self.bid.price


@dataclass
class MMState:
    """Live state of the synthetic market maker."""

    inventory: float = 0.0
    fair_value: float = 0.0
    capital_fmu: float = DEFAULT_INITIAL_CAPITAL_FMU
    cumulative_realized_pnl: float = 0.0
    bars_quoted: int = 0
    bars_eligible: int = 0
    recent_signed_flow: List[float] = field(default_factory=list)
    withdrawn: bool = False
    withdraw_reason: Optional[str] = None


@dataclass
class MMStatus:
    """Snapshot of MM operational status — for diagnostics / experiment hooks."""

    active: bool
    inventory: float
    capital_fmu: float
    capital_floor_fmu: float
    capital_breached: bool
    presence_ratio: float
    cumulative_pnl: float
    withdraw_reason: Optional[str]


# ---------------------------------------------------------------------------
# Public class
# ---------------------------------------------------------------------------


class SyntheticMarketMaker:
    """Era-aware sophisticated MM for one synthetic security.

    Lifecycle:
        1. Construct with the security, current Timeline, and config.
        2. Each CONTINUOUS bar: call ``observe(mid, vol_estimate)`` to
           refresh fair value, then ``quote_for(phase, mid, vol_estimate)``
           to obtain a two-sided quote (or ``None`` if not active).
        3. After each fill: call ``apply_fill(side, price, size)`` so
           inventory, capital, and toxic-flow tracking update.
        4. At auctions: call ``auction_provision(imbalance, phase)`` to
           obtain the size the MM will commit to clear the imbalance,
           subject to capital constraints.

    All methods are deterministic in their inputs — no internal RNG.
    """

    def __init__(
        self,
        security: SyntheticSecurity,
        timeline: Timeline,
        config: Optional[MarketMakerConfig] = None,
        tick_rules: Optional[TickSizeRules] = None,
        initial_fair_value: Optional[float] = None,
    ):
        self.security = security
        self.timeline = timeline
        self.config = config or MarketMakerConfig()
        self.tick_rules = tick_rules or TickSizeRules()
        self.state = MMState(
            capital_fmu=self.config.initial_capital_fmu,
            fair_value=initial_fair_value or 0.0,
        )
        # Shared quoting math (core.market_making) — one definition for both MMs.
        self._params = QuoteParams(
            inventory_skew_coef=self.config.inventory_skew_coef,
            spread_vol_coef=self.config.spread_vol_coef,
            max_inventory=self.config.max_inventory,
            toxic_widen_multiplier=self.config.toxic_widen_multiplier,
            toxic_flow_window_bars=self.config.toxic_flow_window_bars,
        )

    # ------------------------------------------------------------------
    # Activation gating
    # ------------------------------------------------------------------

    def is_active(self) -> bool:
        """True iff the MM is operating this bar."""
        if self.state.withdrawn:
            return False
        if self.config.require_formal_mm_era and not self.timeline.has_formal_market_makers:
            return False
        if self.state.capital_fmu < self.config.liquid_capital_floor_fmu:
            return False
        return True

    def _check_withdrawal(self) -> None:
        """If capital has fallen below the liquid floor, mark withdrawn.

         failure to meet capital requirements is a
        termination trigger.
        """
        if self.state.withdrawn:
            return
        if self.state.capital_fmu < self.config.liquid_capital_floor_fmu:
            self.state.withdrawn = True
            self.state.withdraw_reason = (
                f"capital {self.state.capital_fmu:.0f} FMU below liquid floor "
                f"{self.config.liquid_capital_floor_fmu:.0f} FMU"
            )

    # ------------------------------------------------------------------
    # Fair-value update (single-pole low-pass on observed mid)
    # ------------------------------------------------------------------

    def observe(self, mid: float, smoothing: float = 0.10) -> None:
        """Update the MM's fair-value estimate from an observed mid.

        Single-pole low-pass: ``v_t = (1 - α) v_{t-1} + α · mid``.
        The first observation initializes the fair value directly.
        ``smoothing`` (α) defaults to 0.10 — typical for a slow Kalman-
        like fair-value tracker over per-minute bars.
        """
        self.state.fair_value = update_fair_value(self.state.fair_value, mid, smoothing)

    # ------------------------------------------------------------------
    # Quote generation
    # ------------------------------------------------------------------

    def quote_for(
        self,
        phase: SessionPhase,
        mid: float,
        vol_estimate: float,
    ) -> Optional[MMQuotePair]:
        """Return a two-sided quote pair, or None when MM is inactive
        / not required to quote in this phase.

        ``vol_estimate`` is the per-bar volatility (in FMU, not bps),
        used to size the half-spread. Callers can pass the GARCH
        sigma from :mod:`price_path`.
        """
        # Only quote during CONTINUOUS: the MM is not obligated to
        # maintain executable quotes during the opening auction
        # (auction provision is handled separately).
        if phase != SessionPhase.CONTINUOUS:
            return None
        if not self.is_active():
            return None

        # Shared quoting math (core.market_making.compute_quote): inventory-
        # skewed fair-value mid, vol-scaled half-spread (tick-floored, capped at
        # max_spread/2, widened on toxic flow), inventory-limit side suppression.
        qr = compute_quote(
            fair_value=self.state.fair_value,
            fallback_mid=mid,
            inventory=self.state.inventory,
            vol_estimate=vol_estimate,
            tick_rules=self.tick_rules,
            max_spread_pct=self.config.max_spread_pct,
            params=self._params,
            toxic=self._toxic_flow_detected(),
        )
        bid_price = qr.bid_price
        ask_price = qr.ask_price
        bid_size = self.config.min_quantity if qr.allow_bid else 0
        ask_size = self.config.min_quantity if qr.allow_ask else 0

        self.state.bars_eligible += 1
        if bid_size > 0 or ask_size > 0:
            self.state.bars_quoted += 1

        return MMQuotePair(
            bid=MMQuote(MMQuoteSide.BID, bid_price, bid_size),
            ask=MMQuote(MMQuoteSide.ASK, ask_price, ask_size),
        )

    # ------------------------------------------------------------------
    # Fill bookkeeping
    # ------------------------------------------------------------------

    def apply_fill(self, side: MMQuoteSide, price: float, size: int) -> None:
        """Apply an external fill against the MM's quote.

        Convention: ``side`` is the *MM's* side that was hit. So
        ``BID`` means the MM bought (inventory increases), ``ASK``
        means it sold (inventory decreases).
        """
        signed = +size if side == MMQuoteSide.BID else -size
        # PnL realized against current fair value
        v = self.state.fair_value if self.state.fair_value > 0 else price
        pnl = (v - price) * signed
        self.state.inventory += signed
        self.state.cumulative_realized_pnl += pnl
        self.state.capital_fmu += pnl
        self.state.recent_signed_flow.append(float(signed))
        if len(self.state.recent_signed_flow) > self.config.toxic_flow_window_bars:
            self.state.recent_signed_flow.pop(0)
        self._check_withdrawal()

    # ------------------------------------------------------------------
    # Auction obligation
    # ------------------------------------------------------------------

    def auction_provision(
        self,
        phase: SessionPhase,
        imbalance: float,
    ) -> int:
        """Return shares the MM commits to clear ``imbalance`` (signed)
        at an opening or closing auction.

        ``imbalance`` is signed: positive = excess buy demand the MM
        sells into; negative = excess sell pressure the MM buys.

        The MM commits up to ``min_quantity`` × 5 by default (5×
        normal lot size); subject to capital and inventory limits.
        """
        if phase not in (SessionPhase.OPENING_AUCTION, SessionPhase.CLOSING_AUCTION):
            return 0
        if not self.is_active():
            return 0
        # Cap at 5× the normal min_quantity per auction
        cap = 5 * self.config.min_quantity
        # Direction-aware inventory limit
        if imbalance > 0 and self.state.inventory <= -self.config.max_inventory:
            return 0
        if imbalance < 0 and self.state.inventory >= self.config.max_inventory:
            return 0
        return min(int(abs(imbalance)), cap)

    # ------------------------------------------------------------------
    # Diagnostics
    # ------------------------------------------------------------------

    def _toxic_flow_detected(self) -> bool:
        """Heuristic: net signed flow over recent window is one-sided enough.
        Delegates to the shared :func:`core.market_making.is_toxic`."""
        return is_toxic(self.state.recent_signed_flow, self.config.toxic_flow_window_bars)

    def status(self) -> MMStatus:
        capital_breached = self.state.capital_fmu < self.config.liquid_capital_floor_fmu
        # Shared arithmetic with the regulatory (seconds-based) obligation
        # model — see core/market_making/presence.py. Same ratio definition,
        # different exposure unit (bars here, seconds there).
        presence = compute_presence_ratio(
            self.state.bars_quoted, self.state.bars_eligible
        )
        return MMStatus(
            active=self.is_active(),
            inventory=self.state.inventory,
            capital_fmu=self.state.capital_fmu,
            capital_floor_fmu=self.config.liquid_capital_floor_fmu,
            capital_breached=capital_breached,
            presence_ratio=presence,
            cumulative_pnl=self.state.cumulative_realized_pnl,
            withdraw_reason=self.state.withdraw_reason,
        )
