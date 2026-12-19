# FME, explained

## Abstract

This guide explains FME, and `frontier_market`, the software that simulates it, for readers
who do not write code. FME is a stock exchange that does not exist: its companies, prices,
currency and traders are invented. Its rules are not. They follow a real stock market's
rules and the dates on which they changed, so a run trades under the rules in force on each
of its days, from 1920 to the present. The guide says what the simulator is for, and shows
in three diagrams how FME's rules changed through time, how a trade is made and settled,
and what happens in a run. It ends with what the simulator cannot tell you and where to
read more.

## What FME is

FME, the Frontier Market Exchange, is a stock exchange that does not exist.
`frontier_market` simulates it: the exchange, the companies listed on it, the people and
firms who trade there, and the rules they trade under.

The companies, their shares and prices, the currency (the FMU) and the traders are
invented, and no real market data is used anywhere.

The rules are not invented. FME's rules, and the dates on which they change, follow
Kenya's stock market; the sources document, `INSTITUTIONAL_DESIGN_SOURCES.md`, gives the
source of each rule and says where FME simplifies it.

FME also has a past. Its rules change on fixed dates from 1920, the earliest year a run
can use, to the present, so a run trades under the rules in force on each of its days.

## What it is for

- **Research on market rules.** Run the same traders under two versions of a rule, such
  as a shorter settlement cycle, short selling allowed or not, or a daily call against
  continuous trading, with everything else held fixed, and compare the results.
- **Testing software that handles market data.** The invented market gives prices,
  dividends, listings and index values with no real data and no data license.
- **Teaching.** How an exchange works, why settlement takes days, what a trade costs, and
  how all of this has changed.

Every run can be repeated exactly: the same seed (a number that fixes every random choice
in the run) and the same settings give the same results, every time.

## FME through time

![FME through time, 1920 to 2025](figures/fme-through-time.png)

Trades have met in three ways. To 1953, in a dealer market, each trade is negotiated with
a dealer, when one can be found. From 1954 the exchange holds a call-over: once a day, the
buyers and sellers of each security meet and trade at one price. From 11 September 2006
trading is continuous: orders meet in an order book as they arrive.

Other rules change on their own dates:

- 15 December 1989: a statutory regulator.
- 1 January 1995: foreign investors may trade.
- 10 November 2004: a central depository holds shares electronically, and paper
  certificates end.
- 4 July 2011: settlement at T+3.
- 29 December 2017: short selling, with borrowed shares.
- 7 October 2021: companies may buy back their own shares.
- 8 August 2025: the board lot falls from 100 shares to 1.

Where a source gives only a month or a year, FME applies its first day, and a few dates
are FME's own choice; the sources document gives each date's source and status. In a run
of the daily loop, short selling and buybacks take part only when the run asks for them.

## The life of a trade

![The life of a trade, on the simulator's two paths](figures/life-of-a-trade.png)

A participant decides to buy or sell. The simulator then takes the order down one of two
paths, which it keeps apart.

- **The daily loop** (`build_scenario`). Each day's prices come from the invented market,
  and a trade is priced from them. The order is rounded down to whole board lots and kept
  within the participant's limits; a buyer needs the cash and a seller the shares, and a
  short sale needs borrowed shares. Before 1954 the price is negotiated with a dealer. From
  1954 the day's orders meet once, at one price, in the call-over. From 11 September 2006 the
  order fills at once, at the day's price plus half the spread and a cost for its size.
  The trade pays the fees and taxes in force on its date: the broker's commission,
  levies, any duties or VAT then due, and, before 10 November 2004, the handling of paper
  certificates.
- **The exchange engine** (`build_exchange_session`). Orders meet other traders' orders.
  Before 1954 each order is negotiated with a dealer. From 1954 an order is first checked
  by the market's rules (the session, the tick, the daily price limit and the board lot),
  refused while trading is halted, and sent to the board for its size. In the call-over
  years it then waits for the call, which matches the orders at one price; from 11
  September 2006 an opening auction starts the session, and then the order book matches the
  best price first, then the earliest order. No fees are charged on this path.

Settlement, when the shares and the cash change hands, comes a set number of business
days after the trade: T+3 from 4 July 2011, and earlier T+14 before 1954, T+7 from 1954,
T+5 from 1 August 2000 and T+4 from 10 November 2004.

A buy-in is the remedy when a seller fails to deliver: the shares are bought for the
buyer, at the seller's cost. On the daily loop it never happens: a sale needs shares the
seller holds or has borrowed, so no delivery can fail, and the shares bought, and the money
from a sale, are held until settlement. On the exchange engine it can happen only when the
optional delivery risk is switched on: a seller who fails to deliver is bought in at or
after 11:30 on the settlement day, and the simulator records the buy-in at 2 % above the
higher of the previous average price and the market price.

## A simulation run

![A simulation run of the daily loop](figures/simulation-run.png)

A run starts from a seed, a start date, a number of trading days and a number of
securities. From the seed the simulator builds an invented economy: companies and their
shares, a price and a volume for every trading day, and dividends and other company
events. Options add news, exchange rates, listings and delistings.

Then it seats the participants. There are 11 kinds, each following its own fixed trading
rules, and which kinds may trade depends on the date: for example, fund managers from 15
December 1989, foreign investors from 1 January 1995, and proprietary traders from 11
September 2006. A default run starts on 2 January 2024, lasts 252 trading days and seats 2 of each
of 5 kinds: retail investors, wealthy individuals, institutions, fund managers and
proprietary traders.

Each trading day, company events are paid and trades that fall due settle; each
participant looks at the market and decides; its orders are checked, priced and charged;
and at the close every account is valued.

A run produces each participant's final value; a market-health report with the orders,
the trades, each participant's trading costs and the orders refused; a log of every
order and trade; and the code's version and fingerprint, so a result names the code that
produced it.

## What it cannot tell you

- **Anything about a real market.** FME is fictional. A result is a fact about the
  simulator, not about the market its rules follow or any other.
- **What prices will do.** The simulator does not forecast prices, and it gives no
  investment, legal or financial advice.
- **How people adapt.** The participants follow fixed rules. They react to prices, but
  their rules do not change during a run, so a run cannot show traders learning or
  changing their strategy after a new rule.
- **How trading moves prices, unless asked.** On the daily loop the prices come from the
  invented market, not from trading. From 11 September 2006 one participant's trades do
  not change the price another pays, unless the option that lets trading move prices is
  switched on.
- **What no source records.** Where no source sets a value, the value is FME's own
  choice, labeled stylized, and before 1954 every value is. The sources document marks
  each one.
- **A busy early market.** Runs in the early periods trade little: before 1954 a dealer
  is not always found, and in the call-over a trade needs a buyer and a seller of the
  same security on the same day. The design document, `MARKET_DESIGN.md`, measures this.

## Words used here

| Word | Meaning |
| :--- | :--- |
| Board lot | The smallest number of shares a normal order may carry: 100 from 1954 to 7 August 2025, and 1 before and after. |
| Buy-in | The remedy when a seller fails to deliver: the shares are bought for the buyer, at the seller's cost. |
| Call-over | A once-a-day meeting at which a security's buyers and sellers trade at one price. |
| Continuous trading | Trading in which orders meet in an order book as they arrive. |
| Dealer | A firm that buys and sells from its own stock, at prices it sets. |
| Fingerprint | A code computed from the simulator's source files, so a result can name the exact code that produced it. |
| FMU | FME's invented currency. |
| Order book | A security's waiting buy and sell orders, best price first. |
| Seed | A number that fixes every random choice in a run, so the run can be repeated exactly. |
| Settlement | The exchange of the shares for the cash after a trade. T+3 means 3 business days after the trade day. |
| Short selling | Selling shares one does not own: they are borrowed first and bought back later. |
| Spread | The gap between the price buyers bid and the price sellers ask. |
| Stylized | A value no source sets, chosen by FME's design. |

## Further reading

- **The design document**, `MARKET_DESIGN.md`: why each rule is there, what the simulator
  gives up for it, and what follows in a run.
- **The sources document**, `INSTITUTIONAL_DESIGN_SOURCES.md`: the source of every rule and
  date, and where FME simplifies a rule or sets a value of its own.
- **The technical reference**, `FRONTIER_MARKET_TECHNICAL_REFERENCE.pdf`: the code, module
  by module, and how to run and cite a study.
- **The README** at the top of the project: how to install the package and make a first
  run.

The first three are in this folder, `docs/`, each also as a PDF.
