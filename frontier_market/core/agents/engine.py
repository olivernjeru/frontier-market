"""
Market Maker Engine
===================

Coordinates market maker activities based on timeline.

Automatically selects appropriate market maker mode:
- Pre-2014: Broker-driven market making
- Post-2014: Formal market makers with obligations
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple, Union

from ..regulatory import RegulatoryEngine
from .mode import MarketMakerMode
from .broker_driven import BrokerDrivenMM
from .formal import FormalMarketMaker


@dataclass
class MarketMakerEngine:
    """
    Central coordinator for market maker activities.

    Manages multiple market makers and enforces timeline-appropriate rules.

    Attributes:
        regulatory_engine: Regulatory engine for timeline
        mode: Current market maker mode
        market_makers: Registered market makers
    """

    regulatory_engine: RegulatoryEngine

    # Market maker storage
    broker_driven_mms: Dict[str, BrokerDrivenMM] = field(default_factory=dict)
    formal_mms: Dict[str, FormalMarketMaker] = field(default_factory=dict)

    # Quote tracking
    current_quotes: Dict[str, Dict[str, Tuple[float, float]]] = field(
        default_factory=dict
    )  # ticker -> mm_id -> (bid, ask)

    # Reference prices for calculations
    reference_prices: Dict[str, float] = field(default_factory=dict)

    #: mm_id -> ticker -> average cost of the open position, for realized profit.
    _average_cost: Dict[str, Dict[str, float]] = field(default_factory=dict, repr=False)

    def __post_init__(self):
        """Initialize based on timeline."""
        pass

    @property
    def mode(self) -> MarketMakerMode:
        """Get current market maker mode based on timeline."""
        if self.regulatory_engine.timeline.has_formal_market_makers:
            return MarketMakerMode.FORMAL
        return MarketMakerMode.BROKER_DRIVEN

    @property
    def has_formal_market_makers(self) -> bool:
        """Whether formal market makers are available."""
        return self.regulatory_engine.timeline.has_formal_market_makers

    def register_broker_mm(
        self,
        broker_id: str,
        capital: float = 10_000_000.0,
        **kwargs,
    ) -> BrokerDrivenMM:
        """
        Register a broker-driven market maker.

        Available in all timelines.

        Args:
            broker_id: Broker identifier
            capital: Available capital
            **kwargs: Additional parameters

        Returns:
            Created market maker
        """
        mm = BrokerDrivenMM(
            broker_id=broker_id,
            capital=capital,
            **kwargs,
        )
        self.broker_driven_mms[broker_id] = mm
        return mm

    def register_formal_mm(
        self,
        mm_id: str,
        total_capital: float = 100_000_000.0,
        liquid_capital: float = 30_000_000.0,
        assigned_securities: Optional[List[str]] = None,
        **kwargs,
    ) -> FormalMarketMaker:
        """
        Register a formal market maker.

        Only available post-2014.

        Args:
            mm_id: Market maker identifier
            total_capital: Total capital (min 100M FMU)
            liquid_capital: Liquid capital (min 30M FMU)
            assigned_securities: Securities to assign
            **kwargs: Additional parameters

        Returns:
            Created market maker

        Raises:
            ValueError: If formal MMs not available in current timeline
        """
        if not self.has_formal_market_makers:
            raise ValueError(
                f"Formal market makers not available in timeline "
                f"{self.regulatory_engine.timeline.value}"
            )

        mm = FormalMarketMaker(
            mm_id=mm_id,
            total_capital=total_capital,
            liquid_capital=liquid_capital,
            registration_date=self.regulatory_engine.current_datetime,
            **kwargs,
        )

        # Assign securities
        if assigned_securities:
            for ticker in assigned_securities:
                mm.assign_security(ticker)

        self.formal_mms[mm_id] = mm
        return mm

    def register_market_maker(
        self,
        mm_id: str,
        assigned_securities: Optional[List[str]] = None,
        capital: float = 100_000_000.0,
        **kwargs,
    ) -> Union[BrokerDrivenMM, FormalMarketMaker]:
        """
        Register a market maker (auto-selects type based on timeline).

        Args:
            mm_id: Market maker identifier
            assigned_securities: Securities to assign
            capital: Available capital
            **kwargs: Additional parameters

        Returns:
            Created market maker (type depends on timeline)
        """
        if self.has_formal_market_makers:
            return self.register_formal_mm(
                mm_id=mm_id,
                total_capital=capital,
                liquid_capital=capital * 0.3,
                assigned_securities=assigned_securities,
                **kwargs,
            )
        else:
            return self.register_broker_mm(
                broker_id=mm_id,
                capital=capital,
                **kwargs,
            )

    def get_market_maker(
        self,
        mm_id: str,
    ) -> Optional[Union[BrokerDrivenMM, FormalMarketMaker]]:
        """Get a market maker by ID."""
        if mm_id in self.formal_mms:
            return self.formal_mms[mm_id]
        if mm_id in self.broker_driven_mms:
            return self.broker_driven_mms[mm_id]
        return None

    def set_reference_price(self, ticker: str, price: float) -> None:
        """Set reference price for quote calculations."""
        self.reference_prices[ticker.upper()] = price

    # ==================== Quote management ====================

    def get_quotes(
        self,
        mm_id: str,
        tickers: Optional[List[str]] = None,
    ) -> Dict[str, Tuple[float, float, int, int]]:
        """
        Get quotes from a market maker.

        Args:
            mm_id: Market maker identifier
            tickers: Specific tickers (or all assigned)

        Returns:
            Dict of ticker -> (bid, ask, bid_size, ask_size), with each price on
            the era's tick (:meth:`_on_tick`).
        """
        mm = self.get_market_maker(mm_id)
        if mm is None:
            return {}

        quotes = {}
        current_time = self.regulatory_engine.current_datetime

        if isinstance(mm, FormalMarketMaker):
            target_tickers = tickers or mm.assigned_securities

            for ticker in target_tickers:
                ref_price = self.reference_prices.get(ticker.upper())
                if ref_price:
                    try:
                        bid, ask, bid_sz, ask_sz = mm.calculate_quotes(
                            ticker, ref_price, current_time
                        )
                        quotes[ticker] = (*self._on_tick(bid, ask), bid_sz, ask_sz)
                    except ValueError:
                        pass

        elif isinstance(mm, BrokerDrivenMM):
            target_tickers = tickers or list(self.reference_prices.keys())

            for ticker in target_tickers:
                ref_price = self.reference_prices.get(ticker.upper())
                if ref_price:
                    bid, ask = mm.calculate_quotes(ticker, ref_price)
                    if bid and ask:
                        quotes[ticker] = (*self._on_tick(bid, ask), 100, 100)  # Default sizes

        return quotes

    def _on_tick(self, bid: float, ask: float) -> Tuple[float, float]:
        """A quote's prices snapped to the era's tick, inward.

        The bid rounds up and the ask down, so the quote stays inside the
        spread it was computed with, which for a formal market maker sits just
        inside its maximum spread; rounding outward could break that cap. If
        the two meet, the ask moves one tick above the bid, the narrowest
        quote the book can hold.
        """
        rules = self.regulatory_engine.tick_sizes
        bid_on = rules.round_to_tick(bid, "up")
        ask_on = rules.round_to_tick(ask, "down")
        if ask_on <= bid_on:
            ask_on = rules.round_to_tick(bid_on + rules.get_tick_size(bid_on), "up")
        return bid_on, ask_on

    # ==================== Session ====================

    def start_trading_day(self) -> None:
        """Start-of-day: reset counters and begin presence tracking."""
        current_time = self.regulatory_engine.current_datetime
        for mm in self.formal_mms.values():
            mm.start_trading_day(current_time)

    # ==================== Inventory management ====================

    def update_inventory(
        self,
        mm_id: str,
        ticker: str,
        quantity: int,
        is_buy: bool,
        price: float = 0.0,
    ) -> None:
        """Book one fill of a registered market maker: its inventory, and its
        realized profit on an average-cost basis.

        ``Simulator._record_trade`` calls this for every trade a registered maker
        is party to. Profit is realized when a fill reduces or flips the
        position: the shares closed times the fill price's distance from the
        position's average cost. Adding to a position moves the average cost;
        open inventory is not marked to market.
        """
        mm = self.get_market_maker(mm_id)
        if mm is None:
            return

        before = mm.inventory.get(ticker, 0)
        costs = self._average_cost.setdefault(mm_id, {})
        cost = costs.get(ticker, 0.0)
        signed = quantity if is_buy else -quantity
        realized = 0.0
        if before and (before > 0) != (signed > 0):
            closed = min(abs(signed), abs(before))
            realized = closed * (price - cost) * (1 if before > 0 else -1)
        after = before + signed
        if after == 0:
            costs.pop(ticker, None)
        elif before == 0 or (before > 0) == (signed > 0):
            costs[ticker] = (abs(before) * cost + abs(signed) * price) / abs(after)
        elif (after > 0) != (before > 0):
            costs[ticker] = price              # flipped: the new side opened here

        if isinstance(mm, FormalMarketMaker):
            mm.update_inventory(ticker, quantity, is_buy, price)
        else:
            mm.update_inventory(ticker, quantity, is_buy)
        mm.record_pnl(realized)

    # ==================== Statistics ====================

    def get_all_statistics(self) -> dict:
        """Get statistics for all market makers."""
        return {
            "mode": self.mode.value,
            "timeline": self.regulatory_engine.timeline.value,
            "broker_driven": {
                mm_id: mm.get_statistics()
                for mm_id, mm in self.broker_driven_mms.items()
            },
            "formal": {
                mm_id: mm.get_statistics() for mm_id, mm in self.formal_mms.items()
            },
            "total_market_makers": (len(self.broker_driven_mms) + len(self.formal_mms)),
        }
