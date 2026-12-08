from __future__ import annotations

import datetime as dt
from typing import Any, Optional


def _parse(date_val: Any) -> Optional[dt.date]:
    """Accepts None, str (YYYY-MM-DD), or datetime.date and returns date."""
    if date_val is None or date_val is False:
        return None
    if isinstance(date_val, dt.date):
        return date_val
    if isinstance(date_val, str):
        return dt.date.fromisoformat(date_val)
    # Unknown format; return None to be safe
    return None


def is_active(item: Any, on: dt.date, include_projected: bool = False) -> bool:
    """Return True if an item with effective_from/effective_to/status applies on the given date.
    Accepts dicts with keys: effective_from, effective_to, status.
    """
    status = getattr(item, "status", None) or (
        isinstance(item, dict) and item.get("status")
    )
    if status == "projected" and not include_projected:
        return False

    eff_from = _parse(
        getattr(item, "effective_from", None)
        or (isinstance(item, dict) and item.get("effective_from"))
    )
    eff_to = _parse(
        getattr(item, "effective_to", None)
        or (isinstance(item, dict) and item.get("effective_to"))
    )

    if eff_from and on < eff_from:
        return False
    if eff_to and on > eff_to:
        return False
    return True


def resolve_effective_item(
    items: list[Any], on: dt.date, include_projected: bool = False
) -> Optional[Any]:
    """Pick the latest item effective on `on` date."""
    candidates = [
        i for i in items if is_active(i, on, include_projected=include_projected)
    ]
    if not candidates:
        return None

    # Sort by effective_from desc
    def _key(i: Any):
        eff_from = getattr(i, "effective_from", None) or (
            isinstance(i, dict) and i.get("effective_from")
        )
        return _parse(eff_from) or dt.date.min

    candidates.sort(key=_key, reverse=True)
    return candidates[0]
