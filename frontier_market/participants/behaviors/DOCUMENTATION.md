# `participants/behaviors` — how a seat decides what to trade

A behavior is a pure `decide(archetype, account, portfolio, view) -> [OrderIntent]`
strategy. `Participant.act` calls it, shapes the result, and drops what the
constraint gate refuses. Behaviors never mutate the market and never see each
other, which, with fills from the price series (from 11 September 2006), is
what makes the daily loop's counterfactual property hold.

| Style | Module | Used by |
| --- | --- | --- |
| `momentum` | `momentum.py` | `retail` |
| `balanced` | `balanced.py` | `hnwi` |
| `value` | `value.py` | `institutional` |
| `quantitative` | `quantitative.py` | `fund_manager` |
| `arbitrage` | `arbitrage.py` | `proprietary_trader` |
| `macro` | `macro.py` | `foreign_investor` |
| `buy_hold` | `buy_hold.py` | `passive_investor`, `crowdfunding_investor` |
| `index_tracking` | `index_tracking.py` | index trackers |
| `long_short` | `market_neutral_long_short.py` | `long_short_fund` |
| `market_maker` | `../kits/market_maker/` | `market_maker` |
| `buyback_issuer` | `../kits/buyback_issuer/` | `issuer` |

`param_momentum.py` and `adaptive.py` (registered as `adaptive_liquidity`) are
registered, but no archetype selects them. Both are reachable through
`build_behavior(...)`, a `StrategySpec`, or `config/strategies.yaml`:

- `param_momentum` is the worked example for the parameterized registry:
  `build_behavior("param_momentum", lookback=10, top_k=5)`;
- `adaptive_liquidity` chooses between posting and taking under a maker/taker
  fee schedule; pair it with `build_scenario(maker_taker_policy=...)`.

Both run in the test suite, and `../tests/test_behavior_state_contract.py` pins
the set of unselected behaviors at these two.

## Shared helpers (`base.py`)

`approval_capped` → `liquidity_capped` → `target_buy_quantity` is the standard
buy sizing chain; every entry path uses it. `personality()` derives a
deterministic per-seat `Personality` from the participant id so same-archetype
seats are not clones. `candidate_universe`, `trailing_return`, `buy`, `sell`
are conveniences.

---

## Gotcha: `avg_holding_period_days` binds for only 2 of 11 styles

`matured_exits` is the only enforcement point for the archetype's configured
holding period, and it is called by **`value` and `balanced` only**. The other
nine styles — including `momentum`, `quantitative` and `arbitrage`, i.e. the
styles behind `retail`, `fund_manager` and `proprietary_trader` — exit on their
own signal and never consult the field.

**Changing the field does not change most archetypes.** For the other ten
styles the field is read only by the order-size nudge; turnover for those seats
is set by their signal and by `rebalancing_frequency_days`, which
`Personality.acts_today` does enforce. The configured values (`retail` 101 days,
`proprietary_trader` 21) follow sourced turnover anchors,
`InvestorArchetype.implied_annual_cost_drag` asserts against them in
`../tests/test_archetype_economics.py`, and they are defensive: if
`matured_exits` is wired into more styles, the holding periods that go live are
the sourced ones.

**Note also that `matured_exits` can only shorten a holding period, never
lengthen one.** It adds a maximum age; it cannot stop a signal firing sooner.
So wiring it into `momentum` would not slow `retail` down — to do that you move
`rebalancing_frequency_days` or the signal thresholds.

## Gotcha: throttling an exit can freeze the whole strategy

`sellable_capped` throttles an exit to the day's liquidity, and
`matured_exits` uses it. Applying the same throttle to the **signal-driven**
exits in `momentum` and `quantitative` would freeze them, and with them the
seats that run them.

The mechanism is that those styles hold at most `archetype.max_stocks` names
and only enter names they do not already hold, so a partially-exited name keeps
its slot and blocks every entry queued behind it — a permanent inertness at
`max_stocks`.

The rule, recorded in `sellable_capped`: throttle an exit
only when the residue is guaranteed to be re-offered **and** the position does
not occupy a scarce slot. `matured_exits` qualifies on both counts. The
`market_neutral_long_short` flattening leg is exempt for a third reason — a
stranded long breaks the strategy's defining net-zero invariant.

## Order shaping happens in `Participant.act`, not here

Board lots (`EraProfile.min_board_lot`) and the minimum economic ticket
(`InvestorArchetype.minimum_economic_trade_value`) are applied once in
`Participant._shape_order`, downstream of every behavior. Do not re-implement
them per behavior: the single choke point is what makes the kits and any
new style inherit them.

A **third** rule is the **event-risk damper**. An entry
is scaled by `1 - MarketView.event_severity(ticker)` and refused above
`EVENT_RISK_REFUSE_ABOVE` (0.60). It runs *before* the board-lot rounding so the
damped quantity is still a whole lot. **Buys only** — throttling an exit is the
trapping failure `sellable_capped` documents at length, in a new guise: a seat
that cannot leave a position during bad news is worse off than one that never
sized into it.

The **fourth** is the **passive limit policy**. When
`MarketView.passive_limit_bps` is set, an order is re-priced to sit that many
basis points *behind* the tape price (buy below / sell above), which makes it
non-marketable so it rests in the pending-order ledger. `None` by default.

It lives here for the same reason as the other three — but the division of
labor is worth stating explicitly, because it is the one a behavior author
will be tempted to violate: **a behavior decides what and how much; the shaper
decides where.** Where an order sits relative to the touch is an execution
choice, not an alpha one, so do not hand-roll a passive offset inside a
`decide()`.

It exists because every directional behavior in this package quotes at
`view.prices[ticker]`, which is marketable by construction, so without it
`enable_resting_orders=True` would rest nothing for a directional roster. Only
`market_maker` quotes away from the mid.

**It only re-prices an order that would otherwise aggress**. A
behavior already quoting passively keeps its own price — without that test the
rule would overwrite a market maker's inventory-skewed bid of 97.00 with a blind
99.75. If your `decide()` returns a considered limit, the shaper will respect
it.

`InvestorArchetype.passive_limit_bps` overrides the run-wide offset per seat;
the run-wide knob remains the master switch, and a declared `0.0` means "always
take liquidity" rather than "unset". See `participants/README.md`.

**A full exit is exempt**, exactly as the event damper is buys-only: a partial
trim is made passive, a sell that disposes of the whole remaining holding stays
marketable. Same principle in both rules — a policy knob may shrink or delay
exposure, never stand between a seat and the door.

## Information events: `MarketView.event_severity`

`news_today` / `news_recent` / `calendar` are published on the view, and no
built-in behavior reads them directly. `event_severity(ticker)` is the one
derived signal all consumers share, so
"how loud is the news on this name" has a single definition:

- worst (**not** summed) `|surprise|` in `[0, 1]` over today's events reaching
  the name — `scope="firm"` on that ticker, `scope="sector"` resolved through
  `sector_map`, `macro`/`regulatory` market-wide;
- scheduled calendar events (corporate-action ex-date, MPC day) contribute
  `SCHEDULED_EVENT_SEVERITY` = 0.25, below any material surprise
  because a dated event is *anticipated* information. Holidays are not
  information; calendar entries of kind `news` are skipped because they mirror
  `news_today`, which carries the actual magnitude;
- `0.0` when neither feed is carried — which is what makes every consumer a
  strict no-op on a default run.

**Memoized per bar** in `MarketView._event_cache`, shared by reference across
the per-seat `dataclasses.replace` copies the loop makes.
`EventCalendar.events_on` is a linear scan of every entry over the whole
horizon, so scoring per ticker per seat per bar would be quadratic in run
length. The news scan is left unindexed on purpose — daily event counts are 0–3.

**Methodology.** Consumers are **defensive only**, by design.
`NewsEvent.drift_shift`
decays forward over `decay_days`, so a behavior reading today's news holds
genuinely *predictive* information; a directional reader would hold a real alpha
edge and every downstream result would become a statement about that edge. The
MM widener follows Glosten & Milgrom (1985) and Copeland & Galai (1983): a maker
facing possibly-informed flow widens to price adverse selection. Guarded by
`participants/tests/test_event_risk.py::TestConsumersAreDefensiveOnly`, which
asserts news can never *increase* an order and that severity ignores the sign.

## Liquidity: two denominators, one invariant

`liquidity_capped` sizes against `MarketView.tradable_value` =
`min(trailing ADV, today's traded value)`. The minimum matters:
`simulation.loop._execution_price` prices the fill against *today's* volume, so
a cap on trailing ADV alone would let a fully compliant order consume more than
the entire day whenever the day's volume collapsed.
