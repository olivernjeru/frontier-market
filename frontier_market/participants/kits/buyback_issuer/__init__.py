"""
Buyback Issuer Kit package
==========================

- :class:`BuybackIssuerKit` — the ``issuer`` archetype's behavior: a listed
  company executing its own share-buyback program. The participant-side
  half of the buyback feature (the loop does the treasury / float / index
  accounting after the issuer's fills).

Pure-Python and dependency-light: imported on demand when an ``issuer``
participant is built.
"""

from .kit import BuybackIssuerKit

__all__ = ["BuybackIssuerKit"]
