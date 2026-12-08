# `participants/kits/` — Stateful Behavior Kits

A *kit* is a behavior that carries per-participant state, so unlike the
lightweight stateless behaviors in `participants/behaviors/` it is registered
as a **class factory** and instantiated per seat.

| Kit | Archetype | State it carries |
| --- | --- | --- |
| `market_maker/` | `market_maker` | Per-name fair value (single-pole low-pass) |
| `buyback_issuer/` | `issuer` | Its bound `BuybackProgram` |

## The state contract

A kit that carries run-affecting state **must** implement `snapshot_state()` /
`restore_state()`. `simulation/snapshot.py` calls them duck-typed, so a restored
run reproduces the original decisions instead of re-seeding from scratch. A kit
without them silently restores to a cold start — the numbers still look
plausible, which is what makes it dangerous. Pinned by
`participants/tests/test_behavior_state_contract.py`.

## Gotchas

- **Market making is not viable without `enable_resting_orders=True`.** Every
  fill, including a maker's, is otherwise priced as an aggressor, so a
  two-sided quoter *pays* the spread on both legs. With the flag on its quotes
  rest and earn the spread, which narrows the seat's loss without making it
  profitable on every seed; `simulation/README.md` ("Resting orders") gives the
  measured returns.
- **The maker's spread follows volatility at the default config.** Measured over
  60 days with two makers (seeds 0 to 3), none of a run's 3,360 quotes sits at
  the `max_spread_pct/2` cap, a 5 % half-spread; the median half-spread is 2.5
  to 2.8 % of the mid. On a news day the toxic widener doubles it, which would
  cross the cap for 61 to 85 % of quotes, so the kit lifts its own ceiling
  (`toxic_max_spread_mult`, to a 7.5 % half-spread). With `news=True` on the
  same runs, 334 of 340 toxic quotes widen by the full 2.0x and the other six by
  at least 1.89x. See `core/market_making/README.md`.
