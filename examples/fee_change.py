# %% [markdown]
# ## 3. A lower exchange fee
#
# Every trade pays the broker's commission and a set of statutory levies. One of
# the levies is the exchange's own transaction fee: in 2024, 0.12 % of a trade's
# value, charged to the buyer and to the seller. FME reads its fees from a dated
# schedule, `fees.yaml`.
#
# This example halves the exchange's fee in a copy of that schedule, points the
# simulator at the copy, and runs the same year as before with each schedule.

# %%
import shutil
import tempfile
from datetime import date
from pathlib import Path

import yaml

from frontier_market.engine.loader import get_config_root, set_config_root
from frontier_market.infrastructure.event_store import EventType
from frontier_market.simulation.scenario import build_scenario

SEED = 7
START = date(2024, 1, 2)
DAYS = 252  # trading days: one year


def run():
    """Build and run one year with the schedule in force."""
    scenario = build_scenario(seed=SEED, start_date=START, n_days=DAYS)
    return scenario, scenario.simulation.run()


def shares_bought(scenario):
    """Shares each seat bought over the run, from the run's trade records."""
    bought = {}
    for event in scenario.simulation.event_log.events():
        trade = event.payload
        if event.event_type is EventType.TRADE_EXECUTED and trade["side"] == "buy":
            seat = trade["participant"]
            bought[seat] = bought.get(seat, 0) + trade["quantity"]
    return bought


shipped_scenario, shipped = run()
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder) / "market_data"
    shutil.copytree(get_config_root(), root)
    path = root / "fees.yaml"
    schedule = yaml.safe_load(path.read_text(encoding="utf-8"))
    fees = schedule["fme_equities_trading_fees"]["shares_transaction_fees"]
    for row in fees["standard_rates"]:  # one row per dated schedule
        levies = row.get("components", {}).get("statutory_fees", {})
        if "fme_transaction_fee" in levies:
            levies["fme_transaction_fee"] /= 2
    path.write_text(yaml.safe_dump(schedule, sort_keys=False), encoding="utf-8")
    set_config_root(root)
    try:
        halved_scenario, halved = run()
    finally:
        set_config_root(None)  # back to the shipped schedule

print(f"fills: {shipped.health.total_fills:,d} with the shipped schedule, "
      f"{halved.health.total_fills:,d} with the fee halved")
before, after = shares_bought(shipped_scenario), shares_bought(halved_scenario)
print("Change with the fee halved")
print(f"{'seat':<22}{'final equity, FMU':>20}{'shares bought':>16}")
for seat, equity in shipped.final_equity.items():
    more = after.get(seat, 0) - before.get(seat, 0)
    print(f"{seat:<22}{halved.final_equity[seat] - equity:>+20,.2f}{more:>+16,d}")

# %% [markdown]
# The seats make the same number of trades, and every seat ends the year with
# more. Most seats make exactly the same trades; a few buys grow by a board lot.
#
# ### What this cannot show
#
# - **Volume.** Whether an order goes ahead does not depend on what the trade
#   costs. The lower fee reaches trading only through wealth: the seats size their
#   orders as a share of their equity, so a seat that pays less sends slightly
#   larger orders, and after rounding to whole board lots a few of its buys grow.
#   How much more a real market would trade after a fee cut is not modeled.
# - **Prices.** As in the first example, the seats' orders do not move prices on
#   this daily loop.
# - **Chance.** One seed is one draw. Run several seeds before comparing the
#   seats' gains.
