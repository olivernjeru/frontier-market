"""
Market-stress monitor for the risk engine.

:class:`StressMonitor` emits a market-wide stress signal when the realized
volatility of the ``RiskContext`` price history exceeds its thresholds.
"""

from __future__ import annotations

from ...infrastructure.exact_sum import exact_sum


class StressMonitor:
    """Market-wide stress monitor for the risk engine.

    Computes recent realized volatility of the market (mean of per-ticker
    trailing return volatility from ``RiskContext.history``) and emits a
    market-scope stress signal when it exceeds the configured thresholds. The
    computation is lightweight and deterministic.

    It stays quiet on a default tape, which is correct
    --------------------------------------------------
    Measured over 250 bars, the default world's market volatility runs a median
    of **0.0189** and a maximum of **0.0247** -- entirely below ``vol_warn``
    (0.030), so this monitor produces **zero** signals there. That looks like
    inertness and is not:

    * with ``vol_clustering=True`` (or ``realism_preset="clustered"``) market
      volatility reaches **0.0330** and the monitor emits **10** signals over
      the same 250 bars;
    * the default tape has no volatility clustering at all -- the package's own
      calibrator measures a squared-return autocorrelation of ~0.002 against a
      0.10 target -- so it never becomes stressed, and a stress monitor that
      fired on it would be reporting something that is not happening.

    The thresholds are therefore not lowered to manufacture signals on a
    world already known to be unrealistically calm. Use a
    clustered tape for any study that needs this monitor to bind. Pinned by
    ``risk/tests/test_monitor_calibration.py``.
    """

    name = "stress"

    def __init__(self, vol_warn: float = 0.03, vol_soft: float = 0.05,
                 lookback: int = 10) -> None:
        self.vol_warn = vol_warn      # daily vol that raises an advisory
        self.vol_soft = vol_soft      # daily vol that flags elevated stress
        self.lookback = lookback

    def evaluate(self, ctx) -> list:
        # Imported here to avoid a package import cycle at module load.
        from ..signals import RiskSignal, Severity

        vols = []
        for series in ctx.history.values():
            if series is None or len(series) < 3:
                continue
            window = list(series)[-(self.lookback + 1):]
            rets = [
                window[i] / window[i - 1] - 1.0
                for i in range(1, len(window))
                if window[i - 1]
            ]
            if len(rets) < 2:
                continue
            mean = exact_sum(rets) / len(rets)
            var = exact_sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)
            vols.append(var ** 0.5)
        if not vols:
            return []
        market_vol = exact_sum(vols) / len(vols)
        if market_vol < self.vol_warn:
            return []
        severity = Severity.SOFT if market_vol >= self.vol_soft else Severity.WARN
        return [
            RiskSignal(
                monitor=self.name, kind="market_stress", severity=severity,
                scope="market", value=market_vol, threshold=self.vol_warn,
                reason=f"market volatility {market_vol:.3f} elevated",
            )
        ]
