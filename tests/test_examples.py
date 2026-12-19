"""The examples in ``examples/`` run, and what their text says holds.

Each script runs as ``python examples/<name>.py`` would run it, through
``runpy.run_path`` with ``run_name="__main__"`` in this process, and the tests
read the names the script leaves behind. Running the scripts themselves keeps
one copy of the code: a change to the simulator that breaks an example, or
makes a sentence of its text untrue, fails here. Each test's docstring quotes
the sentence it checks.

The three scripts make nine runs of a simulated year, so their tests are
marked slow.

The notebook in the same folder is built from the scripts by
``build_notebook.py``; its ``--check`` runs here, so the notebook cannot drift
from them, and the version it installs and its Colab link must be the
package's own.
"""

from __future__ import annotations

import importlib.util
import json
import re
import runpy
import subprocess
import sys
from pathlib import Path

import pytest

from frontier_market import __version__
from frontier_market.engine.loader import get_config_root

EXAMPLES = Path(__file__).resolve().parent.parent / "examples"
SCRIPTS = ("settlement_cycle.py", "short_selling.py", "fee_change.py")
NOTEBOOK = EXAMPLES / "frontier_market_examples.ipynb"
#: The board lot in 2024, the examples' year.
BOARD_LOT = 100


def _run(name: str) -> dict:
    return runpy.run_path(str(EXAMPLES / name), run_name="__main__")


@pytest.fixture(scope="module")
def settlement() -> dict:
    return _run("settlement_cycle.py")


@pytest.fixture(scope="module")
def short_selling() -> dict:
    return _run("short_selling.py")


@pytest.fixture(scope="module")
def fee_change() -> dict:
    before = get_config_root()
    names = _run("fee_change.py")
    return {**names, "root_before": before, "root_after": get_config_root()}


@pytest.mark.parametrize("name", SCRIPTS)
def test_each_example_ends_with_what_it_cannot_show(name):
    text = (EXAMPLES / name).read_text(encoding="utf-8")
    markers = re.findall(r"^# %%.*$", text, flags=re.M)
    assert markers[0] == markers[-1] == "# %% [markdown]"
    assert "# ### What this cannot show" in re.split(r"^# %%.*$", text, flags=re.M)[-1]


@pytest.mark.slow
def test_a_shorter_cycle_sends_more_orders(settlement):
    """Checks "The shorter the cycle, the sooner cash and shares come back, and the
    more orders the seats send"."""
    orders = {cycle: r.health.total_orders for cycle, r in settlement["runs"].items()}
    assert orders[1] > orders[2] > orders[3]


@pytest.mark.slow
def test_lending_alone_changes_nothing_for_the_default_seats(short_selling):
    """Checks "Nothing changes. No seat in the default roster sells short"."""
    off, on = short_selling["default_off"], short_selling["default_on"]
    assert off.health.total_fills == on.health.total_fills
    assert off.final_equity == on.final_equity


@pytest.mark.slow
def test_without_lending_every_short_sale_is_refused(short_selling):
    """Checks "Without lending, every short sale is refused"."""
    refused = short_selling["short_refusals"](short_selling["funds_off"])
    assert refused.get("no lending market", 0) > 0
    for seat in short_selling["no_lending"].participants:
        assert all(qty >= 0 for qty in seat.account.holdings.values())


@pytest.mark.slow
def test_with_lending_the_funds_are_short_in_index_names_only(short_selling):
    """Checks "With it, the funds can short index names, while short sales of other
    names find no shares to borrow" and "Every short position still open at the end
    of the year is in an index name"."""
    scenario = short_selling["lending"]
    refused = short_selling["short_refusals"](short_selling["funds_on"])
    assert refused.get("no shares to borrow outside the SYN-20 index", 0) > 0
    assert "no lending market" not in refused
    shorts = {t for seat in scenario.participants
              for t, qty in seat.account.holdings.items() if qty < 0}
    assert shorts and shorts <= scenario.simulation.slb_market.eligible_tickers


@pytest.mark.slow
def test_a_lower_fee_leaves_the_trades_and_raises_every_seat(fee_change):
    """Checks "The seats make the same number of trades, and every seat ends the
    year with more"."""
    shipped, halved = fee_change["shipped"], fee_change["halved"]
    assert shipped.health.total_fills == halved.health.total_fills
    assert all(halved.final_equity[s] > e for s, e in shipped.final_equity.items())


@pytest.mark.slow
def test_a_lower_fee_grows_a_few_buys_by_a_board_lot(fee_change):
    """Checks "Most seats make exactly the same trades; a few buys grow by a board
    lot"."""
    shares = fee_change["shares_bought"]
    before = shares(fee_change["shipped_scenario"])
    after = shares(fee_change["halved_scenario"])
    more = {s: after.get(s, 0) - before.get(s, 0) for s in fee_change["shipped"].final_equity}
    assert all(n >= 0 and n % BOARD_LOT == 0 for n in more.values())
    grown = [s for s, n in more.items() if n]
    assert 0 < len(grown) < len(more) / 2


@pytest.mark.slow
def test_the_fee_example_restores_the_shipped_schedule(fee_change):
    assert fee_change["root_after"] == fee_change["root_before"]


def test_the_notebook_is_built_from_the_scripts():
    done = subprocess.run([sys.executable, str(EXAMPLES / "build_notebook.py"), "--check"],
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.mark.parametrize("script, error", [
    ("x = 1\n# %%\ny = 2\n", "text before the first cell marker"),
    ("# %% [markdown]\n# Title\nprint(1)\n", "a text cell line is not a comment"),
    ("# %% Setup\nx = 1\n", "a cell marker other than"),
    ("# %% [markdown]\n# Title\n# %%\n\n", "an empty code cell"),
])
def test_the_builder_refuses_a_script_the_notebook_would_show_wrongly(script, error):
    spec = importlib.util.spec_from_file_location("_build_notebook",
                                                  EXAMPLES / "build_notebook.py")
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    with pytest.raises(ValueError, match=error):
        builder.split_cells(script, "example.py")


def test_the_notebook_installs_and_opens_this_version():
    """The pip pin and the Colab link name ``__version__``, and no cell stores
    an output."""
    notebook = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    text = "\n".join("".join(cell["source"]) for cell in notebook["cells"])
    assert re.findall(r"frontier-market==(\S+)", text) == [__version__]
    colab = (r"colab\.research\.google\.com/github/olivernjeru/frontier-market/blob/"
             r"v([^/]+)/examples/" + re.escape(NOTEBOOK.name))
    assert re.findall(colab, text) == [__version__]
    code = [cell for cell in notebook["cells"] if cell["cell_type"] == "code"]
    assert code and all(c["outputs"] == [] and c["execution_count"] is None for c in code)
