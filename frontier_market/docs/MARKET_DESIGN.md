# The design of the FME market

## Abstract

`frontier_market` simulates FME, a fictional stock exchange. Its securities, currency and
prices are invented, but its rulebook, and the dates on which the rules change, follow one
documented frontier market: ten eras, and three ways of matching trades (a dealer market
before 1954, a daily call-over from 1954, and continuous trading from 11 September 2006).
This document explains why the simulated market is built as it is. Parts I to III, on
market design, mechanism design and market microstructure, take one design decision per
entry. Each entry gives the rule and where it is in the code, its source or the label
stylized, the main alternative not taken, the trade-off, and the consequence in a run, with
its evidence named: measured on this version of the package, true by construction, found
by studies of real markets, or not measured. Part IV says what the package solves and what
it does not. Every participant follows a fixed behavior and none computes a best response,
so the package computes no equilibrium, and a rule change shows its mechanical effect, not
a strategic response to it. In the daily loop, with endogenous impact off, prices come from
the invented market rather than from trading, so from 11 September 2006 one participant's
trades do not change another's results, and counterfactual attribution is exact.

## Method

The document has four parts:

- **Part I, market design:** what the market is, who trades in it, and how the simulator is
  built around it.
- **Part II, mechanism design:** the rules that decide what participants can do, when, and
  at what cost.
- **Part III, market microstructure:** how fills, spreads, impact and prices form.
- **Part IV, game theory and optimization:** what the package solves, and what it does not.

The sources document, `INSTITUTIONAL_DESIGN_SOURCES.md`, names the market FME's rulebook
follows and gives the source of each rule. Code detail is in the technical reference,
`FRONTIER_MARKET_TECHNICAL_REFERENCE.pdf`. Both are cited by section: "reference §6.3" and
"sources §2.1". Published works are cited author-date in APA 7 form, each linked to its
entry under References.

**How an entry reads.** *Rule*: what FME does, and where in the code. *Source*: the rule or
study it follows, or *stylized* where the choice is FME's own. *Alternative*: the main design
FME did not take. *Trade-off*: what the choice buys and what it costs. *Consequence*: what
follows in a run, with its evidence named:

- **measured**: a run given in full, reproduced on this version of the package;
- **by construction**: it follows from the code;
- **literature**: a published study, about real markets;
- **not measured**: stated as such.

**How the evidence was gathered.** A measured consequence names the call that produced it,
with its seeds, length, number of securities and start date, so anyone can re-run it. Each
measured figure was re-run on this version of the package before it was cited. The two
figures, and the tables of Sections 4, 6 and 27, are drawn from their runs by
`docs/build_figures.py`, and a test fails when one of those tables no longer matches what
the package computes. A second test checks that every code path and symbol the document
names exists, that every citation links to its entry under References, and that every
section pointer resolves. A measured figure holds for the version it was measured on. A
change of default can move it.

---

## Part I. Market design

### 1. A fictional exchange on a documented rulebook

*Rule.* Matching, price limits, ticks, fees, settlement, lending, halts and reporting
thresholds follow one frontier market's rules, each with the date it took effect.
Everything traded is synthetic (reference §1.1).

*Source.* The sources document, throughout.

*Alternative.* A generic market with timeless rules, or a replica of a real exchange run on
real data.

*Trade-off.* A dated, sourced rulebook lets a study ask what a rule change does, at the date
it happened, with no real data in the package. It ties FME to one market's institutional
history, and no result is a statement about that market (reference §24).

*Consequence.* By construction: a run's start date chooses the rules it trades under. The era
(Section 2) and every dated schedule (settlement cycle, ticks, session hours, fees,
withholding tax) are read by date.

### 2. Ten eras, three matching mechanisms

*Rule.* `core/regulatory/era_profile.py::ERA_PROFILES` holds ten eras. Before 1954 the market
is an over-the-counter dealer market; from 1954 to 10 September 2006 it is a call-over, which
clears each security at one price per call; from 11 September 2006 it is a continuous limit
order book that opens with an auction (reference §9).

*Source.* Sources §1.

*Alternative.* One modern order book at every date.

*Trade-off.* Each era trades under its own mechanism, so a study across eras compares markets
that work differently, not one market with different parameters. A result can change across
eras because the mechanism changed.

*Consequence.* Measured with
`build_exchange_session(securities={"MZIM": 100.0, "KIBE": 50.0}, seed=7)` on three dates:

| Session | Mechanism | Trades | Shares | Who trades |
| :--- | :--- | ---: | ---: | :--- |
| 19 June 2024 | continuous order book | 33 | 16,500 | the market maker is in every trade |
| 17 June 1985 | call-over | 6 | 3,000 | one trade is between two takers |
| 17 June 1940 | dealer market | 121 | 117,000 | the dealer is in every trade: a star |

### 3. Two execution models, kept apart

*Rule.* The daily loop (`simulation/loop.py::MarketSimulation`) fills every order against an
exogenous price tape, at the tape price moved against the order by a half-spread plus
impact, on every day from 11 September 2006 and on every day of a run with
`era_aware=False`. Before that date an era-aware run clears each day's orders in a call
(Section 11), or before 1954 with the dealer (Section 25). The order book
(`core/simulator.py::Simulator`) matches participants against each other (reference §5).

*Alternative.* One engine in which participants' orders form every price.

*Trade-off.* On a day that fills from the tape no participant can move another's price, and
each draws from its own random stream, so a counterfactual is exact: change one participant's
behavior and every other participant's results are unchanged. The cost is that participants do not affect each other's prices. In
a call or with the dealer they do, so `counterfactual()` refuses an era-aware run with a day
before 11 September 2006. The order book has real counterparties and prices that form from
the flow, but no exact replay.

*Consequence.* By construction, and enforced by
`core/tests/test_exchange_session.py::test_the_daily_loop_is_untouched_by_this_module`.
Measured with `build_scenario(seed=0, n_days=60, n_securities=30)` and one retail seat
swapped to buy-and-hold: 3 of 5 other seats ended with different equity from 4 March 1935,
1 of 5 from 4 March 1985, and none of 9 from 4 March 2008
(`simulation/tests/test_replay.py` checks the first and the last). An opt-in
endogenous-impact mode lets aggregate flow move the tape and gives up exactness;
`counterfactual()` refuses to run on it (reference §6.2). Part IV follows from this choice.

### 4. Participants: archetypes with fixed behaviors

*Rule.* Eleven archetypes: retail, high-net-worth and institutional investors, a fund manager,
a market maker, a foreign investor, a crowdfunding investor, a proprietary trader, a passive
investor, a long/short fund and an issuer running a buyback. Each has a behavior, a pure
function from its account, its portfolio and a view of the market to the orders it wants.
Behaviors never see each other (reference §15). An archetype is seated only in the eras
whose institutions allow it: foreign investors from 1 January 1995, fund managers from
15 December 1989, formal market makers from 2014, the proprietary desk, the passive investor
and the long/short fund from 11 September 2006, the crowdfunding investor from 2023, and a
buyback issuer from 7 October 2021 (sources §10.1).

*Source.* Who may trade: sources §10.1. Retail's brokerage is the statutory cap, and its
101-day holding period follows the most active households in
[Barber and Odean (2000)](#ref-barber2000); every other parameter is stylized (sources §10.2).

*Alternative.* Participants that optimize or learn.

*Trade-off.* Fixed rules are transparent, deterministic and auditable, and they keep the
daily loop's counterfactuals exact from 11 September 2006 (Section 3). They do not respond to
each other, or to a change of rules, as a strategic trader would (Part IV).

*Consequence.* Measured with `build_scenario(seed=s, n_days=250, n_securities=30)`, seeds 0
to 3, two seats per archetype: retail loses 13.97 % of its starting equity on average, and the
fund manager, institutional, high-net-worth and proprietary seats end within 0.3 % of where
they started. The large seats keep most of their capital in cash, because every buy is cut to
the default participation cap, 10 % of a name's traded value (simulation README, "Returns by
archetype in default runs").

The chart shows seed 0's run, one of the four averaged above: the trades in each tenth of the
run, and each seat's trading cost, its fees and slippage as a share of its starting capital
(`RunResult.health`). The table gives each seat's cost and return in the chart's order.

![Trades in each tenth of seed 0's run, and each seat's trading cost](figures/market-health.png)

<!-- BEGIN GENERATED: market-health -->

| Seat | Trading cost, % of starting capital | Return, % |
| :--- | ---: | ---: |
| `retail_1` | 13.97 | -10.41 |
| `retail_2` | 13.66 | -12.16 |
| `hnwi_2` | 1.48 | 3.76 |
| `hnwi_1` | 1.22 | 1.23 |
| `proprietary_trader_2` | 0.49 | -0.31 |
| `proprietary_trader_1` | 0.39 | -0.25 |
| `institutional_1` | 0.16 | 0.27 |
| `fund_manager_2` | 0.13 | -0.09 |
| `institutional_2` | 0.10 | 0.26 |
| `fund_manager_1` | 0.09 | -0.01 |

Trades in each tenth of the run, first to last: 254, 252, 282, 346, 248, 271, 238, 238, 308,
298.

<!-- END GENERATED: market-health -->

### 5. Boards, and which trades set the price

*Rule.* A security trades on boards with their own rules (`core/regulatory/board_lots.py::BoardType`):
the normal board; the odd-lot board, while the board lot is 100 shares (1954 to 7 August
2025); block trades, within 30 % of a one-month average; buy-ins; the recovery board, with a
5 % daily band; and an indicative bulletin board. Odd lots, buy-ins and block trades never set
a security's average price; recovery-board trades do (sources §2.5, §2.6).

*Source.* Sources §2.5 and §2.6.

*Trade-off.* Keeping small, forced and negotiated trades out of the average price keeps the
price that sets the next session's limits to trades that are price discovery. The
information those trades carry is not used.

*Consequence.* By construction: an odd-lot trade never moves the reference price (pinned by
`core/tests/test_reference_price_wiring.py`).

### 6. A synthetic world

*Rule.* `synthetic/` generates the economy from one seed: securities, a daily price tape from
market and sector factors with optional volatility clustering, macroeconomic factors,
exchange rates, news, corporate actions, and listings and delistings (reference §19, §22).

*Alternative.* Real prices.

*Trade-off.* Synthetic data can be redistributed and regenerated byte for byte. It carries no
real market's history, so it supports claims about mechanisms, not about a market.

*Consequence.* By construction: the generator clamps each day's move to the daily limit
(Section 9), so daily returns cannot have fat tails; those appear at intraday frequency or
with the clamp off (reference §22.2).

The chart shows the stylized-fact battery's curves on the validation report's two worlds for
seed 0, 30 names over 160 days with volatility clustering, one built from 60-second bars and
one daily only (`synthetic.validation_report.validation_worlds`): the mean autocorrelation of
daily returns and of squared daily returns; the excess kurtosis of intraday returns summed
over longer blocks, beside the daily-only world's daily kurtosis; and the mean volume per bar
through the session. The table gives the battery's seven facts on the intraday world.

![The stylized-fact battery's curves for seed 0's worlds](figures/stylized-facts.png)

<!-- BEGIN GENERATED: stylized-facts -->

| Fact | Frequency | Measured | Condition | Result |
| :--- | :--- | ---: | :--- | :--- |
| No autocorrelation of returns | daily | 0.0157 | mean\|ACF(1..10)\| <= 0.1 | pass |
| Volatility clustering | daily | 0.0779 | \|ret\| ACF(1) >= 0.021 | pass |
| Leverage effect | daily | -0.000152 | corr(r_t,\|r_t+1\|) <= 0.05 | pass |
| Fat tails, intraday | intraday | 8.71 | excess kurtosis (block=5) >= 1.0 | pass |
| Volatility clustering, intraday | intraday | 0.125 | per-bar sq-ret ACF(1) >= 0.03 | pass |
| Aggregational Gaussianity | intraday | 2.2 | kurtosis drop (block 5->20) >= 0.0 | pass |
| U-shaped intraday volume | intraday | 1.82 | (open+close)/mid volume >= 1.05 | pass |

The daily-only world's daily excess kurtosis: 0.31.

<!-- END GENERATED: stylized-facts -->

### 7. Reproducible by design

*Rule.* Every random stream is seeded, the newer ones through SHA-256 namespaces; every float
total is rounded exactly (`infrastructure/exact_sum.py`), so a run gives the same bytes on
Python 3.11, 3.12 and 3.13; the package holds frozen fingerprints of default runs; and a
source fingerprint names the code a result came from (reference §25, §26, §28).

*Trade-off.* A change that moves any default number moves a frozen fingerprint, and the
fingerprint must be re-frozen on purpose. In return, the same seed and version give the same
bytes.

*Consequence.* By construction.

---

## Part II. Mechanism design

### 8. Matching: price, then time

*Rule.* In the continuous eras orders match by price, then time. A market order's unfilled
balance expires; a market-to-limit order's balance rests as a limit at its average fill
price; self-trades are prevented (reference §11).

*Source.* The trading rules (sources §2.2); the resting price of a market-to-limit balance is
stylized.

*Alternative.* Periodic calls only, as before 11 September 2006 (Section 11).

*Trade-off.* Continuous matching gives immediacy and prices through the day. In a thin market
it spreads interest across the day, so takers meet the market maker rather than each other.

*Consequence.* Measured: in the 2024 session of Section 2, the market maker is in all 33
trades.

### 9. Daily price limits

*Rule.* A normal-board price may move at most 10 % from the previous session's average price,
15 % in the call-over eras; the recovery board allows 5 % and block trades 30 %. A security
trades without the limit on its first day, in a session in which its issuer announces
results or material information, in its first session ex entitlement, and after more than
three months untraded (reference §10).

*Source.* The trading rules (sources §2.1).

*Literature.* [Kim and Rhee (1997)](#ref-kim1997), on the Tokyo Stock Exchange, find
volatility spillover, delayed price discovery and trading interference;
[Cho et al. (2003)](#ref-cho2003) find prices accelerating toward the upper limit, a magnet
effect.

*Trade-off.* A limit stops a day's move at the band, which caps one session's loss. The
studies find that the move then spreads over later sessions and that trading stops at the
band.

*Consequence.* By construction, the generator discards the part of a day's move beyond the
band: the next day starts from the clamped close (`synthetic/prices.py`). The tape therefore
shows truncation, not the spillover or delayed price discovery those studies report, and
daily returns cannot have fat tails (reference §22.2); Section 6's chart sets the daily
kurtosis beside the intraday one. No participant conditions on how near a price is to the
limit, so no magnet effect can arise.

### 10. Ticks

*Rule.* Prices move on a dated tick table: before 11 September 2006 the floor's four bands
(0.05 FMU below 20, 0.25 to 50, 0.50 to 100, 1.00 above); from that date six bands, from
0.01 FMU below 5 to 5.00 at 1,000 and above (reference §10).

*Source.* Sources §2.1.

*Literature.* [Angel (1997)](#ref-angel1997): a large tick relative to the price gives dealers
and limit-order traders an incentive to supply liquidity, although it puts a high floor under
the quoted spread.

*Trade-off.* A coarse tick puts a floor under the spread and makes a place in the queue
valuable; a fine tick lets the spread narrow and weakens the incentive to quote.

*Consequence.* By construction: in the continuous eras an aggressing fill's spread is a number
of ticks set by the security's liquidity tier (1, 2, 4, 8 and 16 ticks for tiers 1 to 5,
stylized; sources §10.3), so the tick table sets the spread's floor. A call clears at one
price and charges no spread, so the floor's ticks never meet the era spread multipliers
(sources §1.2). No liquidity provider enters because the tick is coarse: participants do not
respond to the tick (Part IV).

### 11. Auctions: one price per call

*Rule.* An auction clears at the one price that maximizes matched volume, with ties going to
the price nearest the reference; the heavier side is rationed by price priority (reference
§11, §21.3). The continuous eras open with an auction. The call-over eras clear each security
at its calls by the same rule. Every auction searches for its price within the session's
daily limit around the reference, 15 % in the call-over eras and 10 % after, the band order
validation applies (`core/orderbook/matching.py::run_auction`,
`core/orderbook/call_over.py::clear_call_over`).

*Source.* The opening auction follows the trading rules; the call-over's clearing rule and the
tie rule are stylized (sources §2.2). The call-over had no jobbers or other intermediaries, so
no seat stands in the call (sources §10.1).

*Alternative.* A dealer in the call, or continuous trading before 2006.

*Trade-off.* A call gathers interest at one moment and one price, which suits a thin market.
Between calls there is no price, and a call with interest on one side only clears nothing.

*Consequence.* Measured with
`build_scenario(seed=s, n_days=250, n_securities=30, start_date=date(1985, 3, 4))`, seeds 0 to
3: 96 participant fills in all, 48 buys and 48 sells. The count is the same whether the
call-over seats start with 5, 25 or 50 % of their capital in shares. By construction, a call
trades only when someone sells, and no one may sell short in these eras (Section 14).

### 12. Fees, levies and taxes

*Rule.* `frictions/fees.py::FeeEngine` charges the schedule in force on the trade date:
brokerage up to the statutory cap (retail pays the cap, 1.76 %; the other archetypes pay
negotiated rates below it, stylized), the statutory levies, contract-note stamp duty, VAT on
brokerage where it applied, a fixed commission on odd lots, and dividend withholding tax by
date (reference §16.1).

*Source.* Sources §5. Values found in no source are marked `stylized` in the configuration
(reference §24).

*Alternative.* One flat fee for every date. No shipped schedule splits fees between makers
and takers; `build_scenario(maker_taker_policy=...)` imposes such a split for a study
(Section 28).

*Trade-off.* Fees that follow their date make a change of fees at a date a rule change in the
run. They also make costs differ between eras, which a study comparing eras must separate
from the mechanism.

*Consequence.* Measured (Section 4's runs): retail loses 13.97 % over 250 days, and Section 4's
chart gives each seat's trading cost in one of those runs. At its 101-day
holding period its implied fee drag is 10.5 % a year
(`InvestorArchetype.implied_annual_cost_drag`), and spread and impact add to it; the
simulation README splits the loss by cost. The odd-lot schedule is not monotonic: an odd lot
worth 3,000 FMU pays 112.20 FMU and one worth 3,100 pays 67.10, as the schedule has it
(pinned by `frictions/tests/test_fee_engine_wiring.py`).

### 13. Settlement and buy-in

*Rule.* Trades settle on a dated cycle, counted in business days: T+14 before 1954, T+7 from
1954, T+5 from 1 August 2000, T+4 from 10 November 2004, T+3 from 4 July 2011. Before
10 November 2004 settlement is physical, at a 0.10 % certificate-handling cost. A long sale's
proceeds are held until it settles. A failed delivery is bought in at 2 % above the higher of
the previous session's average price and the market price, and the trade is rescinded if no
one sells (reference §9.3, §12).

*Source.* Sources §3. The start of T+4 is stylized.

*Trade-off.* A longer cycle leaves more exposure open between trade and settlement, and keeps
sale proceeds out of use for longer.

*Consequence.* By construction: a seat cannot spend a sale's proceeds before they settle
(`build_scenario(lock_sale_proceeds=True)`, the default), so a longer cycle slows how often
capital can be reused. Not measured: the size of that effect on returns.

### 14. Short selling and securities lending

*Rule.* Covered short selling only, from 29 December 2017 and in Index-20 names. A short sale
needs a borrow located when the order is placed and 110 % collateral marked to market daily;
a short position above 5 % of issued shares is disclosed; and a cap of 10 % applies to each
participant's short position in a security. Off by default; `build_scenario(slb_market=True)`
turns it on (reference §13).

*Source.* Sources §4.

*Alternative.* Uncovered short selling, or none.

*Trade-off.* Covered lending keeps delivery safe and caps concentration. It ties short selling
to a lending market, and without one, negative views reach prices only through holders'
sales.

*Consequence.* Measured (seed 5, 250 days, 30 names, from 2022, a long/short fund seated):
with the lending market off the fund cannot short (0 short positions, 0 loans); with it on,
25 short positions and 197 loans. Without a lending market, a sale beyond a seat's free
settled shares is refused when it is placed (reference §6.3).

### 15. Halts

*Rule.* On the order book, a session's first Index-20 fall of more than 5 % halts trading for
30 minutes. The fall is measured from the previous close until continuous trading starts,
and from the session's opening value after that. A security halt lasts the rest of the
session (reference §14). The daily loop can stop a run on the same breaker
(`index_halt_on_breaker`).

*Source.* The trading rules (sources §2.1).

*Trade-off.* A pause gives participants time to absorb information; it removes trading time.

*Consequence.* Measured (30 securities, seeds 0 to 3, two makers and six takers, a 2024
session, prices 8 % below the index's previous close): trades fall by 3.7 to 4.9 % (1,051 to
1,012, 1,120 to 1,078, 1,017 to 967 and 1,016 to 971), and the closing prices do not change
(`core/indices/README.md`).

### 16. No market order after a session without trades

*Rule.* From 11 September 2006, the trading system refuses a market-type order (market,
market-to-limit, minimum-fill and market-if-touched) for a security that did not trade in the
previous session (reference §10).

*Source.* The trading rules (sources §2.3).

*Trade-off.* A market order in a security with no recent price could execute anywhere in the
book. Requiring a priced order prevents that, at the cost of immediacy in thin names.

*Consequence.* By construction: after a session without trades, a security takes priced
orders only.

### 17. Market makers' obligations: measured, not enforced

*Rule.* Formal market makers exist from 2014. On the order book, the market-maker engine
measures each formal maker's quote presence and does not enforce the obligation (reference
§7.1).

*Alternative.* Penalties for a missed obligation.

*Trade-off.* Measuring presence shows what an obligation would require of a maker, without a
model of how one is enforced.

*Consequence.* By construction: a session report carries presence only from 2014 (reference
§7.3).

### 18. A trade-time reporting gate

*Rule.* Opt-in (`build_scenario(compliance=True)`). From 28 June 2010, an order from a
sanctioned trader or a frozen account is refused, and at each day's open such an account's
open orders are canceled and their holds released, so an account sanctioned or frozen during
a run cannot trade through orders placed before. Every booked fill is checked: a fill at
or above the cash-reporting threshold is filed as a cash-transaction report, whether it looks
suspicious or not, and a trader's total for the day reaching the threshold raises a
daily-total flag, at most once per trader per day. The threshold is the USD 15,000 equivalent
from 6 October 2023, and USD 10,000 before (reference §17).

*Source.* Sources §8. The refusal and the cancellation follow the regulator's guidelines,
which ask for a listed customer's funds to be frozen, or the transaction blocked, without
delay. The report on each cash transaction follows the statute and its regulations; the
daily-total flag is FME's own, since no source adds transactions together.

*Alternative.* Screen each resting order again when it fills, instead of canceling it at the
open. Flag every fill of the day after the trader's total reaches the threshold.

*Trade-off.* Canceling at the open returns the orders' holds at once; screening at the fill
would leave them holding cash or shares until they expire. One flag marks a trader's day
once, and the day's later fills still count toward its total; the flag does not show how far
past the threshold the day went.

*Consequence.* By construction: an account sanctioned or frozen between two days books no
fill from the next open on, and a trader's filings for a day are its cash-transaction reports
and at most one daily-total flag. Not modeled: risk scoring, customer due diligence, detection
of trading rings and record keeping (reference §17).

### 19. Corporate actions and standing orders

*Rule.* Dividends, splits, bonuses, rights and buybacks adjust holdings and indices on their
dates. A company's dividend ex-date falls a delay after the 31 December year-end, drawn per
company and year, and its payment date follows the ex-date (reference §14). Open orders
stand through a corporate action by default; `build_scenario(ex_date_order_policy=...)` can
cancel them before the ex-date session instead (reference §6.4).

*Source.* Sources §6.

*Trade-off.* A standing order follows the trading rules, and keeps its price across the
ex-date's price change; canceling it avoids that and gives up the order.

*Consequence.* By construction.

---

## Part III. Market microstructure

### 20. Order types

*Rule.* Nine order types: limit, market, market-to-limit, minimum-fill market, minimum-fill
limit, market-if-touched, stop, stop-limit and iceberg, which shows at least 25 % of its
quantity. Immediate-or-cancel and fill-or-kill orders are refused where there is no
continuous session, and a good-till-canceled order expires within 30 days (reference §10,
§11).

*Source.* Sources §2.3. Fill-or-kill, stop and stop-limit orders are not in the rules and are
stylized.

*Consequence.* By construction: the daily loop uses two of them. A market order aggresses;
with `enable_resting_orders=True`, a limit order away from the price rests (Section 22).

### 21. Who pays the spread

*Rule.* In the daily loop an aggressing fill pays a half-spread: 10 basis points by default,
or in era-aware runs the tier's spread in ticks times the era's spread multiplier. A resting
fill pays no half-spread and no impact (reference §6.2, §6.3, §16.2).

*Source.* The tier ladder and the multipliers are stylized (sources §1.2, §10.3).

*Trade-off.* Pricing aggressing and resting fills differently lets a liquidity provider earn
the spread instead of paying it. Without resting orders every fill pays it, the market
maker's included.

*Consequence.* Measured with
`build_scenario(n_days=400, with_market_makers=1, max_participation=0.15, seed=s)`, seeds 0
to 4: the market maker returns -23.8 % on average without resting orders (-38.7 to -15.0 %)
and -6.3 % with them (-14.2 to +0.5 %). Resting orders narrow the loss; they do not make the
seat profitable on every seed.

### 22. Resting orders and gaps

*Rule.* A resting buy fills only on a day whose low reaches its limit, and a resting sell on
a day whose high does. An order that rests through a gap fills at the open, not at its limit.
`passive_limit_bps` places directional entries behind the tape price so that they rest
(reference §6.3).

*Trade-off.* Filling at the open prices a gap at a price the market printed: a buy limit at
95 on a day that opens at 88 fills at 88. An order placed further from the price costs less
when it fills, and fills less often.

*Consequence.* Measured with `build_scenario(seed=5, n_days=120, n_securities=30,
start_date=date(2024, 1, 2), enable_resting_orders=True, with_market_makers=2)`: 826 of 2,946
resting fills (28.0 %) are priced through a gap. With `passive_limit_bps` set (seed 5, 120
days, 30 names, no makers):

| `passive_limit_bps` | Orders rested | Filled | Expired | Fill rate |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 1,050 | 874 | 162 | 83.2 % |
| 25 | 1,092 | 872 | 205 | 79.9 % |
| 50 | 1,143 | 876 | 249 | 76.6 % |
| 100 | 1,276 | 895 | 354 | 70.1 % |
| 250 | 1,788 | 839 | 891 | 46.9 % |

### 23. The market maker's quote

*Rule.* `participants/kits/market_maker/kit.py` quotes around a fair value shifted against its
inventory, after [Ho and Stoll (1981)](#ref-ho1981), with a half-spread of 1.5 times its
volatility estimate, at least one tick and at most 5 % of the mid. On a security's news days
it doubles the half-spread, after [Glosten and Milgrom (1985)](#ref-glosten1985) and
[Copeland and Galai (1983)](#ref-copeland1983), and raises its cap to 7.5 % so that the
doubling is not cut back (reference §21.2).

*Trade-off.* A spread that scales with volatility charges more when the risk is higher. The
cap bounds the quote in normal conditions, and raising it on news days lets the response to
adverse selection exceed it.

*Consequence.* Measured with `build_scenario(n_days=60, with_market_makers=2, seed=s)`, seeds
0 to 3: none of a run's 3,360 quotes sits at the cap, and the median half-spread is 2.5 to
2.8 % of the mid. With `news=True`, 334 of 340 news-day quotes widen by the full factor of 2;
the other six by at least 1.89.

### 24. Market impact

*Rule.* An aggressing fill pays impact by the square-root law,
$\Delta P / P = Y \sigma \sqrt{Q / V}$, with $Y = 0.7$ and $\sigma$ the security's own daily
volatility, estimated robustly (reference §22.4, §23). One cap, `ExecutionConfig.max_impact`,
bounds it, and `build_scenario` limits each order to 10 % of a security's traded value by
default (reference §15.4).

*Source.* [Tóth et al. (2011)](#ref-toth2011) give the law in this form, with $Y$ of order
unity; [Almgren et al. (2005)](#ref-almgren2005) scale impact by volatility times a function
of size relative to volume.

*Trade-off.* A concave law charges a large order less per share than a linear one would, and
the volatility scaling charges a volatile security more at the same participation. Published
exponents range from 0.4 to 0.7, and Almgren et al. fit 3/5 for temporary impact, so 1/2 is
one choice among them.

*Consequence.* By construction, pinned by `frictions/tests/test_market_impact_law.py`: a caller
that supplies no volatility pays 1.5 % at 100 % of daily volume.

### 25. The dealer market before 1954

*Rule.* `core/orderbook/dealer_market.py`: the dealer quotes around a reservation price that
moves against its inventory ([Ho & Stoll, 1981](#ref-ho1981)); a counterparty is found with
probability one minus the era's no-trade probability, and at least 0.05: 0.40 before 1954
([Duffie et al., 2005](#ref-duffie2005)); and the price splits the gap between the quote and
the mid by the agent's bargaining power, equally at the default of 0.5
([Nash, 1950](#ref-nash1950)) (reference §21.1).

*Source.* Stylized: a tractable stand-in for a market with no exchange (reference §21.1).

*Trade-off.* Three classical models give a market without an exchange a price, a search
friction and a negotiated outcome. They do not reconstruct how dealers of the period behaved.

*Consequence.* By construction: every trade involves the dealer (121 of 121 in Section 2's
1940 session), the dealer ignores a limit order's price, and no band bounds the reference
price, which each fill re-anchors (reference §7.5).

### 26. Two closing prices

*Rule.* An order-book session closes at its last trade, else the mid (the default), or with
`ReferencePriceEngine` at the session's volume-weighted average price, with the rules'
rounding, limits and 100-share threshold (reference §7.4).

*Trade-off.* The default keeps existing order-book studies' results; the engine follows the
rules.

*Consequence.* By construction: the close sets the next session's limits. On identical flow
(300 shares at 92.0, then 100 at 108.0), the default closes at 108.0 and the engine at 96.0
(pinned by `core/tests/test_reference_price_wiring.py`).

### 27. Liquidity across eras

*Rule.* Each era carries three liquidity values (reference §9.3). The spread multiplier is
4.0 before 1954 and the impact multiplier 3.0; both fall era by era to 1.0 from 8 August 2025.
The no-trade probability is 0.60 before 1954, 0.40 to 1974, 0.45 to 1989, 0.20 to 2001, 0.10
to 10 September 2006 and 0 after. An era-aware run, the default of `build_scenario`, reads
them in two places: the multipliers price an aggressing fill in the continuous eras
(Section 21), and before 1954 the spread multiplier widens the dealer's quote and the
no-trade probability sets how often a counterparty is found (Section 25). A call reads none
of them (Section 10). The generator reads them only when a world is generated with
`era_aware_dynamics=True`, which scales its volatility and volume and, with
`dynamic_universe=True`, adds days on which a security does not trade. `build_scenario` never
passes `era_aware_dynamics`, so its runs have no such day unless the caller passes
`dynamic_universe=True` with a `lifecycle_config` that sets a no-trade probability.

*Source.* Stylized; highest before 1989 (sources §1.2).

*Consequence.* Measured with `build_scenario(seed=s, n_days=250, n_securities=30,
start_date=d)`, seeds 0 to 3, from 4 March of three years:

An order counts when it reaches the market, as the market-health report counts it
(`MarketHealth.total_orders`): on the continuous path when it is priced, and in a call or at
the dealer when the day's batch collects it.

<!-- BEGIN GENERATED: liquidity-eras -->

| Runs from | Mechanism | Seats | Orders | Fills | Filled |
| :--- | :--- | ---: | ---: | ---: | ---: |
| 1935 | dealer market | 6 | 5,496 | 2,154 | 39 % |
| 1985 | call-over | 6 | 2,651 | 96 | 3.6 % |
| 2008 | continuous order book | 10 | 11,415 | 11,415 | 100 % |

In the runs from 2008, the two fund managers and two proprietary desks, seats the earlier runs
do not have, send 6,957 of the 11,415 orders.

<!-- END GENERATED: liquidity-eras -->

An early run trades less because of how its era clears, not because of days without a trade:
the dealer is found on 40 % of attempts, and a call clears a security only when a sale meets a
purchase in it (participants README, "The call-over market is thin"), while the daily loop
fills a continuous-era order at the day's generated price. By construction, a fill pays more
in the continuous eras before 8 August 2025 and from the dealer before 1954; a call charges
no spread.

---

## Part IV. Game theory and optimization

### 28. What the package solves

- **Bargaining.** The dealer's price is the symmetric solution of
  [Nash (1950)](#ref-nash1950) at the default bargaining power; other powers split the gap
  between quote and mid in proportion (Section 25).
- **Auction clearing.** Each auction solves a small optimization: among the candidate prices
  (the orders' limit prices inside the band; the daily loop's call clearing also tries the
  reference itself), the one with the most matched volume, ties going to the price nearest
  the reference
  (`core/orderbook/call_over.py::clear_call_over`, `core/orderbook/matching.py::run_auction`).
  The search takes time proportional to the number of candidate prices times the number of
  orders.
- **Inventory and adverse selection.** The market maker's inventory skew and news-day widening
  follow [Ho and Stoll (1981)](#ref-ho1981) and [Glosten and Milgrom (1985)](#ref-glosten1985)
  in direction, with fixed coefficients (Section 23). FME does not solve the dealer's optimal
  pricing problem or the spread at which a maker breaks even.
- **Response to fees.** The `adaptive_liquidity` behavior, for runs with
  `build_scenario(maker_taker_policy=...)`, chooses to post or to take by a fixed rule of the
  fee schedule: its probability of posting rises with the gap between the taker and maker
  fees, and a maker rebate tightens its posting distance (`participants/behaviors/adaptive.py`).
  It is deterministic and does not learn.

### 29. What it does not solve

No participant computes a best response, and the package computes no equilibrium: every
behavior is a fixed function of what its participant observes (Section 4).

In the daily loop with endogenous impact off, a continuous era has no game at all. A seat's
result is the same whether another seat holds or trades at its maximum size, so an
equilibrium or exploitability measure computed over such a run measures nothing
(`simulation/scenario.py::build_scenario`, `endogenous_impact`). In the call-over eras the
seats' orders do cross each other at the calls; with endogenous impact on, or on the order
book, participants affect each other's prices. FME still computes no equilibrium there.

### 30. What follows for a study

- A rule change shows its mechanical effect under fixed behaviors, not participants'
  strategic response to it. No participant re-optimizes for a new fee, limit, tick or
  settlement cycle.
- An effect that needs such a response does not arise unless a study supplies behaviors that
  respond: a magnet effect at the limit (Section 9), liquidity providers drawn by a coarse
  tick (Section 10), or order flow moving between posting and taking as fees change, for which
  `adaptive_liquidity` is the package's one example (Section 28).
- Counterfactual attribution in the daily loop is exact for the same reason, on every day
  from 11 September 2006. A study that needs participants to interact gives that exactness
  up (Section 3).

---

## Limitations

- **Few, short runs.** Each measured figure comes from one to five seeds, from single
  sessions to runs of 400 trading days, most with 30 securities. It shows a mechanism at
  work in named runs. It is not an estimate with a confidence interval, and other seeds,
  sizes or dates can give other values.
- **Figures in the text are not re-checked.** Only the tables of Sections 4, 6 and 27 are
  tested against the package. A figure quoted in the text holds for the version it was
  measured on.
- **Alternatives are described, not run.** An alternative is measured only where the
  package offers it as a setting, such as `passive_limit_bps` (Section 22). A trade-off is a
  judgment; it is not computed by weighing outcomes on one scale.
- **Studies of real markets.** A consequence labeled literature is what a study found in a
  real market. FME shows it only where its mechanism is in the code. An effect that needs
  participants to respond to a rule, such as a magnet effect at a price limit, does not
  arise under fixed behaviors (Section 30).
- **No strategic behavior.** No participant learns or re-optimizes, and the package
  computes no equilibrium (Sections 28 to 30).
- **How the cited works were checked.** Each of the eleven works was checked against its
  full text, two of them in an earlier version: [Almgren et al. (2005)](#ref-almgren2005)
  as its working paper and [Tóth et al. (2011)](#ref-toth2011) as its arXiv preprint.
- **One market.** The rulebook follows one documented market. Nothing in this document is a
  statement about that market or any other.

---

## References

<a name="ref-almgren2005"></a>Almgren, R., Thum, C., Hauptmann, E., & Li, H. (2005). Direct
estimation of equity market impact. *Risk*, *18*(7), 57–62.

<a name="ref-angel1997"></a>Angel, J. J. (1997). Tick size, share prices, and stock splits.
*The Journal of Finance*, *52*(2), 655–681.
<https://doi.org/10.1111/j.1540-6261.1997.tb04817.x>

<a name="ref-barber2000"></a>Barber, B. M., & Odean, T. (2000). Trading is hazardous to your
wealth: The common stock investment performance of individual investors. *The Journal of
Finance*, *55*(2), 773–806. <https://doi.org/10.1111/0022-1082.00226>

<a name="ref-cho2003"></a>Cho, D. D., Russell, J., Tiao, G. C., & Tsay, R. (2003). The magnet
effect of price limits: Evidence from high-frequency data on Taiwan Stock Exchange. *Journal
of Empirical Finance*, *10*(1–2), 133–168. <https://doi.org/10.1016/S0927-5398(02)00024-5>

<a name="ref-copeland1983"></a>Copeland, T. E., & Galai, D. (1983). Information effects on the
bid-ask spread. *The Journal of Finance*, *38*(5), 1457–1469.
<https://doi.org/10.1111/j.1540-6261.1983.tb03834.x>

<a name="ref-duffie2005"></a>Duffie, D., Gârleanu, N., & Pedersen, L. H. (2005).
Over-the-counter markets. *Econometrica*, *73*(6), 1815–1847.
<https://doi.org/10.1111/j.1468-0262.2005.00639.x>

<a name="ref-glosten1985"></a>Glosten, L. R., & Milgrom, P. R. (1985). Bid, ask and
transaction prices in a specialist market with heterogeneously informed traders. *Journal of
Financial Economics*, *14*(1), 71–100. <https://doi.org/10.1016/0304-405X(85)90044-3>

<a name="ref-ho1981"></a>Ho, T., & Stoll, H. R. (1981). Optimal dealer pricing under
transactions and return uncertainty. *Journal of Financial Economics*, *9*(1), 47–73.
<https://doi.org/10.1016/0304-405X(81)90020-9>

<a name="ref-kim1997"></a>Kim, K. A., & Rhee, S. G. (1997). Price limit performance: Evidence
from the Tokyo Stock Exchange. *The Journal of Finance*, *52*(2), 885–901.
<https://doi.org/10.1111/j.1540-6261.1997.tb04827.x>

<a name="ref-nash1950"></a>Nash, J. F. (1950). The bargaining problem. *Econometrica*,
*18*(2), 155–162. <https://doi.org/10.2307/1907266>

<a name="ref-toth2011"></a>Tóth, B., Lempérière, Y., Deremble, C., de Lataillade, J.,
Kockelkoren, J., & Bouchaud, J.-P. (2011). Anomalous price impact and the critical nature of
liquidity in financial markets. *Physical Review X*, *1*(2), Article 021006.
<https://doi.org/10.1103/PhysRevX.1.021006>
