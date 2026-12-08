"""
Price Tape
==========

A simple, deterministic daily price/volume source the simulation loop drives
participants against. Built from a seeded :class:`SyntheticMarket` (or any
aligned close/volume series), keeping the loop decoupled from world generation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Mapping, Sequence


@dataclass
class PriceTape:
    """Aligned daily closes + volumes over a list of trading dates.

    Attributes:
        dates: Trading dates (length T).
        closes: ticker -> close series (length T, aligned to ``dates``).
        volumes: ticker -> volume series (length T, aligned to ``dates``).
        highs / lows: optional ticker -> intraday high/low series (length T).
            Used by the resting-order ledger to detect limit crossings;
            absent, matching falls back to closes (conservative).
        opens: optional ticker -> session open series (length T). Used only to
            price a resting fill when the session gapped through the limit --
            see ``MarketSimulation``'s gap-aware fill. Absent, a resting order
            fills at its limit exactly as before, which is what keeps every
            hand-built tape bit-identical.
        warmup_dates / warmup_closes / warmup_volumes: an optional pre-run
            prefix (length W) that behaviors can see as history but that is
            not tradeable and not part of ``len(tape)``. Long-lookback signals
            (e.g. the balanced style's 63-day trend, which needs 64
            observations) would otherwise be dead for the first W bars of
            every run, silently idling that archetype. Because the prefix sits
            outside ``len(tape)``, every trading index stays 0-based and no
            downstream consumer (equity curves, reports, replay, snapshots)
            shifts. Build one with :meth:`with_warmup` or
            ``from_synthetic_market(..., warmup_bars=N)``.
    """

    dates: List[date]
    closes: Dict[str, List[float]]
    volumes: Dict[str, List[float]] = field(default_factory=dict)
    highs: Dict[str, List[float]] = field(default_factory=dict)
    lows: Dict[str, List[float]] = field(default_factory=dict)
    opens: Dict[str, List[float]] = field(default_factory=dict)
    warmup_dates: List[date] = field(default_factory=list)
    warmup_closes: Dict[str, List[float]] = field(default_factory=dict)
    warmup_volumes: Dict[str, List[float]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        n = len(self.dates)
        for name, by_ticker in (
            ("close", self.closes), ("high", self.highs), ("low", self.lows),
            ("open", self.opens),
        ):
            for ticker, series in by_ticker.items():
                if len(series) != n:
                    raise ValueError(
                        f"{name} series for {ticker} has length {len(series)}, "
                        f"expected {n}"
                    )
        w = len(self.warmup_dates)
        for name, by_ticker in (
            ("warmup close", self.warmup_closes),
            ("warmup volume", self.warmup_volumes),
        ):
            for ticker, series in by_ticker.items():
                if len(series) != w:
                    raise ValueError(
                        f"{name} series for {ticker} has length {len(series)}, "
                        f"expected {w}"
                    )

    @property
    def warmup_bars(self) -> int:
        """Number of non-tradeable history-only bars preceding the run."""
        return len(self.warmup_dates)

    def __len__(self) -> int:
        return len(self.dates)

    @property
    def tickers(self) -> List[str]:
        return list(self.closes)

    def prices_at(self, i: int) -> Dict[str, float]:
        """Close prices on day index ``i``."""
        return {t: series[i] for t, series in self.closes.items()}

    def volumes_at(self, i: int) -> Dict[str, float]:
        """Volumes on day index ``i`` (0.0 if unknown)."""
        return {t: self.volumes.get(t, [0.0] * len(self))[i] for t in self.closes}

    def _with_warmup(
        self,
        i: int,
        window: int,
        series_by_ticker: Mapping[str, Sequence[float]],
        warmup_by_ticker: Mapping[str, Sequence[float]],
        default: float,
    ) -> Dict[str, List[float]]:
        """Trailing ``window`` observations ending at ``i``, back-filled from
        the warmup prefix when the in-run slice is short (oldest..newest)."""
        n = len(self)
        out: Dict[str, List[float]] = {}
        for t in self.closes:
            series = series_by_ticker.get(t) or [default] * n
            lo = max(0, i - window + 1)
            recent = list(series[lo : i + 1])
            missing = window - len(recent)
            if missing > 0:
                pre = warmup_by_ticker.get(t) or ()
                if pre:
                    recent = list(pre[len(pre) - missing:]) + recent
            out[t] = recent
        return out

    def history_at(self, i: int, window: int) -> Dict[str, List[float]]:
        """Close history up to and including day ``i`` (last ``window`` obs).

        Back-filled from ``warmup_closes`` when the run has not yet produced
        ``window`` bars, so long-lookback signals are live from day 0 (see the
        ``warmup_*`` fields).
        """
        return self._with_warmup(i, window, self.closes, self.warmup_closes, 0.0)

    def volume_history_at(self, i: int, window: int) -> Dict[str, List[float]]:
        """Volume history up to and including day ``i`` (last ``window`` obs).

        Mirrors :meth:`history_at` for share volume; the basis for the ADV a
        liquidity-aware behavior sizes against (see
        ``participants/behaviors/base.py::liquidity_capped``).
        """
        return self._with_warmup(i, window, self.volumes, self.warmup_volumes, 0.0)

    def with_warmup(self, warmup_bars: int) -> "PriceTape":
        """Return a copy with the first ``warmup_bars`` bars moved into the
        history-only prefix, so the run trades the remaining bars but
        long-lookback signals are live from its very first step.

        The returned tape is shorter by ``warmup_bars``: generate that many
        extra days up front rather than shortening the study window.
        """
        if warmup_bars <= 0:
            return self
        if warmup_bars >= len(self):
            raise ValueError(
                f"warmup_bars={warmup_bars} leaves no tradeable bars "
                f"(tape length {len(self)})"
            )
        w = warmup_bars
        return PriceTape(
            dates=self.dates[w:],
            closes={t: s[w:] for t, s in self.closes.items()},
            volumes={t: s[w:] for t, s in self.volumes.items()},
            highs={t: s[w:] for t, s in self.highs.items()},
            lows={t: s[w:] for t, s in self.lows.items()},
            opens={t: s[w:] for t, s in self.opens.items()},
            warmup_dates=list(self.warmup_dates) + self.dates[:w],
            warmup_closes={
                t: list(self.warmup_closes.get(t, [])) + s[:w]
                for t, s in self.closes.items()
            },
            warmup_volumes={
                t: list(self.warmup_volumes.get(t, [])) + s[:w]
                for t, s in self.volumes.items()
            },
        )

    @classmethod
    def from_synthetic_market(
        cls, world: object, warmup_bars: int = 0
    ) -> "PriceTape":
        """Build a tape from a ``SyntheticMarket`` (uses daily ``world.prices``).

        ``warmup_bars`` (default 0 = unchanged) moves that many leading bars
        into the history-only prefix — see :meth:`with_warmup`.
        """
        prices: Mapping[str, Sequence] = getattr(world, "prices")
        if not prices:
            raise ValueError("SyntheticMarket has no prices")
        # Dates from the first ticker's bar stream.
        first = next(iter(prices.values()))
        dates = [bar.date for bar in first]
        closes: Dict[str, List[float]] = {}
        volumes: Dict[str, List[float]] = {}
        highs: Dict[str, List[float]] = {}
        lows: Dict[str, List[float]] = {}
        opens: Dict[str, List[float]] = {}
        for ticker, bars in prices.items():
            closes[ticker] = [bar.close for bar in bars]
            volumes[ticker] = [float(bar.volume) for bar in bars]
            highs[ticker] = [bar.high for bar in bars]
            lows[ticker] = [bar.low for bar in bars]
            # ``OHLCVBar`` has carried ``open`` all along; the tape discarded
            # it, which is why a resting order could only ever be priced at its
            # own limit even on a day that gapped straight through it.
            opens[ticker] = [bar.open for bar in bars]
        tape = cls(
            dates=dates, closes=closes, volumes=volumes, highs=highs, lows=lows,
            opens=opens,
        )
        return tape.with_warmup(warmup_bars)
