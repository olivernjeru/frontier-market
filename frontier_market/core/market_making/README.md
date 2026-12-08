# Market-Making Core

Framework-agnostic market-maker quoting math, shared by **both** MM
implementations so there is a single definition of the quoting brain:

- `participants/kits/market_maker/kit.py` — `MarketMakerKit`, the daily,
  multi-name participant behavior that trades in `MarketSimulation`.
- `synthetic/intraday/market_maker.py` — `SyntheticMarketMaker`, the
  per-security, intraday research / benchmark MM.

## Why it lives in `core`

`participants` already depends on `synthetic` (e.g. `registry` imports
`synthetic.fx`). Putting the shared math under `participants` and importing it
from `synthetic` would create a circular package dependency. `core` is the
lowest layer both depend on, so it is the correct home.

## Contents (`quote_core.py` — pure functions + value types)

- `update_fair_value(prev, mid, smoothing)` — single-pole low-pass fair value.
- `is_toxic(recent_signed_flow, window)` — adverse-selection heuristic
  (net flow > 80% one-sided over a full window).
- `compute_quote(...) -> QuoteResult` — inventory-skewed fair-value mid, a
  volatility-scaled half-spread (floored at one tick, capped at
  `max_spread_pct/2`, widened on toxic flow), and inventory-limit side
  suppression (`allow_bid` / `allow_ask`).
- `QuoteParams` — the shared knobs (`inventory_skew_coef`, `spread_vol_coef`,
  `max_inventory`, toxic-flow window/multiplier, `fair_value_smoothing`).

Everything is pure (no randomness, no I/O); each caller keeps its own state (the
kit per ticker on the participant's account; the synthetic MM in its `MMState`),
so the two very different state containers stay intact while the math is
identical.

## Methodology

Standard inventory-aware market making (Ho-Stoll / Avellaneda-Stoikov family,
simplified): quote symmetrically around a fair value skewed toward mean-zero
inventory, with a spread that scales with volatility and widens under one-sided
(toxic) flow. (inventory management) and (two-sided continuous
quoting) ground the behavior for the FME.

## The `toxic` widener: callers, and the cap that can absorb it

The two callers differ, by design, in what makes flow "toxic":

| caller | toxicity source |
| --- | --- |
| `synthetic.intraday.SyntheticMarketMaker` | `is_toxic(recent_signed_flow, window)` — realized one-sided order flow |
| `participants.kits.market_maker.MarketMakerKit` | `MarketView.event_severity(ticker) >= 0.25` — a public information event |

**Read this before relying on the widener.** `compute_quote` caps the
half-spread at `max_spread_pct/2` *before* applying `toxic_widen_multiplier`
and re-caps immediately after, so the widener does **nothing** on a name whose
vol-scaled half-spread has already reached the ceiling, and less than its 2.0x
on one within a factor of two of it. At the kit's defaults no quote reaches the
cap: measured over 60 days with two makers (seeds 0 to 3), none of a run's 3,360
quotes sits at it, and the median half-spread is 2.5 to 2.8 % of the mid against
a 5 % cap. Doubled, 61 to 85 % of them would cross it.

The kit therefore lifts its own ceiling under an event
(`MarketMakerKitConfig.toxic_max_spread_mult = 1.5`, a 7.5 % half-spread)
rather than letting the cap absorb the widener: `max_spread_pct` encodes the
widest quote in *normal* conditions, and an adverse-selection event is not
normal conditions. That is a kit-level setting, so `SyntheticMarketMaker` is
unaffected. Measured with `news=True` on the same runs: 334 of 340 toxic quotes
widen by the full 2.0x and the other six by at least 1.89x.

## Tests

`tests/test_quote_core.py`;
`participants/tests/test_event_risk.py::TestMarketMakerWidensOnInformation`
for the kit's event-driven path.
