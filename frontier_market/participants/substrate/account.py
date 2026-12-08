"""
Account
=======

The correctness-critical ledger for a single participant: cash, holdings
(long OR short), collateral, T+3 settlement, cost basis, and realized /
unrealized PnL.

This is shared, invariant market plumbing — every participant (retail, MM,
a strategy under study, ...) uses the *same* Account, because the exchange treats every
participant's money identically. Bespoke behavior lives elsewhere
(``participants/behaviors``); the maths lives here and is heavily tested.

Settlement model (FME T+3): bought shares enter ``holdings`` immediately but
only become sellable (``settled_holdings``) after ``settlement_lag_days`` days.
You can only *long-sell* settled shares.

**T+N counts business days**, as the trading rules have it and as
``core/settlement/obligation.py`` counts them via ``MarketCalendar``
(:attr:`Account.settlement_day_count`):

* ``"business"`` -- the default: T+3 from a Friday is Wednesday.
* ``"calendar"`` -- calendar days, for a study that needs them (T+3 from a
  Friday is Monday). Over the 365 trade dates of 2024 the two disagree on
  227 of them (62.2 %), by up to 2 days.

**Both legs settle at T+N** (:attr:`Account.lock_sale_proceeds`, on by
default): long-sale proceeds are held in ``_pending_cash`` and released by
:meth:`process_settlements` on the securities leg's schedule, so a seller
cannot spend proceeds before settlement (the free-riding constraint). Locked
proceeds count in equity, not in free cash. With the flag off, proceeds are
credited on the fill and only the securities leg is encumbered: shortening
T+N then relaxes only half the capital lockup.

Known limitation: :attr:`lock_sale_proceeds` covers long-sale proceeds only.
Short opens/covers route through the SLB layer (``core/slb``) and post
collateral on their own schedule.

Open-order holds: an order that rests on the order ledger puts what it would
spend on hold when it is placed, as a broker's order-entry check does. A buy
holds its limit value plus its fee (:attr:`held_cash`); a sell holds the
settled shares it delivers (:attr:`held_shares`). Held cash and shares stay
the account's own, so they count in equity, but they leave free :attr:`cash`
and the sellable :attr:`settled_holdings`. Every later order, fill, short
opening and repatriation therefore sees only what is free, and two orders
cannot spend the same cash or sell the same shares. :meth:`hold` and
:meth:`release` move amounts between the free and held balances; the
simulation loop calls them when an order rests, fills, is canceled or
expires. With no resting orders both balances stay empty.

Signed positions (short-selling): ``holdings[ticker]`` may be negative (a
covered short). Sign conventions, both chosen so realized PnL nets all fees and
reconciles with cash:

- Long (qty > 0): ``cost_basis`` = average cost per share including buy fees.
  Realized on sell = ``(sell_price - basis) * qty - sell_fee``.
- Short (qty < 0): ``cost_basis`` = average fee-credited entry per share
  = ``(notional - open_fee) / qty``. Realized on cover
  = ``(basis - cover_price) * covered - cover_fee``.

``unrealized_pnl = Σ (price - basis) * qty`` is correct for both signs.

Short collateral (``collateral_posted``) is the participant's own cash locked
as SLB collateral (110%). It is part of equity but not free cash. The
SLB layer (``core/slb``) drives borrow matching, collateral mark-to-market, and
borrow fees via :meth:`post_collateral` / :meth:`release_collateral` /
:meth:`accrue_borrow_fee`.

Home-currency layer (foreign participants — opt-in, identity for domestic):
``home_currency`` tags the participant's reporting/funding currency (e.g.
``"USD"``). When set, the account also carries a home-currency cash balance
(``home_cash``) and books FX at the FMU<->home boundary: :meth:`fund_from_home`
on entry and :meth:`repatriate` on exit, each charging ``conversion_spread`` and
(for repatriation) realizing currency P&L into ``realized_fx_pnl`` — measured
against the entry rate ``opening_fx_rate`` (FMU per home unit). Reporting is via
:meth:`equity_home` / :meth:`total_return_home`. When ``home_currency is None``
(every domestic participant) all of this is inert and the FMU ledger below is
unchanged — a single-reference translation simplification
documented in the participants module docs.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Dict, List, Mapping, Optional

from ...infrastructure.exact_sum import exact_sum

_EPS = 1e-9

#: Held cash below this many FMU is floating-point residue from adding and
#: removing the same amounts, and :meth:`Account.release` sets it to zero. No
#: order holds less than one share's price.
_HOLD_RESIDUE = 1e-6

#: Day-count conventions accepted by :attr:`Account.settlement_day_count`.
#: ``"calendar"`` is the shipped default and adds N *calendar* days;
#: ``"business"`` adds N *business* days via
#: :class:`~...core.regulatory.calendar.MarketCalendar`. Both exist because they
#: disagree -- see "Two day-count conventions" in the module docstring.
SETTLEMENT_DAY_COUNTS = ("calendar", "business")

#: Lazily-built process-wide calendar. ``MarketCalendar`` materializes a holiday
#: table on construction, so one per settlement date would be O(trades) holiday
#: tables; it is read-only once built, so a single shared instance is safe.
_MARKET_CALENDAR = None


def _business_settlement_date(trade_date: date, lag_days: int) -> date:
    """``trade_date`` + ``lag_days`` business days, skipping weekends/holidays.

    Imported lazily: ``participants.substrate`` is the lowest layer of the
    participant stack, and a module-level import of ``core.regulatory`` would
    couple it to the regulatory package for a path most runs never take.
    """
    global _MARKET_CALENDAR
    if _MARKET_CALENDAR is None:
        from ...core.regulatory.calendar import MarketCalendar

        _MARKET_CALENDAR = MarketCalendar()
    return _MARKET_CALENDAR.add_business_days(trade_date, lag_days)


@dataclass
class PendingSettlement:
    """A bought lot awaiting T+settlement_lag to become sellable."""

    settlement_date: date
    ticker: str
    quantity: int


@dataclass
class PendingCash:
    """Cash due on a later date: long-sale proceeds awaiting T+settlement_lag
    when :attr:`Account.lock_sale_proceeds` is on (the cash leg of settlement,
    without which a shortened settlement cycle relaxes only half the capital
    lockup it should), and dividends between their ex-date and payment date
    (negative for a short, which owes the manufactured payment). ``kind`` says
    which: ``"sale"`` or ``"dividend"``.
    """

    settlement_date: date
    amount: float
    kind: str = "sale"


@dataclass
class Account:
    """Single-participant ledger.

    Attributes:
        participant_id: Owner identifier.
        initial_cash: Opening cash (for return calculations).
        cash: Free cash (excludes locked collateral and held cash).
        holdings: ticker -> signed shares (positive long, negative short).
        settled_holdings: ticker -> long shares available to sell (T+3
            cleared, not held for an open sell).
        held_cash: Cash on hold for open buy orders.
        held_shares: ticker -> settled shares on hold for open sell orders.
        cost_basis: ticker -> signed-position average entry (see module docstring).
        collateral_posted: own cash locked as SLB short collateral.
        realized_pnl: Cumulative realized PnL (net of all fees).
        cumulative_fees: All fees paid (trade + borrow).
        cumulative_turnover: Gross traded notional.
        settlement_lag_days: T+N settlement lag (default 3).
    """

    participant_id: str
    initial_cash: float
    cash: float = field(default=None)  # type: ignore[assignment]
    holdings: Dict[str, float] = field(default_factory=dict)
    settled_holdings: Dict[str, float] = field(default_factory=dict)
    cost_basis: Dict[str, float] = field(default_factory=dict)
    #: ticker -> the date the current long position was opened from flat. It
    #: lets ``behaviors.base.matured_exits`` exit a position older than
    #: ``InvestorArchetype.avg_holding_period_days`` (the ``value`` and
    #: ``balanced`` styles call it). Set on the buy
    #: that takes a ticker from flat to long, refreshed never (so it measures the
    #: age of the position, not of the last top-up), and cleared when the
    #: position returns to flat.
    opened_on: Dict[str, date] = field(default_factory=dict)
    collateral_posted: float = 0.0
    realized_pnl: float = 0.0
    cumulative_fees: float = 0.0
    cumulative_turnover: float = 0.0
    cumulative_interest: float = 0.0
    settlement_lag_days: int = 3
    # ---- Home-currency layer (opt-in; all inert when home_currency is None) ----
    home_currency: Optional[str] = None     # e.g. "USD"; None => domestic (FMU)
    home_cash: float = 0.0                   # idle balance in the home currency
    home_capital: float = 0.0                # home-ccy capital deployed (return base)
    opening_fx_rate: Optional[float] = None  # FMU per home unit at funding (FX basis)
    conversion_spread: float = 0.0           # boundary FX spread (fraction)
    realized_fx_pnl: float = 0.0             # realized currency P&L (home terms)
    repatriating: bool = False               # transient: set by behavior for risk-off
    last_fx_rate: Optional[float] = None     # most recent known FMU per home unit
    # ---- Settlement conventions (see the module docstring) ----
    #: "business" (default) or "calendar". See :data:`SETTLEMENT_DAY_COUNTS`.
    settlement_day_count: str = "business"
    #: When True (default), long-sale proceeds are held until T+N instead of
    #: being spendable on the fill (the free-riding constraint).
    lock_sale_proceeds: bool = True
    # ---- Open-order holds (empty unless orders rest; see the module docstring) ----
    held_cash: float = 0.0
    held_shares: Dict[str, float] = field(default_factory=dict)
    _pending: List[PendingSettlement] = field(default_factory=list, repr=False)
    _pending_cash: List[PendingCash] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        if self.cash is None:
            self.cash = self.initial_cash
        if self.settlement_day_count not in SETTLEMENT_DAY_COUNTS:
            raise ValueError(
                f"settlement_day_count must be one of {SETTLEMENT_DAY_COUNTS}, "
                f"got {self.settlement_day_count!r}"
            )

    # ------------------------------------------------------------ settlement
    def settlement_date_for(self, trade_date: date) -> date:
        """The T+N settlement date for a trade on ``trade_date``.

        Honors :attr:`settlement_day_count`. Both conventions read
        :attr:`settlement_lag_days`, which the loop rewrites per bar under
        ``era_aware``; already-pending items keep their stored date, so changing
        the lag mid-run only affects new trades.
        """
        if self.settlement_day_count == "business":
            return _business_settlement_date(trade_date, self.settlement_lag_days)
        return trade_date + timedelta(days=self.settlement_lag_days)

    # ------------------------------------------------------------------ buys
    def can_buy(self, quantity: int, price: float, fee: float) -> bool:
        """True if free cash covers notional + fee."""
        return self.cash + _EPS >= quantity * price + fee

    def apply_buy(
        self, ticker: str, quantity: int, price: float, fee: float, trade_date: date
    ) -> bool:
        """Settle a buy fill into the ledger. Cover-aware: when the position is
        short, the buy first covers (realizing short PnL) before going long.

        Returns False (and does nothing) if free cash is insufficient.
        """
        ticker = ticker.upper()
        notional = quantity * price
        total_cost = notional + fee
        if total_cost > self.cash + _EPS:
            return False

        prev_qty = self.holdings.get(ticker, 0.0)
        # Stamp the open date only when coming from flat/short, so a top-up
        # does not reset the clock -- ``opened_on`` measures the age of the
        # position, not of the most recent trade in it.
        if prev_qty <= _EPS:
            self.opened_on[ticker] = trade_date

        if prev_qty < -_EPS:
            # Covering a short (partly or fully), maybe flipping to long.
            cover_qty = min(float(quantity), -prev_qty)
            long_qty = quantity - cover_qty
            cover_fee = fee * (cover_qty / quantity) if quantity else 0.0
            long_fee = fee - cover_fee

            short_basis = self.cost_basis.get(ticker, price)
            # Short PnL: profit when covering below the entry.
            self.realized_pnl += (short_basis - price) * cover_qty - cover_fee

            new_qty = prev_qty + quantity
            if long_qty > _EPS:
                # Flipped net long: fresh long basis (fees included).
                self.cost_basis[ticker] = (long_qty * price + long_fee) / long_qty
                self._pending.append(
                    PendingSettlement(
                        settlement_date=self.settlement_date_for(trade_date),
                        ticker=ticker,
                        quantity=int(round(long_qty)),
                    )
                )
            elif abs(new_qty) <= _EPS:
                self.cost_basis.pop(ticker, None)
            # else: still short — short basis of the remainder is unchanged.

            self.holdings[ticker] = 0.0 if abs(new_qty) <= _EPS else new_qty
        else:
            # Pure long buy: weighted-average basis (fees included); T+3 pending.
            prev_basis = self.cost_basis.get(ticker, 0.0)
            new_qty = prev_qty + quantity
            self.cost_basis[ticker] = (
                (prev_qty * prev_basis + notional + fee) / new_qty if new_qty else 0.0
            )
            self.holdings[ticker] = new_qty
            self._pending.append(
                PendingSettlement(
                    settlement_date=self.settlement_date_for(trade_date),
                    ticker=ticker,
                    quantity=quantity,
                )
            )

        self.cash -= total_cost
        self.cumulative_fees += fee
        self.cumulative_turnover += notional
        return True

    # ----------------------------------------------------------------- sells
    def can_sell(self, ticker: str, quantity: int) -> bool:
        """True if enough *settled* (long) shares are available to sell."""
        return self.settled_holdings.get(ticker.upper(), 0.0) >= quantity

    def apply_sell(
        self,
        ticker: str,
        quantity: int,
        price: float,
        fee: float,
        trade_date: Optional[date] = None,
    ) -> bool:
        """Settle a long-sell fill into the ledger.

        Returns False (and does nothing) if there are insufficient settled
        shares (FME forbids selling unsettled stock; shorting goes through
        :meth:`apply_short_open`), or if the fee would exceed the proceeds.

        Fee > proceeds is refused. Unguarded, ``cash += notional - fee`` would
        let a sale whose commission exceeds what it raises reduce cash — a
        "sale" that costs money to make — and such a leak shows only at long
        horizons, where it can take a non-margin account below zero. The
        minimum economic ticket guards against that ticket on the way in; this
        is the ledger's own backstop for anything that gets past it, including
        fills the loop prices directly.

        ``trade_date`` is required when :attr:`lock_sale_proceeds` is on (the
        default), because the proceeds then need a settlement date; without it
        a sale that would book raises before it changes the ledger. It is
        ignored otherwise.
        """
        ticker = ticker.upper()
        settled = self.settled_holdings.get(ticker, 0.0)
        if quantity > settled:
            return False

        notional = quantity * price
        if fee > notional:
            return False

        if self.lock_sale_proceeds and trade_date is None:
            raise ValueError(
                "apply_sell needs trade_date when lock_sale_proceeds is on: "
                "the proceeds have to be given a settlement date."
            )

        basis = self.cost_basis.get(ticker, 0.0)
        self.realized_pnl += (price - basis) * quantity - fee

        self.holdings[ticker] = self.holdings.get(ticker, 0.0) - quantity
        self.settled_holdings[ticker] = settled - quantity
        if self.holdings[ticker] <= _EPS:
            self.holdings[ticker] = 0.0
            self.cost_basis.pop(ticker, None)
            # Flat again: the next buy starts a new holding period.
            self.opened_on.pop(ticker, None)

        if self.lock_sale_proceeds:
            self._pending_cash.append(
                PendingCash(
                    settlement_date=self.settlement_date_for(trade_date),
                    amount=notional - fee,
                )
            )
        else:
            self.cash += notional - fee
        self.cumulative_fees += fee
        self.cumulative_turnover += notional
        return True

    # ------------------------------------------------------------- shorts
    def apply_short_open(
        self,
        ticker: str,
        quantity: int,
        price: float,
        fee: float,
        collateral: float,
    ) -> bool:
        """Open or extend a short position (covered short — borrow + collateral
        are arranged by the SLB layer before calling this).

        Receives sale proceeds into cash, locks ``collateral`` of own cash, and
        carries ``holdings`` more negative. Returns False if free cash cannot
        fund the collateral (after receiving proceeds).
        """
        ticker = ticker.upper()
        prev_qty = self.holdings.get(ticker, 0.0)
        if prev_qty > _EPS:
            # Long position present — caller must long-sell those first.
            return False

        notional = quantity * price
        proceeds = notional - fee
        if self.cash + proceeds + _EPS < collateral:
            return False

        prev_mag = -prev_qty  # existing short magnitude (>= 0)
        prev_basis = self.cost_basis.get(ticker, 0.0)
        new_mag = prev_mag + quantity
        # Weighted-average fee-credited short entry.
        self.cost_basis[ticker] = (
            (prev_mag * prev_basis + proceeds) / new_mag if new_mag else 0.0
        )
        self.holdings[ticker] = prev_qty - quantity

        self.cash += proceeds
        self.post_collateral(collateral)
        self.cumulative_fees += fee
        self.cumulative_turnover += notional
        return True

    # --------------------------------------------------------- collateral
    def post_collateral(self, amount: float) -> None:
        """Lock ``amount`` of free cash as SLB collateral (still part of equity)."""
        self.collateral_posted += amount
        self.cash -= amount

    def release_collateral(self, amount: float) -> None:
        """Return locked collateral to free cash (on cover / margin reduction)."""
        amount = min(amount, self.collateral_posted)
        self.collateral_posted -= amount
        self.cash += amount

    def accrue_borrow_fee(self, amount: float) -> None:
        """Pay a borrow fee (reduces cash + realized PnL)."""
        self.cash -= amount
        self.realized_pnl -= amount
        self.cumulative_fees += amount

    # ---------------------------------------------------------- order holds
    def hold(self, ticker: str, cash: float = 0.0, shares: float = 0.0) -> bool:
        """Put free cash and settled shares of ``ticker`` on hold for an open
        order.

        Returns False, and holds nothing, when free cash or free settled
        shares fall short. Equity is unchanged: held amounts stay the
        account's own.
        """
        ticker = ticker.upper()
        if cash > self.cash + _EPS:
            return False
        if shares > self.settled_holdings.get(ticker, 0.0) + _EPS:
            return False
        if cash:
            self.cash -= cash
            self.held_cash += cash
        if shares:
            self.settled_holdings[ticker] = self.settled_holdings.get(ticker, 0.0) - shares
            self.held_shares[ticker] = self.held_shares.get(ticker, 0.0) + shares
        return True

    def release(
        self, ticker: str, cash: float = 0.0, shares: float = 0.0
    ) -> tuple:
        """Return amounts :meth:`hold` put on hold to the free balances.

        Each amount is capped at what is held, so a release can never create
        cash or shares. The cap binds only after a share consolidation has
        reduced the held shares (see :meth:`apply_share_ratio`). Returns the
        ``(cash, shares)`` actually released.
        """
        ticker = ticker.upper()
        if cash:
            cash = min(cash, self.held_cash)
            self.held_cash -= cash
            self.cash += cash
            if self.held_cash < _HOLD_RESIDUE:
                self.held_cash = 0.0
        if shares:
            held = self.held_shares.get(ticker, 0.0)
            shares = min(shares, held)
            if held - shares <= _EPS:
                self.held_shares.pop(ticker, None)
            else:
                self.held_shares[ticker] = held - shares
            self.settled_holdings[ticker] = self.settled_holdings.get(ticker, 0.0) + shares
        return cash, shares

    # ------------------------------------------------------------- interest
    def accrue_cash_interest(
        self, annual_rate: float, periods_per_year: int = 252
    ) -> float:
        """Credit one period of deposit interest on the cash balance.

        The balance is free cash plus cash held for open orders, which is
        still on deposit. Positive balances only (no overdraft modeling);
        collateral does not earn (it backs the SLB borrow). Returns the
        credited amount.
        """
        balance = self.cash + self.held_cash
        if annual_rate <= 0.0 or balance <= 0.0:
            return 0.0
        interest = balance * annual_rate / periods_per_year
        self.cash += interest
        self.cumulative_interest += interest
        return interest

    # ----------------------------------------------------- home currency (FX)
    @property
    def is_foreign(self) -> bool:
        """True if this account runs the home-currency layer (opt-in)."""
        return self.home_currency is not None

    def fund_from_home(self, home_amount: float, fx_rate: float) -> float:
        """Convert ``home_amount`` of home currency into FMU free cash.

        ``fx_rate`` is FMU per home unit (e.g. FMUUSD = 130). The boundary
        ``conversion_spread`` is charged on the converted notional (received FMU
        is reduced). The first funding fixes ``opening_fx_rate`` — the reference
        rate for currency P&L. Returns the net FMU credited.
        """
        if home_amount <= 0 or fx_rate <= 0:
            return 0.0
        gross_fmu = home_amount * fx_rate
        net_fmu = gross_fmu * (1.0 - self.conversion_spread)
        self.home_cash -= home_amount
        self.cash += net_fmu
        if self.opening_fx_rate is None:
            self.opening_fx_rate = fx_rate
        self.last_fx_rate = fx_rate
        return net_fmu

    def repatriate(self, fmu_amount: float, fx_rate: float) -> float:
        """Convert up to ``fmu_amount`` of FMU free cash back to home currency.

        Charges ``conversion_spread`` and realizes currency P&L (home terms)
        versus the entry rate ``opening_fx_rate``:
        ``fx_pnl = fmu/fx_rate - fmu/opening`` (gross), net of the spread. The
        repatriated amount is capped at free cash. Returns net home credited.
        """
        amount = min(fmu_amount, self.cash)
        if amount <= _EPS or fx_rate <= 0:
            return 0.0
        gross_home = amount / fx_rate
        net_home = gross_home * (1.0 - self.conversion_spread)
        self.cash -= amount
        self.home_cash += net_home
        self.last_fx_rate = fx_rate
        if self.opening_fx_rate:
            home_at_entry = amount / self.opening_fx_rate
            self.realized_fx_pnl += net_home - home_at_entry
        return net_home

    def equity_home(self, prices: Mapping[str, float], fx_rate: float) -> float:
        """Total account value in the home currency: idle home cash plus the FMU
        equity translated at ``fx_rate`` (FMU per home unit)."""
        if fx_rate <= 0:
            return self.home_cash
        return self.home_cash + self.equity_exchange(prices) / fx_rate

    def unrealized_fx_pnl(self, prices: Mapping[str, float], fx_rate: float) -> float:
        """Translation gain/loss (home terms) on the FMU equity versus the entry
        rate: ``equity_fmu * (1/fx_rate - 1/opening)``. 0 before funding."""
        if not self.opening_fx_rate or fx_rate <= 0:
            return 0.0
        return self.equity_exchange(prices) * (1.0 / fx_rate - 1.0 / self.opening_fx_rate)

    def total_return_home(self, prices: Mapping[str, float], fx_rate: float) -> float:
        """Fractional return in the home currency vs deployed home capital."""
        if self.home_capital <= 0:
            return 0.0
        return self.equity_home(prices, fx_rate) / self.home_capital - 1.0

    # ----------------------------------------------------- corporate actions
    def apply_cash_distribution(
        self, ticker: str, cash_per_share: float, pay_date: Optional[date] = None,
    ) -> float:
        """Book a per-share cash distribution (dividend, sold-rights value).

        Signed by position: longs are credited, shorts are debited (the
        manufactured payment a borrower owes the lender). Entitlement follows
        the trade date, so the full signed ``holdings`` (including unsettled
        T+3 buys) is used, not just settled shares. With ``pay_date`` the
        amount is income now but cash on that date: it waits in
        :attr:`pending_cash` (and counts in equity) until
        :meth:`process_settlements` reaches the date. Returns the signed amount.
        """
        ticker = ticker.upper()
        qty = self.holdings.get(ticker, 0.0)
        if abs(qty) <= _EPS or cash_per_share == 0.0:
            return 0.0
        amount = cash_per_share * qty
        if pay_date is None:
            self.cash += amount
        else:
            self._pending_cash.append(
                PendingCash(settlement_date=pay_date, amount=amount, kind="dividend")
            )
        self.realized_pnl += amount
        return amount

    def apply_share_ratio(
        self,
        ticker: str,
        num: int,
        den: int,
        reference_price: float = 0.0,
    ) -> float:
        """Rescale a position for a split / bonus issue by ``num / den``
        (e.g. 2:1 split -> num=2, den=1; 1:10 bonus -> num=11, den=10).

        Holdings, settled holdings, pending T+3 lots, and (inversely) the
        cost basis are all rescaled, so unrealized PnL and equity are
        unchanged by the rescale itself. Returns the change in (signed)
        holdings.

        Cash in lieu of fractions. A rescale alone would leave fractional
        share counts on the book, and those are unsellable — every sell path
        floors to ``int`` and the board-lot rule refuses what is left — so they
        would accumulate as permanently stranded value that still counts toward
        equity.

        A registrar does not issue fractional shares: it rounds the entitlement
        down and pays the fraction out in cash at the ex-date reference price.
        That is what happens here, with ``reference_price`` the cum-price the
        caller already has (``simulation.corporate_actions`` passes
        ``prev_close``). Equity is preserved across the action to within the
        rounding of a single share.

        With no ``reference_price`` the fraction cannot be valued, so holdings
        are still rounded — an integral book matters more than the residue —
        and the value is dropped rather than invented. Callers that care pass
        the price.
        """
        if num <= 0 or den <= 0:
            raise ValueError(f"share ratio components must be positive, got {num}:{den}")
        ticker = ticker.upper()
        factor = num / den
        before = self.holdings.get(ticker, 0.0)

        def _split_whole(value: float) -> tuple[float, float]:
            """(whole shares, fractional residue) after rescaling ``value``."""
            scaled = value * factor
            whole = math.floor(abs(scaled)) * (1.0 if scaled >= 0 else -1.0)
            return whole, scaled - whole

        cash_in_lieu = 0.0
        if ticker in self.holdings:
            whole, residue = _split_whole(self.holdings[ticker])
            self.holdings[ticker] = whole
            cash_in_lieu += residue * max(0.0, reference_price) / factor
        held = self.held_shares.get(ticker, 0.0)
        if ticker in self.settled_holdings or held:
            # Settled shares can never exceed total holdings, so floor here too
            # and clamp: a settled count above the (now integral) holding would
            # let a seat sell stock it does not have.
            #
            # Shares held for open sells are settled shares, so they rescale
            # with the rest. The open orders keep their quantities, so the
            # held count stays as it is, unless a consolidation leaves fewer
            # settled shares than are held; then all of them are held.
            whole, _ = _split_whole(self.settled_holdings.get(ticker, 0.0) + held)
            whole = min(whole, abs(self.holdings.get(ticker, 0.0)))
            if held > whole:
                held = whole
                if held > 0:
                    self.held_shares[ticker] = held
                else:
                    self.held_shares.pop(ticker, None)
            self.settled_holdings[ticker] = whole - held
        if ticker in self.cost_basis:
            self.cost_basis[ticker] = self.cost_basis[ticker] / factor
        for lot in self._pending:
            if lot.ticker == ticker:
                lot.quantity = int(round(lot.quantity * factor))

        if cash_in_lieu:
            self.cash += cash_in_lieu
            self.realized_pnl += cash_in_lieu
        return self.holdings.get(ticker, 0.0) - before

    # ----------------------------------------------------------- settlement
    def process_settlements(self, current_date: date) -> int:
        """Clear T+N settlements due on/before ``current_date``.

        Both legs settle here: bought lots become sellable, and (only when
        :attr:`lock_sale_proceeds` is on) locked sale proceeds become spendable.

        Algorithm / data structure. Each leg is a flat ``list``
        partitioned in one O(P) pass into "due" and "still pending". A heap
        would give O(log P) pops but the operation here is a partition, not a
        pop-min, and P is bounded by the trades in flight over the lag window
        (single digits per account per day), so the list is both simpler and
        faster in practice.

        Returns the number of share lots settled (the cash leg is not counted,
        so the return value keeps its pre-existing meaning for every caller).
        """
        still_pending: List[PendingSettlement] = []
        settled_count = 0
        for item in self._pending:
            if item.settlement_date <= current_date:
                self.settled_holdings[item.ticker] = (
                    self.settled_holdings.get(item.ticker, 0.0) + item.quantity
                )
                settled_count += 1
            else:
                still_pending.append(item)
        self._pending = still_pending

        if self._pending_cash:
            still_pending_cash: List[PendingCash] = []
            for cash_item in self._pending_cash:
                if cash_item.settlement_date <= current_date:
                    self.cash += cash_item.amount
                else:
                    still_pending_cash.append(cash_item)
            self._pending_cash = still_pending_cash

        return settled_count

    @property
    def pending_cash(self) -> List[PendingCash]:
        """Cash due on a later date: locked sale proceeds and declared dividends."""
        return list(self._pending_cash)

    @property
    def unsettled_cash(self) -> float:
        """Total cash due on a later date (locked sale proceeds, declared
        dividends net of manufactured payments owed)."""
        return exact_sum(c.amount for c in self._pending_cash)

    # --------------------------------------------------------------- valuation
    def market_value(self, prices: Mapping[str, float]) -> float:
        """Marked value of (signed) holdings at ``prices`` — negative for shorts.

        A held ticker with no price is a MISSING mark, not a worthless asset.
        The simulation carries the last known price forward (see
        ``MarketSimulation.prices``) so this should not happen; if it does, the
        holding is skipped and reported by :meth:`unpriced_holdings` rather than
        silently valued at zero. Valuing an unpriced holding at 0 would drive
        equity to 0, which would pin drawdown at -100% and could gate the
        participant out of the run entirely.
        """
        return exact_sum(
            qty * prices[ticker]
            for ticker, qty in self.holdings.items()
            if qty and ticker in prices
        )

    def unpriced_holdings(self, prices: Mapping[str, float]) -> List[str]:
        """Held tickers with no mark in ``prices`` — an empty list is the norm."""
        return [t for t, q in self.holdings.items() if q and t not in prices]

    def home_cash_fmu(self) -> float:
        """Idle home-currency cash expressed in FMU at the last known rate.

        Zero only when there genuinely is no home cash. Without this term,
        ``equity`` omitted a real asset: a foreign seat that had repatriated
        held its entire balance in ``home_cash`` and reported equity of exactly
        0.00 FMU, recovering the moment it re-entered. That produced an
        impossible -100% drawdown on every foreign seat.
        """
        if self.home_cash <= 0:
            return 0.0
        rate = self.last_fx_rate or self.opening_fx_rate
        return self.home_cash * rate if rate else 0.0

    def equity_exchange(self, prices: Mapping[str, float]) -> float:
        """FMU value held ON the exchange: free cash + cash held for open
        orders + locked sale proceeds + collateral + holdings.

        Shares held for open sells are part of ``holdings`` and so already
        in the market value.

        Excludes idle home-currency cash. This is the quantity exposed to FX
        translation, so it — not :meth:`equity` — is what the home-currency
        accessors below must use, or ``home_cash`` would be counted twice.

        Locked proceeds (``lock_sale_proceeds``) are a receivable the account
        owns, so they are equity but not free cash, exactly like collateral.
        Left out, a sale under the lock would show as a loss of its whole
        proceeds until T+N, a fake loss that grows with N and that any
        settlement sweep would measure. ``unsettled_cash`` is exactly 0 with the
        lock off.
        """
        return (self.cash + self.held_cash + self.unsettled_cash
                + self.collateral_posted + self.market_value(prices))

    def equity(self, prices: Mapping[str, float]) -> float:
        """Total account value in FMU: on-exchange value plus idle
        home-currency cash translated at the last known rate.

        Without home cash a foreign seat that had repatriated would report
        exactly 0.00 while holding its whole balance abroad — an impossible
        -100% drawdown that would also gate the participant.
        """
        return self.equity_exchange(prices) + self.home_cash_fmu()

    def unrealized_pnl(self, prices: Mapping[str, float]) -> float:
        """Mark-to-market PnL on open positions vs cost basis (signed)."""
        total = 0.0
        for ticker, qty in self.holdings.items():
            if qty:
                total += (prices.get(ticker, 0.0) - self.cost_basis.get(ticker, 0.0)) * qty
        return total

    def total_return(self, prices: Mapping[str, float]) -> float:
        """Fractional return vs initial cash."""
        if self.initial_cash <= 0:
            return 0.0
        return self.equity(prices) / self.initial_cash - 1.0

    def is_short(self, ticker: str) -> bool:
        return self.holdings.get(ticker.upper(), 0.0) < -_EPS

    # --------------------------------------------------------------- snapshot
    @classmethod
    def from_snapshot(cls, snap: dict) -> "Account":
        """Reconstruct an Account from :meth:`snapshot` output."""
        acct = cls(
            participant_id=snap["participant_id"],
            initial_cash=snap["initial_cash"],
            cash=snap["cash"],
            holdings=dict(snap["holdings"]),
            settled_holdings=dict(snap["settled_holdings"]),
            cost_basis=dict(snap["cost_basis"]),
            # ``.get`` with a default so a snapshot without holding-period
            # history still restores, as "never aged out" rather than a crash.
            opened_on={
                t: date.fromisoformat(d)
                for t, d in (snap.get("opened_on") or {}).items()
            },
            collateral_posted=snap.get("collateral_posted", 0.0),
            realized_pnl=snap["realized_pnl"],
            cumulative_fees=snap["cumulative_fees"],
            cumulative_turnover=snap["cumulative_turnover"],
            cumulative_interest=snap.get("cumulative_interest", 0.0),
            settlement_lag_days=snap["settlement_lag_days"],
            home_currency=snap.get("home_currency"),
            home_cash=snap.get("home_cash", 0.0),
            home_capital=snap.get("home_capital", 0.0),
            opening_fx_rate=snap.get("opening_fx_rate"),
            conversion_spread=snap.get("conversion_spread", 0.0),
            realized_fx_pnl=snap.get("realized_fx_pnl", 0.0),
            repatriating=snap.get("repatriating", False),
            last_fx_rate=snap.get("last_fx_rate"),
            # ``.get`` with the default, so a snapshot without the field
            # restores as the calendar convention.
            settlement_day_count=snap.get("settlement_day_count", "calendar"),
            lock_sale_proceeds=snap.get("lock_sale_proceeds", False),
            held_cash=snap.get("held_cash", 0.0),
            held_shares=dict(snap.get("held_shares") or {}),
        )
        acct._pending = [
            PendingSettlement(date.fromisoformat(sd), ticker, qty)
            for sd, ticker, qty in snap.get("pending", [])
        ]
        # Entries are (date, amount) for sale proceeds and (date, amount, kind)
        # otherwise; a snapshot may hold only the first form.
        acct._pending_cash = [
            PendingCash(date.fromisoformat(item[0]), item[1], *item[2:3])
            for item in snap.get("pending_cash", [])
        ]
        return acct

    def snapshot(self) -> dict:
        """Serializable state snapshot (for replay / checkpointing)."""
        return {
            "participant_id": self.participant_id,
            "initial_cash": self.initial_cash,
            "cash": self.cash,
            "holdings": dict(self.holdings),
            "settled_holdings": dict(self.settled_holdings),
            "cost_basis": dict(self.cost_basis),
            "opened_on": {t: d.isoformat() for t, d in self.opened_on.items()},
            "collateral_posted": self.collateral_posted,
            "realized_pnl": self.realized_pnl,
            "cumulative_fees": self.cumulative_fees,
            "cumulative_turnover": self.cumulative_turnover,
            "cumulative_interest": self.cumulative_interest,
            "settlement_lag_days": self.settlement_lag_days,
            "home_currency": self.home_currency,
            "home_cash": self.home_cash,
            "home_capital": self.home_capital,
            "opening_fx_rate": self.opening_fx_rate,
            "conversion_spread": self.conversion_spread,
            "realized_fx_pnl": self.realized_fx_pnl,
            "repatriating": self.repatriating,
            "last_fx_rate": self.last_fx_rate,
            "settlement_day_count": self.settlement_day_count,
            "lock_sale_proceeds": self.lock_sale_proceeds,
            "held_cash": self.held_cash,
            "held_shares": dict(self.held_shares),
            "pending": [
                (p.settlement_date.isoformat(), p.ticker, p.quantity)
                for p in self._pending
            ],
            "pending_cash": [
                (c.settlement_date.isoformat(), c.amount)
                if c.kind == "sale"
                else (c.settlement_date.isoformat(), c.amount, c.kind)
                for c in self._pending_cash
            ],
        }


def build_funded_account(
    participant_id: str,
    home_capital: float,
    opening_fx_rate: float,
    *,
    home_currency: str,
    conversion_spread: float = 0.0,
    settlement_lag_days: int = 3,
) -> "Account":
    """Build a foreign participant's account funded from home currency.

    The full ``home_capital`` (home-currency units) is converted to FMU at
    ``opening_fx_rate`` (FMU per home unit), charging ``conversion_spread`` at
    the boundary. The resulting FMU cash becomes ``initial_cash`` (the FMU
    return base); ``home_capital`` is the home-currency return base.
    """
    acct = Account(
        participant_id=participant_id,
        initial_cash=0.0,
        cash=0.0,
        settlement_lag_days=settlement_lag_days,
        home_currency=home_currency,
        home_capital=home_capital,
        conversion_spread=conversion_spread,
    )
    acct.home_cash = home_capital
    acct.fund_from_home(home_capital, opening_fx_rate)
    acct.initial_cash = acct.cash
    return acct
