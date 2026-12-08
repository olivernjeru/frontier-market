"""The figures of ``frontier_market.viz``: their structure and their numbers.

Each figure is checked against what it reads: the rule steps against the
schedules they come from, the cost steps against a scan of every day, the
stylized-fact panels against the battery's curves, the price, equity and
market-health marks against their inputs. The functions must leave a caller's
matplotlib settings alone and never load ``pyplot``, and ``save_figure`` must
write the same bytes twice with no software or date stamp.
"""

from __future__ import annotations

import datetime as dt
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import numpy as np
import pytest

matplotlib = pytest.importorskip("matplotlib")  # the optional "visualization" extra

from frontier_market import viz
from frontier_market.core.regulatory.era_profile import (
    CONTINUOUS_TRADING_FROM,
    NONRESIDENT_DIVIDEND_WHT_SCHEDULE,
    RESIDENT_DIVIDEND_WHT_SCHEDULE,
    SETTLEMENT_CYCLE_SCHEDULE,
    MatchingMode,
    dated_value,
)
from frontier_market.core.regulatory.trading_sessions import (
    SESSION_HOURS_SCHEDULE,
)
from frontier_market.frictions.fees import FeeEngine, fee_schedule_dates
from frontier_market.participants.registry import ParticipantRegistry
from frontier_market.simulation.backtest import BacktestReport
from frontier_market.simulation.loop import RunResult
from frontier_market.simulation.market_health import MarketHealth
from frontier_market.synthetic import (
    SyntheticMarket,
    daily_acf_curves,
    daily_excess_kurtosis,
    intraday_volume_profile,
    kurtosis_by_block,
)
from frontier_market.synthetic.prices import OHLCVBar
from frontier_market.viz import plots

START, END = dt.date(1954, 1, 1), dt.date(2025, 12, 31)


def _labeled_lines(ax):
    return [line for line in ax.get_lines() if not line.get_label().startswith("_")]


def _legend_texts(ax):
    legend = ax.get_legend()
    return [] if legend is None else [t.get_text() for t in legend.get_texts()]


# ---------------------------------------------------------------------------
# A world's prices
# ---------------------------------------------------------------------------


def _toy_world(mask=None):
    days = [dt.date(2024, 6, 3) + dt.timedelta(days=i) for i in range(6)]
    prices = {
        "AAA": [OHLCVBar("AAA", d, 10.0 + i, 10.0 + i, 10.0 + i, 10.0 + i, 100 * (i + 1))
                for i, d in enumerate(days)],
        "BBB": [OHLCVBar("BBB", d, 20.0, 20.0, 20.0, 20.0, 50) for d in days],
    }
    return SimpleNamespace(prices=prices, active_mask=mask or {})


def test_prices_are_rebased_to_100_above_volume():
    fig = viz.plot_prices(_toy_world(), ["AAA", "BBB"])
    top, bottom = fig.axes
    assert top.get_yscale() == "log"
    lines = {line.get_label(): line for line in _labeled_lines(top)}
    assert sorted(lines) == ["AAA", "BBB"] == sorted(_legend_texts(top))
    np.testing.assert_allclose(lines["AAA"].get_ydata(), [100, 110, 120, 130, 140, 150])
    np.testing.assert_allclose(lines["BBB"].get_ydata(), [100] * 6)
    np.testing.assert_allclose(bottom.get_lines()[0].get_ydata(), [100, 200, 300, 400, 500, 600])
    assert lines["AAA"].get_color() == plots.SERIES_COLORS[0]


def test_a_day_a_name_does_not_trade_breaks_its_line():
    """The world repeats the last close on an untraded day; the figure leaves a
    gap there, rebases at the first traded close, and dots a lone traded day."""
    mask = {"AAA": [False, True, True, False, True, False]}
    top, bottom = viz.plot_prices(_toy_world(mask), "AAA").axes
    line, dot = top.get_lines()[1:]          # after the line at 100
    y = line.get_ydata()
    assert np.isnan(y[[0, 3, 5]]).all()
    np.testing.assert_allclose(y[[1, 2, 4]], [100, 1200 / 11, 1400 / 11])
    assert dot.get_linestyle() == "None" and list(dot.get_xdata()) == [dt.date(2024, 6, 7)]
    assert np.isnan(bottom.get_lines()[0].get_ydata()[[0, 3, 5]]).all()
    assert top.get_legend() is None          # one series: no legend


@pytest.mark.parametrize("tickers, error", [
    (["AAA", "BBB", "AAA"], ValueError),     # the same name twice
    (["A", "B", "C", "D", "E"], ValueError),  # more than four
    ([], ValueError),
    (["ZZZ"], KeyError),
])
def test_price_arguments_are_checked(tickers, error):
    with pytest.raises(error):
        viz.plot_prices(_toy_world(), tickers)


def test_a_mask_of_the_wrong_length_or_a_name_that_never_trades_raises():
    with pytest.raises(ValueError, match="activity flags"):
        viz.plot_prices(_toy_world({"AAA": [True]}), "AAA")
    with pytest.raises(ValueError, match="never trades"):
        viz.plot_prices(_toy_world({"AAA": [False] * 6}), "AAA")


# ---------------------------------------------------------------------------
# A backtest's equity
# ---------------------------------------------------------------------------


def _report(pid, curve):
    dates = [dt.date(2024, 6, 19) + dt.timedelta(days=i) for i in range(len(curve) - 1)]
    return BacktestReport(
        participant_id=pid, dates=dates, equity_curve=list(curve), returns=[],
        metrics={}, turnover=0.0, total_fees=0.0, n_fills=0, fills=[], avg_cost_bps=0.0,
        run=RunResult(steps=len(dates), reason="end", final_equity={}))


def test_equity_is_indexed_to_the_pre_run_value_and_drawdown_runs_from_the_peak():
    """The curve's first value is the base, at no date: 100 -> 110, 99, 121 is
    an index of 110, 99, 121, and the drawdown is 0, -10 %, 0."""
    fig = viz.plot_equity({"baseline": _report("s", [100.0, 110.0, 99.0, 121.0]),
                           "counterfactual": _report("s", [100.0, 90.0, 95.0, 120.0])})
    top, bottom = fig.axes
    lines = {line.get_label(): line for line in _labeled_lines(top)}
    np.testing.assert_allclose(lines["baseline"].get_ydata(), [110, 99, 121])
    drawdown = {line.get_label(): line for line in _labeled_lines(bottom)}
    np.testing.assert_allclose(drawdown["baseline"].get_ydata(), [0, -10, 0], atol=1e-12)
    np.testing.assert_allclose(drawdown["counterfactual"].get_ydata(), [-10, -5, 0], atol=1e-12)
    assert _legend_texts(top) == ["baseline", "counterfactual"]


def test_equity_takes_one_report_or_a_sequence_labeled_by_seat():
    one = viz.plot_equity(_report("retail_1", [100.0, 101.0]))
    assert [line.get_label() for line in _labeled_lines(one.axes[0])] == ["retail_1"]
    two = viz.plot_equity([_report("a", [100.0, 101.0]), _report("b", [50.0, 49.0])])
    assert _legend_texts(two.axes[0]) == ["a", "b"]
    with pytest.raises(ValueError, match="twice"):
        viz.plot_equity([_report("a", [100.0, 101.0]), _report("a", [100.0, 99.0])])


def test_an_equity_curve_without_its_pre_run_value_or_base_raises():
    bad = _report("a", [100.0, 101.0])
    bad.equity_curve = [101.0]
    with pytest.raises(ValueError, match="before the first trading day"):
        viz.plot_equity(bad)
    with pytest.raises(ValueError, match="base"):
        viz.plot_equity(_report("a", [0.0, 1.0]))


# ---------------------------------------------------------------------------
# A run's market health
# ---------------------------------------------------------------------------


def _health(deciles, cost_share, fills=50):
    dead = 0
    for v in reversed(deciles):
        if v:
            break
        dead += 1
    return MarketHealth(
        days=100, total_orders=fills, total_fills=fills, trades_by_decile=list(deciles), slippage_mean=None,
        slippage_median=None, slippage_p90=None, impact_saturations=0, cost_share=cost_share,
        inactive_participants=[], frozen_out_participants=[], denials={},
        dead_trailing_deciles=10 if fills == 0 else dead)


def test_market_health_draws_the_deciles_and_ranks_the_seats():
    health = _health([5, 5, 5, 5, 5, 5, 5, 5, 10, 0], {"a": 0.02, "b": 0.10, "c": 0.05})
    for subject in (health, RunResult(steps=100, reason="end", final_equity={}, health=health)):
        left, right = viz.plot_market_health(subject).axes
        assert [p.get_height() for p in left.patches] == [5] * 8 + [10, 0]
        np.testing.assert_allclose([p.get_width() for p in right.patches], [10, 5, 2])
        labels = dict(zip(right.get_yticks(), [t.get_text() for t in right.get_yticklabels()]))
        assert [labels[y] for y in sorted(labels, reverse=True)] == ["b", "c", "a"]
        assert any("the market stopped" in t.get_text() for t in left.texts)


def test_market_health_needs_a_report():
    with pytest.raises(ValueError, match="no market-health report"):
        viz.plot_market_health(RunResult(steps=1, reason="end", final_equity={}))
    with pytest.raises(TypeError):
        viz.plot_market_health(object())
    quiet = viz.plot_market_health(_health([0] * 10, {}, fills=0)).axes[0]
    assert any("No trades in the run" in t.get_text() for t in quiet.texts)


# ---------------------------------------------------------------------------
# The stylized-fact battery's curves
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def daily_world():
    return SyntheticMarket.generate(seed=7, n_securities=10, n_days=160, build_indices=False,
                                    daily_only=True, vol_clustering=True)


@pytest.fixture(scope="module")
def intraday_world():
    return SyntheticMarket.generate(seed=7, n_securities=4, n_days=62, build_indices=False,
                                    intraday_bar_interval_seconds=60.0, vol_clustering=True,
                                    require_calibration=False)


def test_a_daily_world_draws_the_autocorrelation_panel_from_the_battery(daily_world):
    (ax,) = viz.plot_stylized_facts(daily_world).axes
    returns_acf, squared_acf = daily_acf_curves(daily_world, plots.ACF_LAGS)
    heights = [p.get_height() for p in ax.patches]
    np.testing.assert_allclose(heights, returns_acf + squared_acf)
    assert _legend_texts(ax) == ["returns", "squared returns"]


def test_an_intraday_world_adds_kurtosis_and_the_session_profile(intraday_world, daily_world):
    fig = viz.plot_stylized_facts(intraday_world, daily_world)
    panels = {ax.get_title(loc="left"): ax for ax in fig.axes}
    assert len(panels) == 3
    k_ax = panels["Excess kurtosis of summed returns"]
    v_ax = panels["Mean volume per bar through the session"]
    by_block = kurtosis_by_block(intraday_world, plots.KURTOSIS_BLOCKS)
    assert by_block, "the test world is too small for the kurtosis panel"
    intraday, daily = _labeled_lines(k_ax)
    np.testing.assert_allclose(intraday.get_ydata(), [by_block[b] for b in sorted(by_block)])
    assert daily.get_ydata()[0] == pytest.approx(daily_excess_kurtosis(daily_world))
    np.testing.assert_allclose(v_ax.get_lines()[0].get_ydata(),
                               intraday_volume_profile(intraday_world))


def test_a_world_without_enough_daily_bars_raises():
    short = SyntheticMarket.generate(seed=1, n_securities=3, n_days=20, build_indices=False,
                                     daily_only=True)
    with pytest.raises(ValueError, match="enough daily bars"):
        viz.plot_stylized_facts(short)


# ---------------------------------------------------------------------------
# The dated rules
# ---------------------------------------------------------------------------


def _expected_steps(read, schedules, start=START, end=END):
    """Change points rebuilt from schedule tables: the value on ``start`` and
    on every effective date inside the range, consecutive repeats dropped."""
    dates = sorted({start} | {d for s in schedules for d, _ in s if d and start < d <= end})
    out = []
    for d in dates:
        value = read(d)
        if not out or value != out[-1][1]:
            out.append((d, value))
    return out


def test_the_rule_steps_are_the_schedules():
    """A scan of every day finds exactly the changes the schedule tables hold."""
    steps, mechanisms = plots.rule_steps(START, END, plots.RULES)
    assert steps["settlement"] == _expected_steps(
        lambda d: dated_value(SETTLEMENT_CYCLE_SCHEDULE, d), [SETTLEMENT_CYCLE_SCHEDULE])
    assert steps["dividend_tax"] == _expected_steps(
        lambda d: (round(dated_value(RESIDENT_DIVIDEND_WHT_SCHEDULE, d) * 100, 6),
                   round(dated_value(NONRESIDENT_DIVIDEND_WHT_SCHEDULE, d) * 100, 6)),
        [RESIDENT_DIVIDEND_WHT_SCHEDULE, NONRESIDENT_DIVIDEND_WHT_SCHEDULE])
    assert steps["session_hours"] == _expected_steps(
        lambda d: tuple(t.hour + t.minute / 60 for t in dated_value(SESSION_HOURS_SCHEDULE, d)),
        [SESSION_HOURS_SCHEDULE])
    assert steps["price_limit"] == [(START, 15.0), (CONTINUOUS_TRADING_FROM, 10.0)]
    assert steps["board_lot"] == [(START, 100), (dt.date(2025, 8, 8), 1)]
    assert mechanisms == [(START, MatchingMode.CALL_OVER),
                          (CONTINUOUS_TRADING_FROM, MatchingMode.CONTINUOUS_LOB)]


def test_the_rules_figure_draws_each_rule_on_one_date_axis():
    fig = viz.plot_rules()
    assert len(fig.axes) == len(plots.RULES)
    settlement = fig.axes[plots.RULES.index("settlement")]
    line = settlement.get_lines()[-1]
    assert list(line.get_ydata()) == [7, 5, 4, 3, 3]
    assert list(line.get_xdata())[-1] == END + dt.timedelta(days=1)
    names = [t.get_text() for t in fig.axes[0].texts]
    assert names == ["call-over", "continuous order book"]
    assert _legend_texts(fig.axes[plots.RULES.index("dividend_tax")]) == [
        "residents", "non-residents"]


def test_a_range_before_1954_shows_the_dealer_market():
    fig = viz.plot_rules("1940-01-01", END, ["settlement"])
    (ax,) = fig.axes
    assert [t.get_text() for t in ax.texts] == ["dealer market", "call-over",
                                                "continuous order book"]
    assert list(ax.get_lines()[-1].get_ydata()) == [14, 7, 5, 4, 3, 3]
    # A span too narrow for its name is left unlabeled rather than overflow.
    narrow = viz.plot_rules("1940-01-01", "2010-12-31", ["settlement"]).axes[0]
    assert [t.get_text() for t in narrow.texts] == ["dealer market", "call-over"]


@pytest.mark.parametrize("kwargs", [
    {"rules": ["settlement", "unknown"]},
    {"rules": []},
    {"rules": ["settlement", "settlement"]},
    {"start": "2000-01-02", "end": "2000-01-01"},
])
def test_rule_arguments_are_checked(kwargs):
    with pytest.raises(ValueError):
        viz.plot_rules(**kwargs)


# ---------------------------------------------------------------------------
# The cost of a trade
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_the_cost_steps_equal_a_scan_of_every_day():
    """Pricing at the schedule's dates gives the same cost as pricing every day."""
    start, end = dt.date(2000, 1, 1), dt.date(2022, 12, 31)
    steps = plots.cost_steps(start, end, 100_000.0, None)
    day, i = start, 0
    while day <= end:
        while i + 1 < len(steps) and steps[i + 1][0] <= day:
            i += 1
        assert plots._trade_cost(day, 100_000.0, None) == steps[i][1], day
        day += dt.timedelta(days=1)
    assert len(steps) > 5


def test_every_fee_component_falls_in_one_cost_group():
    """Every component the engine returns, on every schedule date, for both
    sides, board lots and odd lots, each archetype and a minimum commission,
    has a group, and the groups add up to the charge."""
    registry = ParticipantRegistry()
    archetypes = [None] + [registry.archetypes[name] for name in sorted(registry.archetypes)]
    seen = set()
    for on in fee_schedule_dates():
        engines = [FeeEngine(on=on, minimum_commission=5_000.0)]
        engines += [FeeEngine(on=on) if a is None else plots.participant_fee_engine(on, a)
                    for a in archetypes]
        for engine in engines:
            for side in ("buy", "sell"):
                for value, quantity in ((100_000.0, None), (2_000.0, 10), (50_000.0, 10)):
                    charge = engine.equity_trade_cost(value, side, quantity=quantity)
                    seen.update(charge)
                    assert set(charge) <= set(plots.COMPONENT_GROUPS), on
                    assert sum(charge.values()) == pytest.approx(charge.total)
    assert set(plots.COMPONENT_GROUPS.values()) == {key for key, _ in plots.COST_GROUPS}
    assert seen == set(plots.COMPONENT_GROUPS), "a group entry names no component"


def test_an_unknown_fee_component_raises(monkeypatch):
    class _NewLevy(FeeEngine):
        def equity_trade_cost(self, *args, **kwargs):
            return super().equity_trade_cost(*args, **kwargs).plus("new_levy", 1.0)

    monkeypatch.setattr(plots, "FeeEngine", _NewLevy)
    with pytest.raises(ValueError, match="new_levy"):
        viz.plot_trading_cost("2020-01-01", "2020-12-31")


def test_the_cost_figure_stacks_the_groups_for_a_buy_and_a_sell():
    fig = viz.plot_trading_cost(START, END)
    buy, sell = fig.axes
    assert "buy" in buy.get_title(loc="left") and "sell" in sell.get_title(loc="left")
    assert _legend_texts(buy) == [label for _, label in plots.COST_GROUPS][::-1]
    late = viz.plot_trading_cost("2022-01-01", "2023-12-31")
    assert _legend_texts(late.axes[0]) == ["statutory levies", "stamp duties", "brokerage"]


@pytest.mark.parametrize("kwargs", [
    {"start": "2001-01-01", "end": "2000-01-01"},
    {"start": "2000-01-01", "end": "2001-01-01", "value": 0},
])
def test_cost_arguments_are_checked(kwargs):
    with pytest.raises(ValueError):
        viz.plot_trading_cost(**kwargs)


# ---------------------------------------------------------------------------
# Style, isolation and files
# ---------------------------------------------------------------------------


def test_the_palette_is_the_checked_one():
    """The README reports the color check for these five values, in this order."""
    assert plots.SERIES_COLORS == ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4")


#: Settings a caller might have: some the style sets, some it does not, and
#: some read only when a file is written.
_HOSTILE = {
    "font.family": "serif", "xtick.labelsize": 20.0, "grid.color": "red",
    "lines.antialiased": False, "patch.antialiased": False, "path.simplify": False,
    "savefig.facecolor": "white", "savefig.bbox": "tight", "savefig.transparent": True,
    "pdf.fonttype": 42, "svg.fonttype": "none",
}


@pytest.mark.parametrize("suffix", [".png", ".pdf", ".svg"])
def test_a_callers_settings_change_neither_the_figure_nor_its_file(tmp_path, suffix):
    """Built on matplotlib's defaults plus the style and saved on the default
    save settings, a figure writes the same bytes whatever the caller has set,
    and the caller's settings are the same after the call."""
    def write(name):
        fig = viz.plot_rules("2000-01-01", "2012-12-31", ["settlement", "dividend_tax"])
        return viz.save_figure(fig, tmp_path / f"{name}{suffix}").read_bytes()

    clean = write("clean")
    with matplotlib.rc_context(_HOSTILE):
        before = dict(matplotlib.rcParams)
        hostile = write("hostile")
        assert dict(matplotlib.rcParams) == before
    assert hostile == clean


def test_no_function_loads_pyplot():
    child = textwrap.dedent(
        """
        import sys, tempfile, os
        sys.path[:0] = {paths!r}
        import {viz_module} as viz
        fig = viz.plot_rules("2000-01-01", "2001-12-31", ["settlement"])
        viz.save_figure(fig, os.path.join(tempfile.mkdtemp(), "f.png"))
        print("matplotlib.pyplot" in sys.modules)
        """
    ).format(paths=list(sys.path), viz_module=viz.__name__)
    out = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True,
                         check=True)
    assert out.stdout.strip() == "False", out.stdout + out.stderr


@pytest.mark.parametrize("suffix, stamps", [
    (".png", [b"Software"]),
    (".pdf", [b"/Producer", b"/Creator", b"/CreationDate"]),
    (".svg", [b"<dc:date>", b"Matplotlib v"]),
])
def test_save_figure_writes_the_same_bytes_with_no_stamp(tmp_path, suffix, stamps):
    fig = viz.plot_rules("2000-01-01", "2012-12-31", ["settlement"])
    plain = tmp_path / f"plain{suffix}"
    fig.savefig(plain)
    assert any(s in plain.read_bytes() for s in stamps), (
        "matplotlib no longer stamps this format, so this test cannot tell")
    first = viz.save_figure(fig, tmp_path / f"a{suffix}").read_bytes()
    second = viz.save_figure(fig, tmp_path / f"b{suffix}").read_bytes()
    assert first == second
    assert not [s for s in stamps if s in first]


def test_save_figure_refuses_a_format_it_cannot_clean(tmp_path):
    fig = viz.plot_rules("2000-01-01", "2001-12-31", ["settlement"])
    with pytest.raises(ValueError, match=".png, .pdf or .svg"):
        viz.save_figure(fig, tmp_path / "f.eps")
