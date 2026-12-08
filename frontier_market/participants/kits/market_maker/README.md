# `participants/kits/market_maker`

The `market_maker` archetype's detailed kit. Unlike the ten lightweight
behaviors (shared stateless singletons), the market maker is **stateful**, so it
is instantiated per participant (registered as a class factory;
`get_behavior("market_maker")` returns a fresh instance).

| Module | Role |
| --- | --- |
| `kit.py` (`MarketMakerKit`, `MarketMakerKitConfig`) | The running behavior: inventory-aware, **two-sided** quoting around an independent fair value, sharing its quoting brain with the intraday MM via `core/market_making`. This is what the `market_maker` archetype runs. |

## Kit behavior

The kit shares one quoting brain with `SyntheticMarketMaker` via
`core/market_making` (`compute_quote` / `update_fair_value` / `is_toxic`).

- **Two-sided from t=0, including the short side.** It always quotes a bid *and*
  an offer of the same size (the MM archetype `can_short_sell`), rather than
  offering only once it holds settled inventory. The substrate books settled
  shares first and opens a covered short for the remainder when an SLB market is
  present.
- **Inventory skew.** The quote mid shifts against the held position by up to
  `max_inventory_skew_frac` of price at the position limit. Sides are suppressed
  at the position-limit bound.
- **Independent fair value** (per-name single-pole low-pass) instead of anchoring
  to the last print; **capital-floor withdrawal**; **era self-gating** (withdraws
  when `EraProfile.has_formal_market_makers` is false — the roster already
  excludes the archetype pre-2014, this guards a directly-built MM too).
- **Adverse selection.** Under an information event (`MarketView.event_severity`
  at or above 0.25) it widens the spread and lifts the cap by
  `toxic_max_spread_mult` (Glosten and Milgrom 1985; Copeland and Galai 1983).

All knobs are in `MarketMakerKitConfig`. Spreads are vol-scaled
(`spread_vol_coef` 1.5) and capped wider than a developed market (`max_spread_pct`
default 10 %), matching frontier illiquidity. Determinism: no randomness;
per-instance state only.

The shared quoting math lives in `frontier_market/core/market_making/` (see its
README for the layering rationale).
