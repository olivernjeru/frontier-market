# `core/corporate_actions/` — Corporate Action Types

Value types for the five action kinds, each knowing how to adjust a cum-price.

| Module | Types | Price effect |
| --- | --- | --- |
| `base.py` | `CorporateActionType`, `CorporateAction` (ABC) | Declares `adjusted_reference_price(cum_price)` |
| `dividends.py` | `CashDividend` | Ex-date drop by the dividend per share; paid on `payment_date`; the price indices adjust only for a `special` dividend |
| `splits.py` | `StockSplit`, `BonusIssue` | Ratio rescale of price and holdings; `apply_to_indices` adjusts the indices |
| `rights.py` | `RightsIssue` | Theoretical ex-rights price, (N·P + M·S) / (N + M) for M new per N held at S; `apply_to_indices` adjusts the indices |
| `buybacks.py` | `BuybackProgram` | **No ex-date jump** — see below |

## The one contract that matters

`adjusted_reference_price(cum_price)` is the single definition of an action's
price effect. `synthetic/corporate_actions.py` applies it when generating the
tape and `simulation/corporate_actions.py` applies the matching holder effect on
the same bar, so a participant holding through an ex-date does not leak the drop.

## Gotchas

- **Dispatch holder effects by enum name, never `isinstance`.** The package is
  reachable through two import trees, so an `isinstance` check fails for one of
  them without an error.
- **Buybacks are not baked into the tape.** Unlike dividends and splits, a
  buyback has no ex-date adjustment: the price effect is meant to emerge from
  the issuer's demand through the endogenous-impact overlay, so a buyback moves
  the price only with `build_scenario(endogenous_impact=True)`; otherwise it is
  treasury and float accounting only.
- **The generator is sparse.** Measured across 36 (start_date x horizon x seed)
  configurations, only 6 produced a program at all and **none below 600
  bars**. A short run with `buybacks=True` is not evidence that buybacks work;
  see `test_the_buyback_matrix_entry_actually_buys_back`.
