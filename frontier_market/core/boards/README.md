# `core/boards/` — Board Routing

| Module | Type | What it does |
| --- | --- | --- |
| `manager.py` | `BoardManager` | One per security. Owns an order book per `BoardType`, routes an incoming order to the right board, and exposes auction control (`start_auction` / `run_auction` / `end_auction`) plus `expire_orders(as_of=...)` |

## Board routing

`BoardManager.submit_order` picks the board from the order's size and value
against the era's board-lot rules: whole lots go to `NORMAL`, sub-lot
quantities to `ODD_LOTS`, orders passing the block-trade two-path test go to
`BLOCK_TRADE`, and a caller may override with `force_board`.

## The recovery board

`Simulator.add_security(..., on_recovery_board=True)` calls
`BoardManager.add_to_recovery_board`, and from then on the security's orders
route to `RECOVERY` and its ±5 % band (`price_limits.py`), not `NORMAL` and
±10 %. Odd lots go there too, because routing checks recovery membership before
lot size; only buy-ins and orders that pass the block-trade test go elsewhere
(`BoardLotRules.get_board_for_order`). Membership is permanent: nothing removes
a security from the board or checks its tenure there, and no era rule gates it,
so a security can join the board in any era.

**One set of board-lot rules.** Each `BoardManager` routes, and records recovery
membership, through `RegulatoryEngine.board_lots`, the rules `validate_order`
reads, so asking the engine directly gives the live path's answer: for a
recovery security `RegulatoryEngine.route_order` returns `RECOVERY`, and
`validate_order(board=None)` refuses 107 against a close of 100, as
`Simulator.submit_order` does.

## Reaching the Block Trade Board

The two-path test is `(>= 3B FMU AND >= 5 % of outstanding)` or
`(< 3B FMU AND > 15 %)`. Both paths need `pct_of_shares`, which is threaded
through `Simulator.submit_order`, `BoardManager.submit_order` and
`OrderBook.submit_order`, defaulting to `0.0`: a caller that does not supply it
never reaches the board, since `is_block_trade(value, 0.0)` is False at every
size and value.

**The caller must supply it** because only the caller knows the issuer's share
count; the order book carries no securities registry.

Two rules keep the board's checks honest:

- **A routed block trade is validated by its own criteria.**
  `RegulatoryEngine.validate_order` passes `pct_of_shares` to
  `validate_order_for_board`, so the two-path test does not re-run at 0 % and
  reject the trade it just routed.
- **`force_board` does not bypass the block rules.** `validate_order` validates
  the board the order lands on (an input), not one it re-derives; otherwise a
  5-share order forced onto the Block Trade Board would pass as a valid odd lot.

The board's own **±30 % price band** applies because `check_price` receives the
landing board.

`validate_order_for_board` checks the 24.99 % cap **before** the two-path test:
`is_block_trade` returns False above the cap too, so with the checks the other
way round an over-cap order would be told it "does not meet block trade
criteria", pointing at the size thresholds rather than the cap it breached.

## Gotchas

- **The Block Trade Board's price band uses a rolling one-month VWAP.** The
  rules put block trades at ±30 % of a one-month average price.
  `PriceLimitRules.get_limits` reads `block_trade_reference_prices` for it and
  falls back to `previous_closes` while a ticker has none (its first session).
  `Simulator.end_trading_day` publishes a 21-session VWAP
  (`_accumulate_block_trade_reference`, `BLOCK_TRADE_VWAP_SESSIONS`) of the trades
  that set the average price: not odd lots, buy-ins or block trades
  (`BoardType.sets_average_price`), so a block trade does not move the band of
  the next one (measured: 100 shares at 100 on NORMAL and 50 at 104 on
  ODD_LOTS give 100.00, not 101.33).
- **An order above 24.99 % of outstanding routes to `NORMAL`, not rejected.**
  It is simply not a block trade, and no rule in the corpus forbids it on the
  Normal board; FME does not invent a prohibition the rules do not state.
- **`book_id` is set here and nowhere else.** `_create_board` stamps each book
  `"<TICKER>:<BOARD>"`, which is what makes trade — and therefore settlement
  obligation — ids unique across the venue. This is the only place that knows
  both halves. See `core/settlement/README.md`.

- **The default close reads the board the security trades on.**
  `get_main_board_price()` returns the last trade, else the mid, on the recovery
  board while the security is on it, otherwise on the normal board. It is the
  close `Simulator.end_trading_day` uses when no `reference_price_engine` is
  supplied, and the price the simulator's index reads; odd-lot prints count
  toward neither close. `get_normal_board_price()` remains for the market
  snapshot's normal-board price. See `core/DOCUMENTATION.md`, "Two closing prices".
- Board routing is **era-dependent** through `min_board_lot`: 100 shares from
  1954 until 7 August 2025, and 1 either side of that. A quantity
  that lands on `ODD_LOTS` in 2024 lands on `NORMAL` in 2026.
