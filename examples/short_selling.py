# %% [markdown]
# ## 2. Short selling and a lending market
#
# A short sale sells shares the seller does not own. On FME every short sale is
# covered: the seller borrows the shares first, from the securities lending
# market, and only the 20 names of the SYN-20 index can be borrowed. Short
# selling is allowed from 29 December 2017, so a 2024 run may use it, but the
# lending market is off unless a run switches it on.
#
# First, switch it on for the same ten seats as in the first example.

# %%
from datetime import date

from frontier_market.simulation.scenario import build_scenario

SEED = 7
START = date(2024, 1, 2)
DAYS = 252  # trading days: one year


def run(**options):
    """Build and run one year; return the scenario and its result."""
    scenario = build_scenario(seed=SEED, start_date=START, n_days=DAYS, **options)
    return scenario, scenario.simulation.run()


_, default_off = run()
_, default_on = run(slb_market=True)
print("fills without lending:", default_off.health.total_fills)
print("fills with lending:   ", default_on.health.total_fills)
print("same final equity for every seat:",
      default_off.final_equity == default_on.final_equity)

# %% [markdown]
# Nothing changes. No seat in the default roster sells short, so a rule about
# short sales binds no one. Add two long-short funds, which do sell short, and
# compare again.

# %%
def short_refusals(result):
    """The long-short funds' refused short sales, counted by reason."""
    counts = {}
    for seat, reasons in result.health.denials.items():
        if not seat.startswith("long_short_fund"):
            continue
        for reason, n in reasons.items():
            if reason.startswith("short-sell not permitted"):
                key = "no lending market"
            elif "not Index-20 eligible" in reason:
                key = "no shares to borrow outside the SYN-20 index"
            else:
                continue
            counts[key] = counts.get(key, 0) + n
    return counts


FUNDS = ("long_short_fund",)
no_lending, funds_off = run(extra_archetypes=FUNDS)
lending, funds_on = run(extra_archetypes=FUNDS, slb_market=True)
for label, result in (("without lending", funds_off), ("with lending", funds_on)):
    print(f"{label}: {result.health.total_fills:,d} fills")
    for reason, n in short_refusals(result).items():
        print(f"    short sales refused, {reason}: {n}")

# %% [markdown]
# Without lending, every short sale is refused. With it, the funds can short
# index names, while short sales of other names find no shares to borrow. Every
# short position still open at the end of the year is in an index name:

# %%
eligible = lending.simulation.slb_market.eligible_tickers
for seat in lending.participants:
    name = seat.participant_id
    if name.startswith("long_short_fund"):
        shorts = sorted(t for t, qty in seat.account.holdings.items() if qty < 0)
        change = funds_on.final_equity[name] - funds_off.final_equity[name]
        print(f"{name}: short in {', '.join(shorts)}")
        print(f"    all in the index: {set(shorts) <= eligible}; "
              f"final equity against no lending: {change:+,.2f} FMU")

# %% [markdown]
# ### What this cannot show
#
# - **Strategy.** The seats follow fixed rules. The funds aim for the same kind of
#   long-short book with or without lending, and none plans around a refused
#   borrow.
# - **Lenders.** The lenders are synthetic: each day they stand ready to lend up
#   to 5 % of each index name's issued shares, at a fixed 2 % a year. How much a
#   real lending market supplies, and at what price, is not modeled.
# - **Prices.** As in the first example, the seats' orders do not move prices on
#   this daily loop, so short sales cannot push a price down.
# - **Chance.** One seed is one draw. Run several seeds before reading anything
#   into the sign of a fund's change.
