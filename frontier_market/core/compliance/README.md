# `core/compliance/` — the trade-time compliance checks

| Module | Types | What it does |
| --- | --- | --- |
| `hooks.py` | `PreTradeCheck`, `PostTradeCheck`, `CheckResult` | Pre-trade: an order from a sanctioned trader or a frozen account is refused, and the daily loop cancels such an account's open orders at each open. Post-trade: a fill at or above the cash-reporting threshold in force on its date is filed as a cash-transaction report, and a trader's total for the day reaching the threshold raises a daily-total flag, at most once per trader per day; each filing names its kind (`CASH_TRANSACTION_REPORT`, `DAILY_TOTAL_FLAG`) |

The daily loop runs both through `simulation/compliance.py::ComplianceMonitor`,
reached via `build_scenario(compliance=True)`, and every booked fill reaches it
(taker, maker and batch paths). It is a pass-through before the statutory AML
regime starts on 28 June 2010 and enforces from that day; the threshold steps
up on 6 October 2023, when the regulations that set the lower amount were
replaced. It re-checks both dates at the open of every trading day, so a run
that crosses either date switches on that day. The daily-total flag is FME's
own: no source adds transactions together (`docs/INSTITUTIONAL_DESIGN_SOURCES.md`,
section 8).

AML risk scoring, customer due diligence and onboarding, suspicious-transaction
casework, counterparty ring detection and record retention are not modeled.
