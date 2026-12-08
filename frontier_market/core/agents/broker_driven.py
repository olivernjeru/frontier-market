"""
Broker-Driven Market Making
============================

Pre-2014 informal market making simulation.

Characteristics:
----------------
- No formal requirements
- Brokers provide liquidity when profitable
- No quote obligations
- Market-making driven by order flow
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

from ..orderbook import Order


@dataclass
class BrokerDrivenMM:
    """
    Pre-2014 broker-driven market maker.

    Simulates informal market making where brokers provide
    liquidity opportunistically without regulatory obligations.

    Attributes:
        broker_id: Broker identifier
        capital: Available trading capital
        inventory: Current inventory per ticker
        max_position: Maximum position per ticker
        spread_target: Target bid-ask spread
    """

    broker_id: str
    capital: float = 10_000_000.0  # 10M FMU default

    # Position management
    inventory: Dict[str, int] = field(default_factory=dict)
    max_position: int = 50_000  # Max shares per ticker

    # Trading parameters
    spread_target: float = 0.02  # 2% target spread
    min_edge: float = 0.005  # 0.5% minimum profit margin

    # Order tracking
    active_bids: Dict[str, Order] = field(default_factory=dict)
    active_asks: Dict[str, Order] = field(default_factory=dict)

    # Statistics
    total_trades: int = 0
    total_pnl: float = 0.0

    def get_position(self, ticker: str) -> int:
        """Get current inventory for a ticker."""
        return self.inventory.get(ticker, 0)

    def calculate_quotes(
        self,
        ticker: str,
        reference_price: float,
        market_bid: Optional[float] = None,
        market_ask: Optional[float] = None,
    ) -> Tuple[Optional[float], Optional[float]]:
        """
        Calculate bid/ask quotes for informal market making.

        Quotes are adjusted based on:
        1. Current inventory position
        2. Profitability (minimum edge)
        3. Market conditions

        Args:
            ticker: Stock ticker
            reference_price: Reference price for quoting
            market_bid: Current market bid
            market_ask: Current market ask

        Returns:
            (bid_price, ask_price) tuple, None if not quoting
        """
        position = self.get_position(ticker)

        # Calculate base spread
        half_spread = reference_price * (self.spread_target / 2)

        bid = reference_price - half_spread
        ask = reference_price + half_spread

        # Adjust for inventory
        # Long inventory -> lower bid, higher ask (want to sell)
        # Short inventory -> higher bid, lower ask (want to buy)
        if position > 0:
            inventory_skew = min(position / self.max_position, 1.0)
            bid *= 1 - inventory_skew * 0.01  # Lower bid
            ask *= 1 + inventory_skew * 0.005  # Slightly higher ask
        elif position < 0:
            inventory_skew = min(abs(position) / self.max_position, 1.0)
            bid *= 1 + inventory_skew * 0.005  # Slightly higher bid
            ask *= 1 - inventory_skew * 0.01  # Lower ask

        # Check profitability vs market
        if market_bid and market_ask:
            # Don't quote if market is too tight for profit
            market_spread = (market_ask - market_bid) / reference_price
            if market_spread < self.min_edge:
                return None, None

        # Capital constraint - don't quote if can't back up
        max_buy_value = self.capital * 0.2  # Max 20% of capital per quote
        if bid * 100 > max_buy_value:  # Assume 100 share quote
            return None, None

        return bid, ask

    def update_inventory(self, ticker: str, quantity: int, is_buy: bool) -> None:
        """
        Update inventory after a trade.

        Args:
            ticker: Stock ticker
            quantity: Trade quantity
            is_buy: True if MM bought
        """
        current = self.inventory.get(ticker, 0)

        if is_buy:
            self.inventory[ticker] = current + quantity
        else:
            self.inventory[ticker] = current - quantity

        self.total_trades += 1

    def record_pnl(self, amount: float) -> None:
        """Add realized profit from one fill (``MarketMakerEngine.update_inventory``)."""
        self.total_pnl += amount

    def get_statistics(self) -> dict:
        """Get market maker statistics."""
        return {
            "broker_id": self.broker_id,
            "mode": "broker_driven",
            "capital": self.capital,
            # Shares held, long and short together (a count, not a value).
            "inventory_shares": sum(abs(qty) for qty in self.inventory.values()),
            "positions": dict(self.inventory),
            "total_trades": self.total_trades,
            # Realized since registration, on an average-cost basis.
            "total_pnl": self.total_pnl,
        }
