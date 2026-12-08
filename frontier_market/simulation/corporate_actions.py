"""
Corporate-Action Effects in the Simulation Loop
===============================================

The synthetic scheduler bakes corporate actions into the price tape at world
generation (``synthetic/corporate_actions.py``): the ex-date bar and all
later bars are rescaled. Without holder-side effects a participant holding
through an ex-date would take the price drop with no offsetting cash or
shares — a wealth leak. This module applies the matching ledger effects on
the same bar the tape was adjusted on.

Per action type:

- ``CashDividend`` — cash per share = cum-close minus adjusted close
  (== ``dividend_per_share``), credited on signed holdings (longs receive,
  shorts pay the manufactured dividend). Entitlement follows the trade date,
  so unsettled T+3 buys are included. Credited on the ex-date (record/pay
  dates are not modeled — documented simplification). Credited net of
  era-aware withholding tax when the driver passes ``dividend_wht_rate``
  (0.0 = gross; the loop supplies the era's resident / non-resident rate).
- ``StockSplit`` / ``BonusIssue`` — holdings, settled holdings, pending T+3
  lots and (inversely) cost basis rescale by the exact share ratio.
- ``RightsIssue`` — the rights are sold automatically: cash per share =
  cum-close minus TERP (the theoretical value of the rights attached to one
  existing share). Taking up the rights is not modeled.
- Anything else (e.g. buybacks) — no holder-side effect.

Skip rules mirror ``apply_to_daily_prices`` exactly (no prior bar, factor
non-positive or ~1.0), so ledger effects fire if and only if the tape was
actually adjusted — applying one without the other would leak in reverse.

Everything here is a pure function of (tape, actions, account state):
ex-indices are precomputed from the tape, so snapshot/restore and
deterministic replay hold with no extra state.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

from ..core.corporate_actions import CorporateAction
from ..participants.substrate.account import Account
from .tape import PriceTape


def actions_by_step(
    tape: PriceTape, actions: Sequence[CorporateAction]
) -> Dict[int, List[CorporateAction]]:
    """Map tape index -> actions effective on that bar.

    An action is effective on the first bar with ``date >= ex_date`` — the
    same bar ``apply_to_daily_prices`` adjusted. Actions falling before the
    second bar or after the tape are dropped (as the tape adjuster does).
    """
    out: Dict[int, List[CorporateAction]] = {}
    for action in actions:
        idx = next(
            (i for i, d in enumerate(tape.dates) if d >= action.ex_date), None
        )
        if idx is None or idx == 0:
            continue
        out.setdefault(idx, []).append(action)
    for idx in out:
        out[idx].sort(key=lambda a: (a.ticker, a.action_type.name))
    return out


def apply_corporate_action(
    account: Account,
    action: CorporateAction,
    prev_close: float,
    *,
    dividend_wht_rate: float = 0.0,
) -> Optional[Dict[str, Any]]:
    """Apply one action's holder-side effects to ``account``.

    ``prev_close`` is the cum-price (the close of the bar before the
    ex-bar). Returns an event payload describing what was booked, or None
    when the action had no effect on this account (no position, or the
    tape adjuster would have skipped it too).

    ``dividend_wht_rate`` (era-aware withholding tax, default 0.0 = gross)
    nets cash *dividends* only — rights-sale proceeds are not dividends and
    are never withheld. Longs receive the net dividend; shorts pay the net
    manufactured dividend (consistent with manufactured-dividend rules).
    """
    if prev_close <= 0:
        return None
    adjusted = action.adjusted_reference_price(prev_close)
    if adjusted <= 0:
        return None
    factor = adjusted / prev_close
    if math.isclose(factor, 1.0):
        return None

    # Dispatch on the action-type name (a string), not isinstance: a defensive
    # boundary, so a CorporateAction handed in from a different import path
    # (e.g. a caller that imported the package a second way) is still handled
    # correctly, where isinstance would silently fail across two class trees.
    # The enum name is identical regardless of import path.
    ticker = action.ticker
    name = action.action_type.name
    if name in ("CASH_DIVIDEND", "RIGHTS_ISSUE"):
        cash_per_share = prev_close - adjusted
        # Cash dividends are credited net of withholding tax (era-aware).
        # Rights-sale proceeds are not dividends, so no WHT applies.
        withheld = dividend_wht_rate > 0.0 and name == "CASH_DIVIDEND"
        if withheld:
            cash_per_share *= (1.0 - dividend_wht_rate)
        # A dividend is paid on its payment date; sold-rights cash at once.
        pay_date = (
            getattr(action, "payment_date", None) if name == "CASH_DIVIDEND" else None
        )
        amount = account.apply_cash_distribution(ticker, cash_per_share, pay_date)
        if amount == 0.0:
            return None
        payload = {
            "ticker": ticker,
            "action": name,
            "ex_date": action.ex_date.isoformat(),
            "cash_per_share": cash_per_share,
            "amount": amount,
        }
        if pay_date is not None:
            payload["payment_date"] = pay_date.isoformat()
        if withheld:
            payload["wht_rate"] = dividend_wht_rate
        return payload
    if name in ("STOCK_SPLIT", "BONUS_ISSUE"):
        if name == "STOCK_SPLIT":
            num, den = action.ratio_new, action.ratio_old
        else:
            num, den = (
                action.per_existing + action.bonus_shares,
                action.per_existing,
            )
        if abs(account.holdings.get(ticker.upper(), 0.0)) == 0.0:
            return None
        # ``prev_close`` is the cum-price, which is exactly the reference a
        # registrar values a fractional entitlement at. Passing it means the
        # residue is paid out as cash in lieu instead of being left on the book
        # as an unsellable fraction. See Account.apply_share_ratio.
        delta = account.apply_share_ratio(ticker, num, den, prev_close)
        return {
            "ticker": ticker,
            "action": name,
            "ex_date": action.ex_date.isoformat(),
            "share_ratio": f"{num}:{den}",
            "share_delta": delta,
        }
    return None


__all__ = ["actions_by_step", "apply_corporate_action"]
