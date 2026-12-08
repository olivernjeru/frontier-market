"""
FME Market Impact Model - the square-root law

Market impact for the FME environment: the square-root law (Toth et al.
2011), scaled by daily volatility as in Almgren et al. (2005), with era-correct
transaction costs from ``FeeEngine``.

Classes:
    EnhancedMarketImpactModel: the impact and transaction-cost model, and the
        only one; "Enhanced" is part of its public name.

No market data of any kind enters this model.

Features:
    - Square-root impact law with per-name volatility, returned uncapped (the
      ceiling belongs to ``ExecutionConfig.max_impact``)
    - Era-correct transaction costs from ``FeeEngine``, by trade side
    - A per-instance cache of transaction costs; execution-style multipliers

Example:
    >>> from frontier_market.frictions.market_impact import EnhancedMarketImpactModel
    >>> model = EnhancedMarketImpactModel()
    >>> market_impact = model.calculate_market_impact('MZIM', 1000000, 5000000)
    >>> transaction_cost = model.calculate_transaction_cost('MZIM', 1000000, 'buy')
"""

from __future__ import annotations

from typing import Optional
import numpy as np
import datetime as dt

from .fees import DEFAULT_FEE_DATE, FeeEngine

# No module-scope warning filter. A library must not change the process's
# warning state on import: a filter installed here would mute matching
# RuntimeWarnings from every other library in the interpreter. The one
# division that could fail is guarded where it arises (``daily_volume_value <=
# 0`` returns ``NO_LIQUIDITY_IMPACT`` before dividing). Scope any suppression a
# computation needs with ``warnings.catch_warnings()`` around it.

# Liquidity-tier friction settings, read from the editable friction config
# (frontier_market/frictions/config/frictions.yaml) through the
# FrictionRegistry. Its defaults are the calibrated constants.
from .registry import get_friction_registry as _get_friction_registry

from ..core.fee_breakdown import FeeBreakdown

_friction_profile = _get_friction_registry().profile
#: Per-tier impact ceilings, for the caller to apply: ``MarketSimulation``
#: narrows ``ExecutionConfig.max_impact`` with them when it has a ``tier_map``.
#: This module does not apply them (see "one cap, one owner" below).
TIER_MAX_IMPACT_CAPS = _friction_profile.impact_max_caps

# ---------------------------------------------------------------------------
# The square-root law of market impact
# ---------------------------------------------------------------------------
#
# Temporary/permanent impact of a metaorder of size Q executed against a name
# whose daily traded volume is V:
#
#     dP / P  =  Y * sigma_daily * sqrt(Q / V)
#
# Sources:
#
#   - Toth, Lemperiere, Deremble, de Lataillade, Kockelkoren, Bouchaud (2011),
#     "Anomalous price impact and the critical nature of liquidity in financial
#     markets", Physical Review X 1(2):021006 — state the law in this form with
#     Y "of order unity" and published exponents between 0.4 and 0.7; add their
#     own futures data (0.5 for small-tick, 0.6 for large-tick contracts); and
#     explain the square root by a latent order book whose liquidity vanishes
#     near the current price.
#   - Almgren, Thum, Hauptmann, Li (2005), "Direct estimation of equity market
#     impact", Risk 18(7) 57-62 — impact scaled by daily volatility times a
#     function of size relative to volume: the sigma * f(Q/V) factorization
#     used here. For temporary impact they fit an exponent of 3/5, not 1/2.
#   - Bouchaud, Bonart, Donier, Gould (2018), "Trades, Quotes and Prices",
#     CUP, ch. 12 — a review of the square-root law for metaorders.
#
# Sigma is the traded name's own daily volatility, so a volatile name pays
# more impact at the same participation, as the factorization says.
#
# One cap, one owner. This module returns the modeled impact uncapped. The
# ceiling belongs to whoever prices the fill (``simulation.loop`` applies
# ``ExecutionConfig.max_impact``, optionally narrowed per liquidity tier), so
# one number bounds a fill's impact, and raising or lowering it takes effect.

#: Order-unity prefactor Y. 0.7 is this package's value inside that range;
#: keep it in [0.5, 1.0] without a fresh calibration behind the change.
IMPACT_SQRT_LAW_PREFACTOR = 0.7

#: Daily volatility used when the caller supplies none, as a fraction.
#: 0.0214 daily = 34 % annualized (x sqrt(252)), the volatility this
#: simulator's default world exhibits (measured vol_mean 0.32), near the 0.30
#: target in ``synthetic.calibration.StylizedFactTargets.annual_vol_mean``.
#: ``IMPACT_SQRT_LAW_PREFACTOR * DEFAULT_IMPACT_DAILY_VOL == 0.015`` to three
#: decimals, so a caller that supplies no volatility pays 1.5 % at 100 % of
#: ADV. ``frictions/tests/test_market_impact_law.py`` pins both properties.
DEFAULT_IMPACT_DAILY_VOL = 0.0214

#: Returned when daily traded value is zero or unknown: participation is
#: undefined (formally infinite), so the modeled impact is unbounded and the
#: caller's ceiling decides. It is far above any plausible ``max_impact``, so
#: the ceiling truncates it and the loop records the truncation as a saturation.
NO_LIQUIDITY_IMPACT = 1.0


class EnhancedMarketImpactModel:
    """
    FME market impact model: the square-root law, with fee-aware transaction costs.

    Features:
    - Temporary impact from the square-root law (``_calculate_fallback_impact``;
      derivation in the module-scope "square-root law" block)
    - Era-correct transaction costs from FeeEngine
    - A per-instance cache of transaction costs

    FME is fictional, and no market data enters this model.
    """

    def __init__(self) -> None:
        """Initialize the impact model with an empty transaction-cost cache."""
        self._cache = {}


    def _get_cache_key(
        self,
        ticker: str,
        trade_value: float,
        transaction_type: str,
        trade_date: dt.date,
    ) -> str:
        """Cache key for a transaction cost: ticker, value, side and date."""
        return f"{ticker}_{trade_value}_{transaction_type}_{trade_date}"

    def calculate_market_impact(
        self, ticker: str, trade_value: float, daily_volume_value: float, **kwargs
    ) -> float:
        """
        Calculate pure market impact (price movement due to trade).

        The value is uncapped: it is the model's estimate, not a tradeable
        concession. Apply your own ceiling; the simulator's is
        :attr:`ExecutionConfig.max_impact`, narrowed per liquidity tier by
        ``MarketSimulation._impact_cap_for``. The "square-root law" block at
        module scope explains why there is one cap and who owns it.

        Args:
            ticker: Stock ticker symbol
            trade_value: Trade value in FMU
            daily_volume_value: Average daily trading value in FMU
            **kwargs: ``volatility`` (this name's daily sigma as a fraction;
                defaults to :data:`DEFAULT_IMPACT_DAILY_VOL`), ``urgency``
                (0.0-1.0), ``is_aggressive`` (bool)

        Returns:
            Market impact as decimal (excluding transaction costs). Zero or
            unknown ``daily_volume_value`` yields :data:`NO_LIQUIDITY_IMPACT`.
        """
        return self._calculate_fallback_impact(
            trade_value, daily_volume_value, **kwargs
        )


    def _calculate_fallback_impact(
        self, trade_value: float, daily_volume_value: float, **kwargs
    ) -> float:
        """Square-root-law impact: ``Y * sigma_daily * sqrt(Q / V)``.

        The only impact path: :meth:`calculate_market_impact` delegates here.
        See the "square-root law" block at module scope for the derivation and
        sources. Returns the modeled impact uncapped: the ceiling belongs to
        the caller (:class:`~frontier_market.simulation.loop.ExecutionConfig`).

        Args:
            trade_value: Q, the order's value in FMU.
            daily_volume_value: V, the name's daily traded value in FMU.
            volatility: sigma_daily for this name, as a fraction (e.g. 0.02 for
                2 %). Omit it and :data:`DEFAULT_IMPACT_DAILY_VOL` stands in.
            urgency / is_aggressive: execution-style multipliers (x1.4 when
                aggressive or urgency > 0.8, x0.9 when urgency < 0.3).
        """
        if daily_volume_value <= 0:
            # Participation is undefined, not small. See NO_LIQUIDITY_IMPACT.
            return NO_LIQUIDITY_IMPACT

        sigma = kwargs.get("volatility")
        if sigma is None or sigma <= 0:
            sigma = DEFAULT_IMPACT_DAILY_VOL

        participation_rate = trade_value / daily_volume_value
        base_impact = (
            IMPACT_SQRT_LAW_PREFACTOR * sigma * np.sqrt(participation_rate)
        )

        # Urgency adjustment
        urgency = kwargs.get("urgency", 0.5)
        is_aggressive = kwargs.get("is_aggressive", False)

        if is_aggressive or urgency > 0.8:
            base_impact *= 1.4
        elif urgency < 0.3:
            base_impact *= 0.9

        return float(base_impact)


    def calculate_transaction_cost(
        self,
        ticker: str,
        trade_value: float,
        transaction_type: str = "buy",
        trade_date: Optional[dt.date] = None,
    ) -> float:
        """
        Transaction cost of one trade from the era's FeeEngine.

        Args:
            ticker: Stock ticker symbol
            trade_value: Trade value in FMU
            transaction_type: 'buy' or 'sell'
            trade_date: Date for fee calculation. Defaults to
                ``DEFAULT_FEE_DATE``, a fixed date, not today's. It selects the
                fee era, so it moves the returned cost; pass the simulated
                date whenever it is known.

        Returns:
            Transaction cost as decimal
        """
        if trade_date is None:
            # A fixed default keeps the fee era, and the cache key below,
            # independent of the wall clock.
            trade_date = DEFAULT_FEE_DATE

        # Check cache first
        cache_key = self._get_cache_key(
            ticker, trade_value, transaction_type, trade_date
        )
        if cache_key in self._cache:
            return self._cache[cache_key]

        # A trade priced by value alone is priced as a board-lot trade. A date
        # the schedule does not cover raises from FeeEngine rather than
        # returning an invented rate.
        fee_engine = FeeEngine(on=trade_date)
        cost_breakdown = fee_engine.equity_trade_cost(trade_value, transaction_type)
        transaction_cost = cost_breakdown.total / trade_value
        self._cache[cache_key] = transaction_cost
        return transaction_cost

    def calculate_total_execution_cost(
        self,
        ticker: str,
        trade_value: float,
        daily_volume_value: float,
        transaction_type: str = "buy",
        trade_date: Optional[dt.date] = None,
        **kwargs,
    ) -> FeeBreakdown:
        """Market impact plus transaction cost of one trade, as fractions of its value.

        Returns a :class:`FeeBreakdown` with the components ``market_impact`` and
        ``transaction_cost``; ``total`` is their sum.
        """
        market_impact = self.calculate_market_impact(
            ticker, trade_value, daily_volume_value, **kwargs
        )
        transaction_cost = self.calculate_transaction_cost(
            ticker, trade_value, transaction_type, trade_date
        )

        return FeeBreakdown(
            {"market_impact": market_impact, "transaction_cost": transaction_cost}
        )
