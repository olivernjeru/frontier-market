"""
Portfolio
=========

Read-only analytical views over an :class:`Account` given current prices
and (optional) sector / liquidity-tier metadata. Kept separate from the
Account so the ledger stays minimal and the views stay pure.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Mapping, Optional

from .account import Account


@dataclass
class Portfolio:
    """Analytical views over an account.

    Attributes:
        account: The underlying ledger.
        sector_map: ticker -> sector (optional).
        tier_map: ticker -> liquidity-tier label (optional).
    """

    account: Account
    sector_map: Mapping[str, str] = field(default_factory=dict)
    tier_map: Mapping[str, str] = field(default_factory=dict)

    def weights(self, prices: Mapping[str, float]) -> Dict[str, float]:
        """Fraction of equity in each held name (cash excluded)."""
        equity = self.account.equity(prices)
        if equity <= 0:
            return {}
        return {
            ticker: (qty * prices.get(ticker, 0.0)) / equity
            for ticker, qty in self.account.holdings.items()
            if qty
        }

    def cash_weight(self, prices: Mapping[str, float]) -> Optional[float]:
        """Free cash (``account.cash``) as a fraction of equity.

        ``None`` when equity is zero or negative, where no weight is defined
        (:meth:`weights` returns an empty dict there). The rest of equity is in
        neither this nor :meth:`weights`: cash held for open orders, locked
        sale proceeds, collateral (where a short's sale proceeds go) and
        home-currency cash.
        """
        equity = self.account.equity(prices)
        return self.account.cash / equity if equity > 0 else None

    def sector_exposure(self, prices: Mapping[str, float]) -> Dict[str, float]:
        """Net fraction of equity per sector, from current holdings.

        A short counts negative, so long and short positions in one sector
        offset. Tickers missing from ``sector_map`` fall under ``"UNKNOWN"``.
        Open orders are not counted. The sector limit in
        :meth:`ConstraintSet.check_order` measures something else: the book as
        it would stand with the order and the seat's open orders filled, gross
        unless the book is ``market_neutral``. Its totals differ from these.
        """
        equity = self.account.equity(prices)
        if equity <= 0:
            return {}
        out: Dict[str, float] = {}
        for ticker, qty in self.account.holdings.items():
            if not qty:
                continue
            sector = self.sector_map.get(ticker, "UNKNOWN")
            out[sector] = out.get(sector, 0.0) + qty * prices.get(ticker, 0.0) / equity
        return out

    def tier_exposure(self, prices: Mapping[str, float]) -> Dict[str, float]:
        """Net fraction of equity per liquidity tier, from current holdings.

        Measured as :meth:`sector_exposure` is, over ``tier_map``; the tier
        limit in :meth:`ConstraintSet.check_order` differs from it in the same way.
        """
        equity = self.account.equity(prices)
        if equity <= 0:
            return {}
        out: Dict[str, float] = {}
        for ticker, qty in self.account.holdings.items():
            if not qty:
                continue
            tier = self.tier_map.get(ticker, "UNKNOWN")
            out[tier] = out.get(tier, 0.0) + qty * prices.get(ticker, 0.0) / equity
        return out

    def num_positions(self) -> int:
        return sum(1 for q in self.account.holdings.values() if q)

    def largest_position(self, prices: Mapping[str, float]) -> Optional[str]:
        """The ticker with the largest position by absolute marked value.

        Long and short positions rank alike. ``None`` when nothing is held; on
        a tie, the one that comes first in ``account.holdings``.
        """
        held = {t: abs(q * prices.get(t, 0.0)) for t, q in self.account.holdings.items() if q}
        return max(held, key=held.get) if held else None
