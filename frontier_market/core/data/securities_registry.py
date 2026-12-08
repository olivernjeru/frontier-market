"""
Securities Registry
===================

Loads the FME securities list from
``frontier_market/config/market_data/securities.yaml`` and exposes a
look-up API returning :class:`SecurityListing` instances.

Usage::

    from frontier_market.core.data.securities_registry import SecuritiesRegistry
    registry = SecuritiesRegistry()
    scom = registry.get("MZIM")
    print(scom.name, scom.outstanding_shares)

    # iterate all
    for listing in registry.all():
        print(listing.ticker, listing.segment.value)
"""

from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional, Sequence

import yaml

from ..regulatory.listing_segment import ListingSegment, SecurityListing


_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config" / "market_data"


def _parse_segment(s: str) -> ListingSegment:
    """Convert a YAML segment string to the enum."""
    return ListingSegment(s)


class SecuritiesRegistry:
    """In-memory registry of FME-listed securities.

    Parameters
    ----------
    yaml_path : Path | str | None
        Override for the securities YAML file.
        Defaults to ``frontier_market/config/market_data/securities.yaml``.
    """

    def __init__(self, yaml_path: Optional[Path] = None) -> None:
        path = Path(yaml_path) if yaml_path else _CONFIG_DIR / "securities.yaml"
        with open(path, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f)

        self._by_ticker: Dict[str, SecurityListing] = {}
        self._by_sector: Dict[str, List[SecurityListing]] = {}
        self._by_segment: Dict[ListingSegment, List[SecurityListing]] = {}
        self._index_constituents: Dict[str, List[str]] = {}

        for entry in raw.get("securities", []):
            listing = SecurityListing(
                ticker=entry["ticker"].upper(),
                segment=_parse_segment(entry["segment"]),
                isin=entry.get("isin"),
                name=entry.get("name"),
                outstanding_shares=int(entry.get("outstanding_shares", 0)),
                is_newly_listed=False,
                is_suspended=(entry.get("status", "active") == "suspended"),
                foreign_ownership_cap=entry.get("foreign_cap"),
            )
            # Attach extra metadata not in the dataclass
            listing._reference_price = float(entry.get("reference_price", 0.0))  # type: ignore[attr-defined]
            listing._sector = entry.get("sector", "Unknown")  # type: ignore[attr-defined]

            self._by_ticker[listing.ticker] = listing
            self._by_sector.setdefault(listing._sector, []).append(listing)  # type: ignore[attr-defined]
            self._by_segment.setdefault(listing.segment, []).append(listing)

        # Index constituents
        for idx_name, idx_data in raw.get("index_constituents", {}).items():
            self._index_constituents[idx_name] = [
                t.upper() for t in idx_data.get("tickers", [])
            ]

    # ── Look-up API ──────────────────────────────────────────

    def get(self, ticker: str) -> Optional[SecurityListing]:
        """Return the listing for *ticker*, or ``None``."""
        return self._by_ticker.get(ticker.upper())

    def __getitem__(self, ticker: str) -> SecurityListing:
        """Return the listing for *ticker*, or raise ``KeyError``."""
        return self._by_ticker[ticker.upper()]

    def __contains__(self, ticker: str) -> bool:
        return ticker.upper() in self._by_ticker

    def __len__(self) -> int:
        return len(self._by_ticker)

    # ── Collection helpers ───────────────────────────────────

    def all(self) -> List[SecurityListing]:
        """Return all listings sorted by ticker."""
        return sorted(self._by_ticker.values(), key=lambda s: s.ticker)

    def tickers(self) -> List[str]:
        """All ticker symbols, sorted."""
        return sorted(self._by_ticker.keys())

    def by_sector(self, sector: str) -> List[SecurityListing]:
        """Return listings in *sector*."""
        return self._by_sector.get(sector, [])

    def sectors(self) -> List[str]:
        """All distinct sector names."""
        return sorted(self._by_sector.keys())

    def by_segment(self, segment: ListingSegment) -> List[SecurityListing]:
        """Return listings in *segment*."""
        return self._by_segment.get(segment, [])

    def active(self) -> List[SecurityListing]:
        """Return only non-suspended listings."""
        return [s for s in self._by_ticker.values() if not s.is_suspended]

    # ── Index constituents ───────────────────────────────────

    def index_tickers(self, index_name: str) -> List[str]:
        """Return ticker list for a named index (e.g. ``'fme_20_core'``)."""
        return self._index_constituents.get(index_name, [])

    def index_names(self) -> List[str]:
        """Available index names."""
        return sorted(self._index_constituents.keys())

    # ── Reference prices (for simulation initialization) ─────

    def reference_prices(self) -> Dict[str, float]:
        """Return ``{ticker: price}`` dict for all securities."""
        return {
            t: s._reference_price  # type: ignore[attr-defined]
            for t, s in self._by_ticker.items()
            if getattr(s, "_reference_price", 0) > 0
        }

    # ── Repr ─────────────────────────────────────────────────

    def __repr__(self) -> str:
        return (
            f"SecuritiesRegistry({len(self)} securities, "
            f"{len(self._by_sector)} sectors)"
        )
