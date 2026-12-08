# Buyback Issuer Kit

The `issuer` archetype's behavior: a listed company executing its own
share-buyback program under FME's own buyback framework (introduced 2021,
codified into its listing and disclosure regulations in 2023). The rule and its
dates follow the sources document (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section
6.1), which lists where FME differs. It is the participant-side half of the
buyback feature; the simulation loop does the corporate accounting (treasury and
public float) after the issuer's fills.

## Why an issuer participant (not a baked tape event)

Unlike a dividend or split, a buyback has **no ex-date reference-price jump**.
Its market effects are (i) sustained issuer *demand* and (ii) *float reduction*.
Modeling the issuer as a real `Participant` makes both empirical: its marketable
buys go through the normal matching + endogenous-impact path (so price support
emerges from real buying, not a formula), and shares genuinely move out of the
public float into treasury. This is why `BuybackProgram` in
`core/corporate_actions/buybacks.py` is **a program record, not a**
`CorporateAction` **subclass** — a buyback is not a price-adjustment event.

## Mechanics (`BuybackIssuerKit.decide`, each eligible trading day)

1. Gate on the program window and the 14-day pre-financial-statement
   blackout using `view.current_date`.
2. Size the day's purchase = `min` of:
   - the daily cap (`25%` of the 4-week ADV),
   - the remaining annual `10%` cap,
   - the remaining `10%` treasury cap,
   - fee-buffered affordable cash.
3. Post one marketable limit BUY just above the observed price, capped at the
    maximum (`10%` above the 30-day VWAP).
4. `BuybackProgram.validate_order` is the final belt-and-suspenders gate.

The kit holds a reference to its (mutable) `BuybackProgram`; the loop updates
that program's counters via `record_buyback` after fills, so the next day's
sizing sees the reduced remaining capacity. An issuer built **without** a bound
program (the zero-arg archetype default) is **inert** (emits no orders); the
real bound instance is created in `simulation.scenario.build_scenario`.

## Wiring

- Archetype `issuer` in `config/investor_types_comprehensive.yaml`
  (`trading_style: "buyback_issuer"`, single-ticker, never shorts).
- Era-gated: eligible only when `EraProfile.buybacks_permitted` (2021+) via
  `ParticipantRegistry.eligible_archetypes`.
- Registered in `participants/behaviors/registry.py` as a lazy, kwargs-accepting
  factory (`buyback_issuer`).
- Loop accounting: `MarketSimulation(buyback_programs=...)` →
  `_record_buyback_fill` (treasury / public-float; `BUYBACK_EXECUTED` event;
  hard era guard).

## Documented assumptions / limitations (v1)

- **30-day VWAP** is approximated by the trailing 30 daily closes; true intraday
  VWAP is unavailable on the daily tape. **ADV** is captured once at program
  commencement from the tape volume.
- `BuybackProgram.shares_bought_this_fy` does not reset across financial years,
  so the annual `10%` cap is effectively a program-lifetime cap; the `10%`
  treasury cap is the binding constraint in practice.
- Counterparty: in the continuous-LOB path the issuer's buy fills against the
  market (the tape), as all participant trades do — there is no named seller
  account. Float reduction (treasury) and the issuer's cash/share ledger are
  nonetheless real and wealth-consistent for the issuer.
- `build_scenario` wires one program per ticker (the earliest if the generator
  produced sequential programs for the same ticker).

## Tests

`tests/test_buyback_issuer_kit.py` (sizing/caps/blackout/window/affordability/
inert/determinism). Integration (generation, loop accounting, era guard,
determinism, persistence) lives in `simulation/tests/test_buybacks.py`.
