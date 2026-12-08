"""
Multi-Seed Batch World Generation
==================================

Convenience helpers for generating ensembles of synthetic worlds, used
when an experiment needs proper out-of-distribution evaluation rather
than a single train/test split.

Two modes:
    - :func:`generate_multi_seed_universes` -- sequential generation.
    - :func:`generate_multi_seed_universes_parallel` -- ``concurrent.futures``-
      backed parallel generation. Useful for n_seeds >= 8 + n_days >= 1000.

Properties guaranteed:
    - Each output ``SyntheticMarket`` is independent and deterministic
      from its seed (same seed in two batches -> identical world).
    - Determinism holds across a process boundary, not just within one
      interpreter: sequential, threaded and process-pool runs of the same
      seeds produce identical worlds (asserted by
      ``tests/test_batch.py::test_process_pool_matches_sequential``).
    - Output order follows ``seeds``, never completion order.
    - Empty seed list -> empty list.
    - Duplicate seeds raise (no silent duplicate worlds).
    - All other ``SyntheticMarket.generate`` parameters are forwarded
      verbatim through ``**kwargs``.

``ProcessPoolExecutor`` must pickle the callable it runs, so the worker is the
module-level ``_generate_one``, and the pool never starts with ``fork`` (see
``_safe_start_method``).
"""

from __future__ import annotations

import multiprocessing
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from functools import partial
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .world import SyntheticMarket


def _safe_start_method() -> str:
    """``forkserver`` where available, else ``spawn`` -- never ``fork``.

    ``fork`` is the CPython default on Linux and is ~1.9 s cheaper per pool,
    but forking a multi-threaded parent can deadlock the child; Python 3.12
    emits a ``DeprecationWarning`` saying so, and 3.14 changes the Linux
    default to ``forkserver``. All three methods were measured to produce
    identical worlds, so only startup cost is traded away. A caller can still
    pass ``mp_start_method="fork"`` explicitly.
    """
    available = multiprocessing.get_all_start_methods()
    return "forkserver" if "forkserver" in available else "spawn"


def _generate_one(
    seed: int,
    *,
    n_securities: Optional[int],
    n_days: int,
    kwargs: Dict[str, Any],
) -> SyntheticMarket:
    """One world, at module scope so ``ProcessPoolExecutor`` can pickle it.

    Must stay module-level. ``ProcessPoolExecutor`` pickles the callable to
    send it to a worker, and a function defined inside another function cannot
    be pickled (``AttributeError: Can't pickle local object``). ``kwargs`` is
    passed as a dict rather than splatted so ``functools.partial`` carries a
    single picklable payload.
    """
    return SyntheticMarket.generate(
        seed=seed, n_securities=n_securities, n_days=n_days, **kwargs,
    )


def generate_multi_seed_universes(
    seeds: Sequence[int],
    n_securities: Optional[int] = None,
    n_days: int = 252,
    **kwargs: Any,
) -> List[SyntheticMarket]:
    """Generate one synthetic world per seed, sequentially.

    Parameters
    ----------
    seeds
        Distinct integer seeds. Duplicates raise ``ValueError``.
    n_securities, n_days, **kwargs
        Forwarded to :meth:`SyntheticMarket.generate` (``n_securities=None``
        is its default size: 60, or the era's on an era-aware universe).

    Returns
    -------
    List[SyntheticMarket]
        Worlds in the same order as ``seeds``.
    """
    seeds_list = list(seeds)
    if len(set(seeds_list)) != len(seeds_list):
        dup = [s for s in seeds_list if seeds_list.count(s) > 1]
        raise ValueError(f"Duplicate seeds in batch: {sorted(set(dup))}")
    return [
        SyntheticMarket.generate(
            seed=s, n_securities=n_securities, n_days=n_days, **kwargs,
        )
        for s in seeds_list
    ]


def generate_multi_seed_universes_parallel(
    seeds: Sequence[int],
    n_securities: Optional[int] = None,
    n_days: int = 252,
    max_workers: int = 4,
    use_processes: bool = False,
    mp_start_method: Optional[str] = None,
    **kwargs: Any,
) -> List[SyntheticMarket]:
    """Same as :func:`generate_multi_seed_universes` but parallelized.

    Parameters
    ----------
    seeds
        Distinct integer seeds.
    n_securities, n_days, **kwargs
        Forwarded to :meth:`SyntheticMarket.generate` (``n_securities=None``
        is its default size: 60, or the era's on an era-aware universe).
    max_workers
        Worker pool size.
    use_processes
        If True, use ``ProcessPoolExecutor`` (good for CPU-bound work
        like long horizons). Default False uses threads (lower overhead
        for typical n_days <= 252).
    mp_start_method
        Multiprocessing start method when ``use_processes=True``. ``None``
        (default) picks ``"forkserver"`` where available, else ``"spawn"``.
        Pass ``"fork"`` for the faster but unsafe method.

    Returns
    -------
    List[SyntheticMarket]
        Worlds in the same order as ``seeds``.

    Notes
    -----
    **Why not ``fork``** (measured, 3 seeds x 30 names x 20 days):

    ===========  ========  =======================================
    method       pool cost  behavior
    ===========  ========  =======================================
    ``fork``       0.05 s  ``DeprecationWarning``: forking a
                           multi-threaded process may deadlock
    ``forkserver`` 1.90 s  clean
    ``spawn``      1.95 s  clean
    ===========  ========  =======================================

    All three produce **identical worlds**; only startup differs, and it is a
    one-time pool cost, not per-seed. Since this function is documented for
    ``n_seeds >= 8`` and ``n_days >= 1000``, ~1.9 s of startup is noise against
    the generation it parallelizes, while a fork-related deadlock in a threaded
    caller is not recoverable. CPython 3.14 makes ``forkserver`` the Linux
    default for the same reason.
    """
    seeds_list = list(seeds)
    if len(set(seeds_list)) != len(seeds_list):
        dup = [s for s in seeds_list if seeds_list.count(s) > 1]
        raise ValueError(f"Duplicate seeds in batch: {sorted(set(dup))}")
    if not seeds_list:
        return []
    if max_workers <= 0:
        raise ValueError(f"max_workers must be positive, got {max_workers}")

    # partial() over a module-level function, not a closure: a closure defined
    # in here cannot be pickled, so the process pool could not submit it. The
    # thread path pickles nothing. See `_generate_one`.
    worker = partial(
        _generate_one, n_securities=n_securities, n_days=n_days, kwargs=kwargs
    )

    if not use_processes:
        with ThreadPoolExecutor(max_workers=max_workers) as ex:
            # map() preserves input order, so output follows `seeds`.
            return list(ex.map(worker, seeds_list))

    with ProcessPoolExecutor(
        max_workers=max_workers,
        mp_context=multiprocessing.get_context(
            mp_start_method or _safe_start_method()
        ),
    ) as ex:
        return list(ex.map(worker, seeds_list))


def stack_latest_prices(worlds: Iterable[SyntheticMarket]) -> List[dict]:
    """Convenience: collect each world's latest-prices dict.

    Useful for cross-seed analytics (e.g., distribution of terminal
    returns across the batch).
    """
    return [w.latest_prices() for w in worlds]
