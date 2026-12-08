# `core/indices/` — Market Index Engine

Computes the FME index suite from a live price/share vector and keeps its
membership current.

| Module | Type | What it does |
| --- | --- | --- |
| `engine.py` | `IndexEngine` | Owns the four indices, `initialize(prices, shares)`, per-bar `update()`, the INDEX-20 circuit-breaker check (which halts the market through its `regulatory_engine` link when one is set), and the membership setters `set_constituents` / `set_all_share` |
| `index20.py` | `Index20` | 20 members, equal-weighted geometric mean of price relatives; carries the 5 %-drop breaker |
| `index25.py` | `Index25` | 25 members, free-float market-cap weighted, 10 % cap per member |
| `index10.py` | `Index10` | 10 members, float-adjusted market-cap weighted |
| `all_share.py` | `AllShareIndex` | Every listed security, market-cap weighted |
| `maintenance.py` | `IndexMaintenance` | Reviews, replacements, listings, delistings and capital changes (below) |

## How it is reached

Opt-in via `build_scenario(compute_indices=True)`, which builds the engine in
`simulation.scenario._build_index_engine` and configures the constituents from
the **simulated** universe (the SYN-20/25/10 baskets the world already chose) —
not the engine's fixed reference defaults. The all-share index starts with the
securities listed at the first session. The engine carries an
`IndexMaintenance`, which the loop calls before each session and after each
close. `index_halt_on_breaker=True` additionally lets a fired INDEX-20 breaker
halt the run.

### On the order-book path

`Simulator.attach_index_engine(engine)`, or `build_exchange_session(index_engine=engine)`,
links an engine to the order-book simulator and its regulatory engine. Off unless
attached. Then:

- every clock step (`Simulator.set_time`) updates the indices from each member's
  NORMAL-board price (last trade, else mid), or its reference price when the
  board has neither;
- the session's first fall of INDEX-20 by more than 5 % halts the market for 30
  minutes, the rule's maximum (Rule 9.4.1(ii); `check_circuit_breaker` calls
  `RegulatoryEngine.trigger_market_halt(30)`), and `validate_order` refuses
  orders while it lasts. The fall is measured from the previous close until
  continuous trading starts (the first continuous step, which prices the opening
  auction's prints, included), and from the session's opening value after it
  (`Index20.opening_index`, recorded at that first step). A later fall the same
  session does not halt again;
- `end_trading_day` rolls every index forward on the closing reference prices,
  so the next session measures from that close and can halt again.

The engine decides the halt; `PriceLimitRules` only holds it.

Measured (30 securities, seeds 0-3, two makers and six takers, in a 2024
session): with an engine whose previous close matches the session's prices,
nothing halts and the sessions match those without an engine. With the session's prices
8 % below the index's previous close (a gap down), every session halts at its
first clock step (08:45), the first trade comes at 09:15 instead of 09:00,
trades fall 3.7-4.9 % (1051 to 1012, 1120 to 1078, 1017 to 967, 1016 to 971),
and the closing prices do not change. Pinned by `core/tests/test_index_halt_wiring.py`.

The offline index series of a synthetic world (`world.index_series`, built by
`synthetic.indices.build_all_reconstituted_series` for a dynamic universe) runs
the same engine and the same maintenance over the world's bars.

## Maintenance

`IndexMaintenance` follows the published ground rules of the exchange FME's
rulebook is based on (sources below). Each change keeps the index level continuous:
INDEX-20 carries each member's previous price, so a new member's first price
relative starts from its previous close; a weighted index resets its divisor so
that its value at the reference prices does not change (the divisor method:
new divisor = market value at the reference prices / current index value).

Before each session (`before_day`), in this order:

1. **Capital changes going ex.** Stock splits, bonus issues and rights issues
   are adjusted on their ex-date through each action's `apply_to_indices`:
   INDEX-20 scales the member's previous price; a weighted index updates the
   shares and its divisor. A special dividend is adjusted as the price minus
   the dividend, with shares unchanged. Ordinary cash dividends are not
   adjusted: these are price indices, so the ex-dividend fall shows in the
   index.
2. **Delisted members.** A member delisted on or before the session's date
   leaves every index that holds it. INDEX-20, INDEX-25 and INDEX-10 replace it
   with the reserve-list name of largest market capitalization at the
   reference prices; the all-share index simply drops it.
3. **Review**, due at the first session on or after 1 January and 1 July.
   - INDEX-20 and INDEX-25 rank the eligible names by full market
     capitalization and take the top 20 or 25. Eligible: listed, quoted for at
     least 365 days (`MIN_QUOTED_DAYS`), at least 20 % of shares quoted
     (`MIN_FREE_FLOAT`). A member that falls to 21st (26th) or below leaves.
   - INDEX-10 ranks listed names by a weighted mix of activity since the last
     review: float-adjusted market capitalization 40 %, turnover 30 %, shares
     traded 20 %, deals 10 % (`MIX_WEIGHTS`), each as the name's share of the
     total over the eligible names. It takes the top 10.
   - Each index keeps the next five names as its reserve list
     (`RESERVE_SIZE`).

After each close (`after_day`): the session's shares traded, turnover and deals
are added to the review window, and a security that listed that day joins the
all-share index at its first closing price, so it counts from the next session.

Every membership change is appended to `IndexMaintenance.changes` (date, index,
removed, added, reason); in a run it is `sim.index_engine.maintenance.changes`.

### Assumptions and limits

- The rules state that reviews are six-monthly, not on which date they take
  effect; FME uses the first session on or after 1 January and 1 July.
- The ground rules for the 20- and 25-name indices weight four activity
  measures as a liquidity test but give no pass mark, so FME applies only the
  stated eligibility tests and ranks by market capitalization. Their minimum
  market capitalization is set in the real market's currency and is not applied.
- Synthetic securities carry no free float (it is 1.0), so the 20 % test never
  excludes a name.
- Deals are the run's own booked fills (`MarketSimulation._count_deal`), so the
  traders in a run influence INDEX-10's membership. The offline series has no
  trades and ranks INDEX-10 on the other three measures, in the same
  proportions.
- When the reserve list is exhausted, the best-ranked eligible non-member
  replaces a delisted member. With fewer eligible names than an index's size,
  the index holds every eligible name: a 25-name world generated in the
  regional era keeps 24 members in INDEX-25 after its regional name delists on
  1 January 1975 (`build_scenario(seed=s, n_days=250, n_securities=25,
  compute_indices=True, start_date=date(1974, 7, 1))`, seeds 0-3).
- The 10-name rules add new listings on their first day, as the all-share rules
  do; FME admits a new listing to INDEX-10 only through a review.
- INDEX-25 recomputes its capping factors whenever its members change.
- Initial members are the world's baskets (largest by initial market cap;
  INDEX-25 at most four per sector); reviews then apply the rules above.

### Sources

The ground rules followed, by index and section, are cited in
`docs/INSTITUTIONAL_DESIGN_SOURCES.md`, section 6.3 ("Indices").

## Gotchas

- **`compute_indices=True` can legitimately produce no engine.** An era-aware
  universe below `MIN_SECURITIES_FOR_FULL_INDEX_SUITE` (only the pre-1954 OTC
  era) has no baskets; `_build_index_engine` logs a warning and returns `None`
  rather than raising, because an index suite is meaningless in an era whose
  exchange had ~3 listings. A caller who asked for too few securities outright
  still gets a `ValueError` — that is a misconfiguration, not a historical fact.
- **A halt can fire before the first trade.** The indices update at every clock
  step, the pre-open included, so an engine whose previous close disagrees with
  the simulator's reference prices halts at the first step. In a run that rolls
  both forward with `end_trading_day` they agree, and only traded prices move
  the index.
- `index_halt_on_breaker` is a **modifier**: alone it changes nothing, since it
  only matters in a run where the breaker actually fires. It is therefore listed
  in `KNOWN_INERT_AT_THIS_HORIZON` in `simulation/tests/test_no_inert_flags.py`.
