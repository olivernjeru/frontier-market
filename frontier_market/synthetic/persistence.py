"""
Synthetic-Market Persistence
============================

Two on-disk formats, both versioned:

- **JSON** (default; single file). Human-readable; appropriate for
  small daily-only worlds (~few MB). Pickle is not used: loading it can
  run arbitrary code, and it breaks across versions.
- **Parquet** (directory; opt-in via ``format="parquet"``). Columnar,
  much smaller for large worlds, partition-friendly. Required for
  worlds carrying intraday data (multi-million-row OHLCV streams);
  forced automatically when ``intraday_bar_interval_seconds < 60``.

Round-trip guarantee for both formats: same securities, OHLCV bars,
policy-rate snapshots, corporate actions, and indices (rebuilt from
constituent lists).

Parquet layout
--------------

::

    world_dir/
      manifest.json          schema_version + securities +
                              indices_constituents + meta
      prices.parquet         long-format daily OHLCV
      policy_rates.parquet   one row per simulated trading day
      corporate_actions.parquet  one row per scheduled action
      intraday/              optional, present only when world.has_intraday()
        <ticker>.parquet     long-format per-bar OHLCV per ticker
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from ..core.regulatory.listing_segment import ListingSegment
from .bank import RateSnapshot
from .fx import FXSnapshot
from .news import NewsEvent
from .indices import (
    build_all_indices,
    build_all_reconstituted_series,
)
from .prices import OHLCVBar
from .securities import SyntheticSecurity
from .macro import MacroState
from .world import SyntheticMarket


# The saved-file format. A file of any other version raises on load.
SCHEMA_VERSION = 7
SUPPORTED_SCHEMA_VERSIONS = (7,)


# ---------------------------------------------------------------------------
# Serialization
# ---------------------------------------------------------------------------


def _security_to_dict(sec: SyntheticSecurity) -> Dict[str, Any]:
    return {
        "ticker": sec.ticker,
        "name": sec.name,
        "sector": sec.sector,
        "isin": sec.isin,
        "outstanding_shares": sec.outstanding_shares,
        "listing_segment": sec.listing_segment.value,
        "initial_price": sec.initial_price,
        "region": sec.region,
        "delisting_date": (
            sec.delisting_date.isoformat() if sec.delisting_date else None
        ),
        "listing_date": (
            sec.listing_date.isoformat() if sec.listing_date else None
        ),
    }


def _security_from_dict(d: Dict[str, Any]) -> SyntheticSecurity:
    raw_delist = d.get("delisting_date")
    raw_list = d.get("listing_date")
    return SyntheticSecurity(
        ticker=d["ticker"],
        name=d["name"],
        sector=d["sector"],
        isin=d["isin"],
        outstanding_shares=int(d["outstanding_shares"]),
        listing_segment=ListingSegment(d["listing_segment"]),
        initial_price=float(d["initial_price"]),
        region=d.get("region", "FRONTIER"),
        delisting_date=date.fromisoformat(raw_delist) if raw_delist else None,
        listing_date=date.fromisoformat(raw_list) if raw_list else None,
    )


def _macro_to_dict(s: MacroState) -> Dict[str, Any]:
    return {
        "date": s.date.isoformat(),
        "growth": s.growth,
        "inflation": s.inflation,
        "risk_appetite": s.risk_appetite,
        "regime": s.regime,
        "policy_target": s.policy_target,
    }


def _macro_from_dict(d: Dict[str, Any]) -> MacroState:
    return MacroState(
        date=date.fromisoformat(d["date"]),
        growth=float(d["growth"]),
        inflation=float(d["inflation"]),
        risk_appetite=float(d["risk_appetite"]),
        regime=str(d["regime"]),
        policy_target=float(d["policy_target"]),
    )


def _bar_to_dict(bar: OHLCVBar) -> Dict[str, Any]:
    return {
        "ticker": bar.ticker,
        "date": bar.date.isoformat(),
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
    }


def _bar_from_dict(d: Dict[str, Any]) -> OHLCVBar:
    return OHLCVBar(
        ticker=d["ticker"],
        date=date.fromisoformat(d["date"]),
        open=float(d["open"]),
        high=float(d["high"]),
        low=float(d["low"]),
        close=float(d["close"]),
        volume=int(d["volume"]),
    )


def _rate_to_dict(snap: RateSnapshot) -> Dict[str, Any]:
    return {
        "date": snap.date.isoformat(),
        "rate": snap.rate,
        "target_rate": snap.target_rate,
        "flight_pressure": snap.flight_pressure,
        "is_mpc_date": snap.is_mpc_date,
    }


def _rate_from_dict(d: Dict[str, Any]) -> RateSnapshot:
    return RateSnapshot(
        date=date.fromisoformat(d["date"]),
        rate=float(d["rate"]),
        target_rate=float(d["target_rate"]),
        flight_pressure=float(d["flight_pressure"]),
        is_mpc_date=bool(d.get("is_mpc_date", False)),
    )


def _news_to_dict(e: NewsEvent) -> Dict[str, Any]:
    # payload is stored as a JSON string so the row shape is uniform for
    # parquet (payload keys vary by event kind).
    return {
        "event_id": e.event_id,
        "date": e.date.isoformat(),
        "scope": e.scope,
        "kind": e.kind,
        "ticker": e.ticker,
        "sector": e.sector,
        "surprise": e.surprise,
        "drift_shift": e.drift_shift,
        "vol_mult": e.vol_mult,
        "jump": e.jump,
        "decay_days": e.decay_days,
        "headline": e.headline,
        "payload": json.dumps(e.payload, sort_keys=True),
    }


def _news_from_dict(d: Dict[str, Any]) -> NewsEvent:
    raw_payload = d.get("payload") or "{}"
    payload = (
        json.loads(raw_payload) if isinstance(raw_payload, str) else dict(raw_payload)
    )
    return NewsEvent(
        event_id=d["event_id"],
        date=date.fromisoformat(d["date"]),
        scope=d["scope"],
        kind=d["kind"],
        ticker=d.get("ticker"),
        sector=d.get("sector"),
        surprise=float(d["surprise"]),
        drift_shift=float(d["drift_shift"]),
        vol_mult=float(d["vol_mult"]),
        jump=float(d["jump"]),
        decay_days=int(d["decay_days"]),
        headline=d["headline"],
        payload=payload,
    )


def _fx_to_dict(s: FXSnapshot) -> Dict[str, Any]:
    return {
        "date": s.date.isoformat(),
        "pair": s.pair,
        "rate": s.rate,
        "regime": s.regime,
        "depreciation_1d": s.depreciation_1d,
    }


def _fx_from_dict(d: Dict[str, Any]) -> FXSnapshot:
    return FXSnapshot(
        date=date.fromisoformat(d["date"]),
        pair=d["pair"],
        rate=float(d["rate"]),
        regime=d["regime"],
        depreciation_1d=float(d["depreciation_1d"]),
    )


# ---------------------------------------------------------------------------
# Top-level
# ---------------------------------------------------------------------------


def market_to_dict(market: SyntheticMarket) -> Dict[str, Any]:
    """Convert a :class:`SyntheticMarket` to a JSON-serializable dict."""
    return {
        "schema_version": SCHEMA_VERSION,
        "seed": market.seed,
        "intraday_bar_interval_seconds": market.intraday_bar_interval_seconds,
        "securities": [_security_to_dict(s) for s in market.securities],
        "prices": {
            ticker: [_bar_to_dict(b) for b in bars]
            for ticker, bars in market.prices.items()
        },
        "indices_constituents": {
            name: result.tickers for name, result in market.indices.items()
        },
        "policy_rates": [_rate_to_dict(s) for s in market.policy_rates],
        "corporate_actions": [_corp_action_to_dict(a) for a in market.corporate_actions],
        "buyback_programs": [
            _buyback_to_dict(p) for p in market.buyback_programs
        ],
        "news_events": [_news_to_dict(e) for e in market.news_events],
        "fx_rates": {
            pair: [_fx_to_dict(s) for s in path]
            for pair, path in market.fx_rates.items()
        },
        "macro_states": [_macro_to_dict(s) for s in market.macro_states],
        "active_mask": {t: list(m) for t, m in market.active_mask.items()},
    }


def market_from_dict(d: Dict[str, Any]) -> SyntheticMarket:
    """Reconstruct a :class:`SyntheticMarket` from a serialized dict."""
    if "schema_version" not in d:
        raise ValueError("Missing schema_version in serialized market")
    version = d["schema_version"]
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"Unsupported schema_version {version}; "
            f"supported: {SUPPORTED_SCHEMA_VERSIONS}"
        )
    securities = [_security_from_dict(s) for s in d["securities"]]
    prices = {
        ticker: [_bar_from_dict(b) for b in bars]
        for ticker, bars in d["prices"].items()
    }
    rates = [_rate_from_dict(r) for r in d.get("policy_rates", [])]
    _loaded_mask = {
        t: [bool(x) for x in m]
        for t, m in (d.get("active_mask") or {}).items()
    }

    # Rebuild indices from constituents using the canonical builders.
    # Only attempt if the persisted market actually had indices and the
    # universe is large enough.
    indices: Dict[str, Any] = {}
    if d.get("indices_constituents") and len(securities) >= 25:
        indices = build_all_indices(securities)
    cas = [_corp_action_from_dict(c) for c in d.get("corporate_actions", [])]

    return SyntheticMarket(
        seed=int(d["seed"]),
        securities=securities,
        prices=prices,
        indices=indices,
        policy_rates=rates,
        intraday_bar_interval_seconds=d.get("intraday_bar_interval_seconds"),
        corporate_actions=cas,
        buyback_programs=[
            _buyback_from_dict(b) for b in d.get("buyback_programs", [])
        ],
        news_events=[_news_from_dict(e) for e in d.get("news_events", [])],
        fx_rates={
            pair: [_fx_from_dict(s) for s in path]
            for pair, path in (d.get("fx_rates") or {}).items()
        },
        macro_states=[_macro_from_dict(s) for s in d.get("macro_states", [])],
        active_mask=_loaded_mask,
        # index_series is derived from the securities, prices and corporate
        # actions -> recompute (dynamic-universe worlds, which carry a mask).
        index_series=(
            build_all_reconstituted_series(securities, prices, corporate_actions=cas)
            if _loaded_mask else {}
        ),
    )


def save_market(
    market: SyntheticMarket,
    path: Union[str, Path],
    format: str = "json",
) -> Path:
    """Save a market to ``path``. Returns the resolved path.

    Parameters
    ----------
    market
        The :class:`SyntheticMarket` to persist.
    path
        Destination. For ``format="json"`` this is a single ``.json``
        file; for ``format="parquet"`` it's a directory (created if
        absent). Existing files / directories are overwritten.
    format
        Either ``"json"`` (default; small worlds, daily-only data) or
        ``"parquet"`` (required for intraday data, recommended for
        ensembles of 100+ worlds × multi-year horizons).

    Notes
    -----
    Parquet is auto-forced when the market has intraday data with a
    sub-minute bar interval (``intraday_bar_interval_seconds < 60``)
    — JSON would not be a sensible representation for the row counts
    involved.
    """
    p = Path(path)

    # Auto-force parquet for sub-minute intraday — JSON can't reasonably
    # serialize the row count.
    bar_int = market.intraday_bar_interval_seconds
    if (
        format == "json"
        and market.has_intraday()
        and bar_int is not None
        and bar_int < 60.0
    ):
        format = "parquet"

    if format == "json":
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(market_to_dict(market), indent=2))
        return p
    if format == "parquet":
        return _save_market_parquet(market, p)
    raise ValueError(f"Unknown format {format!r}; use 'json' or 'parquet'")


def load_market(path: Union[str, Path]) -> SyntheticMarket:
    """Load a market from ``path`` (auto-detects JSON file vs parquet
    directory).
    """
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Market not found: {p}")
    if p.is_dir():
        return _load_market_parquet(p)
    return market_from_dict(json.loads(p.read_text()))


# ---------------------------------------------------------------------------
# Parquet persistence
# ---------------------------------------------------------------------------


def _save_market_parquet(market: SyntheticMarket, dir_path: Path) -> Path:
    """Save a SyntheticMarket as a parquet directory layout."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    dir_path.mkdir(parents=True, exist_ok=True)

    # 1. manifest.json — securities, indices_constituents, meta
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "format": "parquet",
        "seed": market.seed,
        "intraday_bar_interval_seconds": market.intraday_bar_interval_seconds,
        "securities": [_security_to_dict(s) for s in market.securities],
        "indices_constituents": {
            name: result.tickers for name, result in market.indices.items()
        },
        "active_mask": {t: list(m) for t, m in market.active_mask.items()},
    }
    (dir_path / "manifest.json").write_text(json.dumps(manifest, indent=2))

    # 2. prices.parquet — long format
    rows = []
    for ticker, bars in market.prices.items():
        for b in bars:
            rows.append({
                "ticker": b.ticker,
                "date": b.date.isoformat(),
                "open": float(b.open),
                "high": float(b.high),
                "low": float(b.low),
                "close": float(b.close),
                "volume": float(b.volume),
            })
    if rows:
        pq.write_table(pa.Table.from_pylist(rows), dir_path / "prices.parquet")

    # 3. policy_rates.parquet
    if market.policy_rates:
        rate_rows = [_rate_to_dict(r) for r in market.policy_rates]
        pq.write_table(
            pa.Table.from_pylist(rate_rows), dir_path / "policy_rates.parquet",
        )

    # 4. corporate_actions.parquet
    if market.corporate_actions:
        ca_rows = [_corp_action_to_dict(a) for a in market.corporate_actions]
        pq.write_table(
            pa.Table.from_pylist(ca_rows),
            dir_path / "corporate_actions.parquet",
        )

    # 4a-bis. buyback_programs.parquet (written only when there are programs)
    if market.buyback_programs:
        bb_rows = [_buyback_to_dict(p) for p in market.buyback_programs]
        pq.write_table(
            pa.Table.from_pylist(bb_rows),
            dir_path / "buyback_programs.parquet",
        )

    # 4b. news_events.parquet (payload column is a JSON string)
    if market.news_events:
        news_rows = [_news_to_dict(e) for e in market.news_events]
        pq.write_table(
            pa.Table.from_pylist(news_rows),
            dir_path / "news_events.parquet",
        )

    # 4c. fx_rates.parquet (all pairs in one table, keyed by the pair column)
    if market.fx_rates:
        fx_rows = [
            _fx_to_dict(s) for path in market.fx_rates.values() for s in path
        ]
        pq.write_table(
            pa.Table.from_pylist(fx_rows),
            dir_path / "fx_rates.parquet",
        )

    # 4d. macro_states.parquet (macro ground truth; written only when simulated)
    if market.macro_states:
        macro_rows = [_macro_to_dict(s) for s in market.macro_states]
        pq.write_table(
            pa.Table.from_pylist(macro_rows),
            dir_path / "macro_states.parquet",
        )

    # 5. intraday/<ticker>.parquet (only if populated)
    if market.has_intraday():
        intraday_dir = dir_path / "intraday"
        intraday_dir.mkdir(exist_ok=True)
        for ticker, day_streams in market.intraday.items():
            ib_rows = []
            for stream in day_streams:
                for bar in stream.bars:
                    ib_rows.append({
                        "ticker": stream.ticker,
                        "trading_date": stream.trading_date.isoformat(),
                        "timestamp": bar.timestamp.isoformat(),
                        "phase": bar.phase.value,
                        "open": float(bar.open),
                        "high": float(bar.high),
                        "low": float(bar.low),
                        "close": float(bar.close),
                        "volume": float(bar.volume),
                        "is_auction": bool(bar.is_auction),
                        "bar_interval_seconds": float(stream.bar_interval_seconds),
                    })
            if ib_rows:
                pq.write_table(
                    pa.Table.from_pylist(ib_rows),
                    intraday_dir / f"{ticker}.parquet",
                )
    return dir_path


def _load_market_parquet(dir_path: Path) -> SyntheticMarket:
    """Reconstruct a SyntheticMarket from a parquet directory."""
    import pyarrow.parquet as pq

    manifest_path = dir_path / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"manifest.json not found in {dir_path}")
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("schema_version") not in SUPPORTED_SCHEMA_VERSIONS:
        raise ValueError(
            f"Unsupported schema_version {manifest.get('schema_version')!r}; "
            f"supported: {SUPPORTED_SCHEMA_VERSIONS}"
        )

    securities = [_security_from_dict(s) for s in manifest["securities"]]
    bar_interval = manifest.get("intraday_bar_interval_seconds")

    # Prices
    prices: Dict[str, List[OHLCVBar]] = {s.ticker: [] for s in securities}
    pp = dir_path / "prices.parquet"
    if pp.exists():
        tbl = pq.read_table(pp).to_pylist()
        for row in tbl:
            bar = OHLCVBar(
                ticker=row["ticker"],
                date=date.fromisoformat(row["date"]),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row["volume"]),
            )
            prices.setdefault(row["ticker"], []).append(bar)

    # Policy rates
    rates: List[RateSnapshot] = []
    rp = dir_path / "policy_rates.parquet"
    if rp.exists():
        for row in pq.read_table(rp).to_pylist():
            rates.append(_rate_from_dict(row))

    # Corporate actions
    cas = []
    cap = dir_path / "corporate_actions.parquet"
    if cap.exists():
        for row in pq.read_table(cap).to_pylist():
            cas.append(_corp_action_from_dict(row))

    # Buyback programs (no file when the world has none)
    buyback_programs = []
    bbp = dir_path / "buyback_programs.parquet"
    if bbp.exists():
        for row in pq.read_table(bbp).to_pylist():
            buyback_programs.append(_buyback_from_dict(row))

    # News events (no file when the world has none)
    news_events: List[NewsEvent] = []
    np_ = dir_path / "news_events.parquet"
    if np_.exists():
        for row in pq.read_table(np_).to_pylist():
            news_events.append(_news_from_dict(row))

    # FX rates (no file when the world has none)
    fx_rates: Dict[str, List[FXSnapshot]] = {}
    fxp = dir_path / "fx_rates.parquet"
    if fxp.exists():
        for row in pq.read_table(fxp).to_pylist():
            fx_rates.setdefault(row["pair"], []).append(_fx_from_dict(row))

    # Intraday
    intraday: Dict[str, list] = {}
    intraday_dir = dir_path / "intraday"
    if intraday_dir.exists():
        intraday = _load_intraday_parquet(intraday_dir)

    # Macro states (no file when the macro driver was off)
    macro_states: List[MacroState] = []
    mp = dir_path / "macro_states.parquet"
    if mp.exists():
        for row in pq.read_table(mp).to_pylist():
            macro_states.append(_macro_from_dict(row))
    active_mask = {
        t: [bool(x) for x in m]
        for t, m in (manifest.get("active_mask") or {}).items()
    }

    indices: Dict[str, Any] = {}
    if manifest.get("indices_constituents") and len(securities) >= 25:
        indices = build_all_indices(securities)

    return SyntheticMarket(
        seed=int(manifest["seed"]),
        securities=securities,
        prices=prices,
        indices=indices,
        policy_rates=rates,
        intraday=intraday,
        intraday_bar_interval_seconds=bar_interval,
        corporate_actions=cas,
        buyback_programs=buyback_programs,
        news_events=news_events,
        fx_rates=fx_rates,
        macro_states=macro_states,
        active_mask=active_mask,
        index_series=(
            build_all_reconstituted_series(securities, prices, corporate_actions=cas)
            if active_mask else {}
        ),
    )


def _load_intraday_parquet(intraday_dir: Path) -> Dict[str, list]:
    """Reconstruct ``world.intraday`` per-ticker streams from parquet."""
    import pyarrow.parquet as pq

    from datetime import datetime as _dt

    from .intraday.bars import (
        IntradayBar,
        IntradayBarStream,
    )
    from .intraday.sessions import SessionPhase

    out: Dict[str, list] = {}
    for parquet_file in sorted(intraday_dir.glob("*.parquet")):
        ticker = parquet_file.stem
        rows = pq.read_table(parquet_file).to_pylist()
        # Group by trading_date
        per_day: Dict[date, list] = {}
        bar_interval: float = 60.0
        for row in rows:
            d = date.fromisoformat(row["trading_date"])
            bar = IntradayBar(
                timestamp=_dt.fromisoformat(row["timestamp"]),
                phase=SessionPhase(row["phase"]),
                open=float(row["open"]),
                high=float(row["high"]),
                low=float(row["low"]),
                close=float(row["close"]),
                volume=float(row["volume"]),
                is_auction=bool(row["is_auction"]),
            )
            per_day.setdefault(d, []).append(bar)
            bar_interval = float(row["bar_interval_seconds"])
        # Build per-day streams in chronological order
        streams = [
            IntradayBarStream(
                ticker=ticker,
                trading_date=d,
                bar_interval_seconds=bar_interval,
                bars=bars,
            )
            for d, bars in sorted(per_day.items())
        ]
        out[ticker] = streams
    return out


# ---------------------------------------------------------------------------
# CorporateAction (de)serialization — used by both JSON and Parquet paths
# ---------------------------------------------------------------------------


def _corp_action_to_dict(action) -> Dict[str, Any]:
    """Serialize a corporate action with a stable column schema.

    All columns appear on every row (with None for fields that don't
    apply) so the parquet writer doesn't have to deal with row-level
    schema drift.
    """
    from ..core.corporate_actions import (
        BonusIssue, CashDividend, RightsIssue, StockSplit,
    )
    row: Dict[str, Any] = {
        "ticker": action.ticker,
        "ex_date": action.ex_date.isoformat(),
        "kind": action.action_type.name,
        "dividend_per_share": None,
        "payment_date": None,
        "special": None,
        "ratio_new": None,
        "ratio_old": None,
        "bonus_shares": None,
        "per_existing": None,
        "rights_price": None,
        "ratio_existing": None,
    }
    if isinstance(action, CashDividend):
        row["dividend_per_share"] = float(action.dividend_per_share)
        row["payment_date"] = (
            action.payment_date.isoformat() if action.payment_date else None
        )
        row["special"] = bool(action.special)
    elif isinstance(action, StockSplit):
        row["ratio_new"] = int(action.ratio_new)
        row["ratio_old"] = int(action.ratio_old)
    elif isinstance(action, BonusIssue):
        row["bonus_shares"] = int(action.bonus_shares)
        row["per_existing"] = int(action.per_existing)
    elif isinstance(action, RightsIssue):
        row["rights_price"] = float(action.rights_price)
        row["ratio_new"] = int(action.ratio_new)
        row["ratio_existing"] = int(action.ratio_existing)
    return row


def _corp_action_from_dict(d: Dict[str, Any]):
    from ..core.corporate_actions import (
        BonusIssue, CashDividend, RightsIssue, StockSplit,
    )
    kind = d["kind"]
    ex_date = date.fromisoformat(d["ex_date"])
    if kind == "CASH_DIVIDEND":
        pay = d.get("payment_date")
        return CashDividend(
            ticker=d["ticker"], action_type=None, ex_date=ex_date,
            dividend_per_share=float(d["dividend_per_share"]),
            payment_date=date.fromisoformat(pay) if pay else None,
            special=bool(d.get("special") or False),
        )
    if kind == "STOCK_SPLIT":
        return StockSplit(
            ticker=d["ticker"], action_type=None, ex_date=ex_date,
            ratio_new=int(d["ratio_new"]), ratio_old=int(d["ratio_old"]),
        )
    if kind == "BONUS_ISSUE":
        return BonusIssue(
            ticker=d["ticker"], action_type=None, ex_date=ex_date,
            bonus_shares=int(d["bonus_shares"]),
            per_existing=int(d["per_existing"]),
        )
    if kind == "RIGHTS_ISSUE":
        return RightsIssue(
            ticker=d["ticker"], action_type=None, ex_date=ex_date,
            rights_price=float(d["rights_price"]),
            ratio_new=int(d["ratio_new"]),
            ratio_existing=int(d["ratio_existing"]),
        )
    raise ValueError(f"Unknown corporate-action kind {kind!r}")


def _buyback_to_dict(prog) -> Dict[str, Any]:
    """Serialize a BuybackProgram. ``blackout_ranges`` is JSON-encoded so the
    parquet column stays scalar (same trick as the news payload column)."""
    return {
        "ticker": prog.ticker,
        "commencement_date": prog.commencement_date.isoformat(),
        "shares_class_total": int(prog.shares_class_total),
        "nominal_value": float(prog.nominal_value),
        "avg_daily_volume_4w": float(prog.avg_daily_volume_4w),
        "resolution_price": (
            None if prog.resolution_price is None else float(prog.resolution_price)
        ),
        "treasury_shares": int(prog.treasury_shares),
        "shares_bought_this_fy": int(prog.shares_bought_this_fy),
        "blackout_ranges": json.dumps(
            [[s.isoformat(), e.isoformat()] for s, e in prog.blackout_ranges],
            sort_keys=True,
        ),
    }


def _buyback_from_dict(d: Dict[str, Any]):
    # Relative import so the reconstructed program is in the same class tree as
    # the loop (see synthetic/corporate_actions.py for the double-import note).
    from ..core.corporate_actions import BuybackProgram

    raw = d.get("blackout_ranges") or "[]"
    pairs = json.loads(raw) if isinstance(raw, str) else list(raw)
    return BuybackProgram(
        ticker=d["ticker"],
        commencement_date=date.fromisoformat(d["commencement_date"]),
        shares_class_total=int(d["shares_class_total"]),
        nominal_value=float(d["nominal_value"]),
        avg_daily_volume_4w=float(d["avg_daily_volume_4w"]),
        resolution_price=(
            None if d["resolution_price"] is None else float(d["resolution_price"])
        ),
        treasury_shares=int(d.get("treasury_shares", 0)),
        shares_bought_this_fy=int(d.get("shares_bought_this_fy", 0)),
        blackout_ranges=[
            (date.fromisoformat(s), date.fromisoformat(e)) for s, e in pairs
        ],
    )
