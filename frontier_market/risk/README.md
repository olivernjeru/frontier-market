# `frontier_market.risk`

A **driver-agnostic** market-risk engine that both simulation drivers call:
the tape-driven `simulation.MarketSimulation` and the order-book
`core.Simulator` (settlement and counterparty risk only; see below).

It is **opt-in**: with no engine attached, both drivers run bit-identically.

## Pipeline: identify -> decide -> mitigate

```text
monitors/ (IDENTIFY)            policy + control (DECIDE)        actions (MITIGATE)
  drawdown      -> RiskSignal ┐  RiskMode: AUTONOMOUS|SUPERVISED  freeze participant
  concentration -> RiskSignal ┼-> |OFF                            UNfreeze on recovery
  market_wide   -> RiskSignal ┤  EnforcementPolicy: ENFORCE       reject order
  liquidity     -> RiskSignal ┤  | OBSERVE (per participant)      market halt
  stress        -> RiskSignal ┘  DecisionChannel (supervised)
```

## Modes

- `AUTONOMOUS` (default) — auto-mitigate per policy; deterministic; snapshot /
  replay / counterfactual safe.
- `SUPERVISED` — route each discretionary mitigation to a `DecisionChannel`
  (`CallbackChannel` deterministic script / `TerminalChannel` human /
  `AgentChannel` external agent). Live channels are recorded
  (`RISK_DECISION_RECORDED` + `engine.decision_log`) and replay through a
  `RecordedChannel`; `counterfactual()` and `run_counterfactual_backtest()` refuse
  a live (non-deterministic) engine (`is_replay_safe()`) in the same guard that
  refuses `endogenous_impact`.
- `OFF` — engine is a no-op.

## Enforcement (per participant)

- `ENFORCE` — the participant gets autonomous mitigation (freeze / unfreeze on
  recovery / reject).
- `OBSERVE` — the participant gets the risk *signal* only, never a forced action
  beyond the hard per-intent `ConstraintSet` regulatory gate.

## Usage

```python
from frontier_market.risk import RiskEngine, RiskConfig, RiskMode
from frontier_market.simulation.loop import MarketSimulation

engine = RiskEngine(RiskConfig(mode=RiskMode.AUTONOMOUS))
sim = MarketSimulation(tape, roster, seed=7, risk_engine=engine)   # opt-in
sim.run()
```

## Layout

```text
risk/
  engine.py     RiskEngine: orchestrates monitors -> policy -> mitigations (driver-agnostic)
  config.py     RiskConfig, RiskMode, EnforcementPolicy
  signals.py    RiskSignal, Severity            actions.py   Decision, Mitigation, AppliedMitigation
  policy.py     RiskPolicy (signals -> mitigations)
  control.py    DecisionChannel: Autonomous / Callback / Terminal / Agent / Recorded
  state.py      RiskState (frozen ids, breach counts, index markers; snapshot-safe)
  report.py     RiskReport + EventLog emission
  monitors/     base, drawdown, concentration, market_wide, liquidity, stress, settlement
```

## Settlement / counterparty risk (order-book path)

`monitors/settlement.py::SettlementMonitor` wraps
`frontier_market.infrastructure.settlement_risk.SettlementRiskModel`. It is wired into the
core order-book `Simulator` (the only driver that records both sides of a trade —
`Trade.buyer_trader_id`/`seller_trader_id`), via `RiskEngine.on_trade`
(observational counterparty signals), `RiskEngine.decide_delivery` (seeded
probabilistic delivery on the due date, T+N; a failed delivery goes to the buy-in), and
`RiskEngine.assess_settlement` (records outcomes + emits failure signals). Enable
with `RiskConfig.enable_settlement` (+ `settlement_seed` / `settlement_stress_multiplier`).
The daily loop records no buyer and seller for a trade, so it does not use this monitor.

## Reuse (not reinvented)

`LifecycleState.check_risk` (drawdown), `simulation.metrics.FinancialMetrics`
(VaR/CVaR/maxDD), and the simulation `EventLog`.

## Notes

- **Concentration** reads `Account` as the source of truth; a separate position
  ledger would diverge across drivers.
  It is **net-aware for hedged books**: when a participant's archetype carries
  `ConstraintSet.market_neutral` (the `long_short_fund` hedger), sector/portfolio
  exposure is summed signed so offsetting long/short legs cancel and a balanced
  book is not mis-flagged; every other participant keeps the gross measure. The
  pre-trade sector and tier limits (`ConstraintSet.check_order`) measure these
  books net and every other book gross in the same way. (Concentration tops out
  at SOFT and never freezes under the default policy, so this is about correct
  visibility of hedged exposure.)
- Settlement risk is **observational at trade time** (the trade is already
  matched) — the real mitigation is the FME buy-in mechanism it triggers.

## Reachability and vocabulary

`build_scenario(risk_engine=True)` wires this package into the daily loop; it is
**off by default**. Wiring it is also what applies `max_daily_loss_pct` and
`max_drawdown_pct`, through `DrawdownMonitor` -> `Participant.risk_check`.

Every verdict and mitigation in the vocabulary has a producer and a consumer:

- **No downsize verdict.** It is unreachable by construction: `vet_intent` runs
  after the hard `ConstraintSet` gate on the same `max_position_pct`, and
  `submit_order` gates on that same check without consulting the risk engine.
  In practice `approval_capped` / `liquidity_capped` size orders well inside the
  limit first.
- **No ticker-scoped mitigation** (forced liquidation, ticker halt, quote
  widening, margin calls). Every HARD signal is scoped to a participant or the
  whole market, none to a ticker, and the daily loop has neither a margin
  system nor a quoting hook.
- **A freeze lifts on recovery.** `RiskPolicy.propose_recovery` proposes
  `UNFREEZE_PARTICIPANT` when the participant produces no HARD
  participant-scoped signal, but only when `enable_drawdown` is on: with no
  participant monitor running, "no signal" means "not evaluated", not
  "recovered", and every frozen seat would be released on the next bar.

`market_index_halt_pct` sets the market-wide halt threshold, and a market halt
stops a `step()`-driven run as well as `run()`.
