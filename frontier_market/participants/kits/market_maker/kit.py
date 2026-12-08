"""
Market Maker Kit
================

The ``market_maker`` archetype's behavior: inventory-aware, two-sided quoting
that shares its quoting brain with the intraday research MM via
:mod:`frontier_market.core.market_making` (one definition of fair value,
inventory skew, vol-scaled spread, side suppression).

What this kit does each day, per name in its universe:

1. Track an independent **fair value** (single-pole low-pass on the observed
   price) rather than anchoring to the last print.
2. Quote a **two-sided** market around the inventory-skewed fair value:
   - a bid (unless withdrawn — see below),
   - an ask sized the same as the bid. The MM archetype may short
     (``can_short_sell``), so it provides a genuine offer from t=0 instead of
     only selling down existing inventory; the substrate books settled shares
     first and opens a covered short for the remainder when an SLB market is
     present (else the short portion simply doesn't book).
3. A **meaningful inventory skew**: the quote mid shifts against the held
   position by up to ``max_inventory_skew_frac`` of price at the position limit.
   Sides are suppressed
   once inventory reaches the position-limit bound.
4. **Risk withdrawal**: it stops quoting when equity falls to the capital floor,
   pulls the bid under extreme volatility (won't add inventory into a crash),
   and (era self-gating) withdraws entirely when the active era has no formal
   market makers (``EraProfile.has_formal_market_makers``) — the roster layer
   already excludes the archetype pre-2014, this guards a directly-built MM too.

It is stateful (per-name fair value), so it is instantiated per participant (the
registry registers it as a class factory, not a shared singleton). Determinism:
draws no randomness and mutates only its own per-instance state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List

from ....core.market_making import QuoteParams, compute_quote, update_fair_value
from ....core.regulatory.tick_sizes import TickSizeRules
from ...behaviors.base import (
    MarketView,
    buy,
    candidate_universe,
    liquidity_capped,
    sell,
)
from ...substrate.account import Account
from ...substrate.order_intent import OrderIntent
from ...substrate.portfolio import Portfolio
from ....infrastructure.exact_sum import exact_sum


#: ``MarketView.event_severity`` at or above which the kit treats the name's
#: flow as potentially informed and widens (see ``compute_quote(toxic=...)``).
#: Set below ``SCHEDULED_EVENT_SEVERITY`` (0.25) on purpose: a maker widens
#: ahead of a known event too, which is the point of a published
#: corporate-action / MPC calendar.
_TOXIC_SEVERITY = 0.25


@dataclass
class MarketMakerKitConfig:
    """Tunable knobs for :class:`MarketMakerKit`.

    Spreads are vol-scaled (``spread_vol_coef * realized_vol * price``), floored
    at one tick and capped at ``max_spread_pct/2`` — wider than a developed
    market, matching frontier illiquidity. ``max_inventory_skew_frac`` is the
    fraction of price the quote mid shifts at the position limit.

    The defaults (``spread_vol_coef`` 1.5, ``max_spread_pct`` 0.10) come from a
    sweep of both knobs over 250 bars (seed 7, two makers). With a tighter cap
    relative to the coefficient (2.0 / 0.06) the cap binds on almost every
    quote and the maker posts a constant spread whatever the conditions; at
    1.5 / 0.10 the cap does not bind, so the spread tracks volatility. Below
    ~2 % round-trip the maker loses money: spreads that thin do not cover
    adverse selection plus fees.

    It reaches only runs that seat a maker (``with_market_makers > 0``); no
    ``FROZEN_DEFAULTS`` configuration does.
    """

    quote_fraction: float = 0.02        # per-quote size as a fraction of equity
    spread_vol_coef: float = 1.5        # half-spread = vol_estimate * this
    max_spread_pct: float = 0.10        # spread cap (10% -> 5% max half-spread)
    # Multiplier applied to ``max_spread_pct`` when the name is under an
    # information event. The cap encodes the widest quote in normal conditions,
    # and an adverse-selection event is by definition not normal conditions, so
    # the ceiling lifts rather than clipping the widener.
    #
    # Without the lift the cap would clip the widened half-spread below the
    # 2.0x that ``QuoteParams.toxic_widen_multiplier`` documents.
    #
    # Inert unless news/calendar are wired (``toxic`` is then always False), so
    # default runs are unaffected.
    toxic_max_spread_mult: float = 1.5
    max_inventory_skew_frac: float = 0.02  # mid shift at the position limit (frac of price)
    withdraw_vol: float = 0.08          # daily vol above which the bid is pulled
    capital_floor: float = 0.0          # equity at/below which the MM withdraws
    fair_value_smoothing: float = 0.10  # low-pass alpha for the fair-value tracker
    vol_lookback: int = 10              # bars for the realized-vol estimate


class MarketMakerKit:
    """Inventory-aware, two-sided, stress-responsive market maker."""

    name = "market_maker"

    def __init__(self, config: MarketMakerKitConfig | None = None) -> None:
        self.config = config or MarketMakerKitConfig()
        self._tick_rules = TickSizeRules()
        # Per-participant, per-name fair-value tracker (why this is a class
        # factory, not a shared singleton).
        self._fair_values: Dict[str, float] = {}

    # ------------------------------------------------------------- persistence
    # The kit's only run-affecting mutable state is ``_fair_values`` (the
    # per-name low-pass fair-value tracker that every quote is built around);
    # ``_tick_rules`` is a stateless lookup and ``config`` is immutable. A
    # ``MarketSimulation`` snapshot calls these (duck-typed) so a restored run
    # reproduces the original quotes instead of re-seeding fair values from
    # scratch — see ``simulation/snapshot.py`` and
    # ``participants/behaviors/base.py`` (Behavior protocol note).
    def snapshot_state(self) -> Dict[str, Any]:
        """Serializable copy of the kit's mutable decision state."""
        return {"fair_values": dict(self._fair_values)}

    def restore_state(self, state: Dict[str, Any]) -> None:
        """Restore the kit's mutable decision state from :meth:`snapshot_state`."""
        self._fair_values = dict(state.get("fair_values", {}))

    def _market_vol(self, view: MarketView) -> float:
        """Mean trailing realized volatility across the universe (stress proxy),
        as a fractional return std."""
        lookback = self.config.vol_lookback
        vols: List[float] = []
        for series in view.history.values():
            if series is None or len(series) < 3:
                continue
            window = list(series)[-(lookback + 1):]
            rets = [
                window[i] / window[i - 1] - 1.0
                for i in range(1, len(window))
                if window[i - 1]
            ]
            if len(rets) < 2:
                continue
            mean = exact_sum(rets) / len(rets)
            var = exact_sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
            vols.append(var ** 0.5)
        return exact_sum(vols) / len(vols) if vols else 0.0

    def decide(self, archetype, account: Account, portfolio: Portfolio,
               view: MarketView) -> List[OrderIntent]:
        cfg = self.config
        prices = view.prices
        equity = account.equity(prices)
        # Capital-floor withdrawal (mirrors SyntheticMarketMaker.is_active).
        if equity <= cfg.capital_floor:
            return []
        # Era self-gating: no formal market makers in this era -> withdraw.
        era = view.era_profile
        if era is not None and not getattr(era, "has_formal_market_makers", True):
            return []

        vol_frac = self._market_vol(view)
        withdraw_bid = vol_frac >= cfg.withdraw_vol  # severe stress: stop adding inventory

        max_pos_pct = float(getattr(archetype.constraints, "max_position_pct", 1.0))
        names = candidate_universe(view, archetype.tier_preference)[: archetype.max_stocks]
        intents: List[OrderIntent] = []
        for ticker in names:
            price = prices.get(ticker, 0.0)
            if price <= 0:
                continue
            # Quote size is a fraction of equity, optionally bounded by the
            # name's liquidity: a market maker quoting many multiples of the
            # day's traded value is not providing liquidity, it IS the market.
            # No-op unless the loop sets max_participation.
            quote_value = liquidity_capped(equity * cfg.quote_fraction, ticker, view)
            quote_qty = int(quote_value / price)
            if quote_qty <= 0:
                continue

            # Independent fair value (low-pass on the observed price).
            fv = update_fair_value(
                self._fair_values.get(ticker, 0.0), price, cfg.fair_value_smoothing
            )
            self._fair_values[ticker] = fv

            inventory = account.holdings.get(ticker, 0.0)
            # Position-limit bound (shares) -> side suppression + skew scaling.
            max_inv_shares = (equity * max_pos_pct) / price if max_pos_pct > 0 else 0.0
            skew_coef = (
                cfg.max_inventory_skew_frac * price / max_inv_shares
                if max_inv_shares > 0 else 0.0
            )
            params = QuoteParams(
                inventory_skew_coef=skew_coef,
                spread_vol_coef=cfg.spread_vol_coef,
                max_inventory=max_inv_shares if max_inv_shares > 0 else float("inf"),
            )
            toxic = view.event_severity(ticker) >= _TOXIC_SEVERITY
            qr = compute_quote(
                fair_value=fv,
                fallback_mid=price,
                inventory=inventory,
                vol_estimate=vol_frac * price,  # price-unit volatility
                tick_rules=self._tick_rules,
                # The ceiling lifts under an information event -- otherwise the
                # cap would cut the widener below back to it (doubled, most
                # quotes would cross it). See the config field.
                max_spread_pct=(
                    cfg.max_spread_pct * cfg.toxic_max_spread_mult
                    if toxic else cfg.max_spread_pct
                ),
                params=params,
                # Adverse selection: this is the production caller of
                # ``QuoteParams.toxic_widen_multiplier`` and ``is_toxic``.
                #
                # Methodology. Glosten & Milgrom (1985) and Copeland
                # & Galai (1983): a maker quoting against possibly-informed
                # flow loses on every trade it wins, and widens the spread to
                # price that risk. A public information event is the canonical
                # trigger, so the severity of today's news on this name drives
                # the widener. Defensive, not directional -- the kit never
                # trades the news, it only charges more to stand in front of it.
                #
                # The widener is re-capped by ``max_spread_pct/2`` inside
                # ``compute_quote``, which is why the ceiling above is lifted
                # in the same breath -- see ``toxic_max_spread_mult``.
                toxic=toxic,
            )

            if qr.allow_bid and not withdraw_bid and qr.bid_price > 0:
                intents.append(buy(ticker, quote_qty, qr.bid_price))
            if qr.allow_ask and qr.ask_price > 0:
                # Genuine two-sided offer: settled shares book first, the
                # remainder opens a covered short when an SLB market is present.
                intents.append(sell(ticker, quote_qty, qr.ask_price))
        return intents
