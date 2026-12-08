# `risk/monitors/` — Risk Monitors

Each monitor reads a `RiskContext` and emits signals; the policy layer in
`risk/` turns signals into mitigations. All are pure observers — a monitor never
mutates an account.

| Module | Type | Watches |
| --- | --- | --- |
| `base.py` | `RiskMonitor`, `RiskContext` | The protocol every monitor implements |
| `drawdown.py` | `DrawdownMonitor` | Per-seat drawdown against `max_drawdown_pct` and daily loss against `max_daily_loss_pct` |
| `concentration.py` | `ConcentrationMonitor` | Single-name and sector exposure, net-aware |
| `liquidity.py` | `LiquidityMonitor` | Position size against tradable liquidity |
| `market_wide.py` | `MarketWideMonitor` | Index-level stress and the market-halt threshold |
| `settlement.py` | `SettlementMonitor` | Counterparty / delivery risk (order-book path only) |
| `stress.py` | `StressMonitor` | Market-wide stress from the realized volatility of recent prices |

## Reachability

Opt-in via `build_scenario(risk_engine=True)` (off by default). Wiring it is
what applies `max_daily_loss_pct` and `max_drawdown_pct`, which each archetype
declares.

## The three default-off monitors, and why each is off

Only one of the three is off for a capability limit; the other two are cost and
noise choices.

| monitor | default | why |
| --- | --- | --- |
| `settlement` | off | Capability: needs each trade's buyer and seller, which only the order-book `Simulator` records |
| `liquidity` | off | Cost/noise only. It works: it flags positions larger than a day's trading |
| `stress` | off | Cost/noise only. It works, and it stays quiet on the calm default tape |

### `StressMonitor` — quiet on the default tape, and that is correct

On the default world the market volatility stays below `vol_warn` (0.030), so
the monitor emits no signal over 250 bars; with `vol_clustering=True` the tape
crosses the threshold and the monitor fires (`risk/tests/test_monitor_calibration.py`
pins both). The default tape has no volatility clustering — the package's own
calibrator measures a squared-return autocorrelation near 0.002 against a 0.10
target — so a stress monitor firing on it would be reporting something that is
not happening. The thresholds are not lowered to manufacture signals on a world
already known to be unrealistically calm.

### `LiquidityMonitor` — 1.0x daily volume

It measures a **held position** against the name's daily traded value (how many
days it would take to exit), *not* the size of a single order — that is
`build_scenario(max_participation=...)`, a different instrument on a different
quantity.

1.0x is where the metric starts to mean something: the position exceeds an
entire day's trading, so it cannot be exited in a day. Over 250 bars of the
default world it flags some positions without flooding, while a 0.10 threshold
flags ordinary holdings more than 10,000 times, and a monitor that warns on most
holdings trains its reader to ignore it (`risk/tests/test_monitor_calibration.py`).
The SOFT escalation is 5x the warn level: a week of volume to exit.

## Gotcha

`SettlementMonitor` needs the order-book `Simulator` to have bilateral
counterparties, which the **daily tape loop does not have** — from 11 September
2006 participants fill against the tape, a call-over auction has no bilateral
pairing at all, and before 1954 the dealer takes the other side of every trade.
`simulation.scenario._build_risk_engine` therefore leaves the settlement and
counterparty monitors off on the daily path: enabling them there would produce
signals about a mechanism that driver does not model.
