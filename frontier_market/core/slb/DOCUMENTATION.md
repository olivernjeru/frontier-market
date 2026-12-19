# `core/slb` — securities lending & covered short selling

Implements covered short selling and the securities-borrowing market that makes
it possible. Methodology: FME's covered short-selling rules, which follow the regulations and
the depository's lending framework cited in the sources document
(`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 4) — short sales must
be pre-borrowed, declared, disclosed above 5 %
of issued shares per holder, and capped at 10 % of the shares in issue for each
participant and security (regulation 16(3) counts a participant with its related
persons; FME has none, so each participant stands alone), with the
regulator able to suspend a name or the whole market (the model suspends a name:
`SLBMarket.suspend_ticker`).

| Module | What it owns |
| --- | --- |
| `core.py` | `SLBRequest` / `SLBTransaction` types, `MIN_SLB_QUANTITY` (100), `MAX_LOAN_DAYS`, `DEFAULT_SLB_DATE` |
| `matching.py` | `SLBMatchingEngine` — two-sided borrow/lend matching by rate |
| `short_selling.py` | `ShortSellingManager` — the regulatory rules (5 % disclosure, the 10 % position cap per participant, suspensions) |
| `collateral.py` | `CollateralManager` — the 110 % requirement and the margin-call penalty (the collateral itself is on the `Account`) |
| `fees.py` | `SLBFeeCalculator` — borrow-fee accrual |
| `market.py` | `SLBMarket` — the service the simulation talks to; orchestrates the four above |

## Wiring

`build_scenario(slb_market=True)` — **off by default**.

`SLBMarket.for_world(world)` takes eligible tickers from the SYN-20 index and
issued shares from the securities registry. Both matter: with no issuance data
`validate_short_sale` refuses **every** short, so a market wired without it
looks present and behaves absent.

Measured over 250 days with `long_short_fund` seated (seed 5, 30 names, 2022):

| | `can_short` | short positions | SLB transactions |
| --- | --- | --- | --- |
| off (default) | False | 0 | 0 |
| on | True | 25 | 197 |

Without a lending market, `Participant.can_short` is `False`, so
`long_short_fund`, a market-neutral long/short archetype, runs long-only: a sell
beyond its free settled shares is refused at entry by `check_order`, and the
refusal is counted in the run's health report.

## Gotchas

**Ids come from counters.** Loans are `SLB-00000001`, `SLB-00000002`, ... in
the order they match, and requests `LEND-`, `BORROW-` and `RETURN-` share one
counter per market, so the same seed gives the same ids in every process
(`test_two_runs_with_one_seed_issue_the_same_lending_ids`). `seed_lenders` walks
the tickers sorted, because a set's order varies with `PYTHONHASHSEED` and each
request takes the next id. A snapshot carries both counters with the requests
and loans they issued, and a restore sets them back together, so one run never
issues an id twice; a duplicate loan id raises.

**The matching engine has no clock of its own.** `SLBMatchingEngine.current_date`
must be injected by the driver; `SLBMarket.seed_lenders(prices, sim_date)` and
`accrue_daily(..., sim_date)` do it, and the loop passes the bar's date. The
fallback is `DEFAULT_SLB_DATE` (2022-08-12), a fixed constant — **never**
`today()`, which would stamp a historical run's loans with the real-world date
and give the same seed different loan dates on different days. A loan stamped
with the fallback inside a 1990s run is still wrong, so pass the date.

**`MIN_SLB_QUANTITY` constrains requests, not returns.** Rounding a cover up to
the minimum would put 100 shares back in the lendable pool for a 1-share cover,
conjuring 99 from nothing, so `on_cover` drops sub-minimum returns; the
borrower's position closes regardless and `seed_lenders` restores the pool to
target next bar. If you add another return path, do not round it up.

**"No issuance data" is not "no breach".** `check_disclosure_threshold` returns
`False` and `get_aggregate_short_pct` returns `0.0` for a ticker whose issued
shares are unknown — both indistinguishable from a genuine pass or a genuine
zero. They now increment `ShortSellingManager.unknown_issuance_checks`; a
non-zero counter means some of those answers were vacuous. Use
`aggregate_short_pct_or_none` when you can handle `None`. These are reporting
predicates only — `validate_short_sale` independently refuses a short without
issuance data, so nothing trades on a vacuous check.

**Collateral lives on the `Account`.** `CollateralManager` only computes the 110 %
requirement and the margin-call penalty, and the matching engine matches rates
only. `SLBMarket` locks the collateral from the participant's own cash when a
short opens and marks it to market daily (`accrue_daily`), so equity stays
deterministic and there is no second collateral ledger to diverge. Collateral is
cash; haircuts on other collateral, margin-call deadlines and wind-up are not
modeled.

**Not modeled:** loan recalls, early returns, buy-ins and loan penalties. A loan
lasts until the short is covered.

**Two checks run before anything is borrowed.** `SLBMarket.locate` answers, when
a short sale is placed, whether the lending market's rules and the day's supply
allow it (`Participant._borrow_refusal` calls it). `SLBMarket.can_open_short`
runs every condition `open_short` checks (the rules, supply, collateral, and no
long position left in the name), without borrowing or booking; `Participant.on_fill`
calls it before booking either part of a sell, and `open_short` calls it before
it borrows, so a refused short leaves no loan behind.

**Eligibility is era- and index-gated.** Shorting is refused before
`SHORT_SELLING_EFFECTIVE_DATE` (29 December 2017) and for non-Index-20 names. Both are
relaxed by the `enforce_rules=False` research toggle, which also switches
`_borrowable_tickers` from the Index-20 set to every ticker with issuance data.
