"""
Synthetic Ticker Generator
==========================

Deterministic, seeded generator that produces 4-letter pseudo-tickers
drawn from a curated vocabulary.

Design:
    - Domain-evocative: a fixed list of 4-letter pseudo-codes gives the
      fictional exchange a frontier-market feel.
    - Deterministic: same ``seed`` produces the same ordered ticker list,
      regardless of platform or Python version (uses ``random.Random`` with
      stable ``random.shuffle`` semantics).
    - Extensible: when the curated pool runs out, a fallback procedural
      generator (prefix ``XS`` + 2 letters) yields additional codes.
"""

from __future__ import annotations

import random
import string
from dataclasses import dataclass, field
from typing import List, Optional, Set


# ---------------------------------------------------------------------------
# Domain-evocative vocabulary
# ---------------------------------------------------------------------------
# Each entry is a 4-letter pseudo-code derived from a word, grouped by the kind
# of word. Designed to feel domain-evocative without overlapping any listed
# symbol.

# Rivers & water bodies
_RIVERS_LAKES = (
    "NZOI", "TANA", "MARA", "EWAS", "KERI", "GUCH", "RUFI", "MAGD", "KIVU",
    "NJEM", "NYAI", "BARN", "TURK", "BOGO", "ELME", "KIBO", "AMBO", "MWEA",
    "MZIM", "RYWA", "SOND", "IRHE", "NTAA", "EBUR", "NJAR", "KWAL", "MNDI",
    "NTHU", "MIVU", "PWAN", "MAGI", "OLOG", "RUKA", "SIMA",
)

# Towns, regions & geographic features
_PLACES = (
    "NJUR", "NIMU", "ELDM", "NAVY", "BUNG", "BUSA", "KISU", "KILI", "MERU",
    "EMBU", "MTOM", "MERA", "MWPA", "NYKO", "RIRA", "GALA", "BURI", "OEWA",
    "KAGA", "BAHU", "KOMA", "TIBI", "TURB", "VIHI", "NJOR", "WAJI", "ISLO",
    "NAKR", "ELDR", "NAYR", "KAJA", "KILO", "MOLO", "NYNZ", "KABA", "MUMO",
    "MURG", "NYAH", "NDAR", "TAVU", "KINA", "TVTR", "OYUG", "MAUE", "KIBE",
    "KIRI", "MACL", "NAVI", "GILG", "OLKL", "KEEN", "OLOI",
)

# Words (commerce, virtues, abstractions)
_SWAHILI = (
    "HABA", "JUMA", "REHE", "FURA", "IMAR", "BIRA", "MEMA", "MOTO", "RAFA",
    "JIWE", "NJIA", "PWLA", "NIMA", "MAPA", "NDIZ", "JAFA", "NCHE", "FAID",
    "NEMA", "PESA", "ZAWA", "SOKO", "AKIB", "KAZI", "LAZI", "MALI", "SAFI",
    "TUMA", "VIJU", "ANDI", "SIRA", "JEMA", "MWEZ", "KETI", "MEZA", "KIPA",
    "WAKA", "HARA", "NEZA", "ALIM", "BARI", "JIRA", "KATU", "RUKO", "DUMI",
    "UKUM",
)

# Flora, fauna, and natural features
_FLORA_FAUNA = (
    "BAOB", "ACAC", "OLIV", "MERR", "PAUL", "FERN", "PALM", "TWIG", "JUNI",
    "MUKO", "MUTI", "NDOV", "SIMB", "KOBE", "ZEBR", "BUFA", "RYNO", "EAGL",
    "HAWK", "KITE", "SUNB", "ROBN", "BIRD", "KIGE", "WAMB", "GAZE", "GIRA",
    "MUKU", "ILMI", "RUMA", "MATU", "MUTE", "MPAJ", "MTHI", "OLEA",
)


def _all_curated() -> List[str]:
    """Return the deduplicated curated pool."""
    raw = list(_RIVERS_LAKES) + list(_PLACES) + list(_SWAHILI) + list(_FLORA_FAUNA)
    seen: Set[str] = set()
    out: List[str] = []
    for t in raw:
        if t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


@dataclass
class TickerGenerator:
    """Deterministic, seeded synthetic-ticker generator.

    Same ``seed`` -> same ordered output, every time.

    Parameters
    ----------
    seed : int
        Random seed; full determinism across calls.
    fallback_prefix : str
        Two-letter prefix used by the procedural fallback when the curated
        vocabulary is exhausted. Default ``"XS"`` (eXtended Synthetic).
        Must not be a known real-ticker prefix.
    """

    seed: int = 0
    fallback_prefix: str = "XS"
    _curated_pool: List[str] = field(default_factory=list, repr=False)
    _used: Set[str] = field(default_factory=set, repr=False)

    def __post_init__(self) -> None:
        if len(self.fallback_prefix) != 2 or not self.fallback_prefix.isalpha():
            raise ValueError(
                f"fallback_prefix must be 2 alphabetic chars, got {self.fallback_prefix!r}"
            )
        # Build the deterministically-shuffled curated pool.
        rng = random.Random(self.seed)
        pool = _all_curated()
        rng.shuffle(pool)
        self._curated_pool = pool

    # ----- Public API -----

    def generate(self, n: int) -> List[str]:
        """Generate ``n`` unique synthetic tickers.

        Drains the curated pool first, falls back to procedural generation
        with the configured prefix.
        """
        if n < 0:
            raise ValueError(f"n must be non-negative, got {n}")
        out: List[str] = []
        # Curated drain
        for t in self._curated_pool:
            if len(out) >= n:
                break
            if t in self._used:
                continue
            self._used.add(t)
            out.append(t)
        # Procedural fallback
        if len(out) < n:
            out.extend(self._procedural_fallback(n - len(out)))
        return out

    def curated_pool_size(self) -> int:
        """Return the size of the deduplicated curated pool."""
        return len(self._curated_pool)

    def reset(self) -> None:
        """Reset the used-ticker set so the same instance can regenerate."""
        self._used.clear()

    # ----- Internals -----

    def _procedural_fallback(self, n: int) -> List[str]:
        """Generate procedural tickers of form ``<prefix><2 letters>``.

        Iterates A..Z × A..Z = 676 candidates per prefix, deterministic order.
        """
        out: List[str] = []
        prefix = self.fallback_prefix.upper()
        # Deterministic walk through AA..ZZ
        rng = random.Random(self.seed + 0xCAFE)
        suffix_pool = [a + b for a in string.ascii_uppercase for b in string.ascii_uppercase]
        rng.shuffle(suffix_pool)
        for suf in suffix_pool:
            if len(out) >= n:
                break
            cand = prefix + suf
            if cand in self._used:
                continue
            self._used.add(cand)
            out.append(cand)
        if len(out) < n:
            raise RuntimeError(
                f"Exhausted ticker pool: requested {n} fallback tickers, "
                f"only generated {len(out)}. Curated={len(self._curated_pool)}, "
                f"prefix={prefix}."
            )
        return out


def generate_tickers(n: int, seed: int = 0, fallback_prefix: str = "XS") -> List[str]:
    """One-shot convenience: generate ``n`` synthetic tickers from ``seed``."""
    return TickerGenerator(seed=seed, fallback_prefix=fallback_prefix).generate(n)
