"""``infrastructure.exact_sum``: exactly rounded float sums, version-independent."""

from __future__ import annotations

import math

import numpy as np
import pytest

from frontier_market.infrastructure.exact_sum import exact_sum


def _left_to_right(values):
    """Python 3.11's float sum: each item added in turn."""
    total = 0
    for v in values:
        total = total + v
    return total


def test_a_float_sum_is_exactly_rounded():
    # Left-to-right addition loses the 1.0 and the ten 0.1s; the exact sum keeps them.
    values = [0.1] * 10 + [1e16, 1.0, -1e16]
    assert exact_sum(values) == math.fsum(values) == 2.0
    assert _left_to_right(values) == 0.0


def test_a_generator_is_accepted():
    assert exact_sum(x / 10 for x in range(1, 4)) == math.fsum([0.1, 0.2, 0.3])


def test_ints_mixed_with_floats_are_summed_exactly():
    assert exact_sum([1, 0.5, 2]) == 3.5


@pytest.mark.parametrize("values, expected, kind", [
    ([], 0, int),                     # an empty sum stays the integer 0
    ([1, 2, 3], 6, int),              # an integer sum stays an integer
    ([True, True], 2, int),           # bools are not floats
])
def test_non_float_sums_keep_the_built_in_result(values, expected, kind):
    result = exact_sum(values)
    assert result == expected and type(result) is kind


def test_numpy_scalars_keep_the_built_in_result():
    values = [np.float64(0.1), np.float64(0.2)]
    result = exact_sum(values)
    assert type(result) is np.float64 and result == np.float64(0.1) + np.float64(0.2)
