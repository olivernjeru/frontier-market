# Institutional design sources

## Abstract

`frontier_market` simulates FME, a fictional stock exchange. FME's companies, securities,
prices and participants are invented, but its rulebook is not: it follows the rules of
Kenya's capital markets, and the dates on which they changed, across ten eras from the
dealer market before 1954 to the present. This document gives the source of every
institutional rule and parameter FME applies: the eras, trading rules, settlement and
buy-in, securities lending and short selling, fees, levies and taxes, corporate actions
and indices, listings and delistings, anti-money laundering, the market calendar and the
participants. Each entry names its source, the edition checked, and a status: FME follows
the source, simplifies it, differs from it, or uses a stylized value that no source sets.
The sources are first the official texts: the trading rules of the Nairobi Securities
Exchange (NSE), the regulations and guidelines of the Capital Markets Authority (CMA), the
rules and procedures of the Central Depository and Settlement Corporation (CDSC), and the
statutes on tax, anti-money laundering and public holidays. Historical studies and reports
date the rules whose official text was not found. A citation here justifies a design
choice. It does not validate a result: no output of the simulator is a statement about the
NSE or any other real market.

## How to read this document

**FME is fictional.** Its currency (FMU), tickers, companies, securities, index levels,
participants and prices are invented, and no real market data is used anywhere in the
package. FME is not the NSE and is not a replica of it. FME, CMR and CDR are the
simulator's names for its own fictional exchange, regulator and depository. FME has no
rulebook of its own: every trading rule the code or the documentation cites is a rule of
the NSE's *Trading Rules for Equity Securities*, cited as R2025 or R2023 (see Editions,
below), and every other institutional value is cited to its own source here. A value no
source sets is FME's own design and is labeled stylized. FME routes no orders, connects
to nothing and gives no investment, legal or financial advice.

**Each entry carries a status:**

| Status | Meaning |
| :--- | :--- |
| follows | FME applies the rule as the source states it. |
| simplified | FME applies a simpler form of the rule; the entry says how. |
| differs | FME's value differs from the source; the entry gives both. |
| stylized | No source sets the value; it is a design choice, and a variable for experiments. |

**A citation justifies a design; it does not validate a result.** No output of the
simulator is a statement about the NSE or any real market.

**Units.** Amounts the sources state in Kenya shillings (KES) carry over to FMU with the
same number: a block trade's KES 3 billion is 3 billion FMU.

**Editions.** Rules change. Each entry names the edition it was checked against. The NSE's
*Trading Rules for Equity Securities* are cited as R2025 (amended July 2025) and R2023
(amended January 2023); a rule number without an edition holds in both. R2025 still uses
some R2023 numbers in its own cross-references.

## Method

The entries were compiled from the code. Every institutional rule and parameter a run
reads, each era field, dated schedule, fee or tax rate and rule constant
(`core/regulatory/era_profile.py` and the modules each entry names), was traced to the
source that sets it, or labeled stylized where none does.

Each entry was checked against the source itself, not a search summary or an abstract:

- **Official texts** were read in official copies: the exchange's trading rules,
  guidelines and index ground rules as it publishes them; the regulator's guidelines,
  annual reports and statistical bulletins; the depository's rules and procedures; and
  statutes and regulations in their Kenya Law consolidations or gazetted texts. A rule cited
  by number is cited from the edition named.
- **A dated change**, such as a new fee schedule, a tax rate or a settlement cycle, is dated
  by the instrument that made it where that instrument was found; otherwise by a history or
  report that records it, or by a stylized date. The entry says which.
- **A legal notice with no commencement clause** comes into operation "on the date of its
  publication in the Gazette" (the Statutory Instruments Act, 2013, section 23(1); before
  25 January 2013, "on the day of publication", the Interpretation and General Provisions
  Act, Cap. 2, section 27(1)). A notice is printed in a dated Kenya Gazette supplement and
  listed later in a weekly issue; no text or decision found says which date is meant, and
  Kenya Law uses both. FME dates each such notice by its supplement's own date, except
  Legal Notices 125 of 2002 and 88 of 2012, whose supplements' dates were not found: they
  take the date of the issue that lists them (section 5.1).
- **Published studies and reports** were read at the page or table cited.

Where FME's value is not the source's, the entry gives both. Where two sources disagree,
the entry gives both and says which FME follows. Where a source gives only a month or a
year, FME applies its first day, and the entry says so.

Published works are cited author-date in APA 7 form, each linked to its entry under
References. Official texts are cited as their source cites them: by title, chapter or legal
notice, and rule or paragraph.

The tables beside the two figures (sections 1.2 and 5) are drawn from the package by
`docs/build_figures.py`, and a test fails when a table no longer matches what the package
computes. The rest is prose: it was checked against the code and the sources, and no test
re-checks it.

## 1. The eras

### 1.1 Era boundaries

FME's rulebook changes on dates that follow the development of Kenya's market
(`core/regulatory/era_profile.py`, `ERA_PROFILES`).

| Era (`era_id`) | Dates in FME | Stage, and its source |
| :--- | :--- | :--- |
| `pre_1954` | to 31 December 1953 | Shares dealt "on a gentleman's agreement with no physical trading floor" (NSE, "Our story"). |
| `1954_1974` | 1 January 1954 to 31 December 1974 | The exchange registered in 1954 as a voluntary association of stockbrokers (NSE, "Our story"; [Ngugi, 2003a, p. 7](#ref-ngugi2003a)), trading by call-over ([Ngugi, 2003a, pp. 12-13](#ref-ngugi2003a)); a regional market listing companies and governments of Kenya, Tanzania and Uganda (NSE, "Our story"). |
| `1975_1989` | 1 January 1975 to 14 December 1989 | A domestic market after the East African Community's collapse, which the exchange's history dates to 1975 (NSE, "Our story"), as does [Ngugi (2003a, p. 23; 1975-76 in its chronology, p. 50)](#ref-ngugi2003a). Simplified: the sources give the year, and FME starts the era on its first day. |
| `1989_2001` | 15 December 1989 to 31 December 2001 | A statutory regulator: the Capital Markets Authority Act (Cap. 485A), assented to on 13 December 1989 and commenced on 15 December 1989; the CMA was constituted in January 1990 (NSE, "Our story"). Floor open outcry from November 1991 ([Ngugi, 2003a, p. 28](#ref-ngugi2003a)). |
| `2002_2006` | 1 January 2002 to 10 September 2006 | The statutory fee schedule from 19 July 2002 (section 5.1); the central depository commissioned on 10 November 2004 (NSE, "Our story"). The era's 1 January start is stylized: what changes on 19 July 2002 is dated in the fee schedule. |
| `2006_2013` | 11 September 2006 to 31 December 2013 | Electronic continuous trading, live on 11 September 2006 (NSE, "Our story"). |
| `2014_2021` | 1 January 2014 to 6 October 2021 | Formal market makers (FME's date; stylized). |
| `2021_2022` | 7 October 2021 to 31 December 2022 | Share buybacks, from the date of the CMA's guidelines (section 6.1). |
| `2023_2025` | 1 January 2023 to 7 August 2025 | R2023: the block-trade board, and odd lots of 1 to 99 shares on their own board. |
| `post_july_2025` | from 8 August 2025 | R2025: a board lot of one security and no odd-lot board. The exchange applied the change from 8 August 2025 ([Ndung'u, 2025](#ref-ndungu2025), reporting the exchange's announcement). |

Rules that change inside an era are dated on their own, not by the era: the settlement
cycle, the end of physical settlement, foreign access and the dividend withholding rates
(`era_profile.py`, the dated schedules; section 1.2), the tick table and the session hours
(sections 2.1 and 2.2).

### 1.2 The era table, field by field

| Field | FME's values | Source and status |
| :--- | :--- | :--- |
| `matching_mode` | OTC dealer before 1954; call-over from 1954 to 10 September 2006; continuous order book from 11 September 2006 | Follows the stages above. Simplified: floor open outcry (from November 1991) is modeled as call-over. |
| Settlement cycle (`SETTLEMENT_CYCLE_SCHEDULE`, dated) | T+14 before 1954; T+7 from 1954; T+5 from 1 August 2000; T+4 from 10 November 2004; T+3 from 4 July 2011 | T+14 is stylized. [Ngugi (2003b, p. 35)](#ref-ngugi2003b) codes the cycle before delivery versus payment as T+7, and transfers took "a week or two" as late as 1998 ([Ngugi, 2003a, p. 30](#ref-ngugi2003a), citing the NSE Annual Report 1998): simplified, FME applies T+7 back to 1954. Five-day settlement began with delivery versus payment on 1 August 2000 ([Ngugi, 2003a, p. 31](#ref-ngugi2003a)): follows. The cycle moved from T+4 to T+3 on 4 July 2011 (NSE, "Our story"): follows; no source found dates the start of T+4, so FME's 10 November 2004, the depository's commissioning, is stylized. T+3 is the current rule (R2025 6.7.1; R2023 6.8.2). The run loop and the order book read the same schedule. |
| Physical settlement (`DEMATERIALIZED_FROM`, dated) | before 10 November 2004 | Follows: the central depository was commissioned on 10 November 2004 (NSE, "Our story"). |
| `min_board_lot`, `has_odd_lots_board` | 1 before 1954; 100 with an odd-lot board from 1954 to 7 August 2025; 1 without one from 8 August 2025 | Follows R2023 6.3 and 6.4 (a 100-share lot; odd lots of at most 99 on their own board) and R2025 6.3.1-6.3.3 (one security), from the day the exchange applied the change. Simplified: FME applies the 2023 values back to 1954. |
| `has_block_trade_board` | from 2023 | Follows R2023 (Rule 6.5.3) and R2025 (Rule 6.4.3); stylized before 2023. |
| `has_formal_market_makers` | from 2014 | Stylized date. R2025 defines a market maker as a person appointed for a security under the exchange's rules, and Rule 5.11 binds their orders to those rules. A formal market maker's capital (100 million FMU, 30 million FMU of it liquid) and quoting obligations (a 5 % maximum spread, a 100-share minimum quote held at least 5 minutes, quotes present 80 % of continuous trading; `core/agents/formal.py`) are FME's own stylized values; no source is cited for them. |
| `has_statutory_regulator` | from 15 December 1989 | Follows: the statute commenced on 15 December 1989 (above). |
| Foreign investors (`FOREIGN_INVESTORS_FROM`, dated) | from 1 January 1995 | Follows: restrictions on foreign portfolio investment on the exchange were lifted in January 1995 ([Ngugi, 2003a, p. 34](#ref-ngugi2003a)); the source gives the month, and FME applies its first day. |
| `regional_listings` | 1954 to 31 December 1974; they delist on 1 January 1975 | Follows (section 7.2). |
| `normal_board_limit_pct` | 15 % from 1954 to 10 September 2006; 10 % otherwise | On the floor a quotation moved at most 15 % from the opening bid or offer in a day ([Ngugi, 2003a, p. 29](#ref-ngugi2003a), citing the 1997 rules): follows from November 1991; simplified back to 1954. Rule 5.10.1 (10 %) from 11 September 2006; stylized before 1954 (section 2.1). |
| Dividend withholding (`RESIDENT_DIVIDEND_WHT_SCHEDULE`, `NONRESIDENT_DIVIDEND_WHT_SCHEDULE`, dated) | resident: 15 % to 31 May 1992, 10 % from 1 June 1992, 7.5 % from 1 June 1995, 5 % from 1 June 1996; non-resident: 15 % to 1988, 10 % from 1989, 15 % from 25 April 2020 | Section 5.3. |
| `listing_rate`, `delisting_rate` | annual rates by era | Follows (section 7.1). |
| `typical_listed_count` | the era's mean listed count | Section 7.3. |
| `buybacks_permitted` | from 7 October 2021 | Follows: the date of the CMA's guidelines (section 6.1). |
| `spread_multiplier`, `impact_multiplier`, `no_trade_probability` | highest before 1989; the multipliers fall to 1.0 from 8 August 2025, the no-trade probability to 0.0 from 11 September 2006 | Stylized. In the run loop the multipliers price continuous-era fills (with the 2006 tick table) and the dealer market's half-spread, which takes no tick; a call clears at one price with no spread, so the floor's ticks and the spread multiplier never meet |

The chart draws five of these rules from 1954 to 2025 as a run applies them: each is read
for every day with the lookup a run uses, and the call-over years are shaded. Before 1954
every value is stylized, which a chart cannot show, so the chart and its table start in 1954;
the field table above gives the earlier values. The table gives each rule's value on
1 January 1954 and each change after it.

![FME's dated rules, 1954 to 2025](figures/rules.png)

<!-- BEGIN GENERATED: rules -->

| From | Rule | Value |
| :--- | :--- | :--- |
| 1 January 1954 | Matching mechanism | call-over |
| 1 January 1954 | Daily price limit, normal board | 15 % |
| 1 January 1954 | Settlement cycle | T+7 |
| 1 January 1954 | Board lot | 100 shares |
| 1 January 1954 | Dividend withholding tax | 15 % residents, 15 % non-residents |
| 1 January 1954 | Trading session | 10:00 to 12:00 |
| 1 January 1989 | Dividend withholding tax | 15 % residents, 10 % non-residents |
| 1 June 1992 | Dividend withholding tax | 10 % residents, 10 % non-residents |
| 1 June 1995 | Dividend withholding tax | 7.5 % residents, 10 % non-residents |
| 1 June 1996 | Dividend withholding tax | 5 % residents, 10 % non-residents |
| 1 August 2000 | Settlement cycle | T+5 |
| 10 November 2004 | Settlement cycle | T+4 |
| 11 September 2006 | Matching mechanism | continuous order book |
| 11 September 2006 | Daily price limit, normal board | 10 % |
| 11 September 2006 | Trading session | 10:00 to 13:00 |
| 1 February 2008 | Trading session | 09:00 to 15:00 |
| 4 July 2011 | Settlement cycle | T+3 |
| 25 April 2020 | Dividend withholding tax | 5 % residents, 15 % non-residents |
| 8 August 2025 | Board lot | 1 share |

<!-- END GENERATED: rules -->

## 2. Trading rules

### 2.1 Prices: ticks, daily limits and halts

| Rule | FME | Source | Status |
| :--- | :--- | :--- | :--- |
| Tick size, from 11 September 2006 | six price bands: below 5, 0.01; 5 to below 10, 0.02; 10 to below 50, 0.05; 50 to below 500, 0.25; 500 to below 1,000, 1.00; 1,000 and above, 5.00 (`core/regulatory/tick_sizes.py`, `TICK_TABLE`) | Rule 5.9, "Bidding Advance and Dealing Spreads" | follows. Simplified: FME applies the R2023 table from the start of automated trading (earlier editions were not read) |
| Tick size, before 11 September 2006 | four bands: below 20, 0.05; 20 to below 50, 0.25; 50 to below 100, 0.50; 100 and above, 1.00 (`FLOOR_TICK_TABLE`) | the floor's dealing spreads: 5 cents below KSh 20, 25 cents for KSh 20-50, 50 cents for KSh 50-100, 100 cents over KSh 100 ([Ngugi, 2003a, p. 29](#ref-ngugi2003a), citing the 1997 rules) | follows for the open-outcry floor. Simplified: FME applies the table back to 1954 (no earlier table was found), and at exactly 50 and 100 it takes the higher band, as Rule 5.9 does, where the source's wording leaves the boundary open |
| Daily limit | 10 % of the previous session's average price; 15 % in the call-over eras (1954 to 10 September 2006, `EraProfile.normal_board_limit_pct`), in the order book, the generator's clamp and the call-over clearing; 5 % on the recovery board | Rules 5.10.1 and 5.10.2; on the floor from November 1991, quotations moved at most 15 % from the opening bid or offer in a day, and none stood more than six spreads from the last ([Ngugi, 2003a, p. 29](#ref-ngugi2003a), citing the 1997 rules) | follows from 2023 and on the floor; simplified: the floor's 15 % back to 1954, and the 2023 values from 11 September 2006 (earlier editions were not read). The six-spread band is not modeled: differs |
| Exemptions | a newly listed security trades without limits on its first day; a session in which the issuer announces results or material information, the first session ex entitlement and a security untraded for over three calendar months trade without the daily limit (`PriceLimitRules.exempt_from_limits`, `start_new_session`) | R2025 7.7.2 and 5.10.5(i)-(iii) | follows. The synthetic generator lifts its own clamp on the issuer's announcement days (its firm-scope news), on the daily path and at the intraday path's bars and auction prints; an entitlement's price adjustment is applied after the clamp, so the ex-date needs no exemption there; block trades have their own band (section 2.6). The order book's announcement and ex-date exemptions are declared by the caller: no order-book run produces announcements |
| Security halt | the security halts for the rest of the session, its pending orders on every board are purged, and the next session trades it without the daily limit (`Simulator.halt_security`) | R2025 6.10.4-6.10.6 | follows. No run triggers one |
| Market halt | the session's first INDEX-20 fall of more than 5 % halts the market for 30 minutes: from the previous close until continuous trading starts (the opening auction's prints included), from the session's opening value after (`Simulator.attach_index_engine`) | R2025 9.4.1(ii): a fall of more than 5 % "at the opening session compared to its closing value or during the continuous session compared to its opening value"; the halt lasts at most 30 minutes | follows; the halt lasts the rule's maximum |

**What the literature says the limits do.** [Kim and Rhee (1997)](#ref-kim1997), on the Tokyo Stock
Exchange: the evidence supports volatility spillover, delayed price discovery and trading
interference, which suggests that price limits may be ineffective. [Cho et al. (2003)](#ref-cho2003), on intraday data from the Taiwan Stock Exchange, report a statistically and
economically significant acceleration of prices toward the upper limit and weak evidence
of acceleration toward the lower one, which they present as the first empirical
verification of the magnet effect.

**A consequence for calibration.** A daily limit truncates extreme daily moves, so daily
excess kurtosis stays near zero whatever the data-generating process. That is a property
of a price-limit market, not a defect of the generator, and it is why the daily stylized
fact used for calibration is volatility clustering, which the limit does not erase, while
fat tails are measured intraday (`synthetic/calibration.py`, `StylizedFactTargets`).

**Why tick size is a first-class variable.** [Angel (1997)](#ref-angel1997) argues that a large relative
tick gives dealers an incentive to make markets and investors an incentive to supply
liquidity with limit orders, despite placing a high floor under the quoted spread, and
that companies split their stock so that the mandated tick stays optimal relative to the
price.

### 2.2 Sessions, the opening auction and matching

| Rule | FME | Source | Status |
| :--- | :--- | :--- | :--- |
| Session hours (`SESSION_HOURS_SCHEDULE`, dated) | 10:00-12:00 from 1954 to 10 September 2006; 10:00-13:00 from 11 September 2006; 09:00-15:00 from 1 February 2008; 09:00-15:00 for the dealer session before 1954 | the exchange traded 10:00-12:00 before 11 September 2006, 10:00-13:00 after, and 09:00-15:00 from 1 February 2008 (NSE, "Our story"); the floor traded 10 am to noon ([World Bank, 2002, pp. 30 and 56](#ref-worldbank2002)) | follows from November 1991. Simplified: the floor's day is applied back to 1954, when brokers met daily at 9:30 am for the call-over ([Lukasiewicz, 2025, p. 10](#ref-lukasiewicz2025)). Stylized: the hours before 1954 |
| Sessions | pre-trading from 15 minutes before the open; opening auction from the open to 30:59 minutes after it; regular trading to the close; a close and correction window of 15 minutes: 08:45, 09:00, 09:31, 15:00 and 15:15 at the current hours (`core/regulatory/trading_sessions.py`, `session_times_on`) | R2025 6.1.3 and 7.5.2 | follows at the current hours. Stylized: the same offsets at the 2006-2008 hours, and the call-over eras' morning and closing calls at the day's open and close; the OTC era is open for dealer trading all session. The synthetic intraday bars follow the same hours, with the per-bar volatility scaled so a shorter day carries the same daily variance (stylized) |
| Order entry in pre-trading | not accepted | R2025 7.1.2 | follows. Cancellation in pre-trading is not restricted (Rule 7.1.3 lets the exchange cancel GTC and GTD orders then) |
| Opening auction | one price that maximizes matched volume, within the daily limits; ties go to the price nearest the reference | R2025 7.2.4-7.2.5 | follows; the tie rule is stylized |
| Call-over clearing (1954 to 10 September 2006) | the same maximum-volume rule, once per call, within the day's limit | the call-over itself ([Ngugi, 2003a, pp. 12-13](#ref-ngugi2003a)); on the floor a deal was done only when the bid was within two spreads of the offer (p. 29) | the clearing rule is stylized; FME does not apply the two-spread rule |
| Matching | price, then time; a market order's unfilled balance expires; a market-to-limit order's balance rests as a limit order at its average fill price | R2025 7.4.1-7.4.8 | follows; the resting price is stylized (Rule 7.4.8 does not state it) |
| Self-trades | prevented (`OrderBook.enable_self_trade_prevention`, on by default) | R2023 6.6.3; R2025 6.5.2 | follows |

### 2.3 Orders

| Order | FME | Source | Status |
| :--- | :--- | :--- | :--- |
| Immediate or cancel | fills what it can, cancels the rest | Rule 5.1 | follows |
| Good till canceled | expires at the close of the last trading day not later than 30 calendar days after its input date | Rule 5.2: canceled "not later than 30 days from the date on which it was input" | follows |
| Good till date, day order | until the date given; until the end of the session | Rules 5.3 and 5.4 | follows |
| Iceberg | at least 25 % of the quantity shown | Rule 5.5.1 | follows |
| Minimum fill limit order (MFLO) | executes as a market order; its stated minimum (`Order.min_quantity`, one share by default) fills on entry or nothing does; the remainder rests as a limit order at its price | Rule 5.7 | follows; the resting price is FME's (Rule 5.7.2 says "a regular limit order") |
| Minimum fill market order (MFMO) | executes as a market order; its stated minimum fills on entry or nothing does; the remainder expires | Rule 5.6 | follows |
| Market if touched (MITO) | parked until the last traded price touches its trigger (`stop_price`; a buy when the price falls to it, a sell when it rises to it), then entered as a market order | Rule 5.8: held "until a certain price condition is met", then "entered in to the order book" | follows; the direction of the condition is FME's |
| Fill or kill, stop, stop-limit | available | not in the rules | stylized |
| Market orders after a session without trades | refused on the trading system (from 11 September 2006): every market-type order (market, market-to-limit, MFMO, MFLO, MITO) for a security with no trade in the previous session, a new listing apart (`PriceLimitRules.market_orders_refused`) | R2025 5.10.7: where no trade was concluded in the previous session (Rule 5.10.3), the trading system accepts no market order | follows; the order types counted are FME's reading |

### 2.4 Reference and closing prices

| Rule | FME (`core/regulatory/reference_price.py`) | Source | Status |
| :--- | :--- | :--- | :--- |
| Reference price | the session's volume-weighted average price | R2025 7.6.1-7.6.4 | follows |
| No trade | the previous reference | R2025 7.6.2 and 7.6.5 | follows |
| Fewer than 100 shares | the closing price stays at the previous average | R2025 7.6.6 | follows |
| Rounding and limits | rounded to the tick; clamped to the daily limits | none | stylized |
| ETF | the session's last trade; in a session without trades, the mid of the market makers' best firm quotes (`ReferencePriceEngine.mark_etf`, `set_etf_firm_quotes`) | R2025 7.8.1: the last traded price on the normal board; 7.8.2: the market makers' firm quotes "shall be factored to determine the closing price" | follows 7.8.1; simplified for 7.8.2 (FME takes the quotes' mid). No FME security is an ETF unless a study marks one |

The reference-price engine applies these rules when a study attaches it; the order-book
path's default close is the session's last trade.

### 2.5 Boards and board lots

FME's boards are the normal board, the recovery board, the block-trade board, the buy-in
board, the bulletin board and, until 7 August 2025, the odd-lot board
(`core/regulatory/board_lots.py`). They follow R2025 6.2-6.4 and, for odd lots, R2023
6.3-6.4. The recovery board's band is 5 % (Rule 5.10.2), and a security placed on it stays
there for the run. Board lots: section 1.2.

The July 2025 change was made for retail access: shares trade in multiples of one, the
odd-lot board is discontinued and every trade executes in the main order book ([Ndung'u, 2025](#ref-ndungu2025)). The rule that the closing price changes only when at least 100 shares trade
remains (R2025 7.6.6).

### 2.6 Which trades set the average price, and block trades

**FME value:** normal and recovery-board trades set a security's average price (its
session close and the one-month block-trade reference); odd lots, buy-ins and block trades
do not. Block trades must fall within 30 % of a rolling one-month average price. The
sources, R2023 and R2025:

- Odd lots: "the price of a security on the Odd Lots Board shall not be taken into account
  in determining the equity average price" (R2023 5.10.1); odd-lot transactions are not
  counted for the index, the reference price or market capitalization (R2023 7.6.6).
  R2025 has no odd-lot board.
- Buy-ins: buy-in board transactions "shall not affect the average price of the affected
  security" (R2023 6.5.1.7; R2025 6.4.1.7).
- Block trades: they are reported "as off market transactions and shall not affect the
  market statistics with the exception of the total market turnover" (R2023 6.5.3.6;
  R2025 6.4.3.6), and must be concluded "within a 30 % range based on the average price of
  the affected security for the last one month" (R2023 6.5.3.3; R2025 6.4.3.3).
- Recovery board: a security on it moves at most 5 % from "the equity average price as
  determined during the previous session" (R2025 5.10.2), so its own trades set that
  price.

A block trade is a sale worth more than KES 3 billion of at least 5 % of the issuer's
shares, or worth less than KES 3 billion of more than 15 %, in both cases at most 24.99 %
(R2025 6.4.3.2). FME applies the test as written, so a sale worth exactly 3 billion FMU
meets neither path. The rules do not say
how the one-month average is weighted or how many sessions make a month: FME
volume-weights it over 21 trading sessions (stylized).

### 2.7 Market segments

FME lists each security on one of four segments (`core/regulatory/listing_segment.py`):
main and growth, each restricted or unrestricted. They follow the NSE's Main Investment
Market Segment (MIMS) and its growth segment, each with restricted and unrestricted
boards (R2025 6.2.1-6.2.2, where the growth segment is the Small and Medium Enterprise
Market Segment). The exchange split its market into MIMS, an alternative segment (AIMS) and
the Fixed Income Securities Market Segment (FISMS) in 2001, and launched the Growth
Enterprise Market Segment (GEMS) on 22 January 2013 (NSE, "Our story"). FME carries the
restricted and unrestricted labels but enforces no foreign-ownership cap on either.

### 2.8 Direct market access

| Rule | FME | Source | Status |
| --- | --- | --- | --- |
| High-frequency and algorithmic trading | from 1 October 2019, a world generated with intraday bars under 60 seconds logs a notice (`timeline.hft_prohibited_for_date`, read by `SyntheticMarket.generate`); nothing is enforced, and both cadences run | the NSE's *Direct Market Access Guidelines* (October 2019), 8.1.4: "The DMA Facility shall not be used for High-Frequency and/or Algorithmic trading." | simplified: the guideline restricts trading through the direct market access facility, not all trading; the source gives the month, not a day, and FME applies its first day |

## 3. Settlement and buy-in

| Rule | FME (`core/settlement/`) | Source | Status |
| :--- | :--- | :--- | :--- |
| Cycle | T+3 business days, counted with the market calendar (section 9) | R2025 6.7.1: "All transactions shall be settled by T+3" (R2023 6.8.2) | follows; earlier dates in section 1.2 |
| Participants' ledger | bought shares become sellable, and sale proceeds spendable, at T+N business days (`Account.settlement_day_count="business"`, `Account.lock_sale_proceeds=True`, the defaults) | the same rule | follows. A study can count calendar days or credit proceeds on the fill |
| Buy-in trigger | 11:30 on the settlement day | R2025 6.4.1.1 (R2023 6.5.1.1); R2025 6.7.2 (R2023 6.8.3) gives "before the commencement of trading on T+3 9.00 am" | follows 6.4.1.1 |
| Buy-in price | 2 % above the previous session's average price or the prevailing market price (the main-board price), whichever is higher; for a security trading without the daily limit, the best bid on the normal board in the market price's place | R2025 6.4.1.4: at least 2 % above "the previous average price ... or the prevailing market price, whichever is higher"; 6.4.1.5 | follows |
| Unexecuted buy-in | the obligation is rescinded (`SettlementStatus.RESCINDED`) | R2025 6.4.1.6: the depository rescinds the transaction and the defaulting participant is disciplined | follows; the discipline is not modeled. A buy-in fails only when a study supplies the seller pool and it is empty |
| Buy-in trades | do not set the average price | section 2.6 | follows |

## 4. Securities lending and short selling

The sources are the Capital Markets (Securities Lending, Borrowing and Short-selling)
Regulations, 2017 (Legal Notice 295 of 2017, in Kenya Gazette Supplement No. 191 of 29
December 2017), and the CDSC's lending framework: its Securities Lending and Borrowing
Rules, 2022, its SLB Operational Procedures, 2022, its answers to the questions of its
April 2021 webinar, and its SLB Finance Model.

| Rule | FME (`core/slb/`) | Source | Status |
| :--- | :--- | :--- | :--- |
| Covered short selling | a short sale needs a matched borrow first | Regulation 12(2) | follows |
| Declaration | every short sale is declared | Regulation 15(1) | follows |
| Disclosure | a short position reaching 5 % of the shares in issue is flagged (`ShortSellingManager.check_disclosure_threshold`) | Regulation 16(1) | follows |
| Position cap | each participant's short position in a security is at most 10 % of the shares in issue | Regulation 16(3): a participant and related persons hold at most 10 % | follows; simplified: FME has no related persons, so each participant stands alone |
| Suspension and price controls | short selling can be suspended for a security or for all (`ShortSellingManager.suspend_ticker`) | Regulation 17: the CMA may suspend short sales or impose price controls, and reviews them at least once a week | simplified: price controls and the weekly review are not modeled |
| Start | short selling from 29 December 2017 | the regulations have no commencement clause (regulation 1 is citation only); made on 27 November 2017, they are printed in Kenya Gazette Supplement No. 191, a special issue dated 29 December 2017 (Legislative Supplement No. 96), and the weekly issue of 12 January 2018 lists them (the National Treasury's letter of 17 January 2018: they "appeared in the Kenya Gazette of 12th January, 2018"). FME uses the supplement's date (Method) | follows |
| Eligible securities | INDEX-20 constituents | Procedure 6.1: the NSE 20 Share Index constituents | follows |
| Size and term | at least 100 shares; 1 to 365 days | Procedures 7.1 and 8.1 (100 shares); webinar answers, question 7 (1 to 365 days) | follows |
| Central counterparty | a matched loan is novated, the depository standing between lender and borrower | SLB Rules 2022, rule 20(3) | follows |
| Collateral | 110 % of the borrowed value, in cash, marked to market daily | Procedure 7.1.9 (collateral and margin of 110 %); Regulation 8(1) (at least 100 %) and 8(4) (daily revaluation); Procedure 10.4 | follows. Simplified: collateral is cash only, while Regulation 8(3) also allows government securities and other securities the CMA specifies |
| Margin call | a shortfall is charged 1 % of the shortfall, at least FMU 10,000, at once | Procedure 10.4.4: 1 % of the additional collateral, at least KES 10,000, if it is not provided by 12:00 the next day; the agreement is wound up by 10:00 the day after (10.4.5) | simplified: no deadline and no wind-up |
| Fees | borrower: 0.20 % depository levy, 0.30 % agent commission and 0.05 % guarantee-fund levy on the borrowed value, prorated by days / 365; lender: 7 %, 8 % and 1 % of the lending fee | Procedure 15(B); the Finance Model prorates the borrower's 0.55 % in the same way | follows |

## 5. Fees, levies and taxes

FME charges a layered statutory stack (`frictions/fees.py`, `config/market_data/fees.yaml`):
brokerage commission subject to a cap, VAT on the commission, an exchange transaction
levy, a regulator levy, a depository fee and the investor-protection contributions, with
the stamp duties of each era. The structure is Kenya's. The access fee an exchange
controls is small relative to the statutory and intermediary costs above it, so a
mechanism-design study that leaves out the stack overstates what fee policy can achieve:
FME's retail cost of about 2 % a side is dominated by that base.

The chart shows what a trade of 100,000 FMU costs from 1954 to 2025 at the schedule's maximum
brokerage, which is what a retail seat pays, by component: a buy above a sell. 100,000 FMU is
the top of the statutory schedule's first band from 19 July 2002. The fee engine prices the
trade at every date its charges can change, and the table gives the cost on 1 January 1954
and at each change, in percent of the trade. A cell with two values gives a buy's cost, then a
sell's.

![The cost of a 100,000 FMU trade, 1954 to 2025](figures/trading-cost.png)

<!-- BEGIN GENERATED: trading-cost -->

| From | Brokerage | VAT on brokerage | Stamp duties | Statutory levies | Certificate handling | Buy | Sell |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 January 1954 | 2.00 | 0.00 | 1.00 / 0.00 | 0.00 | 0.10 | 3.10 | 2.10 |
| 1 January 1958 | 2.00 | 0.00 | 1.01 / 0.01 | 0.00 | 0.10 | 3.11 | 2.11 |
| 1 January 1966 | 1.50 | 0.00 | 1.01 / 0.01 | 0.00 | 0.10 | 2.61 | 1.61 |
| 1 December 1967 | 1.50 | 0.00 | 0.51 / 0.01 | 0.00 | 0.10 | 2.11 | 1.61 |
| 14 June 1985 | 1.50 | 0.00 | 1.02 / 0.02 | 0.00 | 0.10 | 2.62 | 1.62 |
| 1 January 1989 | 2.50 | 0.00 | 1.02 / 0.02 | 0.00 | 0.10 | 3.62 | 2.62 |
| 7 June 1990 | 2.50 | 0.00 | 0.02 | 0.00 | 0.10 | 2.62 | 2.62 |
| 1 January 1995 | 1.70 | 0.00 | 0.02 | 0.00 | 0.10 | 1.82 | 1.82 |
| 1 July 1995 | 1.70 | 0.00 | 0.02 | 0.02 | 0.10 | 1.84 | 1.84 |
| 1 July 1997 | 1.70 | 0.00 | 0.02 | 0.16 | 0.10 | 1.98 | 1.98 |
| 19 July 2002 | 1.80 | 0.00 | 0.02 | 0.28 | 0.10 | 2.20 | 2.20 |
| 29 October 2004 | 1.78 | 0.00 | 0.02 | 0.32 | 0.10 | 2.22 | 2.22 |
| 10 November 2004 | 1.78 | 0.00 | 0.02 | 0.32 | 0.00 | 2.12 | 2.12 |
| 26 February 2016 | 1.76 | 0.00 | 0.02 | 0.34 | 0.00 | 2.12 | 2.12 |
| 25 April 2020 | 1.76 | 0.25 | 0.02 | 0.34 | 0.00 | 2.37 | 2.37 |
| 1 January 2021 | 1.76 | 0.28 | 0.02 | 0.34 | 0.00 | 2.40 | 2.40 |
| 16 December 2021 | 1.76 | 0.00 | 0.02 | 0.34 | 0.00 | 2.12 | 2.12 |

<!-- END GENERATED: trading-cost -->

### 5.1 The statutory schedule from 19 July 2002

- *The 2002 schedule.* The Capital Markets (Licensing Requirements) (General) Regulations,
  2002 (Legal Notice 125 of 2002), Fifth Schedule, paragraph 2, as made: Kenya Gazette
  Supplement No. 65, listed in the Kenya Gazette, Vol. CIV, No. 48, of 19 July 2002; Kenya
  Law records it as "Commenced on 19 July 2002". The gazetted supplement is not online, so
  its own date was not found, and FME uses the listing date; the Capital Markets
  Authority's and the NSE's published copies agree cell for cell. Up
  to KSh 100,000: net brokerage commission 1.80 %, transaction fees NSE 0.14 % and CMA
  0.14 %, Investor Compensation Fund fees NSE 0.01 % and CMA 0.01 %; above KSh 100,000,
  "Open to negotiation subject to a maximum of 1.5%". The notes: "Stockbrokerage
  commission is net of contribution by the stockbroker of 0.02% to the Investor
  Compensation Fund"; "The Investor Compensation Fund fee payable to the Authority and the
  Exchange is charged on the brokers commission, and does not, therefore increase the cost
  of the investor"; and the odd-lot note: "Stockbrokerage commission shall be limited to
  Kshs 100 for all odd lots transactions up to Kshs 3000 excluding statutory fees. Odd lots
  transaction in excess of Kshs. 3000 shall be charged a commission at the prescribed rate
  of 1.8% excluding statutory fees." The [World Bank (2002, p. 57)](#ref-worldbank2002) lists the same fees.
- *The 2004 schedule.* Legal Notice 119 of 2004, the Capital Markets (Licensing
  Requirements) (General) (Amendment) Regulations, 2004 (Kenya Gazette Supplement No. 67,
  dated 29 October 2004; Kenya Law dates it 5 November 2004, the date of the Gazette that
  lists it; FME uses the supplement's date), substitutes a new Fifth Schedule. Up to KSh
  100,000: net brokerage commission 1.78 %; transaction fees CMA 0.12 %, NSE 0.12 % and
  CDSC 0.06 %; Investor Compensation Fund fees CMA 0.01 % and NSE 0.01 %; above KSh
  100,000, at most 1.5 %. The odd-lot note stays, with 1.8 %. The note that the fund fees
  add nothing to the investor's cost is gone, and FME counts the two 0.01 % fees in the
  investor's cost, as the printed totals of the 2016 schedule do.
- *The amendments of 2010, 2012 and 2013.* The Capital Markets Act, Cap. 485A, Revised
  Edition 2012 [2010], prints the schedule as amended by Legal Notice 189 of 2010, whose
  text was not found, and by Legal Notice 88 of 2012; its note to the schedule cites both.
  Every rate and note of the 2004 equity table is unchanged, and the two 0.01 % fees stand
  under "CMA INVESTOR COMPENSATION FUND %" and "CDSC GUARANTEE FUND %". Legal Notice
  88 of 2012 (made on 27 June 2012; listed in the Kenya Gazette of 17 August 2012),
  regulation 30, only amends three column headings: the NSE's fund column becomes "CDSC
  GUARANTEE FUND". Its supplement's own date was not found (Kenya Law's scan of the
  notice starts without the supplement's cover), so FME uses the listing date; no rate
  depends on it. Legal Notice 112 of 2013, regulation 17, adds private-transfer fees.
- *The 2016 schedule.* Legal Notice 35 of 2016 (made on 23 December 2015; Kenya Gazette
  Supplement No. 21, dated 26 February 2016; Kenya Law dates it 11 March 2016, the date of
  the Gazette that lists it; FME uses the supplement's date). The Kenya Law
  consolidation as at 6 October 2023, the CMA's revision of 26 July 2022 and a revised
  edition of August 2017 agree cell for cell. Up to KES 100,000: net brokerage commission
  1.76 %, NSE 0.12 %, CMA 0.12 %, CDSC 0.08 %, CDSC Guarantee Fund 0.01 %, CMA Investor
  Compensation Fund 0.01 %, maximum total cost to the investor 2.10 %. Above KES 100,000:
  a commission open to negotiation, at most 1.36 %; maximum total cost 1.70 %. The
  gazetted notice (Kenya Subsidiary Legislation, 2016, p. 1522) and all three later copies
  print the NSE cell as "2"; the row totals imply 0.12 %. The odd-lot note keeps
  KSh 100 up to KSh 3,000 and charges 1.76 % above. The schedule sets no minimum
  commission on secondary trades; its only minimum, KES 100, is on the placing commission
  for new issues (paragraph 1(b)(i)). Legal Notice 135 of 2022 (Kenya Subsidiary
  Legislation, 2022, p. 866; Kenya Law dates it 12 August 2022) replaces paragraph 3, the
  fee tables for corporate and government bonds; the equity table is unchanged. Kenya
  Law's consolidation as at 6 October 2023 prints a private-transfer cap of 1.7 % and
  cites this notice in its note to the schedule, but the gazetted notice amends only
  paragraph 3; the August 2017 edition and the CMA's copy of 26 July 2022 print 1.5 %,
  and no gazetted source for 1.7 % was found. FME charges no private-transfer fee.
- *The 2025 Regulations.* The Capital Markets (Licensing Requirements) (General)
  Regulations, 2025 (Legal Notice 197 of 2025, Kenya Gazette Supplement No. 210 of 11
  December 2025, in force that day) revoke the 2002 Regulations (regulation 59). Their
  Fifth Schedule, paragraph 2: up to KES 100,000, net brokerage 1.76 %, NSE 0.12 %, CMA
  0.12 %, CDSC 0.12 %, the two funds 0.01 % each, maximum total cost 2.10 %; above KES
  100,000, at most 1.5 %, maximum total cost 1.70 %. The cells add up to 2.14 % and 1.88 %:
  two of them (CDSC 0.12 %, the 1.5 % cap) disagree with the printed totals, which match
  the 2016 schedule.

**What `fees.yaml` takes from them.** The 2002 schedule from 19 July 2002 (1.80 %, at most
1.5 % above KSh 100,000, the exchange's and the regulator's 0.14 %; the two fund fees,
which the schedule takes out of the broker's commission, are not charged to the
investor); the 2004 schedule from 29 October 2004; the same rates from 17 August 2012,
with the exchange's fund fee renamed the depository's guarantee fund fee; and the 2016
schedule from 26 February 2016, which holds to the present: runs dated after 11 December
2025 use it, as the 2025 table's printed totals do. No archetype carries a minimum
commission. The odd-lot note is in every version from 2002, so the fee engine charges an
odd lot worth up to 3,000 FMU the 100 FMU maximum, and an odd lot worth more the note's
rate (1.8 % to 25 February 2016, 1.76 % from 26 February 2016) at the negotiated discount; the
charge ends with odd lots themselves. Each archetype's brokerage rate is set against the
2016 cap (1.76 %), and a participant pays the same share of the cap in force on the trade
date: retail pays the cap, 1.80 % from 19 July 2002 and 1.78 % from 29 October 2004.

### 5.2 Before 19 July 2002, and the dated duties and VAT

- *Commission before 19 July 2002: the exchange's fixed scales,* the same for every seat.
  Members could not charge less ([Ngugi, 2003a, p. 14](#ref-ngugi2003a): "The Exchange lay down minimum rates
  and any member charging less than the foregoing rate was liable to a fine"); FME charges
  the scale exactly.
  - 1954 rules ([Ngugi, 2003a, Table 2, p. 16](#ref-ngugi2003a), from the NSE Rules and Regulations of 1954 and
    1997; the same column in [Lukasiewicz, 2025, Table 2, p. 9](#ref-lukasiewicz2025)): 10 cents a share below KSh
    1.5 rising to 40 cents for KSh 15-20; 2 % of the consideration above KSh 20; minimum
    KSh 40 on trades of KSh 200-600 and KSh 60 above, at the member's discretion below 200.
    FME applies it from 1920; before 1954 there was no exchange (stylized).
  - 1966 rules ([Lukasiewicz, 2025, Table 2, p. 9](#ref-lukasiewicz2025)): 3 cents a share below KSh 1, 5 cents to
    KSh 2.5, then 10, 15, 20, 25 and 30 cents; 1.5 % above KSh 20; minimum KSh 20 on KSh
    200-600 and KSh 40 above. From 1 January 1966 (the source gives the year) to 1988.
  - 1989 rules ([Ngugi, 2003a, Table 2](#ref-ngugi2003a)): 15-55 cents a share; 2.5 % above KSh 20; minimum
    KSh 100 on any transaction of KSh 100 or more.
  - 1995 rules ([Ngugi, 2003a, Table 2](#ref-ngugi2003a)): 1.70 % on the first KSh 10 million, 1.50 % on the
    next 40 million, 0.80 % above, read as marginal; minimum KSh 100. From 1 January 1995
    (the source gives the year).
  - Where the price ranges share an endpoint, FME puts it in the higher band, and a price
    of exactly KSh 20 in the percentage. A trade priced by value alone pays the
    percentage.
- *Compensation levies from 1 July 1995* ([Ngugi, 2003a, p. 28 and note 9](#ref-ngugi2003a)): buyers and sellers
  each pay 0.01 % to the exchange's compensation fund and 0.01 % to the investor
  compensation fund; the fund dates from July 1995, and FME dates the exchange's levy with
  it.
- *The regulator's transaction fee from 1 July 1997.* The CMA's accounts list "NSE -
  Transaction fees" in its fee income from the financial year 1997/98 (CMA Annual Report
  1999, note 2), and [Ngugi (2003a, p. 26)](#ref-ngugi2003a) dates the fee structure "gazetted in July 1997".
  No source found states the rate before 19 July 2002; FME charges 0.14 % on each side
  from 1 July 1997 (stylized, the rate and the day) and no exchange transaction fee before
  19 July 2002. The [World Bank (2002, pp. 8 and 28)](#ref-worldbank2002) reports negotiable commissions from
  April 2002; FME keeps the fixed scale until the statutory schedule commenced.
- *Stamp duty on transfers, paid by the buyer.* Stamp Duty Act (Cap. 480), Schedule, item
  12: the person liable is "The purchaser or transferee" (Revised Edition 1982; Kenya Law,
  as at 31 December 2022 and 1 July 2026). The 1982 rate is KSh 5 per KSh 1,000 or part
  above KSh 2,000 (0.5 %). "With the establishment of the East African Community in 1967,
  government stamp duties were set at a rate of 0.5% for Kenya registered companies"
  ([Lukasiewicz, 2025, p. 9](#ref-lukasiewicz2025), citing the Nairobi Stock Exchange Annual 1970, p. 4); the
  treaty was signed on 1 December 1967 ([Ngugi, 2003a, p. 18](#ref-ngugi2003a)). FME: 1 % before that date
  (stylized), 0.5 % from it; 1 % from 14 June 1985 (the Stamp Duty
  (Amendment of Schedule) Order, 1985, Legal Notice 192 of 1985; stylized, since its text
  was not found and the Revised Edition 2009 shows the doubled rate); listed shares exempt
  from 7 June 1990 (Finance (No. 2) Act, 1990, section 63(s), now section 117(1)(k), in
  force on 7 June 1990 under section 1(f)).
- *Stamp duty on contract notes, both sides.* Item 10: KSh 1 up to KSh 2,000, KSh 2 up to
  KSh 10,000, and KSh 2 for every further KSh 10,000 or part (Kenya Law, as at 31 December
  2022 and 1 July 2026); in 1982, 50 cents, KSh 1 and KSh 1. Section 41 requires a note to
  each principal and lets the broker add the duty to the brokerage, so each side pays its
  own; the listed-share exemption covers the transfer, not the note. FME: none before
  1958 (the Act is No. 31 of 1958); the 1982 amounts from 1 January 1958 (stylized before
  1982); the present amounts from 14 June 1985.
- *VAT on brokerage.* None before VAT began on 1 January 1990 (Value Added Tax Act, Cap.
  476). Exempt from then: Cap. 476, Third Schedule, paragraph 13, and the VAT Act, 2013
  (No. 35 of 2013), First Schedule, Part II, paragraph 10. The Tax Laws (Amendment) Act,
  2020 (No. 2 of 2020; assent 25 April 2020) replaced that paragraph with "Tea and coffee
  brokerage services", so brokerage paid the standard rate: 14 % to 31 December 2020
  (Legal Notice 35 of 2020) and 16 % from 1 January 2021 (Legal Notice 206 of 2020).
  *Association of Kenya Insurers v Kenya Revenue Authority* [2021] KEHC 402 (KLR), 16
  December 2021, paragraph 90(a), declared the amended paragraph unconstitutional; FME
  treats brokerage as exempt from that date. [PwC Kenya (2022)](#ref-pwckenya2022) and
  [EY (2022)](#ref-ey2022) read the ruling as covering securities brokerage.
- *No levy on sales.* [PwC Kenya (2015)](#ref-pwckenya2015), a tax alert on the Finance Act, 2015 (assent 11
  September 2015): "The Finance Act scrapped the proposed levy/withholding tax of 0.3%".
- *Physical-settlement cost,* 0.10 % before dematerialization: stylized.
- *Minimum capital and liquid-capital floors* for intermediaries: stylized.

### 5.3 Dividend withholding tax

FME withholds tax on cash dividends at the era's rate, resident or non-resident by the
participant (`simulation/loop.py`).

| Period | FME, resident / non-resident | Source | Status |
| :--- | :--- | :--- | :--- |
| to 1988 | 15 % / 15 % | in the 1974/75 fiscal year the non-resident rate rose from 12.5 % to 15 % and the resident rate to 15 % ([Ngugi, 2003a, p. 21](#ref-ngugi2003a)) | follows from 1974/75; stylized before |
| 1989 to May 1992 | 15 % / 10 % | the withholding tax was made final at 15 % in June 1991 ([Ngugi, 2003b, Table 2, p. 27](#ref-ngugi2003b)) | the resident rate follows; the non-resident 10 % from 1989 is stylized |
| June 1992 to May 1995 | 10 % / 10 % | "Withholding tax reduced to 10%" in June 1992 (the same table) | the resident rate follows, from the first day of the month (simplified) |
| June 1995 to May 1996 | 7.5 % / 10 % | reduced to 7.5 % in June 1995 (the same table) | as above |
| June 1996 to 24 April 2020 | 5 % / 10 % | reduced to 5 % in June 1996 (the same table); Income Tax Act (Cap. 470), Third Schedule, Head B, paragraph 5(e): 5 % on a qualifying dividend, a final tax; paragraph 3(d) read "ten" until 2020 | follows |
| from 25 April 2020 | 5 % / 15 % | the Tax Laws (Amendment) Act, 2020 (No. 2 of 2020; Kenya Gazette Supplement No. 56, 27 April 2020) replaced "ten" with "fifteen" in paragraph 3(d), in force on assent, 25 April 2020 (section 1(b)) | follows |

The same paper's text gives another path: the withholding tax on dividends "was further
reduced during the 1992/93 fiscal year to 5 percent for the local investors and 7.5
percent for non-residents" ([Ngugi, 2003b, p. 14](#ref-ngugi2003b)). FME follows the dated table, the
paper's more specific record, and keeps the non-resident rate at 10 % through the 1990s
(stylized).

### 5.4 Day trading

`fees.yaml`'s day-trading block prices a trade only for a fee engine built with
`is_day_trading=True`, which no run built by `build_scenario` sets. The caller flags a
trade that offsets a position opened the same day; FME pairs no trades. The block follows
the exchange's *Day Trading Operational Guidelines* (the file is dated 1 September 2021),
made under the Capital Markets Act, the Central Depositories Act 2000 and the exchange's
trading rules. Their definition is FME's: "the buying and selling or selling and buying
of shares of the same security on the same account on the same day"; and "Rebates will be
offered on all trade offsetting positions created on the same day". Their table rebates
5 % of the exchange's 0.12 % levy and none of the CMA's 0.12 % or the CDSC's 0.08 %. It
prints the exchange's chargeable levy as "0.0114%"; FME charges 0.114 %, which the 5 %
implies. The rebate is on levies only, so a flagged trade pays the standard trade's
brokerage, VAT and duties.

The exchange launched day trading on 22 November 2021, after the Capital Markets
Authority's approval of 26 October 2021 (its press release of 3 December 2021), and FME's
block starts that day; a flagged trade dated earlier raises `ValueError`. Not modeled: the
exchange waived its whole levy on a day trade's second leg from 6 July 2022, for 30 days,
and extended the waiver to the end of 2022 (its press releases of 6 July and 9 September
2022). No text on the rebate after 2022 was found, and FME keeps the guidelines' 5 %
throughout.

## 6. Corporate actions and indices

### 6.1 Share buybacks

The CMA's *Guidelines on Share Buybacks for Listed Companies* (Gazette Notice No. 12325,
dated 7 October 2021) were codified into the Capital Markets (Public Offers, Listings and
Disclosures) Regulations, 2023 (Legal Notice 172 of 2023, commenced on 27 October 2023),
Part XI. FME's rules are in `core/corporate_actions/buybacks.py`.

| Rule | FME | Regulation (2023) | Status |
| :--- | :--- | :--- | :--- |
| Maximum price | 10 % above the average close of the 30 days ending on each purchase date | 60(a): 10 % above "the weighted price average of the shares during the period of thirty days before the day of the board resolution" | simplified: FME has no resolution date, so it re-checks every purchase against a trailing, unweighted average |
| Minimum price | the nominal value or the market price on the date of the board resolution, whichever is higher (`BuybackProgram.resolution_price`) | 60(b): "the nominal price of the shares or the prevailing market price, whichever is higher, on the date of the board resolution" | follows; simplified: FME takes the program's commencement as the resolution's date |
| Annual limit | 10 % of the class per financial year; treasury shares at most 10 % | 62(1)-(2) | follows |
| Daily volume | at most 25 % of the average daily volume of the preceding four weeks; none in the pre-open session | 63(1)-(3) | follows |
| Timing | complete within 18 months; programs 12 months apart; none in the 14 days before half-yearly or annual statements | 65(a)-(b), 67(1)(a) | follows |
| Delisting after a buyback | at least 75 % of the independent shareholders' votes cast, and at most 10 % against | 69(b) | follows |
| Start | from 7 October 2021 | the guidelines are dated 7 October 2021 | follows |

### 6.2 Dividends and other corporate actions

- **Open orders at a corporate action.** R2025 neither adjusts nor cancels open orders at
  an ex-date. A GTC order lapses no later than 30 days after input (Rule 5.2); the
  exchange may cancel GTC and GTD orders in the pre-trading session (Rule 7.1.3); an
  issuer announcement received during a session halts the security for the rest of it,
  and all its pending orders are purged (Rules 6.10.4 and 6.10.5). FME's default
  (`ex_date_order_policy="stand"`) follows them; `"cancel"` is an opt-in market-design
  alternative.
- **Dividend timing.** Each company's ex-date falls 90-180 days after its December
  year-end and its payment 28-35 days later (`ex_date_delay_days`, `payment_delay_days`).
  The bounds follow two official sources, a thin sample: the 2023 listing regulations,
  Thirteenth Schedule (Continuing Obligations), paragraph 4.1 (an issuer "shall prepare
  and publish an annual report containing audited annual financial statements within four
  months of the close of its financial year"), and the NSE's *2025 Combined Corporate
  Calendar*, where December year-end results fell between 21 February and 30 April, the
  two final-dividend book closures it lists on 30 April and 23 May, payment 28 and 33 days
  after book closure, and payments between 28 May and 31 July. The ex-date stands in for
  the book-closure date.
- **Ex-date price adjustment.** Cash dividend: the adjusted reference price is the
  cum-price minus the dividend. Rights issue: the theoretical ex-rights price,
  (N x cum-price + M x subscription price) / (N + M) for M new shares per N held, which is
  the all-share ground rules' "price of parent minus price of rights / right ratio" with
  the price of rights read as the value of the right to one new share. These are
  arithmetic identities, not rules of one market.

### 6.3 Indices

A divisor adjusted for capital changes, listings and delistings; six-monthly reviews,
reserve lists and replacements as in the exchange's index ground rules
(`core/indices/README.md` lists the rules and FME's assumptions). Base values and base
dates are invented. The ground rules followed:

- *Ground Rules for the Management of the NSE 20 Share Index*, version 1.6 (21 May 2025):
  methodology (geometric mean), eligibility (Section 3), periodic review (Section 4),
  reserve list (Section 5), removal and replacement (Section 6), changes to constituent
  weightings (Section 10).
- *Ground Rules for the Management of the NSE 25 Share Index*, version 1.4 (21 May 2025):
  periodic review, reserve list, removal and replacement.
- *Ground Rules for the Management of the NSE 10 Share Index*, version 2.0 (21 May 2025):
  eligibility and liquidity measures, six-month review, additions and withdrawals.
- *Ground Rules for Generation of NSE All Share Index* (no version or date): maintenance
  methodology (additions on the first day of listing, withdrawals), Appendix I (the index
  divisor and the types of maintenance adjustment).

The index halt is in section 2.1.

## 7. Listings and delistings

### 7.1 Listing and delisting rates

**FME value:** each era carries an annual listing rate and an annual delisting rate per
listed company (`EraProfile.listing_rate`, `delisting_rate`), and
`LifecycleConfig.era_default` turns them into a run's probabilities when
`SyntheticMarket.generate(dynamic_universe=True)` gets no `lifecycle_config`.

**Method.** Rate = events / company-years, where company-years are the listed counts
summed over the period (yearly counts where published, otherwise the mean of the two end
counts times the years). A run sums each trading day's era rate times 1/252 over the
window in which `build_lifecycle` places events (the 10-90 % interior of the horizon), so
a run that crosses eras uses each era's rate for its own days. A security then delists
with probability 1 - exp(-H) for the summed delisting rate H (a constant hazard, the
standard survival-model reading of an annual rate), and lists mid-run with probability
L / (1 + L) for the summed listing rate L, so the expected new listings are L times the
names listed at the start. Event dates stay uniform in the window. Event counts are small
(2 to 39 per period), so each rate is uncertain by tens of percent (a Poisson count of 9
has a standard error of a third of itself).

| Era | Source period | New | Delisted | Company-years | Listing / yr | Delisting / yr |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: |
| `pre_1954` | none (no formal list) | - | - | - | 0 | 0 |
| `1954_1974` | 1954-1979 | 39 | 24 | 1,503 | 2.59 % | 1.60 % |
| `1975_1989` | 1980-1989 | 3 | 3 | 570 | 0.53 % | 0.53 % |
| `1989_2001` | 1990-1998 | 9 | 8 | 517.5 | 1.74 % | 1.55 % |
| `2002_2006` | 2000-2005 | 2 | 3 | 300 | 0.67 % | 1.00 % |
| `2006_2013` | 2006-2013 | 15 | 2 | 450 | 3.33 % | 0.44 % |
| `2014_2021` | 2014-2020 | 8 | 5 | 459 | 1.74 % | 1.09 % |
| `2021_2022`, `2023_2025`, `post_july_2025` | 2021-2025, pooled | 2 | 2 | 329 | 0.61 % | 0.61 % |

**1954-2005: [Ngugi and Njiru (2005)](#ref-ngugi2005), section 2.1 (pp. 4-8).** Listed companies: 46 by
1954 and 50 in 1956 (p. 4); "By 1959, the market had a total of 13 new listings and four
delistings"; in the 1960s "the number of new listings increased to 19 while the number of
delistings rose to 11, such that the total number of listed companies increased from 56 in
1960 to 63 in 1969"; in the 1970s 11 delistings against 7 new listings, "the total number
of firms listed declined from 64 in 1970 to 57 in 1979; two of the delisted firms followed
the breakup of the East African Community" (p. 5); 1980-1989, "only three initial public
offers", and the count "was therefore 57 in 1989, similar to the level in 1980";
1990-1999, "nine (9) new public offers ... of which four (4) were part of the ...
privatization process" (p. 6); "By 1998, the market had 58 companies and 69 securities
listed"; from 2000, two listings (African Lakes, Mumias Sugar), "three companies were
delisted from the year 2000", and "the market has 50 active listed companies" in 2005 (p.
8). How each era's figures are formed:

- `1954_1974`: the three periods 1954-1959, 1960-1969 and 1970-1979 pooled (the decades do
  not break at 1974, so the rate includes 1975-1979: simplified); the 2 delistings that
  followed the regional break-up are left out, since the regional cohort (7.2) carries them.
- `1975_1989`: 1980-1989 (its first five years take this period's rate: simplified). The
  paper gives the offers and the end counts, not the delistings; 57 at both ends with 3 new
  listings implies 3.
- `1989_2001`: 1990-1998, from 57 (1989) to 58 (1998) with 9 new listings, which implies 8
  delistings.
- `2002_2006`: 2000-2005, about 50 listed throughout (the era runs to 10 September 2006).

The paper's numbers are not fully consistent, and the table uses section 2.1 throughout.
Section 3 gives other period totals: 1954-1962, 46 to 57 with 13 new listings and two
delistings (p. 17); 1963-1970, 55 to 63 with 9 new listings and one delisting (p. 19);
1977-1989, 61 to 55 in 1988 (p. 23). Section 2.1's own sums miss by one to three
(56 + 19 - 11 = 64, not 63; 64 + 7 - 11 = 60, not 57). Its Table 1 (p. 7) counts 10 offers
in 1991-1997 against the text's nine for the decade, and some of the decade's offers were
sales of further shares in companies already listed (Kenya Commercial Bank's 1990, 1996
and 1998 offers). The paper's summary, a policy brief
([Kenya Institute for Public Policy Research and Analysis, 2006](#ref-kenyainstituteforpublicpolicyresearchandanalysis2006)), repeats the decade figures. No yearly series of new listings and delistings before 2006 was found; the World
Bank's yearly count of listed domestic companies for Kenya ([World Bank, n.d.](#ref-worldbanknd)) defines a listed company differently and cannot give the flows.

**2006-2025: Capital Markets Authority, Quarterly Statistical Bulletin Q4 2025 (Issue
65/2025).** Table 13 (initial public offers 2006-2025, p. 18), Table 15 (listings by
introduction 2006-2025, p. 19) and Table 19 (listed counters by year, 2005-2025, with the
named delistings, pp. 22-23). New listings by year: 2006, 4 (KenGen, Scangroup, Eveready,
and Equity Bank by introduction); 2007, 2 (Access Kenya, Kenya Re); 2008, 2 (Safaricom,
Co-op Bank); 2011, 3 (British American, and CFC Insurance Holdings and Trans-Century by
introduction); 2012, 3 (Longhorn Publishers, CIC Insurance, Umeme); 2013, 1 (Home Afrika);
2014, 3 (the NSE itself, Flame Tree, Kurwitu Ventures); 2015, 1 (Stanlib Fahari REIT);
2016, 1 (Nairobi Business Ventures); 2017, 1 (Barclays New Gold ETF); 2018, 1 (Bank of
Kigali Group); 2020, 1 (Homeboyz Entertainment); 2025, 2 (Shri Krishana Overseas, Satrix
MSCI World Feeder ETF). Delistings: Unilever Tea (2008), Access Kenya (2013), Rea Vipingo
(2015), Marshall East Africa, Hutchings Biemer and A. Baumann (2017), KenolKobil (2019),
National Bank of Kenya (2022), ILAM Fahari I-REIT (2024). Listed counters: 51, 54, 55, 55,
55, 58, 61, 61 (2006-2013); 64, 64, 66, 67, 67, 65, 66 (2014-2020); 66, 65, 66, 65, 67
(2021-2025). The counters include the REIT and the ETFs, as FME's sectors do. The Q4 2019
issue (Issue 41/2019, Tables 11, 13 and 17) gives the same rows for 2005-2019. The tables'
counts and flows do not reconcile exactly either: 48 counters in 2005, plus 25 listings,
less 9 delistings, is 64, against 67 in 2025.

### 7.2 The regional delistings

**FME value:** in the 1954-1974 era, two of every 64 listings, and at least one, are
regional (`MASHARIKI` or `KUSINI`) and delist on 1 January 1975 (`synthetic/securities.py`,
`_REGIONAL_SHARE`; `era_profile.REGIONAL_DELISTING_DATE`).

**Source.** [Ngugi and Njiru (2005)](#ref-ngugi2005): of the 1970s' eleven delistings, "two of the delisted
firms followed the breakup of the East African Community (EAC)" (p. 5), out of 64 listed in
1970; and in 1954-1962 "a few of the listed industrial shares were those of companies
registered in Tanzania and Uganda" (p. 18). Two of 64 is 3.1 %. The exchange's history
describes "the delisting of companies domiciled in Uganda and Tanzania" (NSE, "Our story")
and dates the Community's collapse to 1975, as does [Ngugi (2003a, p. 23; 1975-76 in its
chronology, p. 50)](#ref-ngugi2003a). Simplified: the sources give the year, and FME delists on its first
day.

### 7.3 Universe size by era

`EraProfile.typical_listed_count` is the default number of securities of a world built
for an era. It is the era's mean listed count over the source period of its listing rates,
company-years divided by years (section 7.1): 58 for 1954-1974 (1,503 over 26 years), 57
for 1975-1989 (570 over 10), 58 for 1989-2001 (517.5 over 9), 50 for 2002-2006 (300 over
6), 56 for 2006-2013 (450 over 8) and 66 from 2014 (459 over 7, and 329 over 5): follows.
Before 1954 it is 3 (stylized). A study can set `n_securities`.

### 7.4 Security identifiers

**FME value:** each synthetic security's ISIN has twelve characters: a two-letter prefix,
nine letters and digits from a seeded stream, and a check digit (`synthetic/securities.py`,
`make_synthetic_isin` and `_isin_check_digit`). The prefix is `ZZ` by default, and the
factory refuses `KE`, Kenya's code, so no synthetic ISIN reads as a Kenyan security:
stylized. `ZZ` is one of the codes "reserved by ISO 3166 for private use" ([Phillips &
Davis, 2009, section 2.2.4](#ref-phillips2009)), so it names no country. It is not kept free for synthetic data:
on 29 November 2026 the register of the
[European Securities and Markets Authority (n.d.)](#ref-europeansecuritiesandmarketsauthoritynd) listed four `ZZ` codes with valid check digits,
all four under one LEI. None of them is in FME's registry.

**Check-digit test vectors.** The tests check `_isin_check_digit` against the published
ISINs of two real securities, so the expected digits do not come from FME's own code
(`synthetic/tests/test_securities.py`): US0378331005, Apple Inc., and US4592001014,
International Business Machines Corp., as the
[European Securities and Markets Authority (n.d.)](#ref-europeansecuritiesandmarketsauthoritynd)
lists them in its Financial Instruments Reference Data System (FIRDS), read on 29 November
2026.

### 7.5 Sectors

**FME value:** each synthetic security belongs to one of 13 sectors (`synthetic/securities.py`,
`FME_SECTORS`), drawn with fixed weights (`SECTOR_WEIGHTS`).

**Source.** The 13 are the sector headings under which the Capital Markets Authority's
*Quarterly Statistical Bulletin* for the quarter ended December 2025 (Issue 65/2025) lists
the listed companies, in Table 31 (shareholding per listed company as at November 2025):
follows, writing "Commercial & Services" for its "Commercial and Services". The trading rules
(R2023, R2025) define no sectors. The weights are stylized.

## 8. Anti-money laundering

FME's gate (`core/compliance/hooks.py`, `simulation/compliance.py`) is era-gated. The
sources are the Proceeds of Crime and Anti-Money Laundering Act (Cap. 59A; Kenya Law, as at
4 November 2025), its regulations of 2013 and 2023, and the Capital Markets Authority's
guidelines for market intermediaries (2015).

| Rule | FME | Source | Status |
| :--- | :--- | :--- | :--- |
| Start | the regime starts on 28 June 2010 | the Act was assented to on 31 December 2009, published on 15 January 2010 and commenced on 28 June 2010 (Legal Notice 89 of 2010) | follows |
| Cash-transaction report | each fill at or above the threshold is filed, whether it looks suspicious or not: FMU 1,300,000 to 5 October 2023, FMU 1,950,000 from 6 October 2023 | section 44(6): reports on "all cash transactions equivalent to or exceeding the amount prescribed in the Fourth Schedule, whether they appear to be suspicious or not". The regulations ask the same of each cash transaction "equivalent to or exceeding" US\$10,000 (the 2013 Regulations, regulation 34(1), in force from 28 March 2013, the date of their Gazette supplement) and US\$15,000 (the 2023 Regulations, regulation 40(1), in force from 6 October 2023, when they replaced the 2013 Regulations); the Capital Markets Authority's guidelines apply regulation 34 to market intermediaries (paragraph 11). The Fourth Schedule reads "cash transactions exceeding US\$ 15,000" from 15 September 2023 (the Anti-Money Laundering and Combating of Terrorism Financing Laws (Amendment) Act, 2023, No. 10 of 2023; assent 1 September 2023). From 28 June 2010 to 27 March 2013, FME applies the same US\$10,000: the Act's original Fourth Schedule was not read, and [Eastern and Southern Africa Anti-Money Laundering Group (2022, para. 122)](#ref-easternandsouthernafricaantimoneylaunderinggroup2022) gives US\$10,000 as the threshold before the amendment | follows in form: the Act does not define a cash transaction, and FME treats each fill's value as one. The threshold rises on 6 October 2023, when regulation 34's US\$10,000 ended, three weeks after the Fourth Schedule's rise: a reporting institution bound by both reported from US\$10,000 until then. Both amounts convert at FME's default exchange rate, 130 FMU per US dollar |
| Daily-total flag | once per trader per day, the first fill below the threshold that finds the trader's total for the day at or above it is flagged; every fill, reported or not, counts toward the total | none: the Act and both regulations ask for one report per cash transaction and add no transactions together. The nearest rule is in the Capital Markets Authority's guidelines, whose indicators of potential money laundering include a customer who "funds, deposits, withdraws or purchases financial or monetary instruments below a threshold amount in order to avoid any reporting or recordkeeping requirements" (Appendix I, item 27); a suspicion is reported "immediately or in any case within seven days" (paragraph 10(2)) | stylized |
| Pre-trade screening | at order entry, an order from a sanctioned trader or a frozen account is blocked (a sanctioned trader's account is also frozen); at each day's open, such an account's open orders are canceled and their holds released | the Act requires reports on "all suspicious transactions, including attempted transactions" (section 44(3)); the Capital Markets Authority's guidelines ask a market intermediary, once a customer's match with a sanctions list is confirmed, to "immediately freeze the customer's funds or block the transaction, where applicable, if it is an existing customer without delay and without notice to the entity" (paragraph 18(6)(a)) | follows in form: a daily step acts at the first open after the listing, and FME files no report on a blocked order |

## 9. The market calendar

`MarketCalendar` (`core/regulatory/calendar.py`) skips weekends and public holidays, and it
drives T+N settlement arithmetic, GTC horizons and the holiday-aware tape axis, so its
dates are load-bearing. FME gives the civic days its own names. The sources: the Public
Holidays Act (Cap. 110; Kenya Law, as at 26 April 2024) and the Constitution of Kenya, 2010,
Article 9(3), which makes 1 June, 20 October and 12 December the national days.

| FME day | Date | Source | Status |
| :--- | :--- | :--- | :--- |
| New Year's Day, Good Friday, Easter Monday, Labour Day, Christmas, Boxing Day | 1 January, movable, movable, 1 May, 25 and 26 December | the Act's Schedule, Part I | follows |
| Self-Rule Day, Heroes' Day, Republic Day | 1 June, 20 October and 12 December, from 1963 | Madaraka Day, Mashujaa Day and Jamhuri Day (Part I; the Constitution, Article 9(3)) | the days follow; the year 1963 is stylized |
| Heritage Day | 10 October, from 1989 | the Act lists 10 October in Part I (as Mazingira Day) | the day follows; the year 1989 is stylized |
| Eid ul-Fitr | a table of observed dates for 2010-2025; otherwise the Umm al-Qura calendar plus one day (`hijridate`) | Idd-ul-Fitr, Part I | follows |
| Eid ul-Adha | the same dates, as a market holiday from 2016 | Idd-ul-Azha is in Part II, a holiday for persons of the Islamic faith | stylized |
| A holiday on a Sunday | from 1984, a Part I day on a Sunday moves to the first following day that is not a public holiday, and the Sunday ceases to be one: Tuesday 27 December when Christmas is a Sunday (1988, 1994, 2005, 2011, 2016 and 2022); Eid ul-Adha (Part II) does not move; before 1984 no day moves | section 4: "the first succeeding day, not being a public holiday, shall be a public holiday and the first-mentioned day shall cease to be a public holiday" (inserted by Act No. 2 of 1984) | follows; simplified: the amending Act's day in 1984 was not found, so FME applies the rule to the whole year |

## 10. Participants

### 10.1 Who may trade in each era

`ParticipantRegistry` seats an archetype only in the eras whose institutions allow it
(`participants/registry.py`): retail, high-net-worth and institutional investors in every
era; foreign investors from 1 January 1995 (section 1.2), by the run's date; formal market
makers from 2014; fund managers once a statutory regulator exists (15 December 1989); the
proprietary desk, the passive investor and the long/short fund in the electronic eras (from
11 September 2006); the crowdfunding investor from 2023; and an issuer running a buyback
when buybacks are permitted (7 October 2021). The assignments beyond the sourced era fields
are stylized.

No archetype intermediates the call-over. The exchange had "no additional trading
intermediaries such as jobbers or sub-contracted middlemen", and brokers held a monopoly of
all trade ([Lukasiewicz, 2025, p. 8](#ref-lukasiewicz2025)); it had no specialist, the call-over recorded the highest
bid and lowest offer, and customers dealt through the day at the prices it set ([Ngugi, 2003a,
pp. 12-13](#ref-ngugi2003a)); dealers could be licensed only from the CMA Amendment Act 1994, and one was
licensed in 1999 (p. 33). Since the call clears a batch cross among the seats and nobody
may short, a call-over run would never trade if every seat started in cash, so each seat
starts it holding half its capital in the names it trades, settled at the opening price,
with its equity unchanged (`build_scenario`; the half is stylized). Investors in the
call-over market already owned the listed shares.

### 10.2 Archetype parameters

**Sourced.**

- Brokerage: each archetype's rate is a negotiated rate below the statutory cap of 1.76 %
  on trades up to KES 100,000 (section 5.1; the schedule in force from 26 February 2016).
  Retail pays the cap; the others' discounts are stylized.
- Retail's holding period, 101 days: [Barber and Odean (2000)](#ref-barber2000). The average household turns
  over 75 % of its portfolio a year (p. 773); the most active fifth, 21.49 % a month
  (Table V, Panel A), "more than 250 percent" a year (p. 775), which gives 252 / 2.5 =
  101 days. The implied cost drag at that turnover, 10.5 % a year, follows from FME's own
  schedule (two sides at 2.10 % times 2.5 round trips), not from the paper: the gap
  between that group's gross and net three-factor intercepts is 0.505 % a month, about
  6.1 % a year (Table V, Panels B and C).

**Stylized.** Every other value: capital, position, sector and TIER_3 limits, rebalancing
cadence, the other holding periods, risk tolerance, universe size, the approval
thresholds, the risk limits and the foreign investor's 0.5 % FX conversion spread. Each
block of `config/investor_types_comprehensive.yaml` says so.

### 10.3 Spreads and impact by liquidity tier

**FME values** (`frictions/config/frictions.yaml`): a bid-ask spread of 1, 2, 4, 8 and 16
ticks for liquidity tiers 1 to 5 (`BidAskSpreadModel`, used in every era-aware run), and
impact ceilings of 8, 12, 18, 25 and 35 % by tier (used with `build_scenario(tier_map=True)`).

**Stylized.** No published study found gives spreads in ticks, or impact ceilings, by
liquidity tier for this market or a comparable frontier market. The relation the ladder
encodes, wider spreads and larger impact in less liquid names, is standard; the doubling
per tier and the ceilings are design choices.

## 11. How to cite a run

Citing "FME" alone is not enough. Record the package version and its source fingerprint,
the seed, every non-default parameter, the execution model, the opt-in subsystems that were
enabled, and the run fingerprint. `simulation/provenance.py` records the version, the
source fingerprint, a hash of the configuration and the configuration itself
(`RunProvenance.capture`); the technical reference's section "Provenance for a published
study" lists the rest.

## Limitations

- **Official texts not found.** No source found dates the start of T+4 or states the
  regulator's transaction fee before 19 July 2002, and the text of a 1985 stamp duty order
  and the day in 1984 on which a public holiday was added were not found (sections 1.2, 5.2
  and 9). The trading rules were read in their January 2023 and July 2025 editions only, so
  FME applies the 2023 values before 2023 (section 2.1). Such entries are labeled
  simplified or stylized.
- **Secondary sources.** Where no official text was found, a date or an early rule rests on
  the exchange's published history, a historical study or a news report of an exchange
  announcement. Each entry names its source.
- **Before 1954.** There was no exchange before 1954, and most values FME applies before
  then are stylized.
- **Parts of rules not modeled.** Some rules are applied in part: the discipline of a
  participant who fails to deliver and the floor's six-spread band, for example, are not
  modeled. Each entry says what is left out.
- **Participants.** Apart from the few values section 10.2 cites, the participants'
  parameters, and the spreads and impact by liquidity tier (section 10.3), are FME's own
  design: variables for experiments, not estimates of any real market.
- **What a citation shows.** A citation shows where a design comes from. It does not show
  that the simulator reproduces the market's outcomes, and no test can check that a source
  says what an entry cites it for.
- **Dates of the law.** Each statute is cited as consolidated on the date its entry gives.
  The law may have changed since, and this document is not legal, tax or investment advice.

## References

**Official texts and data (Kenya).**

- Capital Markets Act (Cap. 485A). Kenya Law, as at 11 December 2025; published in the
  Kenya Gazette, Vol. XCI, No. 52, 15 December 1989.
- Capital Markets (Licensing Requirements) (General) Regulations, 2002 (Legal Notice 125 of
  2002), and Legal Notices 119 of 2004, 88 of 2012, 112 of 2013, 35 of 2016 and 135 of
  2022; Capital Markets (Licensing Requirements) (General) Regulations, 2025 (Legal Notice
  197 of 2025). Section 5.1.
- Capital Markets (Securities Lending, Borrowing and Short-selling) Regulations, 2017
  (Legal Notice 295 of 2017; Kenya Gazette Supplement No. 191, 29 December 2017; listed in
  the Kenya Gazette of 12 January 2018).
- Capital Markets (Public Offers, Listings and Disclosures) Regulations, 2023 (Legal Notice
  172 of 2023). Kenya Law, as at 15 December 2023.
- Capital Markets Authority. Gazette Notice No. 1421, *Guidelines on the Prevention of Money
  Laundering and Terrorism Financing in the Capital Markets, 2015*, dated 15 December 2015.
- Capital Markets Authority. Gazette Notice No. 12325, *Guidelines on Share Buybacks for
  Listed Companies*, dated 7 October 2021.
- Capital Markets Authority. *Quarterly Statistical Bulletin*, quarters ended December 2019
  (Issue 41/2019) and December 2025 (Issue 65/2025); *Annual Reports* 1999 to 2003.
- Central Depository and Settlement Corporation. *The Central Depository (Securities
  Lending and Borrowing) Rules, 2022*; *Securities Lending and Borrowing Operational
  Procedures, 2022*; *Questions and Answers* (webinar of April 2021); *SLB Finance Model*.
  cdsckenya.com.
- Constitution of Kenya, 2010. Kenya Law, as at 3 September 2010.
- Income Tax Act (Cap. 470). Kenya Law, as at 1 July 2026.
- Nairobi Securities Exchange. *Trading Rules for Equity Securities*, amended January 2023
  and amended July 2025.
  <https://www.nse.co.ke/wp-content/uploads/NSE-Trading-Rules-Amended-Jan-2023.pdf>,
  <https://www.nse.co.ke/wp-content/uploads/NSE-Equity-Trading-Rules-Amended-Jul-2025.pdf>.
- Nairobi Securities Exchange. *The Nairobi Securities Exchange Direct Market Access
  Guidelines*, October 2019.
  <https://www.nse.co.ke/wp-content/uploads/guidelines-on-direct-market-access-october-2019.pdf>.
- Nairobi Securities Exchange. *Day Trading Operational Guidelines* (file dated 1 September
  2021). <https://www.nse.co.ke/wp-content/uploads/NSE-Day-Trading-Operational-Guidelines.pdf>.
- Nairobi Securities Exchange. Press releases on day trading: 3 December 2021 (the launch),
  6 July 2022 and 9 September 2022 (the levy waiver). Section 5.4.
  <https://www.nse.co.ke/wp-content/uploads/press-release-nse-launches-day-trading.pdf>,
  <https://www.nse.co.ke/wp-content/uploads/Press-Release-NSE-Waives-100-Exchange-Levy-on-all-Equity-Day-Trades-for-the-Next-30-Days..pdf>,
  <https://www.nse.co.ke/wp-content/uploads/Press-release-NSE-EXTENDS-FEES-WAVIER-ON-DAY-TRADES.pdf>.
- Nairobi Securities Exchange. *Ground Rules* for the NSE 20 (v1.6), NSE 25 (v1.4) and NSE
  10 (v2.0) Share Indices (21 May 2025) and for the NSE All Share Index; *2025 Combined
  Corporate Calendar*. nse.co.ke.
- Nairobi Securities Exchange. "Our story". <https://www.nse.co.ke/our-story/>.
- Proceeds of Crime and Anti-Money Laundering Act (Cap. 59A). Kenya Law, as at 4 November
  2025; and the Anti-Money Laundering and Combating of Terrorism Financing Laws
  (Amendment) Act, 2023 (No. 10 of 2023).
- Proceeds of Crime and Anti-Money Laundering Regulations, 2013 (Legal Notice 59 of 2013;
  Kenya Gazette Supplement No. 52, 28 March 2013; listed in the Kenya Gazette Vol. CXV
  No. 57, 5 April 2013). Kenya Law, as at 31 December 2022. The
  2023 Regulations, regulation 49, revoke them by title; the regulation's heading cites
  "L.N. No. 58 of 2013", the number of another notice.
- Proceeds of Crime and Anti-Money Laundering Regulations, 2023 (Legal Notice 153 of 2023;
  Kenya Gazette Vol. CXXV No. 245, 17 November 2023; commenced on 6 October 2023). Kenya
  Law, as at 17 November 2023.
- Public Holidays Act (Cap. 110). Kenya Law, as at 26 April 2024.
- Stamp Duty Act (Cap. 480), Revised Editions 1982 and 2009 and Kenya Law consolidations;
  Finance (No. 2) Act, 1990; Value Added Tax Act (Cap. 476) and VAT Act, 2013; Tax Laws
  (Amendment) Act, 2020; *Association of Kenya Insurers v Kenya Revenue Authority* [2021]
  KEHC 402 (KLR). Section 5.2.

**Published works.**

<a name="ref-angel1997"></a>Angel, J. J. (1997). Tick size, share prices, and stock splits.
*The Journal of Finance*, *52*(2), 655–681.
<https://doi.org/10.1111/j.1540-6261.1997.tb04817.x>

<a name="ref-barber2000"></a>Barber, B. M., & Odean, T. (2000). Trading is hazardous to your
wealth: The common stock investment performance of individual investors. *The Journal of
Finance*, *55*(2), 773–806. <https://doi.org/10.1111/0022-1082.00226>

<a name="ref-cho2003"></a>Cho, D. D., Russell, J., Tiao, G. C., & Tsay, R. (2003). The magnet
effect of price limits: Evidence from high-frequency data on Taiwan Stock Exchange. *Journal
of Empirical Finance*, *10*(1–2), 133–168. <https://doi.org/10.1016/S0927-5398(02)00024-5>

<a name="ref-easternandsouthernafricaantimoneylaunderinggroup2022"></a>Eastern and Southern
Africa Anti-Money Laundering Group. (2022). *Anti-money laundering and counter-terrorist
financing measures: Kenya. Mutual evaluation report*.

<a name="ref-europeansecuritiesandmarketsauthoritynd"></a>European Securities and Markets
Authority. (n.d.). *Financial instruments reference data system* [Data set]. Retrieved
November 29, 2026, from
<https://registers.esma.europa.eu/publication/searchRegister?core=esma_registers_firds>

<a name="ref-ey2022"></a>EY. (2022, January 11). *Kenya High Court rules that insurance
agencies, insurance brokerage and securities brokerage services should remain as
VAT-exempt* (Tax News Update: Global Edition, Document ID 2022-5039).
<https://globaltaxnews.ey.com/news/2022-5039-kenya-high-court-rules-that-insurance-agencies-insurance-brokerage-and-securities-brokerage-services-should-remain-as-vat-exempt>

<a name="ref-kenyainstituteforpublicpolicyresearchandanalysis2006"></a>Kenya Institute for
Public Policy Research and Analysis. (2006). *Enhancing growth of the Nairobi Stock Exchange
primary market* (KIPPRA Policy Brief No. 8/2006).

<a name="ref-kim1997"></a>Kim, K. A., & Rhee, S. G. (1997). Price limit performance: Evidence
from the Tokyo Stock Exchange. *The Journal of Finance*, *52*(2), 885–901.
<https://doi.org/10.1111/j.1540-6261.1997.tb04827.x>

<a name="ref-lukasiewicz2025"></a>Lukasiewicz, M. (2025). Between settler colonialism,
regionalisation and Africanisation: The making of the Nairobi Stock Exchange, 1954–1970.
*Journal of Eastern African Studies*, *19*(1), 2–23.
<https://doi.org/10.1080/17531055.2025.2579333>

<a name="ref-ndungu2025"></a>Ndung'u, M. (2025, July 30). *NSE to allow single-unit trading of
shares from August 8*. HapaKenya.
<https://hapakenya.com/2025/07/30/nse-to-allow-single-unit-trading-of-shares-from-august-8/>

<a name="ref-ngugi2003a"></a>Ngugi, R. W. (2003a). *Development of the Nairobi Stock Exchange:
A historical perspective* (KIPPRA Discussion Paper No. 27). Kenya Institute for Public
Policy Research and Analysis.

<a name="ref-ngugi2003b"></a>Ngugi, R. W. (2003b). *What defines liquidity of the stock market?
The case of the Nairobi Stock Exchange* (KIPPRA Discussion Paper No. 29). Kenya Institute
for Public Policy Research and Analysis.

<a name="ref-ngugi2005"></a>Ngugi, R. W., & Njiru, R. (2005). *Growth of the Nairobi Stock
Exchange primary market* (KIPPRA Discussion Paper No. 47). Kenya Institute for Public
Policy Research and Analysis.

<a name="ref-phillips2009"></a>Phillips, A., & Davis, M. (Eds.). (2009). *Tags for identifying
languages* (RFC 5646, BCP 47). RFC Editor. <https://doi.org/10.17487/RFC5646>

<a name="ref-pwckenya2015"></a>PwC Kenya. (2015, September). *Tax alert: The Finance Act
2015*. <https://www.pwc.com/ke/en/assets/pdf/tax-alert-finance-act-2015.pdf>

<a name="ref-pwckenya2022"></a>PwC Kenya. (2022, January). *Win for the insurance sector as
High Court rules that tax amendment introducing VAT on insurance brokerage and agency
services is unconstitutional* [Tax alert].
<https://web.archive.org/web/20220118150929/https://www.pwc.com/ke/en/assets/pdf/tax-alert-win-for-insurance-sector-in-high-court-ruling.pdf>

<a name="ref-worldbanknd"></a>World Bank. (n.d.). *Listed domestic companies, total*
(CM.MKT.LDOM.NO) [Data set; source: World Federation of Exchanges database]. World
Development Indicators. Retrieved November 24, 2026, from
<https://data.worldbank.org/indicator/CM.MKT.LDOM.NO>

<a name="ref-worldbank2002"></a>World Bank. (2002). *Capital market integration in the East
African Community* (Report No. 38084).
