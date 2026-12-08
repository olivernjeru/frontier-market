"""The parts of a charge, with its total kept apart from them.

Every fee and levy calculation in the package returns a :class:`FeeBreakdown`:
a read-only mapping from component name to amount, whose total is the ``total``
attribute rather than one of the values. Summing the values gives the total, so
no caller can count the total twice, which a plain dict holding its own
``"total"`` key next to its parts invites.

Labels that are not amounts (the brokerage tier a trade fell in, for example)
live in ``info``, so every value is a number.

The module has no dependencies, so any layer of the package can use it.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Dict, Iterator, Optional

from ..infrastructure.exact_sum import exact_sum


class FeeBreakdown(Mapping):
    """A read-only mapping of charge components to amounts, with their total.

    ``total`` defaults to the sum of the components, added in insertion order.
    A rule that charges a combined rate passes its total explicitly: the
    components then show how that charge divides, and their sum can differ from
    the stated total in the last digits of floating-point rounding.
    """

    __slots__ = ("_parts", "_total", "_info")

    def __init__(self, parts: Mapping, total: Optional[float] = None, **info: Any) -> None:
        self._parts: Dict[str, float] = dict(parts)
        self._total = exact_sum(self._parts.values()) if total is None else total
        self._info: Mapping = MappingProxyType(dict(info))

    @property
    def total(self) -> float:
        """The amount charged."""
        return self._total

    @property
    def info(self) -> Mapping:
        """Labels that are not amounts, such as ``tier``."""
        return self._info

    def __getitem__(self, name: str) -> float:
        return self._parts[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._parts)

    def __len__(self) -> int:
        return len(self._parts)

    def plus(self, name: str, amount: float) -> "FeeBreakdown":
        """A copy with one more component, and its total raised by ``amount``."""
        return FeeBreakdown({**self._parts, name: amount}, self._total + amount, **self._info)

    def to_dict(self) -> Dict[str, Any]:
        """The components, then ``total``, then the labels, as one plain dict."""
        return {**self._parts, "total": self._total, **self._info}

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, FeeBreakdown):
            return NotImplemented
        return (self._parts == other._parts and self._total == other._total
                and dict(self._info) == dict(other._info))

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        labels = "".join(f", {k}={v!r}" for k, v in self._info.items())
        return f"FeeBreakdown({self._parts!r}, total={self._total!r}{labels})"
