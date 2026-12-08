"""
OTC Dealer Market (pre-exchange "gentleman's agreement" microstructure)
=======================================================================

Models the pre-1954 informal over-the-counter market, where there was no
exchange, no order book and no continuous matching: an investor wanting to
trade had to *find* a broker-dealer, who quoted a price around their own
inventory position, and the two *bargained* to a deal.

Methodology (named frameworks)
---------------------------------------
Three classical market-microstructure frameworks are combined:

1. Ho & Stoll (1981), "Optimal dealer pricing under transactions and return
   uncertainty", J. Financial Economics. The dealer quotes around a
   *reservation price* that shifts away from inventory: holding a long
   inventory pushes quotes down (to offload); holding a short inventory pushes
   them up (to cover). In their model the spread is the revenue-maximizing
   spread for the demand the dealer faces plus a premium for the risk each
   trade adds (p. 62); here the half-spread is a fixed fraction of the mid
   (base_half_spread), a stylized value. The reservation price is
       r = mid * (1 - inventory_aversion * inventory / inventory_scale)
   and quotes are r * (1 +/- base_half_spread).

2. Duffie, Garleanu & Pedersen (2005), "Over-the-counter markets",
   Econometrica. In an OTC market counterparties meet via a search process;
   not every trade attempt finds a counterparty. We model this as a Bernoulli
   contact with probability ``contact_probability`` per attempt (a one-period
   reduction of the Poisson contact intensity) — a failed search returns no
   trade (delay / no-trade day).

3. Nash (1950), "The bargaining problem", Econometrica. When a counterparty is
   found, the executed price splits the surplus between the dealer's quote and
   the mid according to the agent's ``bargaining_power`` in [0, 1] (0 = dealer
   captures all surplus, trade at the quote; 1 = agent captures all, trade at
   mid).

Assumptions / simplifications
-----------------------------
- One representative dealer per ticker; inventory persists across the run.
- Mid is exogenous (supplied per call from the price tape) — the dealer does not
  set the fundamental, only the quote around it.
- A trade that would push |inventory| beyond ``max_inventory`` is declined
  (the dealer will not take unlimited risk) rather than partially filled.
- Deterministic given the caller's seeded RNG (replay-safe).

A participant's action stays a simple {side, size}; the market is a
dealer-quote market with endogenous (inventory-driven) wide spreads, search
delays and bargaining — a regime genuinely different from a continuous LOB,
behind the same interface. It is a stylization of the historical
microstructure, not a tick-faithful reconstruction.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Dict, Optional


@dataclass(frozen=True)
class DealerMarketConfig:
    """Parameters of the OTC dealer market (see module docstring for theory)."""

    base_half_spread: float = 0.05       # order-processing + base inventory half-spread (fraction of mid)
    inventory_aversion: float = 0.20     # Ho-Stoll reservation-price sensitivity to inventory
    inventory_scale: float = 50_000.0    # shares that move the reservation price by `inventory_aversion`
    contact_probability: float = 0.5     # DGP per-attempt probability of finding a counterparty
    bargaining_power: float = 0.5        # agent's Nash share of the bid-ask-to-mid surplus, in [0, 1]
    max_inventory: float = 500_000.0     # dealer net-inventory cap (shares); breaching trades are declined
    max_reservation_shift: float = 0.25  # clamp on the inventory-driven reservation shift (fraction of mid)


@dataclass
class DealerFill:
    """Result of a successful dealer negotiation."""

    price: float
    quantity: int
    dealer_inventory: float


def dealer_config_for_era(
    profile, base_half_spread: float = 0.02
) -> DealerMarketConfig:
    """Derive a :class:`DealerMarketConfig` from an :class:`EraProfile`.

    Ties the dealer to the era friction scalars so the OTC market is consistent
    with the rest of the era's frictions: the half-spread scales with the era
    ``spread_multiplier`` and the search contact probability is the complement of
    the era ``no_trade_probability``.
    """
    return DealerMarketConfig(
        base_half_spread=base_half_spread * getattr(profile, "spread_multiplier", 1.0),
        contact_probability=max(
            0.05, 1.0 - getattr(profile, "no_trade_probability", 0.0)
        ),
    )


class DealerMarket:
    """A single inventory-aware broker-dealer for one ticker.

    Inventory is the dealer's *net* position (positive = long). It persists
    across calls (and days), so quotes drift as the dealer accumulates risk.
    """

    def __init__(self, config: Optional[DealerMarketConfig] = None) -> None:
        self.config = config or DealerMarketConfig()
        self.inventory: float = 0.0

    def quote(self, mid: float) -> tuple[float, float]:
        """Return (bid, ask) around the inventory-adjusted reservation price."""
        cfg = self.config
        # Ho-Stoll reservation price: shifts opposite to inventory.
        shift = cfg.inventory_aversion * (self.inventory / cfg.inventory_scale)
        shift = max(-cfg.max_reservation_shift, min(cfg.max_reservation_shift, shift))
        reservation = mid * (1.0 - shift)
        bid = reservation * (1.0 - cfg.base_half_spread)
        ask = reservation * (1.0 + cfg.base_half_spread)
        return bid, ask

    def negotiate(
        self,
        side_is_buy: bool,
        quantity: int,
        mid: float,
        rng: random.Random,
    ) -> Optional[DealerFill]:
        """Attempt one OTC trade against the dealer.

        Returns a :class:`DealerFill` on success, or ``None`` when no
        counterparty is found (search failure) or the dealer declines (inventory
        cap). ``side_is_buy`` is the agent's side; the dealer takes the opposite.
        """
        if quantity <= 0 or mid <= 0:
            return None
        cfg = self.config

        # (2) DGP search: a counterparty is found with `contact_probability`.
        if rng.random() >= cfg.contact_probability:
            return None

        # (3) Inventory cap: the dealer takes the opposite side. Agent buy =>
        # dealer sells => dealer inventory falls; agent sell => dealer inventory
        # rises. Decline if the trade would breach the cap.
        dealer_delta = -quantity if side_is_buy else quantity
        new_inventory = self.inventory + dealer_delta
        if abs(new_inventory) > cfg.max_inventory:
            return None

        # (1) Ho-Stoll quote around the inventory-adjusted reservation price.
        bid, ask = self.quote(mid)

        # (4) Nash bargaining: execute between the quote and mid by bargaining_power.
        if side_is_buy:
            price = ask - cfg.bargaining_power * (ask - mid)
        else:
            price = bid + cfg.bargaining_power * (mid - bid)

        self.inventory = new_inventory
        return DealerFill(
            price=price, quantity=quantity, dealer_inventory=self.inventory
        )


class DealerBook:
    """Lazily-created collection of per-ticker :class:`DealerMarket` dealers."""

    def __init__(self, config: Optional[DealerMarketConfig] = None) -> None:
        self._config = config or DealerMarketConfig()
        self._dealers: Dict[str, DealerMarket] = {}

    def dealer(self, ticker: str) -> DealerMarket:
        d = self._dealers.get(ticker)
        if d is None:
            d = DealerMarket(self._config)
            self._dealers[ticker] = d
        return d

    def negotiate(
        self, ticker: str, side_is_buy: bool, quantity: int, mid: float,
        rng: random.Random,
    ) -> Optional[DealerFill]:
        return self.dealer(ticker).negotiate(side_is_buy, quantity, mid, rng)

    # ------------------------------------------------------------- persistence
    def snapshot_state(self) -> Dict[str, float]:
        """Per-ticker dealer inventory — the only state that persists across
        the run and shifts quotes. Config is immutable and reconstructed
        identically on restore. See ``simulation/snapshot.py``.
        """
        return {ticker: d.inventory for ticker, d in self._dealers.items()}

    def restore_state(self, state: Dict[str, float]) -> None:
        """Reinstate the snapshot's dealers, with their inventories, and only
        those: a dealer first used after the snapshot is dropped, so its
        inventory cannot carry into the restored run."""
        self._dealers = {}
        for ticker, inventory in state.items():
            self.dealer(ticker).inventory = float(inventory)


__all__ = [
    "DealerMarketConfig",
    "DealerFill",
    "DealerMarket",
    "DealerBook",
    "dealer_config_for_era",
]
