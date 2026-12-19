# %% [markdown]
# ## 1. A shorter settlement cycle
#
# A trade on FME settles T+3: three business days after the trade, the buyer's
# new shares become sellable and the seller's cash becomes spendable. Until then
# both stay locked in the account.
#
# This example runs one simulated year three times, at T+3, T+2 and T+1. Every
# run uses seed 7, so the world, its prices and the ten trading seats are the
# same in all three; only the settlement cycle changes.

# %%
from datetime import date

from frontier_market.simulation.scenario import build_scenario

SEED = 7
START = date(2024, 1, 2)
DAYS = 252  # trading days: one year

runs = {}
for cycle in (3, 2, 1):
    scenario = build_scenario(seed=SEED, start_date=START, n_days=DAYS,
                              settlement_cycle_days=cycle)
    runs[cycle] = scenario.simulation.run()

print("cycle    orders     fills")
for cycle, result in runs.items():
    print(f"T+{cycle}   {result.health.total_orders:8,d}  {result.health.total_fills:8,d}")

# %% [markdown]
# The shorter the cycle, the sooner cash and shares come back, and the more
# orders the seats send. Whether a seat ends the year richer depends on what it
# trades:

# %%
base = runs[3].final_equity
print("Change in final equity against T+3, FMU")
print(f"{'seat':<22}{'T+2':>16}{'T+1':>16}")
for seat, equity in base.items():
    t2, t1 = (runs[cycle].final_equity[seat] - equity for cycle in (2, 1))
    if t2 or t1:
        print(f"{seat:<22}{t2:>+16,.2f}{t1:>+16,.2f}")
unchanged = [seat for seat, equity in base.items()
             if all(runs[cycle].final_equity[seat] == equity for cycle in (2, 1))]
print("No change:", ", ".join(unchanged))

# %% [markdown]
# ### What this cannot show
#
# - **Strategy.** The seats follow fixed rules. They trade more because cash and
#   shares come back sooner, not because they plan around the cycle.
# - **Prices.** Prices come from the generated tape. On this daily loop, in this
#   era, the seats' orders do not move them, so the extra orders change no price.
# - **Failed settlement.** Every trade here settles. A failed delivery and the
#   buy-in that follows it happen only on the exchange engine, with a risk engine
#   that settles trades, so the risk a shorter cycle adds is not in this example.
# - **Chance.** One seed is one draw. Run several seeds before reading anything
#   into the sign of one seat's change.
