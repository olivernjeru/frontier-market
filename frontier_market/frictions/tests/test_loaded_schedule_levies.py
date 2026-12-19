"""Every levy in a fee schedule is priced, under its own name.

A schedule loaded through the config override (``engine.loader.set_config_root``
or the ``FME_SIM_CONFIG_PATH`` variable) may name levies that FME's own schedule
does not. One reader, ``frictions.fees._levy_rates``, feeds both
``FeeEngine.equity_trade_cost`` and ``statutory_fee_rate``, so a trade's levies
equal the schedule's: a 0.05 % levy added to the 2016 row moves a 100,000 FMU buy
on 2022-08-12 from 2,120.00 to 2,170.00, and the 10.00 guarantee-fund levy under
another name stays in the total. Each test loads an edited copy of the shipped
schedule.
"""

from __future__ import annotations

import datetime as dt
import shutil

import pytest
import yaml

from frontier_market.engine import loader
from frontier_market.frictions.fees import (
    FeeEngine,
    fee_schedule_dates,
    statutory_fee_rate,
    statutory_levy_rates,
)
from frontier_market.viz.plots import COST_GROUPS, cost_steps

VALUE = 100_000.0
EXTRA = 0.0005  # a levy FME's schedule does not have: 0.05 % of the consideration
ON = dt.date(2022, 8, 12)


@pytest.fixture
def load_schedule(tmp_path, monkeypatch):
    """Load a copy of the shipped schedule after ``edit(standard_rates)``; the
    shipped schedule is in force again after the test."""
    monkeypatch.delenv("FME_SIM_CONFIG_PATH", raising=False)
    loader.set_config_root(None)
    shipped = loader.get_config_root()

    def _load(edit):
        root = tmp_path / "config"
        root.mkdir()
        for path in shipped.glob("*.yaml"):
            shutil.copy2(path, root / path.name)
        data = yaml.safe_load((root / "fees.yaml").read_text(encoding="utf-8"))
        edit(data["fme_equities_trading_fees"]["shares_transaction_fees"]["standard_rates"])
        (root / "fees.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
        loader.set_config_root(root)

    yield _load
    loader.set_config_root(None)


def _levies(rows, effective_from):
    """The ``statutory_fees`` of the row in force from ``effective_from``."""
    for row in rows:
        if str(row["effective_from"]) == effective_from:
            return row["components"]["statutory_fees"]
    raise KeyError(effective_from)


def _add_levy(effective_from, **levy):
    return lambda rows: _levies(rows, effective_from).update(levy)


# The three ways a trade is priced: the regulator's schedule (2016 row), the
# exchange's commission scale before 2002 (1995 row), and day trading's rebates.
PATHS = [
    pytest.param("2016-02-26", ON, {}, id="schedule"),
    pytest.param("1995-07-01", dt.date(1996, 6, 3), {}, id="exchange-scale"),
    pytest.param("2016-02-26", ON, {"is_day_trading": True}, id="day-trading"),
]


@pytest.mark.unit
@pytest.mark.parametrize("row,on,options", PATHS)
def test_a_levy_outside_the_six_names_is_priced(load_schedule, row, on, options):
    before = FeeEngine(on=on, **options).equity_trade_cost(VALUE, "buy")
    load_schedule(_add_levy(row, market_development_levy=EXTRA))
    after = FeeEngine(on=on, **options).equity_trade_cost(VALUE, "buy")
    assert after["market_development_levy"] == pytest.approx(EXTRA * VALUE)
    assert after.total == pytest.approx(before.total + EXTRA * VALUE)
    others = {name: amount for name, amount in after.items() if name != "market_development_levy"}
    assert others == dict(before), "no other line may move"


@pytest.mark.unit
def test_the_known_case_moves_by_exactly_the_new_levy(load_schedule):
    """The known case: 2,120.00 without the 0.05 % levy, 2,170.00 with it."""
    assert round(FeeEngine(on=ON).equity_trade_cost(VALUE, "buy").total, 2) == 2120.00
    load_schedule(_add_levy("2016-02-26", market_development_levy=EXTRA))
    assert round(FeeEngine(on=ON).equity_trade_cost(VALUE, "buy").total, 2) == 2170.00
    assert statutory_fee_rate(ON) == pytest.approx(0.0039)


@pytest.mark.unit
@pytest.mark.parametrize("side", ["buy", "sell"])
def test_a_trades_levies_equal_the_schedules_on_every_shipped_date(side):
    dates = fee_schedule_dates()
    assert dates, "the shipped schedule has dates"
    for on in dates:
        rates = statutory_levy_rates(on)
        breakdown = FeeEngine(on=on).equity_trade_cost(VALUE, side)
        levies = {name: amount for name, amount in breakdown.items() if name in rates}
        assert set(levies) == set(rates), on
        assert sum(levies.values()) == pytest.approx(statutory_fee_rate(on) * VALUE), on


@pytest.mark.unit
def test_a_renamed_levy_keeps_its_amount(load_schedule):
    before = FeeEngine(on=ON).equity_trade_cost(VALUE, "buy")

    def rename(rows):
        levies = _levies(rows, "2016-02-26")
        levies["settlement_guarantee_levy"] = levies.pop("cdr_guarantee_fund_fee")

    load_schedule(rename)
    after = FeeEngine(on=ON).equity_trade_cost(VALUE, "buy")
    assert "cdr_guarantee_fund_fee" not in after
    assert after["settlement_guarantee_levy"] == before["cdr_guarantee_fund_fee"]
    assert after.total == before.total


@pytest.mark.unit
def test_a_levy_under_its_line_name_is_the_same_levy(load_schedule):
    """A schedule may give one of FME's six levies under its line name."""
    before = FeeEngine(on=ON).equity_trade_cost(VALUE, "buy")

    def rename(rows):
        levies = _levies(rows, "2016-02-26")
        levies["fme_fee"] = levies.pop("fme_transaction_fee")

    load_schedule(rename)
    assert FeeEngine(on=ON).equity_trade_cost(VALUE, "buy") == before


@pytest.mark.unit
@pytest.mark.parametrize(
    "levy,message",
    [
        pytest.param({"fme_fee": 0.0012}, "twice", id="both-names"),
        pytest.param({"market_development_levy": True}, "true or false", id="true-false"),
        pytest.param({"stamp_duty": 0.01}, "another line", id="reserved-name"),
    ],
)
def test_a_malformed_levy_is_refused(load_schedule, levy, message):
    load_schedule(_add_levy("2016-02-26", **levy))
    with pytest.raises(ValueError, match=message):
        FeeEngine(on=ON).equity_trade_cost(VALUE, "buy")
    with pytest.raises(ValueError, match=message):
        statutory_fee_rate(ON)


@pytest.mark.unit
def test_the_cost_plot_counts_a_loaded_levy_among_the_levies(load_schedule):
    levies = [key for key, _ in COST_GROUPS].index("levies")
    ((_, before),) = cost_steps(ON, ON)
    load_schedule(_add_levy("2016-02-26", market_development_levy=EXTRA))
    ((_, after),) = cost_steps(ON, ON)
    for side in ("buy", "sell"):
        assert after[side][levies] == pytest.approx(before[side][levies] + EXTRA * 100.0)
