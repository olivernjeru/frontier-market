"""
FME Plots
=========

Figures of what the package produces: a world's prices, a backtest's equity, a
run's market health, the stylized-fact battery's curves, the dated rules and
the cost of a trade through the eras. Each function returns a matplotlib
``Figure``; ``save_figure`` writes one as PNG, PDF or SVG with no software or
date stamp, so one figure always writes the same bytes. ``rule_steps`` and
``cost_steps`` return the numbers the last two draw, and need no matplotlib.

matplotlib is optional: install the ``visualization`` extra. This package
imports without it, and a function called without it raises an
``ImportError`` that names the extra. See ``viz/README.md``.

Usage::

    from frontier_market.viz import plot_rules, save_figure
    fig = plot_rules()                       # 1954 to 2025, every rule
    save_figure(fig, "rules.png")
"""

from .plots import (
    cost_steps,
    plot_equity,
    plot_market_health,
    plot_prices,
    plot_rules,
    plot_stylized_facts,
    plot_trading_cost,
    rule_steps,
    save_figure,
)

__all__ = [
    "plot_prices",
    "plot_equity",
    "plot_market_health",
    "plot_stylized_facts",
    "plot_rules",
    "plot_trading_cost",
    "rule_steps",
    "cost_steps",
    "save_figure",
]
