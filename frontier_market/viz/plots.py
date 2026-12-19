"""
Plots of a world, a run and the dated rules
===========================================

Six functions draw what the package produces. Each returns a matplotlib
``Figure`` and neither shows nor saves it:

* :func:`plot_prices`: a world's closes, rebased to 100 (log scale), above
  daily volume.
* :func:`plot_equity`: backtest equity, indexed to 100, above its drawdown.
* :func:`plot_market_health`: trades in each tenth of a run beside each seat's
  trading cost.
* :func:`plot_stylized_facts`: the stylized-fact battery's curves for one world.
* :func:`plot_rules`: the dated rules, one step chart each, on one date axis.
* :func:`plot_trading_cost`: the cost of one trade by component, through the
  eras.

:func:`rule_steps` and :func:`cost_steps` return the numbers the last two draw,
so a table can give a chart's values; they need no matplotlib.

:func:`save_figure` writes a figure as PNG, PDF or SVG without the software
name and date that matplotlib stamps into each file, so one figure always
writes the same bytes.

Design
------
* matplotlib is optional (the ``visualization`` extra). It is imported when a
  function runs, never when the package is imported, and a missing install
  raises an ``ImportError`` that names the extra.
* The object-oriented API only: no ``pyplot``, no backend switch, no global
  setting. Each figure is built on matplotlib's default settings plus this
  module's style (``matplotlib.style.context``), and ``save_figure`` writes on
  the default save settings, so a caller's own settings change neither a
  figure nor its file, and are the same after a call as before it.
* What a step chart shows is read from the package's own lookups: each rule
  for every day of the range, and the fee engine at every date its charges can
  change (``frictions.fees.fee_schedule_dates``). A chart therefore shows what
  a run uses, not a copy of the rules.
* Color follows the entity: the series take the palette's slots in the order
  given, and a figure with two or more series carries a legend.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

import numpy as np

from ..core.regulatory.era_profile import (
    MatchingMode,
    dividend_wht_on,
    get_era_profile,
    normal_board_limit_on,
    settlement_cycle_for_date,
)
from ..core.regulatory.trading_sessions import session_hours_on
from ..frictions.fees import (
    FeeEngine,
    fee_schedule_dates,
    participant_fee_engine,
    statutory_levy_rates,
)
from ..synthetic.stylized_facts import (
    daily_acf_curves,
    daily_excess_kurtosis,
    intraday_volume_profile,
    kurtosis_by_block,
)

# ---------------------------------------------------------------------------
# Palette and style
# ---------------------------------------------------------------------------

#: Categorical slots, in a fixed order: blue, orange, aqua, yellow, magenta.
#: Checked against the surface below for lightness, chroma and the distance
#: between neighboring slots as seen with and without color-vision deficiency:
#: the worst neighboring pair is 9.1 apart under simulated color blindness and
#: 19.6 with normal vision (OKLab distance times 100; 8 and 15 are the usual
#: floors). Aqua, yellow and magenta have less than 3:1 contrast with the
#: surface, so a figure with two or more series always carries a legend.
SERIES_COLORS: Tuple[str, ...] = ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4")

_SURFACE = "#fcfcfb"
_INK = "#0b0b0b"
_INK_SECONDARY = "#52514e"
_MUTED = "#898781"
_GRID = "#e1e0d9"
_BASELINE = "#c3c2b7"
#: Behind the dealer market and the call-over in :func:`plot_rules`; the
#: continuous order book is left unshaded, and a label names every span.
_MECHANISM_SHADE = "#f0efec"

_STYLE: Dict[str, Any] = {
    "font.family": "DejaVu Sans",     # ships with matplotlib: the same glyphs everywhere
    "font.size": 9.0,
    "text.color": _INK,
    "figure.facecolor": _SURFACE,
    "figure.dpi": 100,
    "axes.facecolor": _SURFACE,
    "axes.edgecolor": _BASELINE,
    "axes.linewidth": 0.8,
    "axes.titlesize": 9.5,
    "axes.titlelocation": "left",
    "axes.titlecolor": _INK,
    "axes.labelsize": 8.5,
    "axes.labelcolor": _INK_SECONDARY,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.grid": True,
    "axes.grid.axis": "y",
    "axes.axisbelow": True,
    "grid.color": _GRID,
    "grid.linewidth": 0.6,
    "grid.linestyle": "-",
    "xtick.color": _BASELINE,
    "ytick.color": _BASELINE,
    "xtick.labelcolor": _INK_SECONDARY,
    "ytick.labelcolor": _INK_SECONDARY,
    "xtick.labelsize": 8.0,
    "ytick.labelsize": 8.0,
    "legend.frameon": False,
    "legend.fontsize": 8.0,
    "lines.linewidth": 1.5,
    "lines.solid_capstyle": "round",
    "lines.solid_joinstyle": "round",
}

#: At most this many series in one figure; more cannot be told apart reliably.
MAX_SERIES = 4

#: What :func:`save_figure` removes from each format: the software name and
#: version, and the date of writing.
_STAMPS: Dict[str, Dict[str, None]] = {
    ".png": {"Software": None},
    ".pdf": {"Creator": None, "Producer": None, "CreationDate": None},
    ".svg": {"Creator": None, "Date": None},
}


def _matplotlib():
    """matplotlib and its ``Figure`` class, or an ``ImportError`` naming the extra."""
    try:
        import matplotlib
        import matplotlib.style  # a submodule: ``import matplotlib`` alone does not load it
        from matplotlib.figure import Figure
    except ImportError as exc:
        raise ImportError(
            "frontier_market.viz needs matplotlib: install the package's "
            "'visualization' extra") from exc
    return matplotlib, Figure


def _style(mpl):
    """matplotlib's default settings plus :data:`_STYLE`, for the duration of a
    ``with`` block. Starting from the defaults, not the caller's settings, makes
    a figure the same whatever the caller has set."""
    return mpl.style.context(["default", _STYLE])


def _check_count(items: Sequence[Any], what: str) -> None:
    if not items:
        raise ValueError(f"no {what} given")
    if len(items) > MAX_SERIES:
        raise ValueError(
            f"at most {MAX_SERIES} {what} in one figure, got {len(items)}: more "
            "series than that cannot be told apart; draw several figures")
    if len(set(items)) != len(items):
        raise ValueError(f"the same {what} is given twice: {list(items)}")


def _legend(ax, n_series: int, **kwargs) -> None:
    if n_series >= 2:
        ax.legend(**kwargs)


def _date_axis(ax) -> None:
    from matplotlib.dates import AutoDateLocator, ConciseDateFormatter

    locator = AutoDateLocator(minticks=4, maxticks=9)
    ax.xaxis.set_major_locator(locator)
    ax.xaxis.set_major_formatter(ConciseDateFormatter(locator))


def _compact(value: float, _pos: Any = None) -> str:
    """0 / 1,000 / 9,000 in full under 10,000; 10K / 2.5M above."""
    magnitude = abs(value)
    if magnitude >= 1e6:
        return f"{value / 1e6:g}M"
    if magnitude >= 1e4:
        return f"{value / 1e3:g}K"
    return f"{value:,.0f}"


def _log_axis(ax, values: np.ndarray) -> None:
    """A log y-axis labeled in plain numbers."""
    from matplotlib.ticker import FuncFormatter, LogLocator, MaxNLocator, NullLocator

    finite = values[np.isfinite(values)]
    ax.set_yscale("log")
    if finite.max() / finite.min() >= 10.0:
        ax.yaxis.set_major_locator(LogLocator(subs=(1.0, 2.0, 5.0)))
    else:
        ax.yaxis.set_major_locator(MaxNLocator(nbins=6))
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}" if v >= 10 else f"{v:g}"))
    ax.yaxis.set_minor_locator(NullLocator())


def _plot_gapped(ax, dates: Sequence[dt.date], values: np.ndarray, color: str,
                 linewidth: float, label: Optional[str] = None, zorder: float = 2) -> None:
    """A line that breaks at NaN, with a dot for each value that stands alone
    between two gaps (a one-day stretch draws no segment)."""
    ax.plot(dates, values, color=color, linewidth=linewidth, label=label, zorder=zorder)
    present = np.isfinite(values)
    alone = present & ~np.r_[False, present[:-1]] & ~np.r_[present[1:], False]
    if alone.any():
        ax.plot([d for d, a in zip(dates, alone) if a], values[alone], linestyle="none",
                marker="o", markersize=2.5, markeredgewidth=0, color=color, zorder=zorder)


def _step_xy(steps: Sequence[Tuple[dt.date, Any]], end: dt.date) -> Tuple[List[dt.date], List[Any]]:
    """Change points as a ``where="post"`` step series that runs through ``end``."""
    xs = [d for d, _ in steps] + [end + dt.timedelta(days=1)]
    ys = [v for _, v in steps] + [steps[-1][1]]
    return xs, ys


def save_figure(fig, path: Union[str, Path], *, dpi: int = 200) -> Path:
    """Write ``fig`` to ``path`` as PNG, PDF or SVG, chosen by the suffix.

    The file carries no software name, version or date: matplotlib stamps them
    by default (PNG ``Software``; PDF ``Creator``, ``Producer`` and
    ``CreationDate``; SVG ``Creator`` and ``Date``), and an SVG's element ids
    come from a fixed salt instead of a random one. The file is written on
    matplotlib's default save settings, whatever the caller has set. One figure
    therefore always writes the same bytes with one matplotlib version. ``dpi``
    sets a PNG's resolution. Returns the path.
    """
    mpl, _ = _matplotlib()
    path = Path(path)
    stamps = _STAMPS.get(path.suffix.lower())
    if stamps is None:
        raise ValueError(f"save_figure writes .png, .pdf or .svg files, not {path.suffix!r}")
    with mpl.style.context(["default", {"svg.hashsalt": "frontier_market"}]):
        fig.savefig(path, dpi=dpi, metadata=dict(stamps))
    return path


# ---------------------------------------------------------------------------
# A world's prices
# ---------------------------------------------------------------------------


def plot_prices(world, tickers: Union[str, Sequence[str]]):
    """A world's daily closes, rebased to 100 on each name's first trading
    day (log scale), above its daily volume, for at most four names.

    ``world`` is a ``SyntheticMarket`` (anything with ``prices``, a dict of
    ticker to daily bars). On a day a name does not trade (before it lists,
    after it delists, or on an era's no-trade day, as the world's
    ``active_mask`` records) the world carries the last close flat with no
    volume; here the line breaks instead, and a day traded between two
    untraded days shows as a dot.
    """
    mpl, Figure = _matplotlib()
    names = [tickers] if isinstance(tickers, str) else list(tickers)
    _check_count(names, "tickers")
    masks = getattr(world, "active_mask", None) or {}
    series = []
    for name in names:
        if name not in world.prices:
            raise KeyError(f"{name!r} is not in the world's prices")
        bars = world.prices[name]
        flags = masks.get(name) or [True] * len(bars)
        if len(flags) != len(bars):
            raise ValueError(f"{name}: {len(flags)} activity flags for {len(bars)} bars")
        close = np.array([b.close if f else np.nan for b, f in zip(bars, flags)], dtype=float)
        volume = np.array([b.volume if f else np.nan for b, f in zip(bars, flags)], dtype=float)
        traded = np.flatnonzero(np.isfinite(close))
        if not len(traded):
            raise ValueError(f"{name} never trades in this world")
        series.append((name, [b.date for b in bars], close / close[traded[0]] * 100.0, volume))

    with _style(mpl):
        fig = Figure(figsize=(8.0, 5.0), layout="constrained")
        top, bottom = fig.subplots(2, 1, sharex=True, gridspec_kw={"height_ratios": (3.0, 1.3)})
        top.axhline(100.0, color=_BASELINE, linewidth=0.8, zorder=1)
        for i, (name, dates, rebased, volume) in enumerate(series):
            _plot_gapped(top, dates, rebased, SERIES_COLORS[i], 1.5, label=name)
            _plot_gapped(bottom, dates, volume, SERIES_COLORS[i], 1.0)
        _log_axis(top, np.concatenate([s[2] for s in series]))
        top.set_title("Close, rebased to 100 on the first trading day (log scale)")
        bottom.set_title("Daily volume (shares)")
        bottom.set_ylim(bottom=0)
        from matplotlib.ticker import FuncFormatter

        bottom.yaxis.set_major_formatter(FuncFormatter(_compact))
        _date_axis(bottom)
        _legend(top, len(series), loc="best")
    return fig


# ---------------------------------------------------------------------------
# A backtest's equity
# ---------------------------------------------------------------------------


def plot_equity(reports):
    """Backtest equity indexed to 100 at the start, above its drawdown, for
    at most four reports.

    ``reports`` is what ``simulation.run_backtest`` returns (a dict of
    participant id to ``BacktestReport``), any dict of label to report (to name
    a baseline and a counterfactual of the same seat apart), a sequence of
    reports (labeled by participant id), or one report. A report's
    ``equity_curve`` starts with the value before the first trading day, so it
    holds one more value than ``dates``: that value is the base of the index,
    and the drawdown is measured from the running peak, the base included.
    """
    mpl, Figure = _matplotlib()
    if hasattr(reports, "equity_curve"):
        labeled = [(str(reports.participant_id), reports)]
    elif isinstance(reports, Mapping):
        labeled = [(str(k), r) for k, r in reports.items()]
    else:
        labeled = [(str(r.participant_id), r) for r in reports]
    _check_count([label for label, _ in labeled], "reports")
    series = []
    for label, report in labeled:
        curve = np.asarray(report.equity_curve, dtype=float)
        if not report.dates:
            raise ValueError(f"{label}: the report has no trading days")
        if len(curve) != len(report.dates) + 1:
            raise ValueError(
                f"{label}: {len(curve)} equity values for {len(report.dates)} dates; "
                "the curve starts with the value before the first trading day")
        if curve[0] <= 0:
            raise ValueError(f"{label}: the starting equity is {curve[0]}, so it cannot be a base of 100")
        drawdown = (curve / np.maximum.accumulate(curve) - 1.0) * 100.0
        series.append((label, list(report.dates), (curve / curve[0] * 100.0)[1:], drawdown[1:]))

    with _style(mpl):
        fig = Figure(figsize=(8.0, 5.0), layout="constrained")
        top, bottom = fig.subplots(2, 1, sharex=True, gridspec_kw={"height_ratios": (3.0, 1.5)})
        top.axhline(100.0, color=_BASELINE, linewidth=0.8, zorder=1)
        bottom.axhline(0.0, color=_BASELINE, linewidth=0.8, zorder=1)
        for i, (label, dates, index, drawdown) in enumerate(series):
            top.plot(dates, index, color=SERIES_COLORS[i], label=label, zorder=2)
            bottom.plot(dates, drawdown, color=SERIES_COLORS[i], linewidth=1.0, label=label, zorder=2)
        top.set_title("Equity, indexed to 100 before the first trading day")
        bottom.set_title("Drawdown from the running peak (%)")
        _date_axis(bottom)
        _legend(top, len(series), loc="best")
    return fig


# ---------------------------------------------------------------------------
# A run's market health
# ---------------------------------------------------------------------------


def plot_market_health(result):
    """Trades in each tenth of a run, beside each seat's trading cost.

    ``result`` is a ``RunResult`` from ``MarketSimulation.run`` or its
    ``MarketHealth``. The left panel's columns are ``trades_by_decile``: a
    trailing zero means the market stopped trading, and the panel says so. The
    right panel ranks the seats by ``cost_share``, fees and slippage as a
    percentage of starting capital.
    """
    mpl, Figure = _matplotlib()
    health = getattr(result, "health", result)
    if health is None:
        raise ValueError("this run carries no market-health report (its health is None)")
    for attribute in ("trades_by_decile", "cost_share", "dead_trailing_deciles", "total_fills"):
        if not hasattr(health, attribute):
            raise TypeError(f"expected a RunResult or a MarketHealth, got {type(result).__name__}")
    deciles = [int(v) for v in health.trades_by_decile]
    ranked = sorted(health.cost_share.items(), key=lambda kv: (-kv[1], kv[0]))
    if health.total_fills == 0:
        note = "No trades in the run."
    elif health.dead_trailing_deciles > 0:
        tenths = "tenth" if health.dead_trailing_deciles == 1 else "tenths"
        note = f"No trades in the last {health.dead_trailing_deciles} {tenths}: the market stopped."
    else:
        note = None

    with _style(mpl):
        fig = Figure(figsize=(9.0, max(3.4, 0.24 * len(ranked) + 1.3)), layout="constrained")
        left, right = fig.subplots(1, 2, gridspec_kw={"width_ratios": (1.0, 1.25)})
        positions = np.arange(1, len(deciles) + 1)
        left.bar(positions, deciles, width=0.62, color=SERIES_COLORS[0], zorder=2)
        left.set_xticks(positions)
        left.set_xlabel("tenth of the run")
        left.set_title("Trades in each tenth of the run")
        from matplotlib.ticker import FuncFormatter

        left.yaxis.set_major_formatter(FuncFormatter(_compact))
        if note:
            left.text(0.02, 0.97, note, transform=left.transAxes, ha="left", va="top",
                      color=_INK_SECONDARY, fontsize=8.0)
        right.set_title("Trading cost by seat: fees and slippage,\n% of starting capital")
        right.grid(False, axis="y")
        right.grid(True, axis="x")
        if ranked:
            rows = np.arange(len(ranked))[::-1]
            right.barh(rows, [v * 100.0 for _, v in ranked], height=0.62,
                       color=SERIES_COLORS[0], zorder=2)
            right.set_yticks(rows)
            right.set_yticklabels([name for name, _ in ranked])
            right.set_xlim(left=0)
        else:
            right.text(0.5, 0.5, "No seat has a starting capital to measure against.",
                       transform=right.transAxes, ha="center", va="center", color=_INK_SECONDARY)
    return fig


# ---------------------------------------------------------------------------
# The stylized-fact battery's curves
# ---------------------------------------------------------------------------

#: Lags of the daily autocorrelation panel (the battery tests lags 1 to 10).
ACF_LAGS = 20
#: Block sizes, in bars, of the kurtosis panel.
KURTOSIS_BLOCKS: Tuple[int, ...] = (1, 5, 15, 30, 60)


def plot_stylized_facts(world, daily_world=None):
    """The stylized-fact battery's curves for one world.

    Always: the mean autocorrelation of daily returns and of squared daily
    returns at lags 1 to 20 (returns show none; squared returns, the
    volatility, decay slowly). When the world has intraday bars, also: the
    excess kurtosis of intraday returns summed over longer and longer blocks of
    bars, beside the daily value (the tails are fat intraday and thin out
    under aggregation; the daily price limit cuts the daily ones), and the mean
    volume per bar through the continuous session (the U-shape).

    The curves come from ``synthetic.stylized_facts`` and use the battery's own
    returns and estimators, so the figure shows what
    ``validate_stylized_facts`` tests. ``daily_world``, when given, supplies
    the daily kurtosis instead of ``world``: the validation report compares an
    intraday world with a daily-only one built from the same seed.
    """
    mpl, Figure = _matplotlib()
    returns_acf, squared_acf = daily_acf_curves(world, ACF_LAGS)
    if not returns_acf:
        raise ValueError(
            "no name in the world has enough daily bars for the battery "
            "(StylizedFactThresholds.min_daily_obs)")
    intraday = hasattr(world, "has_intraday") and world.has_intraday()
    if intraday:
        by_block = kurtosis_by_block(world, KURTOSIS_BLOCKS)
        daily_kurtosis = daily_excess_kurtosis(daily_world if daily_world is not None else world)
        profile = intraday_volume_profile(world)

    with _style(mpl):
        if intraday:
            fig = Figure(figsize=(8.0, 6.2), layout="constrained")
            panels = fig.subplot_mosaic([["acf", "acf"], ["kurtosis", "volume"]])
            acf_ax = panels["acf"]
        else:
            fig = Figure(figsize=(8.0, 3.2), layout="constrained")
            acf_ax = fig.subplots()
        lags = np.arange(1, len(returns_acf) + 1)
        # Above the bars: their surface-colored edges would cut a line below them.
        acf_ax.axhline(0.0, color=_BASELINE, linewidth=0.8, zorder=3)
        acf_ax.bar(lags - 0.2, returns_acf, width=0.4, color=SERIES_COLORS[0],
                   edgecolor=_SURFACE, linewidth=1.0, label="returns", zorder=2)
        acf_ax.bar(lags + 0.2, squared_acf, width=0.4, color=SERIES_COLORS[1],
                   edgecolor=_SURFACE, linewidth=1.0, label="squared returns", zorder=2)
        acf_ax.set_xticks(lags)
        acf_ax.set_xlabel("lag (trading days)")
        acf_ax.set_title("Daily autocorrelation, mean across names")
        _legend(acf_ax, 2, loc="upper right")
        if intraday:
            k_ax, v_ax = panels["kurtosis"], panels["volume"]
            k_ax.axhline(0.0, color=_BASELINE, linewidth=0.8, zorder=1)
            k_ax.set_title("Excess kurtosis of summed returns")
            k_ax.set_xscale("log")
            k_ax.set_xticks(list(KURTOSIS_BLOCKS))
            k_ax.set_xticklabels([str(b) for b in KURTOSIS_BLOCKS])
            k_ax.minorticks_off()
            k_ax.set_xlabel("block (intraday bars)")
            n_series = 0
            if by_block:
                blocks = sorted(by_block)
                k_ax.plot(blocks, [by_block[b] for b in blocks], color=SERIES_COLORS[0],
                          marker="o", markersize=4.5, markeredgecolor=_SURFACE,
                          markeredgewidth=1.0, label="intraday", zorder=3)
                n_series += 1
            if daily_kurtosis is not None:
                k_ax.axhline(daily_kurtosis, color=SERIES_COLORS[1], linewidth=1.5,
                             label="daily", zorder=2)
                n_series += 1
            if not by_block:
                k_ax.text(0.5, 0.5, "Too few intraday returns.", transform=k_ax.transAxes,
                          ha="center", va="center", color=_INK_SECONDARY)
            _legend(k_ax, n_series, loc="upper right")
            centers = (np.arange(len(profile)) + 0.5) / len(profile) * 100.0
            v_ax.plot(centers, profile, color=SERIES_COLORS[0], marker="o", markersize=4.5,
                      markeredgecolor=_SURFACE, markeredgewidth=1.0, zorder=2)
            v_ax.set_xlim(0.0, 100.0)
            v_ax.set_ylim(bottom=0)
            v_ax.set_xlabel("time through the continuous session (%)")
            v_ax.set_title("Mean volume per bar through the session")
            from matplotlib.ticker import FuncFormatter

            v_ax.yaxis.set_major_formatter(FuncFormatter(_compact))
    return fig


# ---------------------------------------------------------------------------
# The dated rules
# ---------------------------------------------------------------------------


def _hours(times) -> Tuple[float, float]:
    return tuple(round(t.hour + t.minute / 60.0, 6) for t in times)  # type: ignore[return-value]


#: The rules :func:`plot_rules` draws, in its order: name -> (reader, title).
#: A reader gives the rule's value on a date, as the package applies it.
_RULE_READERS = {
    "price_limit": (
        lambda d: round(normal_board_limit_on(d) * 100.0, 6),
        "Daily price limit on the normal board (%)"),
    "settlement": (
        settlement_cycle_for_date,
        "Settlement cycle (business days after the trade)"),
    "board_lot": (
        lambda d: get_era_profile(d).min_board_lot,
        "Board lot (shares)"),
    "dividend_tax": (
        lambda d: (round(dividend_wht_on(d, non_resident=False) * 100.0, 6),
                   round(dividend_wht_on(d, non_resident=True) * 100.0, 6)),
        "Dividend withholding tax (%)"),
    "session_hours": (
        lambda d: _hours(session_hours_on(d)),
        "Trading session, open to close (local time)"),
}

#: The names :func:`plot_rules` accepts, in the order it draws them.
RULES: Tuple[str, ...] = tuple(_RULE_READERS)

_MECHANISM_NAMES = {
    MatchingMode.OTC_DEALER: "dealer market",
    MatchingMode.CALL_OVER: "call-over",
    MatchingMode.CONTINUOUS_LOB: "continuous order book",
}


def rule_steps(
    start: Union[str, dt.date] = dt.date(1954, 1, 1),
    end: Union[str, dt.date] = dt.date(2025, 12, 31),
    rules: Sequence[str] = RULES,
) -> Tuple[Dict[str, List[Tuple[dt.date, Any]]], List[Tuple[dt.date, MatchingMode]]]:
    """The numbers :func:`plot_rules` draws: each rule's value on ``start`` and
    at every date it changes up to ``end``, and the matching mechanism's.

    Returns ``(steps, mechanisms)``. ``steps`` maps each rule of ``rules`` to
    its ``(date, value)`` changes, in the units the chart's titles give:
    ``price_limit`` in percent, ``settlement`` in business days, ``board_lot``
    in shares, ``dividend_tax`` as (residents, non-residents) in percent and
    ``session_hours`` as (open, close) in hours. ``mechanisms`` lists the
    ``(date, MatchingMode)`` changes. Every day of the range is read with the
    lookup a run uses. Needs no matplotlib.
    """
    start, end = _as_date(start), _as_date(end)
    if start > end:
        raise ValueError(f"start {start} is after end {end}")
    rules = list(rules)
    unknown = [r for r in rules if r not in _RULE_READERS]
    if unknown or not rules or len(set(rules)) != len(rules):
        raise ValueError(f"rules must be distinct names from {list(RULES)}, got {rules}")
    readers = {name: _RULE_READERS[name][0] for name in rules}
    steps: Dict[str, List[Tuple[dt.date, Any]]] = {name: [] for name in rules}
    mechanisms: List[Tuple[dt.date, MatchingMode]] = []
    day = start
    one_day = dt.timedelta(days=1)
    while day <= end:
        for name, read in readers.items():
            value = read(day)
            if not steps[name] or value != steps[name][-1][1]:
                steps[name].append((day, value))
        mode = get_era_profile(day).matching_mode
        if not mechanisms or mode != mechanisms[-1][1]:
            mechanisms.append((day, mode))
        day += one_day
    return steps, mechanisms


def _as_date(value: Union[str, dt.date]) -> dt.date:
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    return dt.date.fromisoformat(value)


def plot_rules(
    start: Union[str, dt.date] = dt.date(1954, 1, 1),
    end: Union[str, dt.date] = dt.date(2025, 12, 31),
    rules: Sequence[str] = RULES,
):
    """The dated rules from ``start`` to ``end``, one step chart each, on one
    date axis, with the matching mechanism of each period shaded.

    ``rules`` picks from :data:`RULES`: ``price_limit`` (the normal board's
    daily limit), ``settlement`` (the cycle in business days), ``board_lot``,
    ``dividend_tax`` (withholding for residents and for non-residents) and
    ``session_hours`` (the session's open and close). Every rule is read for
    every day of the range with the lookup a run uses, and kept where it
    changes.
    """
    mpl, Figure = _matplotlib()
    steps, mechanisms = rule_steps(start, end, rules)
    rules, start, end = list(steps), _as_date(start), _as_date(end)
    stop = end + dt.timedelta(days=1)
    spans = [(d, mechanisms[i + 1][0] if i + 1 < len(mechanisms) else stop, mode)
             for i, (d, mode) in enumerate(mechanisms)]

    with _style(mpl):
        fig = Figure(figsize=(8.0, 0.6 + 1.45 * len(rules)), layout="constrained")
        axes = fig.subplots(len(rules), 1, sharex=True, squeeze=False)[:, 0]
        for ax, name in zip(axes, rules):
            for left, right, mode in spans:
                if mode is not MatchingMode.CONTINUOUS_LOB:
                    ax.axvspan(left, right, color=_MECHANISM_SHADE, linewidth=0, zorder=0)
            for left, _, _ in spans[1:]:
                ax.axvline(left, color=_BASELINE, linewidth=0.8, zorder=1)
            xs, ys = _step_xy(steps[name], end)
            if name == "dividend_tax":
                ax.step(xs, [v[0] for v in ys], where="post", color=SERIES_COLORS[0],
                        label="residents", zorder=3)
                ax.step(xs, [v[1] for v in ys], where="post", color=SERIES_COLORS[1],
                        label="non-residents", zorder=2)
                values = sorted({x for v in ys for x in v})
                _legend(ax, 2, loc="lower left")
            elif name == "session_hours":
                opens, closes = [v[0] for v in ys], [v[1] for v in ys]
                ax.fill_between(xs, opens, closes, step="post", color=SERIES_COLORS[0],
                                alpha=0.15, linewidth=0, zorder=1)
                ax.step(xs, opens, where="post", color=SERIES_COLORS[0], zorder=2)
                ax.step(xs, closes, where="post", color=SERIES_COLORS[0], zorder=2)
                values = sorted(set(opens) | set(closes))
            else:
                ax.step(xs, ys, where="post", color=SERIES_COLORS[0], zorder=2)
                values = sorted(set(ys))
            ax.set_yticks(values)
            if name == "session_hours":
                ax.set_yticklabels([f"{int(h):02d}:{round(h % 1 * 60):02d}" for h in values])
            else:
                ax.set_yticklabels([f"{v:g}" for v in values])
            low, high = min(values), max(values)
            pad = (high - low) * 0.18 or max(abs(high) * 0.18, 0.5)
            ax.set_ylim(low - pad, high + pad)
            ax.set_title(_RULE_READERS[name][1])
        axes[0].set_xlim(start, stop)
        total_days = (stop - start).days
        for left, right, mode in spans:
            if (right - left).days >= 0.12 * total_days:
                axes[0].annotate(_MECHANISM_NAMES[mode], xy=(left, 1.0),
                                 xycoords=("data", "axes fraction"), xytext=(4, -3),
                                 textcoords="offset points", ha="left", va="top",
                                 color=_INK_SECONDARY, fontsize=7.5)
        _date_axis(axes[-1])
    return fig


# ---------------------------------------------------------------------------
# The cost of a trade
# ---------------------------------------------------------------------------

#: The stacked groups of :func:`plot_trading_cost`, bottom to top: key, label.
COST_GROUPS: Tuple[Tuple[str, str], ...] = (
    ("brokerage", "brokerage"),
    ("vat", "VAT on brokerage"),
    ("duties", "stamp duties"),
    ("levies", "statutory levies"),
    ("certificates", "certificate handling"),
)

#: The group of every component ``FeeEngine.equity_trade_cost`` returns.
#: ``FeeBreakdown`` names its components but does not group them. A levy the
#: schedule names that is not listed here, as in a schedule loaded through the
#: config override, is a statutory levy (``statutory_levy_rates``); any other
#: component missing here raises in :func:`plot_trading_cost` rather than
#: vanish.
COMPONENT_GROUPS: Dict[str, str] = {
    "brokerage": "brokerage",
    "minimum_commission_topup": "brokerage",
    "vat_on_brokerage": "vat",
    "stamp_duty": "duties",
    "contract_note_stamp_duty": "duties",
    "cmr_investor_fee": "levies",
    "icf_broker_contribution": "levies",
    "fme_fee": "levies",
    "fme_compensation_fund_fee": "levies",
    "cdr_fee": "levies",
    "cdr_guarantee_fund_fee": "levies",
    "physical_settlement_cost": "certificates",
}

_GROUP_KEYS = tuple(key for key, _ in COST_GROUPS)


def _trade_cost(on: dt.date, value: float, archetype) -> Dict[str, Tuple[float, ...]]:
    """A buy's and a sell's cost on ``on``, per group, as % of ``value``."""
    engine = FeeEngine(on=on) if archetype is None else participant_fee_engine(on, archetype)
    levies = statutory_levy_rates(on)
    out: Dict[str, Tuple[float, ...]] = {}
    for side in ("buy", "sell"):
        groups = dict.fromkeys(_GROUP_KEYS, 0.0)
        for component, amount in engine.equity_trade_cost(value, side).items():
            group = COMPONENT_GROUPS.get(component)
            if group is None and component in levies:
                group = "levies"
            if group is None:
                raise ValueError(
                    f"the fee engine returned {component!r}, which no cost group holds: "
                    "add it to frontier_market.viz.plots.COMPONENT_GROUPS")
            groups[group] += amount
        out[side] = tuple(groups[key] / value * 100.0 for key in _GROUP_KEYS)
    return out


def cost_steps(
    start: Union[str, dt.date],
    end: Union[str, dt.date],
    value: float = 100_000.0,
    archetype=None,
) -> List[Tuple[dt.date, Dict[str, Tuple[float, ...]]]]:
    """The numbers :func:`plot_trading_cost` draws: the cost of a trade of
    ``value`` FMU on ``start`` and at every date it changes up to ``end``.

    Each step is ``(date, {"buy": costs, "sell": costs})``, where ``costs``
    gives one percentage of the trade per group of :data:`COST_GROUPS`, in that
    order. ``archetype`` is as in :func:`plot_trading_cost`. Needs no
    matplotlib.
    """
    start, end = _as_date(start), _as_date(end)
    if start > end:
        raise ValueError(f"start {start} is after end {end}")
    if not value > 0:
        raise ValueError(f"value must be positive, got {value}")
    value = float(value)
    candidates = [start] + [d for d in fee_schedule_dates() if start < d <= end]
    steps: List[Tuple[dt.date, Dict[str, Tuple[float, ...]]]] = []
    for day in candidates:
        cost = _trade_cost(day, value, archetype)
        if not steps or cost != steps[-1][1]:
            steps.append((day, cost))
    return steps


def plot_trading_cost(
    start: Union[str, dt.date],
    end: Union[str, dt.date],
    value: float = 100_000.0,
    archetype=None,
):
    """What one trade of ``value`` FMU costs from ``start`` to ``end``, as a
    percentage of the trade, a buy above a sell, stacked by component:
    brokerage, VAT on brokerage, stamp duties, statutory levies and, before
    the central depository, certificate handling.

    The fee engine prices the trade at every date its charges can change
    (``frictions.fees.fee_schedule_dates``); between two such dates the cost is
    constant. The trade is priced by value alone, so it is a board-lot trade,
    and an exchange scale that charges by the share price charges its rate for
    prices above its bands. ``archetype=None`` prices at the schedule's
    maximum brokerage, which is what a retail seat pays; an
    ``InvestorArchetype`` prices at its negotiated rate
    (``frictions.fees.participant_fee_engine``). The schedules start in 1920.
    """
    mpl, Figure = _matplotlib()
    steps = cost_steps(start, end, value, archetype)
    start, end = _as_date(start), _as_date(end)
    shown = [i for i, key in enumerate(_GROUP_KEYS)
             if any(cost[side][i] for _, cost in steps for side in ("buy", "sell"))]
    whose = ("the schedule's maximum brokerage" if archetype is None
             else f"the {archetype.name} archetype's negotiated brokerage")

    with _style(mpl):
        fig = Figure(figsize=(8.0, 5.6), layout="constrained")
        axes = fig.subplots(2, 1, sharex=True, sharey=True)
        for ax, side in zip(axes, ("buy", "sell")):
            xs, ys = _step_xy([(d, cost[side]) for d, cost in steps], end)
            layers = [[v[i] for v in ys] for i in shown]
            ax.stackplot(xs, *layers, step="post", colors=[SERIES_COLORS[i] for i in shown],
                         labels=[COST_GROUPS[i][1] for i in shown], edgecolor=_SURFACE,
                         linewidth=0.8, zorder=2)
            ax.set_title(f"A {side} of {value:,.0f} FMU at {whose}: cost, % of the trade")
            ax.set_ylim(bottom=0)
        axes[0].set_xlim(start, end + dt.timedelta(days=1))
        # The legend is always drawn, one group included: the titles do not
        # name the groups. Top to bottom, as the stack reads.
        handles, labels = axes[0].get_legend_handles_labels()
        axes[0].legend(handles=handles[::-1], labels=labels[::-1],
                       loc="upper left", bbox_to_anchor=(1.0, 1.0))
        _date_axis(axes[-1])
    return fig
