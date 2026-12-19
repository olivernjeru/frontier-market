"""
Boards and board lots by era
============================

Timeline-aware board lot definitions for routing orders to appropriate boards.

Board Types:
-----------------------------------
- Normal Board: Standard trades that affect market price
- Odd Lots Board    : Sub-lot trades, no auction, no index impact (pre-Jul 2025)
- Block Trade Board: Large negotiated trades, off-market
- Buy-In Board: Settlement failure remediation
- Bulletin Board: Indicative/info only, no matching
- Recovery board    : Distressed securities, ±5% limit
- Restricted Normal: Securities under special conditions

Block Trade Two-Path Test:
------------------------------------------
Path (i):   Value ≥ 3 billion FMU  and  qty ≥ 5% of outstanding shares
Path (ii):  Value < 3 billion FMU  and  qty > 15% of outstanding shares

Maximum block trade size: 24.99% of total outstanding shares.

Usage:
------
>>> from frontier_market.core.regulatory import BoardLotRules, get_timeline
>>> rules = BoardLotRules(get_timeline("2024-06-19"))
>>> board = rules.get_board_for_order(ticker="KIBE", quantity=50, value_fmu=2500)
>>> print(board)
BoardType.ODD_LOTS
"""

from __future__ import annotations

from datetime import date
from enum import Enum
from dataclasses import dataclass, field
from typing import Dict

from .timeline import Timeline


class BoardType(Enum):
    """
    FME Trading Board Types.

    References:
    - (Market Boards)
    - (Board Lots)
    - (Special Boards)
    """

    NORMAL = "NORMAL"
    ODD_LOTS = "ODD_LOTS"
    BLOCK_TRADE = "BLOCK_TRADE"
    BUY_IN = "BUY_IN" #
    BULLETIN = "BULLETIN" # — indicative only
    RECOVERY = "RECOVERY"
    RESTRICTED_NORMAL = "RESTRICTED_NORMAL"

    @property
    def sets_average_price(self) -> bool:
        """Whether a trade on this board counts toward the security's average
        price: its session close and the one-month block-trade reference.

        Odd lots, buy-ins and block trades do not. The rules keep odd-lot and
        buy-in prices out of the average price and report block trades off
        market, outside the market statistics. Normal and recovery trades do:
        a security on the recovery board is banded on its own average price.
        """
        return self not in (BoardType.ODD_LOTS, BoardType.BUY_IN, BoardType.BLOCK_TRADE)


# ===================== Block trade constants =====================

BLOCK_TRADE_MAX_PCT = 0.2499  # 24.99% of outstanding shares
BLOCK_TRADE_HIGH_VALUE_MIN_PCT = 0.05   # ≥ 5% for path (i) (value > 3 bn)
BLOCK_TRADE_LOW_VALUE_MIN_PCT = 0.15    # > 15% for path (ii)
BLOCK_TRADE_VALUE_THRESHOLD = 3_000_000_000.0  # 3 billion FMU boundary


@dataclass
class BoardLotRules:
    """
    Board lot rules for a specific timeline.

    Determines which board an order should be routed to based on:
    - Number of shares / percentage of outstanding shares
    - Trade value (FMU)
    - Security status (recovery, restricted, buy-in)
    """

    timeline: Timeline

    # Recovery board securities (managed externally)
    recovery_securities: set = None
    # Recovery board entry dates for 2-year tenure tracking
    _recovery_entry_dates: Dict[str, "date"] = None

    def __post_init__(self):
        if self.recovery_securities is None:
            self.recovery_securities = set()
        if self._recovery_entry_dates is None:
            self._recovery_entry_dates = {}

    @property
    def min_normal_board_shares(self) -> int:
        """Minimum shares for Normal Board."""
        return self.timeline.min_board_lot

    @property
    def min_normal_board_value(self) -> float:
        """Minimum value for Normal Board (FMU)."""
        return self.timeline.min_board_lot_value_fmu

    def is_odd_lot(
        self,
        quantity: int,
        value_fmu: float,
    ) -> bool:
        """
        Determine if an order qualifies as an odd lot.

        Post-July 2025: board lot = 1, so there are no odd lots.

        Args:
            quantity: Number of shares
            value_fmu: Total trade value in FMU

        Returns:
            True if order is an odd lot
        """
        # Post-July 2025: No odd lots (all orders go to Normal)
        if not self.timeline.has_odd_lots_board:
            return False

        # All eras with an Odd Lots Board (ERA_1954_1974 through ERA_2023_2025):
        # Odd lot iff quantity < min_board_lot, the era's 100-share lot; there
        # is no 200-share / 3,000-FMU test, which no source supports. Consistent
        # with timeline.min_board_lot.
        return quantity < self.min_normal_board_shares

    def is_block_trade(
        self,
        value_fmu: float,
        pct_of_shares: float = 0.0,
    ) -> bool:
        """
        Determine if an order qualifies as a Block Trade.

        Two-path test (Rule 6.4.3.2):
          (i)  Value > 3 billion FMU  and  qty ≥ 5% of outstanding shares
          (ii) Value < 3 billion FMU  and  qty > 15% of outstanding shares
        A value of exactly 3 billion meets neither path, as in the rule.

        Maximum: 24.99% of total outstanding shares.

        Args:
            value_fmu: Total trade value in FMU
            pct_of_shares: Fraction of total outstanding shares (0.0–1.0)

        Returns:
            True if order qualifies as a block trade
        """
        # Block trades exist from 2023 (the era's block-trade board)
        if not self.timeline.has_block_trade_board:
            return False

        # Cap: must not exceed 24.99%
        if pct_of_shares > BLOCK_TRADE_MAX_PCT:
            return False

        # Path (i): high-value — > 3B and ≥ 5%
        if (
            value_fmu > BLOCK_TRADE_VALUE_THRESHOLD
            and pct_of_shares >= BLOCK_TRADE_HIGH_VALUE_MIN_PCT
        ):
            return True

        # Path (ii): lower-value — < 3B and > 15%
        if (
            value_fmu < BLOCK_TRADE_VALUE_THRESHOLD
            and pct_of_shares > BLOCK_TRADE_LOW_VALUE_MIN_PCT
        ):
            return True

        return False

    def is_recovery_security(self, ticker: str) -> bool:
        """Check if a security is on the recovery board."""
        return ticker.upper() in self.recovery_securities

    def add_to_recovery_board(self, ticker: str, entry_date: date | None = None) -> None:
        """
        Add a security to the recovery board.

        2-year maximum tenure. Company may apply or FME transfers.
        """
        t = ticker.upper()
        self.recovery_securities.add(t)
        if entry_date is not None:
            self._recovery_entry_dates[t] = entry_date

    def get_board_for_order(
        self,
        ticker: str,
        quantity: int,
        value_fmu: float,
        pct_of_shares: float = 0.0,
        is_restricted: bool = False,
        is_buyin: bool = False,
    ) -> BoardType:
        """
        Determine which board an order should be routed to.

        Priority order:
        1. Buy-In Board (if settlement failure)
        2. Block Trade (if meets the two-path test)
        3. recovery board (if security is distressed)
        4. Restricted Normal (if security under restrictions)
        5. Odd Lots (if below minimum lot)
        6. Normal Board (default)

        Args:
            ticker: Stock ticker symbol
            quantity: Number of shares
            value_fmu: Total trade value in FMU
            pct_of_shares: Fraction of total outstanding shares (0.0–1.0)
            is_restricted: Whether security is under restrictions
            is_buyin: Whether this is a buy-in order

        Returns:
            BoardType enum value
        """
        # Buy-in orders are forced to Buy-In Board
        if is_buyin:
            return BoardType.BUY_IN

        # Check block trade (highest priority for size-based routing)
        if self.is_block_trade(value_fmu, pct_of_shares):
            return BoardType.BLOCK_TRADE

        # Check if on recovery board
        if self.is_recovery_security(ticker):
            return BoardType.RECOVERY

        # Check if restricted
        if is_restricted:
            return BoardType.RESTRICTED_NORMAL

        # Check if odd lot
        if self.is_odd_lot(quantity, value_fmu):
            return BoardType.ODD_LOTS

        # Default to Normal Board
        return BoardType.NORMAL

    def get_daily_price_limit(self, board: BoardType) -> float:
        """
        Get the daily price limit for a board.

        Args:
            board: Board type

        Returns:
            Daily price limit as decimal (e.g., 0.10 for ±10%)
        """
        if board == BoardType.RECOVERY:
            return self.timeline.recovery_board_limit_pct

        if board == BoardType.BLOCK_TRADE:
            return 0.30  # 30% from 1-month average price

        return self.timeline.normal_board_limit_pct

    def validate_order_for_board(
        self,
        board: BoardType,
        quantity: int,
        value_fmu: float,
        pct_of_shares: float = 0.0,
    ) -> tuple[bool, str]:
        """
        Validate that an order meets requirements for a specific board.

        Args:
            board: Target board
            quantity: Number of shares
            value_fmu: Trade value in FMU
            pct_of_shares: Fraction of outstanding shares (for block trades)

        Returns:
            (is_valid, error_message)
        """
        if board == BoardType.NORMAL:
            if quantity < self.min_normal_board_shares:
                return (
                    False,
                    f"Quantity {quantity} below minimum {self.min_normal_board_shares}",
                )
            if (
                self.min_normal_board_value > 0
                and value_fmu < self.min_normal_board_value
            ):
                return (
                    False,
                    f"Value {value_fmu} below minimum {self.min_normal_board_value}",
                )

        elif board == BoardType.ODD_LOTS:
            if not self.timeline.has_odd_lots_board:
                return False, "Odd Lots Board not available in this timeline"
            if quantity >= self.min_normal_board_shares:
                return False, f"Quantity {quantity} exceeds odd lot maximum"

        elif board == BoardType.BLOCK_TRADE:
            if not self.timeline.has_block_trade_board:
                return False, "Block Trade Board not available in this timeline"
            # The cap is checked before the two-path test, because
            # ``is_block_trade`` returns False for an over-cap order too: the
            # other order would report an over-cap order as "does not meet
            # block trade criteria", pointing at the size/value thresholds
            # rather than at the cap it actually breached.
            if pct_of_shares > BLOCK_TRADE_MAX_PCT:
                return (
                    False,
                    f"Exceeds 24.99% block trade cap "
                    f"({pct_of_shares:.2%} of outstanding)",
                )
            # Validate two-path test
            if not self.is_block_trade(value_fmu, pct_of_shares):
                return (
                    False,
                    "Does not meet block trade criteria: "
                    "requires (≥3B AND ≥5%) or (<3B AND >15%)",
                )

        elif board == BoardType.BUY_IN:
            # Buy-in: All-or-None required
            pass

        elif board == BoardType.BULLETIN:
            # Bulletin Board: indicative only, no matching
            pass

        return True, ""
