"""
Pending-Order Ledger
====================

Order lifecycle for the tape-driven loop: resting limit orders that can be
tracked, amended, and canceled before they fill. Without it the loop fills
every intent instantly; the full order book lives on the ``core.simulator``
path.

``core.orderbook`` is not wired into the daily loop:
at daily cadence the book would be empty or one-sided (background behaviors
emit roughly-at-tape-price intents once per day), and participant orders
moving shared execution prices would destroy the counterfactual
background-isolation guarantee. Instead, non-marketable limits rest here and
fill when the tape's daily range crosses the limit:

- resting BUY fills when ``day_low <= limit``; resting SELL fills when
  ``day_high >= limit`` (close-only fallback when the tape carries no
  high/low series);
- the execution price is the limit price, unless the session opened beyond
  it, in which case it is the open — an order cannot execute at a price the
  market never printed. That pricing lives in the loop
  (``loop._resting_fill_price``), not here: this ledger decides whether an
  order filled, the loop decides at what (see that function for why filling
  at the limit through a gap would penalize the resting side);
- no half-spread or impact is applied to resting fills (those frictions
  model marketable, aggressing flow; a resting order is the passive side).

Nothing rests without a limit-price policy. Every directional behavior quotes
at the tape price, which is marketable by construction, so this ledger stays
empty on a directional roster. Only the liquidity provider
(``market_maker``) quotes away from the mid.
``MarketSimulation(passive_limit_bps=...)`` is what makes the directional
roster rest; see ``participants/README.md``, "Order shaping".

Holds at entry. When the loop rests an order it puts what the order would
spend on hold in the participant's ``Account``: a buy holds its limit value
plus its fee as a maker, a sell holds the free settled shares it delivers
(``Account.hold``). The amounts are recorded on the order
(:attr:`PendingOrder.held_cash`, :attr:`PendingOrder.held_shares`) and
released when it fills, is canceled or expires. An order the account cannot
cover is rejected when it is placed, and so is a short the lending market
cannot lend (``Participant._borrow_refusal``, ``SLBMarket.locate``). A fill
books in full or not at all (``Participant.on_fill``); a refused fill cancels
the order with the reason ``refused_at_fill`` and its ``cause``. Free cash
can go negative through costs that are not orders (borrow fees, margin-call
penalties, manufactured dividends), so a released hold may no longer cover
its fill; a fee can change between entry and fill, or exceed a small sale's
proceeds; and the short part of a sell holds no collateral until it opens at
fill, when the seat must also hold nothing long in the name.

Constraint scope: archetype position, sector and tier limits are checked
jointly with the participant's open orders (``ConstraintSet.check_order``,
``open_intents``) in ``Participant.act``, ``MarketSimulation.submit_order``
and ``MarketSimulation.amend_order``. The checks value positions at the
prices of the bar on which the order is placed. ``ledger.submit`` itself has
no archetype context and checks nothing; an order placed there holds nothing,
so only the fill-time check applies to it.

By default an open order stands through its security's corporate action, as
the trading rules FME follows have it (they neither adjust nor cancel open
orders at an ex-date): after a split it keeps its quantity and limit, and its
held shares stay held (``Account.apply_share_ratio``); an order placed before
a dividend can fill after the price falls by it. ``ex_date_order_policy=
"cancel"`` instead cancels a security's open orders before its ex-date
session (reason ``corporate_action``), releasing their holds.

Determinism: order ids are ``{participant_id}:{submit_index}:{seq}`` with a
monotone sequence, and matching/expiry walk orders in sorted-id order, so
the ledger is a pure function of (roster order, tape, behavior decisions)
and snapshot/restore-safe.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Tuple

from ..core.orderbook.order import OrderStatus, OrderType
from ..participants.substrate.order_intent import OrderIntent


@dataclass
class PendingOrder:
    """A resting limit order awaiting a tape crossing."""

    order_id: str
    participant_id: str
    intent: OrderIntent
    submitted_index: int
    expiry_index: Optional[int]      # last tape index it may match on; None = GTC
    status: OrderStatus = OrderStatus.PENDING
    #: Cash and settled shares this order holds in its participant's account
    #: (``Account.hold``); zero for an order that holds nothing.
    held_cash: float = 0.0
    held_shares: float = 0.0


class PendingOrderLedger:
    """Resting orders for the tape-driven loop (see module docstring)."""

    def __init__(self) -> None:
        self._orders: Dict[str, PendingOrder] = {}
        self._seq: int = 0

    # -------------------------------------------------------------- submit
    def submit(
        self,
        participant_id: str,
        intent: OrderIntent,
        submit_index: int,
        tif_days: Optional[int],
    ) -> PendingOrder:
        """Rest a non-marketable limit intent. ``tif_days`` bounds validity
        (the order may match on indices ``submit_index + 1 ..
        submit_index + tif_days``); ``None`` is good-till-canceled."""
        if intent.order_type == OrderType.MARKET or intent.price is None:
            raise ValueError("only limit intents with a price can rest")
        if tif_days is not None and tif_days < 1:
            raise ValueError(f"tif_days must be >= 1, got {tif_days}")
        self._seq += 1
        order = PendingOrder(
            order_id=f"{participant_id}:{submit_index}:{self._seq}",
            participant_id=participant_id,
            intent=intent,
            submitted_index=submit_index,
            expiry_index=(
                submit_index + tif_days if tif_days is not None else None
            ),
        )
        self._orders[order.order_id] = order
        return order

    # ------------------------------------------------------------- manage
    def get(self, order_id: str) -> Optional[PendingOrder]:
        return self._orders.get(order_id)

    def cancel(self, participant_id: str, order_id: str) -> bool:
        """Cancel an open order. False when unknown, completed, or not
        owned by ``participant_id``."""
        order = self._orders.get(order_id)
        if (
            order is None
            or order.status != OrderStatus.PENDING
            or order.participant_id != participant_id
        ):
            return False
        order.status = OrderStatus.CANCELED
        return True

    def amend(
        self,
        participant_id: str,
        order_id: str,
        new_price: Optional[float] = None,
        new_quantity: Optional[int] = None,
    ) -> bool:
        """Re-price / re-size an open order in place. The order keeps its id
        and submission index — there is no queue priority to lose in this
        single-resting-side model (unlike ``core.orderbook.amend_order``)."""
        order = self._orders.get(order_id)
        if (
            order is None
            or order.status != OrderStatus.PENDING
            or order.participant_id != participant_id
        ):
            return False
        if new_price is None and new_quantity is None:
            return False
        if new_price is not None and new_price <= 0:
            return False
        if new_quantity is not None and new_quantity <= 0:
            return False
        order.intent = OrderIntent(
            ticker=order.intent.ticker,
            side=order.intent.side,
            quantity=new_quantity if new_quantity is not None else order.intent.quantity,
            price=new_price if new_price is not None else order.intent.price,
            order_type=order.intent.order_type,
        )
        return True

    def open_orders(
        self, participant_id: Optional[str] = None,
    ) -> List[PendingOrder]:
        """PENDING orders (one participant's, or all), in sorted-id order."""
        return sorted(
            (
                o for o in self._orders.values()
                if o.status == OrderStatus.PENDING
                and (participant_id is None or o.participant_id == participant_id)
            ),
            key=lambda o: o.order_id,
        )

    # ------------------------------------------------------------ matching
    def expire_and_match(
        self,
        index: int,
        closes: Mapping[str, float],
        highs: Mapping[str, float],
        lows: Mapping[str, float],
    ) -> Tuple[List[PendingOrder], List[PendingOrder]]:
        """One day's pass over resting orders: expire stale ones, then mark
        limit crossings as FILLED. Returns ``(filled, expired)`` in
        deterministic sorted-id order. The caller releases each order's holds,
        books the fills (at the limit, or at the open when the session gapped
        through it) and reverts a fill the account refuses to CANCELED."""
        filled: List[PendingOrder] = []
        expired: List[PendingOrder] = []
        for order in self.open_orders():
            if order.expiry_index is not None and index > order.expiry_index:
                order.status = OrderStatus.EXPIRED
                expired.append(order)
                continue
            if index <= order.submitted_index:
                continue  # earliest match is the bar after submission
            t = order.intent.ticker
            limit = order.intent.price
            close = closes.get(t)
            if close is None or limit is None:
                continue
            if order.intent.is_buy:
                crossed = lows.get(t, close) <= limit
            else:
                crossed = highs.get(t, close) >= limit
            if crossed:
                order.status = OrderStatus.FILLED
                filled.append(order)
        self._prune_terminal()
        return filled, expired

    #: Terminal statuses. An order in one of these can never change again, so
    #: retaining it only grows memory.
    _TERMINAL = (OrderStatus.EXPIRED, OrderStatus.CANCELED, OrderStatus.FILLED)

    def _prune_terminal(self) -> None:
        """Drop orders that can never change again.

        The ledger never pruned: 25 orders submitted, 25 retained -- 23
        EXPIRED, 2 PENDING -- and on a long run with resting orders enabled it
        grows without bound, one entry per order ever submitted, for the entire
        horizon. Every reader already filters to ``PENDING`` (``open_orders``,
        ``cancel``, ``amend``, ``expire_and_match``), so a terminal order is
        pure ballast.

        Pruning happens after the caller's lists are built, and those lists
        hold references to the very objects being dropped, so the caller still
        books its fills and expiries normally -- dropping the dict entry does
        not invalidate the returned objects. That ordering is the whole
        subtlety here: prune first and the caller would get an empty result.

        Not an event-log substitute: if you need the history of
        every order, read the event log, which is the thing designed to be
        replayable. A live ledger's job is the live book.
        """
        if not self._orders:
            return
        self._orders = {
            oid: o for oid, o in self._orders.items() if o.status not in self._TERMINAL
        }

    # ------------------------------------------------------------ snapshot
    def snapshot(self) -> dict:
        """The ledger as plain data, its orders in the ledger's own order (the
        order they were placed in), so a restore rebuilds it as it was."""
        return {
            "seq": self._seq,
            "orders": [
                {
                    "order_id": o.order_id,
                    "participant_id": o.participant_id,
                    "ticker": o.intent.ticker,
                    "side": o.intent.side.name,
                    "quantity": o.intent.quantity,
                    "price": o.intent.price,
                    "order_type": o.intent.order_type.name,
                    "submitted_index": o.submitted_index,
                    "expiry_index": o.expiry_index,
                    "status": o.status.name,
                    "held_cash": o.held_cash,
                    "held_shares": o.held_shares,
                }
                for o in self._orders.values()
            ],
        }

    def restore(self, snap: dict) -> None:
        from ..core.orderbook.order import OrderSide

        self._seq = int(snap.get("seq", 0))
        self._orders = {}
        for row in snap.get("orders", []):
            order = PendingOrder(
                order_id=row["order_id"],
                participant_id=row["participant_id"],
                intent=OrderIntent(
                    ticker=row["ticker"],
                    side=OrderSide[row["side"]],
                    quantity=int(row["quantity"]),
                    price=row["price"],
                    order_type=OrderType[row.get("order_type", "LIMIT")],
                ),
                submitted_index=int(row["submitted_index"]),
                expiry_index=row["expiry_index"],
                status=OrderStatus[row["status"]],
                held_cash=row.get("held_cash", 0.0),
                held_shares=row.get("held_shares", 0.0),
            )
            self._orders[order.order_id] = order


__all__ = ["PendingOrder", "PendingOrderLedger"]
