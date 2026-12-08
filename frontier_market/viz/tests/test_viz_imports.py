"""``frontier_market.viz`` imports without matplotlib, and a plot then names the extra.

This file needs no matplotlib, so it runs in the environment it guards: an
install without the ``visualization`` extra.
"""

from __future__ import annotations

import subprocess
import sys
import textwrap

from frontier_market import viz

_CHILD = textwrap.dedent(
    """
    import sys
    sys.path[:0] = {paths!r}
    sys.modules["matplotlib"] = None   # as if matplotlib were not installed
    import {viz_module} as viz
    try:
        viz.plot_rules()
    except ImportError as exc:
        print(exc)
    """
)


def test_the_package_imports_without_matplotlib_and_a_plot_names_the_extra():
    child = _CHILD.format(paths=list(sys.path), viz_module=viz.__name__)
    out = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True,
                         check=True)
    assert "'visualization' extra" in out.stdout, out.stdout + out.stderr


_STEPS_CHILD = textwrap.dedent(
    """
    import sys
    sys.path[:0] = {paths!r}
    sys.modules["matplotlib"] = None   # as if matplotlib were not installed
    import {viz_module} as viz
    steps, mechanisms = viz.rule_steps("2006-01-01", "2006-12-31", ["price_limit"])
    costs = viz.cost_steps("2020-01-01", "2021-12-31")
    print(len(steps["price_limit"]), len(mechanisms), len(costs))
    try:
        viz.rule_steps("2007-01-01", "2006-01-01")
    except ValueError:
        print("checked")
    """
)


def test_the_step_functions_need_no_matplotlib():
    """The numbers behind two charts: the 2006 limit and mechanism changes, and
    the 2020-2021 VAT changes (from 25 April 2020, 1 January 2021, 16 December
    2021), with the dates checked before any reading."""
    child = _STEPS_CHILD.format(paths=list(sys.path), viz_module=viz.__name__)
    out = subprocess.run([sys.executable, "-c", child], capture_output=True, text=True,
                         check=True)
    assert out.stdout.split() == ["2", "2", "4", "checked"], out.stdout + out.stderr
