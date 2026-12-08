"""
Buyback Issuer Kit
==================

The ``issuer`` archetype's behavior: a listed company executing its own
share-buyback program under FME's buyback framework (introduced 2021,
codified into its listing and disclosure regulations in 2023; the sources
document, ``docs/INSTITUTIONAL_DESIGN_SOURCES.md``, section 6.1, gives the rule's
source and where FME differs). It is the participant-side
half of the buyback feature; the loop does the corporate accounting (treasury,
public float, index divisor) after the issuer's fills.

Why a participant (not a baked tape event)
------------------------------------------
A buyback has NO ex-date reference-price jump like a dividend. Its market
effects are (i) sustained issuer *demand* and (ii) *float reduction*. Modeling
the issuer as a real :class:`~...participant.Participant` makes both empirical:
its marketable buys are matched against real sellers (so shares genuinely
transfer out of the public float into treasury, wealth-conserving), and the
price support emerges endogenously from that buying via the loop's matching /
endogenous-impact model — not from a formula.

Mechanics (each eligible trading day)
-------------------------------------
1. Gate on the program window and the 14-day pre-financial-
   statement blackout using ``view.current_date``.
2. Size the day's purchase = ``min`` of the daily cap (25 % of the
   4-week ADV), the remaining annual 10 % cap, the remaining 10 %
   treasury cap, and fee-buffered affordable cash.
3. Post one marketable limit BUY just above the observed price to lift offers,
   capped at the maximum (10 % above the 30-day VWAP). The 30-day VWAP is
   approximated by the trailing 30 daily closes (true intraday VWAP is
   unavailable on the daily tape — a documented simplification).
4. ``BuybackProgram.validate_order`` is the final belt-and-suspenders gate.

The issuer never short-sells and only ever trades its own ticker. It is
stateful only in the sense that it holds a reference to its (mutable)
``BuybackProgram``; the loop mutates that program's counters via
``record_buyback`` after fills, so the next day's sizing sees the updated
remaining capacity. Determinism: draws no randomness — a pure function of
program state + the market view (replay / counterfactual safe).

An issuer built without a bound program (the zero-arg archetype default) is
inert — it emits no orders. The real bound instance is created in
``simulation.scenario.build_scenario`` (or directly by callers).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, List, Optional

from ....frictions.fees import participant_fee_engine
from ...behaviors.base import MarketView, buy
from ...substrate.account import Account
from ...substrate.order_intent import OrderIntent
from ...substrate.portfolio import Portfolio
from ....infrastructure.exact_sum import exact_sum

if TYPE_CHECKING:
    from ....core.corporate_actions import BuybackProgram


class BuybackIssuerKit:
    """A listed company executing its share-buyback program."""

    name = "buyback_issuer"

    # Margin above the observed price for the marketable (offer-lifting) buy,
    # always capped by the maximum (10 % above the 30-day VWAP).
    _CROSS_MARGIN = 0.005
    # Trailing daily closes used as the 30-day VWAP proxy.
    _VWAP_WINDOW = 30

    def __init__(
        self,
        ticker: Optional[str] = None,
        program: "Optional[BuybackProgram]" = None,
    ) -> None:
        # Per-participant state (bound to one company + its program).
        self.ticker = ticker.upper() if ticker else None
        self.program = program

    def decide(
        self,
        archetype,
        account: Account,
        portfolio: Portfolio,
        view: MarketView,
    ) -> List[OrderIntent]:
        prog = self.program
        if self.ticker is None or prog is None:
            return []  # inert issuer (no bound program)
        d = view.current_date
        if d is None or not prog.is_program_active(d) or prog.is_in_blackout(d):
            return []

        ticker = self.ticker
        price = view.prices.get(ticker, 0.0)
        if price <= 0:
            return []

        # 30-day VWAP proxy: trailing daily closes (daily-bar approximation).
        closes = list(view.history.get(ticker, ()))[-self._VWAP_WINDOW:]
        vwap_30d = exact_sum(closes) / len(closes) if closes else price

        # Marketable buy price, capped by (<= 10 % above the 30-day VWAP).
        limit_px = round(
            min(prog.max_buyback_price(vwap_30d), price * (1.0 + self._CROSS_MARGIN)),
            2,
        )
        if limit_px <= 0:
            return []

        # Affordability from free cash, priced by the engine the issuer pays
        # with (the schedule in force, at its negotiated brokerage), so the
        # buy never needs more cash than the account holds.
        affordable = self._affordable(account.cash, limit_px, archetype, d)

        # Day quantity = min( daily cap, remaining annual, remaining
        # treasury, affordable).
        qty = min(
            prog.daily_volume_limit,
            prog.remaining_annual_capacity,
            prog.remaining_treasury_capacity,
            affordable,
        )
        if qty <= 0:
            return []

        ok, _reason = prog.validate_order(
            d, limit_px, qty, vwap_30d, price, is_pre_open=False
        )
        if not ok:
            return []
        return [buy(ticker, qty, limit_px)]

    @staticmethod
    def _affordable(cash: float, limit_px: float, archetype, d) -> int:
        """A share count whose cost at ``limit_px``, fees included, fits in
        ``cash``, within 0.01 % of the largest that does. The first estimate
        takes the fee rate of a trade the size of the cash; the count then
        steps down by 0.01 % (at least one share) until the exact fee fits,
        which takes few steps because the rate barely moves with size."""
        if cash <= 0:
            return 0
        engine = participant_fee_engine(d, archetype)

        def cost(q: int) -> float:
            value = q * limit_px
            return value + engine.equity_trade_cost(value, "buy", quantity=q).total

        rate = engine.equity_trade_cost(cash, "buy").total / cash
        qty = int(cash / (limit_px * (1.0 + rate)))
        while qty > 0 and cost(qty) > cash:
            qty -= max(1, int(qty * 1e-4))
        return max(qty, 0)
