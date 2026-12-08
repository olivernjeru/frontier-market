"""
MarketMakerKit tests.

The market_maker archetype runs this kit: per-participant (stateful),
inventory-aware, stress-responsive two-sided quoting.
"""

from __future__ import annotations

from frontier_market.participants.behaviors import MarketView
from frontier_market.participants.kits.market_maker import MarketMakerKit
from frontier_market.participants.kits.market_maker.kit import (
    MarketMakerKitConfig,
)
from frontier_market.participants.registry import get_participant_registry


def _view(prices, history=None, era_profile=None):
    return MarketView(
        prices=prices, tickers=list(prices), history=history or {},
        era_profile=era_profile,
    )


class _Era:
    def __init__(self, formal_mm):
        self.has_formal_market_makers = formal_mm


def _mm(pid="mm1", capital=10_000_000):
    return get_participant_registry().build_participant(pid, "market_maker", capital=capital)


def test_market_maker_archetype_uses_kit():
    assert isinstance(_mm().behavior, MarketMakerKit)


def test_kit_is_per_participant_instance():
    a, b = _mm("mm1"), _mm("mm2")
    assert a.behavior is not b.behavior   # stateful -> never shared


def test_two_sided_quotes_with_settled_inventory():
    p = _mm()
    p.account.cash -= 100_000
    p.account.holdings["AAA"] = 1000
    p.account.settled_holdings["AAA"] = 1000
    intents = p.behavior.decide(p.archetype, p.account, p.portfolio, _view({"AAA": 100.0}))
    aaa = [i for i in intents if i.ticker == "AAA"]
    assert any(i.is_buy for i in aaa) and any(not i.is_buy for i in aaa)


def test_severe_stress_withdraws_the_bid():
    p = _mm()
    calm = _view({"AAA": 100.0}, {"AAA": [100.0] * 15})
    crash_hist = {"AAA": [100.0, 70.0] * 8}            # oscillating -> very high vol
    crash = _view({"AAA": 70.0}, crash_hist)
    assert any(i.is_buy for i in p.behavior.decide(p.archetype, p.account, p.portfolio, calm))
    assert not any(i.is_buy for i in p.behavior.decide(p.archetype, p.account, p.portfolio, crash))


def test_decide_is_deterministic():
    p = _mm()
    p.account.settled_holdings["AAA"] = 500
    p.account.holdings["AAA"] = 500
    v = _view({"AAA": 50.0}, {"AAA": [50.0] * 12})
    first = p.behavior.decide(p.archetype, p.account, p.portfolio, v)
    second = p.behavior.decide(p.archetype, p.account, p.portfolio, v)
    assert [(i.ticker, i.is_buy, i.quantity, i.price) for i in first] == \
           [(i.ticker, i.is_buy, i.quantity, i.price) for i in second]


def test_two_sided_from_t0_without_inventory():
    # Fresh MM, no holdings -> still quotes both a bid and an offer (short),
    # not bid-only (the old kit only offered once it held settled shares).
    p = _mm()
    intents = p.behavior.decide(p.archetype, p.account, p.portfolio, _view({"AAA": 100.0}))
    aaa = [i for i in intents if i.ticker == "AAA"]
    assert any(i.is_buy for i in aaa) and any(not i.is_buy for i in aaa)


def test_era_self_gating_withdraws_without_formal_mm():
    p = _mm()
    no_mm = _view({"AAA": 100.0}, era_profile=_Era(formal_mm=False))
    with_mm = _view({"AAA": 100.0}, era_profile=_Era(formal_mm=True))
    assert p.behavior.decide(p.archetype, p.account, p.portfolio, no_mm) == []
    assert p.behavior.decide(p.archetype, p.account, p.portfolio, with_mm) != []


def test_capital_floor_withdraws():
    cfg = MarketMakerKitConfig(capital_floor=10_000_000_000.0)  # floor above equity
    kit = MarketMakerKit(cfg)
    p = _mm()
    assert kit.decide(p.archetype, p.account, p.portfolio, _view({"AAA": 100.0})) == []


def test_long_inventory_skews_quotes_down():
    p = _mm()
    flat = p.behavior.decide(p.archetype, p.account, p.portfolio, _view({"AAA": 100.0}))
    # A long position within the 25% position limit (~25k shares @100 on ~10M).
    p.account.cash -= 10_000 * 100
    p.account.holdings["AAA"] = 10_000
    p.account.settled_holdings["AAA"] = 10_000
    long_ = p.behavior.decide(p.archetype, p.account, p.portfolio, _view({"AAA": 100.0}))
    flat_bid = next(i.price for i in flat if i.ticker == "AAA" and i.is_buy)
    long_bid = next(i.price for i in long_ if i.ticker == "AAA" and i.is_buy)
    assert long_bid < flat_bid  # long inventory pulls the quote mid (and bid) down


def test_config_is_overridable():
    kit = MarketMakerKit(MarketMakerKitConfig(quote_fraction=0.05))
    assert kit.config.quote_fraction == 0.05


# ------------------------------------------------------------------ vol tracking
class TestSpreadActuallyTracksVolatility:
    """The maker must price volatility, not post a constant.

    If the cap binds on nearly every quote (a coefficient too high for the
    ceiling, such as ``spread_vol_coef=2.0`` against ``max_spread_pct=0.06``),
    the "volatility-scaled spread" the module documents becomes a constant.
    A constant spread is perfectly deterministic, perfectly reproducible, and
    passes every test that does not specifically ask whether it varies. This
    class asks.
    """

    @staticmethod
    def _quote_half_spread(vol_frac: float) -> float:
        """Half-spread as a fraction of mid at a given realized volatility."""
        from frontier_market.core.market_making import (
            QuoteParams, compute_quote,
        )
        from frontier_market.core.regulatory.tick_sizes import (
            TickSizeRules,
        )
        from frontier_market.participants.kits.market_maker.kit import (
            MarketMakerKitConfig,
        )

        cfg = MarketMakerKitConfig()
        price = 100.0
        qr = compute_quote(
            fair_value=price, fallback_mid=price, inventory=0.0,
            vol_estimate=vol_frac * price, tick_rules=TickSizeRules(),
            max_spread_pct=cfg.max_spread_pct,
            params=QuoteParams(
                inventory_skew_coef=0.0,
                spread_vol_coef=cfg.spread_vol_coef,
                max_inventory=float("inf"),
            ),
            toxic=False,
        )
        return qr.half_spread / qr.quote_mid

    def test_the_cap_does_not_bind_at_typical_volatility(self):
        """1.90 % is the measured median daily vol of the default tape."""
        from frontier_market.participants.kits.market_maker.kit import (
            MarketMakerKitConfig,
        )

        cfg = MarketMakerKitConfig()
        demanded = cfg.spread_vol_coef * 0.0190
        ceiling = cfg.max_spread_pct / 2.0
        assert demanded < ceiling, (
            f"at the tape's median 1.90 % daily volatility the maker demands a "
            f"{demanded:.3%} half-spread against a {ceiling:.3%} ceiling, so the "
            "cap binds and the spread becomes a constant -- the defaults must "
            "leave headroom"
        )

    def test_spread_is_monotone_in_volatility(self):
        spreads = [self._quote_half_spread(v) for v in (0.005, 0.010, 0.019, 0.030)]
        assert spreads == sorted(spreads), f"not monotone: {spreads}"
        assert len(set(spreads)) == len(spreads), (
            f"the maker quoted the same spread at different volatilities: "
            f"{spreads} -- the cap is binding again"
        )

    def test_a_doubling_of_volatility_roughly_doubles_the_spread(self):
        lo = self._quote_half_spread(0.010)
        hi = self._quote_half_spread(0.020)
        assert 1.8 < hi / lo < 2.2, (
            f"doubling volatility moved the half-spread {hi / lo:.2f}x, "
            "expected ~2x -- the response is being clipped"
        )

    def test_the_spread_is_still_economically_viable(self):
        """The floor found by the sweep: below ~2 % round-trip the maker loses.

        Guards the opposite failure from the cap — a recalibration that makes
        spreads so tight the seat cannot cover adverse selection plus fees
        (``spread_vol_coef=0.5`` loses money).
        """
        round_trip = 2 * self._quote_half_spread(0.0190)
        assert round_trip > 0.02, (
            f"round-trip spread {round_trip:.3%} at median volatility is below "
            "the ~2 % viability floor measured in the calibration sweep"
        )
