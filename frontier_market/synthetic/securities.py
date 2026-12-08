"""
Synthetic Securities Factory
============================

Builds synthetic equity listings deterministically from a seed.

Each generated ``SyntheticSecurity`` has:
    - A non-colliding pseudo-ticker (from ``synthetic.tickers``).
    - A unique neutral company name: a sector word, a number and a company
      type, such as ``Cement 07 PLC``: a numbered placeholder, not a
      word that could read as a company's name.
    - One of 13 FME-aligned sectors, drawn proportionally to a realistic
      emerging-market sector mix (banking + insurance dominate, telecom
      and manufacturing follow, REIT/ETF tail).
    - A synthetic ISIN with a prefix that is no country's (``ZZ`` by default
      — an ISO 3166-1 reserved code, format-compliant 12-char ISIN, but
      visibly non-real). The prefix is configurable; ``KE`` is rejected.
    - Outstanding shares drawn from a log-normal distribution clamped to
      [1M, 50B], producing a realistic mega-/large-/mid-/small-cap mix.
    - An initial price (FMU-equivalent) drawn from a log-normal in
      [3.16, 3162] (i.e. log10 ∈ [0.5, 3.5]).
    - A ``ListingSegment`` from ``frontier_market.core.regulatory.listing_segment``
      assigned by size (≥ 50M shares -> main, else growth) and a 15%
      probabilistic restricted flag (matches FME foreign-cap split).

Determinism: same ``seed`` -> identical securities, every run.

Public surface:
    - ``SyntheticSecurity``         -- dataclass record.
    - ``SyntheticSecuritiesFactory`` -- seeded generator with ``generate(n)``.
    - ``generate_securities(n, seed)`` -- one-shot convenience.
    - ``FME_SECTORS`` -- the 13 sectors (``docs/INSTITUTIONAL_DESIGN_SOURCES.md``,
      section 7.5).
"""

from __future__ import annotations

import hashlib
import math
import random
import string
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from ..core.regulatory.listing_segment import (
    ListingSegment,
    SecurityListing,
)
from .tickers import TickerGenerator


def _seed_for(master_seed: int, *parts: object) -> int:
    """SHA-256 sub-seed under the reserved ``"securities|"`` namespace."""
    key = "securities|" + "|".join(str(p) for p in (master_seed, *parts))
    return int.from_bytes(
        hashlib.sha256(key.encode("utf-8")).digest()[:8], "big"
    ) & 0x7FFF_FFFF_FFFF_FFFF


# ---------------------------------------------------------------------------
# Sectors: the 13 the sources document cites (section 7.5)
# ---------------------------------------------------------------------------

FME_SECTORS: Tuple[str, ...] = (
    "Agricultural",
    "Automobiles & Accessories",
    "Banking",
    "Commercial & Services",
    "Construction & Allied",
    "Energy & Petroleum",
    "Insurance",
    "Investment",
    "Investment Services",
    "Manufacturing & Allied",
    "Telecommunication & Technology",
    "Real Estate Investment Trust",
    "Exchange Traded Funds",
)

# Sector weights for the draw (stylized; sums to 1.0).
SECTOR_WEIGHTS: Tuple[Tuple[str, float], ...] = (
    ("Banking", 0.20),
    ("Insurance", 0.13),
    ("Manufacturing & Allied", 0.12),
    ("Commercial & Services", 0.11),
    ("Investment", 0.08),
    ("Agricultural", 0.07),
    ("Energy & Petroleum", 0.07),
    ("Construction & Allied", 0.06),
    ("Telecommunication & Technology", 0.05),
    ("Investment Services", 0.04),
    ("Automobiles & Accessories", 0.03),
    ("Real Estate Investment Trust", 0.02),
    ("Exchange Traded Funds", 0.02),
)


# ---------------------------------------------------------------------------
# Company-name vocabulary
# ---------------------------------------------------------------------------

# Sector words, by sector. A name joins one to its number within that word
# and a company type.
_SECTOR_SUFFIXES: dict = {
    "Banking": ("Bank", "Savings", "Commercial Bank", "Microfinance"),
    "Insurance": ("Insurance", "Assurance", "Reinsurance", "Life"),
    "Manufacturing & Allied": ("Manufacturing", "Industries", "Mills", "Foods"),
    "Commercial & Services": ("Holdings", "Services", "Trading", "Group"),
    "Investment": ("Investments", "Capital", "Holdings", "Group"),
    "Telecommunication & Technology": ("Telecom", "Networks", "Technologies", "Digital"),
    "Energy & Petroleum": ("Energy", "Power", "Petroleum", "Oil"),
    "Construction & Allied": ("Construction", "Cement", "Builders", "Materials"),
    "Agricultural": ("Tea", "Coffee", "Sugar", "Plantations", "Farms"),
    "Investment Services": ("Capital Markets", "Securities", "Trustees", "Advisory"),
    "Automobiles & Accessories": ("Motors", "Auto", "Vehicles", "Mobility"),
    "Real Estate Investment Trust": ("REIT", "Property Trust", "Income Trust"),
    "Exchange Traded Funds": ("ETF",),
}

_COMPANY_TYPE_SUFFIXES: Tuple[str, ...] = ("PLC", "Ltd", "Co Ltd", "Limited")


# ---------------------------------------------------------------------------
# Synthetic ISIN
# ---------------------------------------------------------------------------

DEFAULT_SYNTHETIC_ISIN_PREFIX = "ZZ"  # ISO 3166-1 reserved (visibly non-real)
FORBIDDEN_ISIN_PREFIXES = frozenset({"KE"})  # A real country code: rejected.


def _isin_check_digit(body: str) -> str:
    """Compute the ISIN modulo-10 check digit per ISO 6166.

    Letters expand to two digits (A=10, B=11, ..., Z=35); the resulting
    digit string is doubled-from-the-right (Luhn variant) and the check
    digit makes the total a multiple of 10.
    """
    digit_string = ""
    for ch in body:
        if ch.isdigit():
            digit_string += ch
        elif ch.isalpha():
            digit_string += str(ord(ch.upper()) - ord("A") + 10)
        else:
            raise ValueError(f"Invalid ISIN character: {ch!r}")

    digits = [int(d) for d in digit_string]
    total = 0
    # Walk right-to-left; double every other digit starting at position 0
    # (the rightmost element of digits, i.e. before the check digit).
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:
            doubled = d * 2
            total += (doubled // 10) + (doubled % 10)
        else:
            total += d
    return str((10 - (total % 10)) % 10)


def make_synthetic_isin(
    seed: int,
    prefix: str = DEFAULT_SYNTHETIC_ISIN_PREFIX,
) -> str:
    """Construct a synthetic ISIN with the given country prefix.

    The default ``ZZ`` is an ISO 3166-1 user-assigned code (non-real). The
    real country code in ``FORBIDDEN_ISIN_PREFIXES`` is rejected outright.
    Length is exactly 12 chars when ``prefix`` is 2 chars (standard ISIN).
    Other prefix lengths are allowed but the resulting code is non-standard
    length — useful as an "obviously synthetic" marker.
    """
    if prefix.upper() in FORBIDDEN_ISIN_PREFIXES:
        raise ValueError(
            f"ISIN prefix {prefix!r} is a real country code; synthetic "
            f"ISINs must not collide with real ones."
        )
    rng = random.Random(seed)
    body_len = 12 - len(prefix) - 1  # reserve 1 for check digit
    if body_len < 1:
        raise ValueError(
            f"ISIN prefix {prefix!r} too long: leaves no room for body+check."
        )
    body_chars = "".join(
        rng.choice(string.ascii_uppercase + string.digits) for _ in range(body_len)
    )
    body = prefix.upper() + body_chars
    return body + _isin_check_digit(body)


# ---------------------------------------------------------------------------
# Data record
# ---------------------------------------------------------------------------

@dataclass
class SyntheticSecurity:
    """A synthetic equity listing in the synthetic market."""

    ticker: str
    name: str
    sector: str
    isin: str
    outstanding_shares: int
    listing_segment: ListingSegment
    initial_price: float
    # Listing region. "FRONTIER" = domestic. In the 1954-1974 regional era, a
    # fraction of listings are non-domestic neighbors ("MASHARIKI" /
    # "KUSINI", fictional stand-ins) that delist when the regional bloc
    # dissolves (1 January 1975). Default domestic (modern single-country market).
    region: str = "FRONTIER"
    delisting_date: Optional[date] = None  # None = never delisted
    # Listing (IPO) date. None = listed at/before the run start (the
    # default). A date within the run = a mid-run IPO: the security is not
    # tradable before it (the synthetic active/printed mask masks earlier bars).
    listing_date: Optional[date] = None

    def to_security_listing(self) -> SecurityListing:
        """Convert to the canonical ``SecurityListing`` for use with frontier_market rules."""
        return SecurityListing(
            ticker=self.ticker,
            segment=self.listing_segment,
            isin=self.isin,
            name=self.name,
            outstanding_shares=self.outstanding_shares,
        )


# ---------------------------------------------------------------------------
# Factory
# ---------------------------------------------------------------------------

# Outstanding-shares: log10 ~ N(8.0, 0.85) clamped [6.0, 10.7] = [1M, ~50B]
_OUTSTANDING_LOG_MEAN = 8.0
_OUTSTANDING_LOG_STD = 0.85
_OUTSTANDING_LOG_MIN = 6.0
_OUTSTANDING_LOG_MAX = 10.7

# Initial price: log10 ~ N(1.5, 0.5) clamped [0.5, 3.5] = [3.16, 3162]
_PRICE_LOG_MEAN = 1.5
_PRICE_LOG_STD = 0.5
_PRICE_LOG_MIN = 0.5
_PRICE_LOG_MAX = 3.5

# Threshold for assigning main vs growth (50M+ shares -> Main).
_MAIN_BOARD_OUTSTANDING_THRESHOLD = 50_000_000

# 15% of listings are restricted (foreign-cap), matching FME rough split.
_RESTRICTED_PROBABILITY = 0.15

# Share of the 1954-1974 listings that leave at the regional break-up: two of
# the 64 listed in 1970 (sources document, "The regional delistings"). At
# least one name is tagged, so a small universe still has the event.
_REGIONAL_SHARE = 2 / 64


@dataclass
class SyntheticSecuritiesFactory:
    """Seeded factory for synthetic equity listings.

    Same ``seed`` -> identical output, every run.
    """

    seed: int = 0
    isin_prefix: str = DEFAULT_SYNTHETIC_ISIN_PREFIX

    def __post_init__(self) -> None:
        if self.isin_prefix.upper() in FORBIDDEN_ISIN_PREFIXES:
            raise ValueError(
                f"isin_prefix {self.isin_prefix!r} is forbidden (a real country code)."
            )

    # ----- Public API -----

    def generate(
        self, n: int, *, regional_delisting: Optional[date] = None,
    ) -> List[SyntheticSecurity]:
        """Generate ``n`` synthetic securities deterministically.

        When ``regional_delisting`` is given (the 1954-1974 regional
        multi-territory era), two of every 64 listings, and at least one, are
        tagged as non-domestic neighbors ("MASHARIKI" / "KUSINI") that delist on
        that date (the regional bloc dissolving), chosen by a seeded draw. The
        rest stay domestic ("FRONTIER", never delisted).
        ``None`` (default) keeps every listing domestic — bit-identical output.
        """
        if n < 0:
            raise ValueError(f"n must be non-negative, got {n}")
        if n == 0:
            return []

        # Per-aspect RNGs derived from the master seed for stability.
        sector_rng = random.Random(self.seed + 1)
        outstanding_rng = random.Random(self.seed + 2)
        price_rng = random.Random(self.seed + 3)
        segment_rng = random.Random(self.seed + 4)
        name_rng = random.Random(self.seed + 5)
        region_rng = random.Random(self.seed + 6)

        ticker_gen = TickerGenerator(seed=self.seed)
        tickers = ticker_gen.generate(n)

        sectors_pool = self._build_sector_pool(n, sector_rng)
        outstanding_pool = sorted(
            (self._draw_outstanding(outstanding_rng) for _ in range(n)),
            reverse=True,
        )
        prices = [self._draw_initial_price(price_rng) for _ in range(n)]

        regional = (
            set(region_rng.sample(range(n), max(1, round(n * _REGIONAL_SHARE))))
            if regional_delisting is not None else set()
        )
        name_counts: Dict[str, int] = {}
        out: List[SyntheticSecurity] = []
        for i, ticker in enumerate(tickers):
            sector = sectors_pool[i]
            outstanding = outstanding_pool[i]
            segment = self._assign_segment(segment_rng, outstanding)
            name = self._generate_name(name_rng, sector, name_counts)
            # Each ISIN has its own namespace, so its stream is no other
            # stream's: an integer seed per security would reuse the small
            # offsets the other generators take from the master seed.
            isin = make_synthetic_isin(
                seed=_seed_for(self.seed, "isin", i), prefix=self.isin_prefix,
            )
            region, delist = "FRONTIER", None
            if i in regional:
                region = region_rng.choice(("MASHARIKI", "KUSINI"))  # non-domestic
                delist = regional_delisting
            out.append(SyntheticSecurity(
                ticker=ticker,
                name=name,
                sector=sector,
                isin=isin,
                outstanding_shares=outstanding,
                listing_segment=segment,
                initial_price=prices[i],
                region=region,
                delisting_date=delist,
            ))
        return out

    # ----- Internals -----

    @staticmethod
    def _build_sector_pool(n: int, rng: random.Random) -> List[str]:
        """Allocate sectors proportional to ``SECTOR_WEIGHTS``."""
        ordered = list(SECTOR_WEIGHTS)
        counts: List[int] = []
        remaining = n
        for i, (_, w) in enumerate(ordered):
            if i == len(ordered) - 1:
                counts.append(remaining)
            else:
                # round-half-up to nearest, but ensure remaining>=0
                count = max(0, round(n * w))
                count = min(count, remaining)
                counts.append(count)
                remaining -= count
        pool: List[str] = []
        for (sector, _), count in zip(ordered, counts):
            pool.extend([sector] * count)
        rng.shuffle(pool)
        return pool[:n] if len(pool) >= n else (pool + ["Commercial & Services"] * (n - len(pool)))

    @staticmethod
    def _draw_outstanding(rng: random.Random) -> int:
        log_val = rng.gauss(_OUTSTANDING_LOG_MEAN, _OUTSTANDING_LOG_STD)
        log_val = max(_OUTSTANDING_LOG_MIN, min(_OUTSTANDING_LOG_MAX, log_val))
        return int(10 ** log_val)

    @staticmethod
    def _draw_initial_price(rng: random.Random) -> float:
        log_val = rng.gauss(_PRICE_LOG_MEAN, _PRICE_LOG_STD)
        log_val = max(_PRICE_LOG_MIN, min(_PRICE_LOG_MAX, log_val))
        return round(10 ** log_val, 2)

    @staticmethod
    def _assign_segment(rng: random.Random, outstanding: int) -> ListingSegment:
        is_restricted = rng.random() < _RESTRICTED_PROBABILITY
        is_main = outstanding >= _MAIN_BOARD_OUTSTANDING_THRESHOLD
        if is_main:
            return (
                ListingSegment.MAIN_RESTRICTED if is_restricted
                else ListingSegment.MAIN_UNRESTRICTED
            )
        return (
            ListingSegment.GROWTH_RESTRICTED if is_restricted
            else ListingSegment.GROWTH_UNRESTRICTED
        )

    @staticmethod
    def _generate_name(
        rng: random.Random, sector: str, counts: Dict[str, int],
    ) -> str:
        """A neutral company name: sector word, number, company type.

        The number counts the names already given that sector word, so two
        names never share a word and a number: unique by construction.
        """
        sector_word = rng.choice(_SECTOR_SUFFIXES.get(sector, ("Holdings",)))
        counts[sector_word] = counts.get(sector_word, 0) + 1
        company_type = rng.choice(_COMPANY_TYPE_SUFFIXES)
        return f"{sector_word} {counts[sector_word]:02d} {company_type}"


def generate_securities(n: int, seed: int = 0) -> List[SyntheticSecurity]:
    """One-shot convenience: generate ``n`` synthetic securities from ``seed``."""
    return SyntheticSecuritiesFactory(seed=seed).generate(n)


#: The registry's indices: name -> (number of members, description).
REGISTRY_INDICES: Dict[str, Tuple[int, str]] = {
    "fme_20_core": (20, "FME Index 20 constituents (geometric equal-weighted)"),
    "fme_25_core": (25, "FME Index 25 constituents (free-float market-cap weighted, 10% cap)"),
}


def synthetic_registry(n: int = 36, seed: int = 0) -> Dict[str, Any]:
    """The listed-securities registry, drawn from the synthetic factory.

    ``config/market_data/securities.yaml`` is this function's output for the
    defaults, written as YAML, and ``core/tests/test_securities_registry.py``
    checks that it still is. Every field comes from
    :class:`SyntheticSecuritiesFactory`: tickers, names, ``ZZ`` ISINs, sectors,
    segments, outstanding shares, and the initial price as the reference price.
    Each index takes the securities with the largest market capitalization
    (outstanding shares times reference price), largest first, ties broken by
    ticker.
    """
    entries = [
        {
            "ticker": s.ticker,
            "name": s.name,
            "isin": s.isin,
            "segment": s.listing_segment.value,
            "sector": s.sector,
            "outstanding_shares": int(s.outstanding_shares),
            "reference_price": round(float(s.initial_price), 2),
            "status": "active",
        }
        for s in SyntheticSecuritiesFactory(seed=seed).generate(n)
    ]
    by_cap = sorted(entries, key=lambda e: (-e["outstanding_shares"] * e["reference_price"], e["ticker"]))
    return {
        "securities": entries,
        "index_constituents": {
            name: {"description": description, "tickers": [e["ticker"] for e in by_cap[:size]]}
            for name, (size, description) in REGISTRY_INDICES.items()
        },
    }
