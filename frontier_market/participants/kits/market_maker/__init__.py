"""
Market Maker Kit package
========================

- :class:`MarketMakerKit` — the participant-facing behavior (distilled core;
  the ``market_maker`` archetype runs this).

The package imports neither pandas nor the risk package; ``MarketMakerKit`` is
imported lazily when a ``market_maker`` participant is built.
"""

from .kit import MarketMakerKit, MarketMakerKitConfig

__all__ = [
    "MarketMakerKit",
    "MarketMakerKitConfig",
]
