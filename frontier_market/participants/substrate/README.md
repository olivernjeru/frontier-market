# `participants/substrate/` — The Shared Participant Substrate

The correctness layer every behavior composes. Behaviors may size
approximately; **the substrate is what makes cash, settlement and limits
right**, so a bug here reaches all eleven archetypes at once.

| Module | Types | Owns |
| --- | --- | --- |
| `account.py` | `Account`, `PendingSettlement`, `build_funded_account` | Cash, holdings, settled vs pending lots, cost basis, fees, interest, and the whole home-currency (FX) layer |
| `portfolio.py` | `Portfolio` | Read-only views over an `Account` |
| `constraints.py` | `ConstraintSet`, `CheckResult` | Per-order limits: position, sector, tier, approval threshold, shorting |
| `lifecycle.py` | `LifecycleState`, `RiskLimits` | Per-day equity marking and risk-limit state |
| `order_intent.py` | `OrderIntent`, `OrderAction` | What a behavior returns |

## Gotchas

- **`Account.snapshot()` is the definition of a seat's serializable state**, and
  it is what the run fingerprint hashes. Adding a key is therefore a re-freeze
  of `FROZEN_DEFAULTS` even when no behavior changed — this has happened twice
  (`opened_on`, `listing_date`).
- **`ConstraintSet.check_order` rejects everything at `equity <= 0`.** A seat
  ground to zero goes permanently mute and is indistinguishable from one with
  nothing to do. The loop's bankruptcy termination does not catch it either — it
  fires only when *every* seat is below threshold. Denials are surfaced via
  `Participant.last_denials` and `MarketHealthAccumulator` precisely so this is
  visible.
- **Interest accrues on FMU `cash` only.** `home_cash` (a foreign seat's
  repatriated balance) and posted collateral do not accrue; `periods_per_year`
  is hardcoded 252 against era-specific calendars.
- **Equity must include `home_cash`.** Without it a repatriated foreign seat
  shows an exactly 0.00 equity and an impossible -100 % drawdown that gates it
  out of a run.
