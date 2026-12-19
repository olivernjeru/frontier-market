from __future__ import annotations

import datetime as dt
import math
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from ..engine.loader import load_yaml
from ..engine.resolver import resolve_effective_item
from ..core.fee_breakdown import FeeBreakdown
from ..core.regulatory.era_profile import (
    DEMATERIALIZED_FROM,
    ERA_PROFILES,
    get_era_profile,
    settlement_is_physical_on,
)
from ..infrastructure.exact_sum import exact_sum


# Physical settlement (certificate delivery) handling cost. Applied per trade
# before dematerialization (``era_profile.settlement_is_physical_on``: before 10
# November 2004, when the central depository was commissioned). Stylized as a small % of
# consideration representing the certificate transfer / stamping / safekeeping
# overhead of a non-dematerialized market. 0 in the demat (depository) eras.
PHYSICAL_SETTLEMENT_RATE = 0.0010  # 0.10%


# Effective date used when a caller does not supply ``on``. It is a fixed date,
# not today's: a default read from the wall clock would resolve the fee schedule
# and the physical-settlement date (see ``settlement_is_physical_on`` below) from
# the calendar, so the
# same script would price differently in different years.
#
# 2022-08-12 lies inside the 2016 statutory schedule (in force from 2016-02-26
# in ``config/market_data/fees.yaml``; the 2025 schedule keeps its values), so a
# default-constructed engine prices exactly as one dated to any day from 16
# December 2021, when brokerage stopped carrying VAT. It is a fallback, not a
# recommendation: pass ``on`` explicitly whenever the simulated date is known.
DEFAULT_FEE_DATE = dt.date(2022, 8, 12)

# The schedule the archetypes' brokerage rates are set against: each rate is
# that schedule's small-trade cap (1.76 %) or a negotiated share of it. A
# participant pays the same share of the cap in force on the trade date. The
# date is the 2016 schedule's first day.
ARCHETYPE_RATE_REFERENCE_DATE = dt.date(2016, 2, 26)


# The six statutory levies of FME's own schedule: the line each takes in a
# trade's breakdown, and the name the schedule gives it. A schedule may give a
# levy under either name.
_LEVY_LINE_NAMES: Dict[str, str] = {
    "cmr_investor_fee": "cmr_transaction_fee",
    "icf_broker_contribution": "cmr_investor_compensation_fund_fee",
    "fme_fee": "fme_transaction_fee",
    "fme_compensation_fund_fee": "fme_compensation_fund_fee",
    "cdr_fee": "cdr_transaction_fee",
    "cdr_guarantee_fund_fee": "cdr_guarantee_fund_fee",
}

# The breakdown's other lines, and the keys ``FeeBreakdown.to_dict`` adds. A
# levy under one of these names would overwrite that line, so it is refused.
_RESERVED_LINE_NAMES = frozenset({
    "brokerage", "vat_on_brokerage", "minimum_commission_topup", "stamp_duty",
    "contract_note_stamp_duty", "physical_settlement_cost", "total", "tier",
})


def _levy_rates(statutory: Mapping[str, Any]) -> Dict[str, float]:
    """Every levy in a schedule's ``statutory_fees``, as a fraction of the
    consideration, keyed by the line it takes in a trade's breakdown.

    FME's six levies take their lines from ``_LEVY_LINE_NAMES``, in that order,
    whichever of their two names the schedule uses. Any other levy, as in a
    schedule loaded through the config override, is priced under its own name,
    after them, in the schedule's order. A levy of zero takes no line. An entry
    that is not a number is not a levy and is skipped.

    Raises ``ValueError`` for a levy given under both of its names, for a
    true/false value (Python counts ``True`` as 1, a 100 % levy), and for a name
    another line of the breakdown uses. This is the one reader of the levies:
    :meth:`FeeEngine.equity_trade_cost` and :func:`statutory_levy_rates` both
    call it, so a trade's levies and the schedule's cannot disagree.
    """
    line_of = {schedule: line for line, schedule in _LEVY_LINE_NAMES.items()}
    known: Dict[str, float] = {}
    other: Dict[str, float] = {}
    for name, value in statutory.items():
        if isinstance(value, bool):
            raise ValueError(
                f"statutory fee {name!r} is {value!r}: a levy is a rate, not true or false")
        if not isinstance(value, (int, float)):
            continue
        line = line_of.get(name, name)
        if line in known or line in other:
            raise ValueError(
                f"the schedule gives the levy {line!r} twice, under both of its names")
        if line in _RESERVED_LINE_NAMES:
            raise ValueError(
                f"statutory fee {name!r} has the name of another line of a trade's breakdown")
        (known if line in _LEVY_LINE_NAMES else other)[line] = float(value)
    rates = {line: known[line] for line in _LEVY_LINE_NAMES if line in known}
    rates.update(other)
    return {line: rate for line, rate in rates.items() if rate}


class FeeEngine:
    """Compute applicable fees for FME trades given the YAML config.

    Parameters:
    - on: Date for effective rule resolution. Defaults to ``DEFAULT_FEE_DATE``
      (a fixed, documented date) — NOT today. Pass the simulated date whenever
      it is known, or a pre-demat study will be priced at modern rates.
    - include_projected: Include projected rules in resolution
    - include_vat_on_brokerage: Apply VAT to brokerage component
    - vat_rate: VAT rate on brokerage; by default the rate in force on ``on``
      from the schedule's dated VAT table
    - brokerage_rate_multiplier: Multiplier for negotiated rates below regulatory maximum (0.0-1.0)
    - is_day_trading: Whether to apply day trading rebates (default False): the
      rebate on a trade that offsets a position opened the same day, from
      22 November 2021. The caller flags the trade; the engine pairs none
    - minimum_commission: A broker's minimum commission (default 0.0, none)

    Methods:
    - equity_trade_cost(fmu_value, transaction_type, quantity)

    The statutory fees charged are the ones the investor pays. A fee the
    schedule takes out of the broker's commission is not listed in
    ``fees.yaml``.

    Odd lots: an odd lot is a trade of fewer shares than one board lot. Under
    the statutory schedules, an odd lot worth up to the schedule's value
    threshold (3,000 FMU) pays the schedule's odd-lot commission (100 FMU), the
    most the schedule allows, and an odd lot worth more pays the schedule's
    odd-lot rate (1.8 % before 26 February 2016, 1.76 % after) at the negotiated
    discount, whatever its value; the statutory fees are added on top. A
    board-lot trade pays the tiered percentage. The engine recognizes an odd
    lot only when it is given the share quantity.

    Exchange scales: before 2002 the commission is the exchange's fixed scale
    (``commission_regime: exchange_scale``), a per-share amount by price band
    or marginal tiers of the consideration, with a minimum commission. Every
    seat pays the scale, so ``brokerage_rate_multiplier`` does not apply, and
    the scales have no odd-lot rule.
    """

    def __init__(
        self,
        on: Optional[dt.date] = None,
        include_projected: bool = False,
        *,
        include_vat_on_brokerage: bool = True,
        vat_rate: Optional[float] = None,
        brokerage_rate_multiplier: float = 1.0,
        is_day_trading: bool = False,
        minimum_commission: float = 0.0,
    ) -> None:
        self.on = on if on is not None else DEFAULT_FEE_DATE
        # Dates before dematerialization carry a certificate-handling cost, and
        # the era's board lot decides what is an odd lot; both are cached once
        # for the engine's date.
        profile = get_era_profile(self.on)
        self._physical_settlement = settlement_is_physical_on(self.on)
        self._board_lot = int(profile.min_board_lot or 1)
        self.include_projected = include_projected
        self.include_vat_on_brokerage = include_vat_on_brokerage
        self.brokerage_rate_multiplier = min(
            1.0, max(0.0, brokerage_rate_multiplier)
        )  # Clamp between 0 and 1
        self.is_day_trading = is_day_trading
        # A broker's minimum commission, applied as a floor on brokerage plus
        # VAT only, never on the statutory levies, which have no floor and are
        # owed in full at any ticket size. The statutory schedule sets maximum
        # rates and no minimum for secondary trades, so the default is 0.0; a
        # study of broker minimums sets it.
        self.minimum_commission = max(0.0, minimum_commission)
        self._fees = load_yaml("fees")
        # Cache resolved rules keyed by (key, date, is_day_trading) to avoid
        # repeated nested dict traversal + resolve_effective_item on every trade.
        self._rule_cache: Dict[tuple, Dict[str, Any]] = {}
        # VAT on brokerage and stamp duty on transfers follow their own dated
        # tables: brokerage is VAT-exempt in most eras, and listed shares pay no
        # transfer duty from 7 June 1990. An explicit ``vat_rate`` overrides the
        # table.
        self.vat_rate = (
            vat_rate if vat_rate is not None else self._dated_rate("vat_on_brokerage")
        )
        self._stamp_duty_rate = self._dated_rate("stamp_duty_on_transfers")
        self._contract_note = self._dated_row("contract_note_duty")

    def _dated_row(self, key: str) -> Dict[str, Any]:
        """The row in force on the engine's date in a dated table of
        ``fees.yaml`` (``vat_on_brokerage``, ``stamp_duty_on_transfers``,
        ``contract_note_duty``)."""
        rows = self._fees.get("fme_equities_trading_fees", {}).get(key, [])
        if not rows:
            raise ValueError(f"No fee rules found for {key}")
        chosen = resolve_effective_item(rows, self.on, include_projected=self.include_projected)
        if not chosen:
            raise ValueError(f"No effective fee rule for {key} on {self.on}")
        return chosen

    def _dated_rate(self, key: str) -> float:
        """The ``rate`` of the row in force in a dated table."""
        return float(self._dated_row(key)["rate"])

    def _transfer_duties(self, fmu_value: float, transaction_type: str) -> Dict[str, float]:
        """Stamp duties on one trade. The transfer duty falls on the buyer
        only; each side pays the duty on its own contract note: the band's
        amount up to the last band's value, then ``further_duty_fmu`` for every
        further ``per_further_fmu`` or part of it."""
        duties: Dict[str, float] = {}
        if self._stamp_duty_rate > 0 and transaction_type == "buy":
            duties["stamp_duty"] = self._stamp_duty_rate * fmu_value
        bands = self._contract_note.get("bands") or []
        # The bands read the value to the cent: a value on a band edge can be
        # stored a hair above it (0.55 x 200,000 is 110000.00000000001), and
        # that must not count as part of a further step.
        value = round(fmu_value, 2)
        if bands and value > 0:
            duty = None
            for band in bands:
                if value <= band["up_to_fmu"]:
                    duty = float(band["duty_fmu"])
                    break
            if duty is None:
                further = math.ceil(
                    (value - bands[-1]["up_to_fmu"]) / self._contract_note["per_further_fmu"]
                )
                duty = float(bands[-1]["duty_fmu"]) + further * float(
                    self._contract_note["further_duty_fmu"]
                )
            duties["contract_note_stamp_duty"] = duty
        return duties

    def _get_rule(self, key: str) -> Dict[str, Any]:
        cache_key = (key, self.on, self.is_day_trading)
        cached = self._rule_cache.get(cache_key)
        if cached is not None:
            return cached

        if key == "shares_transaction_fees":
            if self.is_day_trading:
                rules = (
                    self._fees.get("fme_equities_trading_fees", {})
                    .get("shares_transaction_fees", {})
                    .get("day_trading_rates", {})
                    .get("periods", [])
                )
            else:
                rules = (
                    self._fees.get("fme_equities_trading_fees", {})
                    .get("shares_transaction_fees", {})
                    .get("standard_rates", [])
                )
        else:
            rules = self._fees.get(key, [])

        if not rules:
            raise ValueError(f"No fee rules found for {key}")

        chosen = resolve_effective_item(
            rules, self.on, include_projected=self.include_projected
        )
        if not chosen:
            raise ValueError(f"No effective fee rule for {key} on {self.on}")

        self._rule_cache[cache_key] = chosen
        return chosen

    def equity_trade_cost(
        self,
        fmu_value: float,
        transaction_type: str = "buy",
        quantity: Optional[int] = None,
    ) -> FeeBreakdown:
        """Every fee on one equity trade, as a :class:`FeeBreakdown`.

        The components are the brokerage, its VAT and stamp duty where they
        apply, and each statutory fee and levy in force on the engine's date;
        ``total`` is the amount charged, and
        ``info["tier"]`` names the brokerage tier the trade fell in. The broker's
        minimum commission, when set, is applied.

        ``quantity`` is the number of shares. It identifies an odd lot (fewer
        shares than one board lot); without it the trade is priced as a
        board-lot trade.
        """
        comps = self._get_rule("shares_transaction_fees")["components"]
        if self.is_day_trading:
            tier, parts = self._equity_itemized_day_trading(
                fmu_value, comps, transaction_type, quantity
            )
        else:
            tier, parts = self._equity_itemized(
                fmu_value, comps, transaction_type, quantity
            )
        return self._apply_minimum_commission(FeeBreakdown(parts, tier=tier))

    def _apply_minimum_commission(self, breakdown: FeeBreakdown) -> FeeBreakdown:
        """Floor brokerage plus VAT at the broker's minimum commission.

        The floor applies to the broker's own charge only. Statutory levies
        (CMR / FME / CDR, stamp duty) are owed
        in full whatever the ticket size and have no minimum, so flooring the
        grand total would silently inflate them.

        The shortfall is added as its own component, so the breakdown shows it
        and ``total`` includes it.
        """
        if self.minimum_commission <= 0.0:
            return breakdown

        brokerage = breakdown.get("brokerage", 0.0)
        vat = breakdown.get("vat_on_brokerage", 0.0)
        charge = brokerage + vat
        if charge >= self.minimum_commission:
            return breakdown

        return breakdown.plus("minimum_commission_topup", self.minimum_commission - charge)

    # --- internal helpers ---
    def _equity_itemized_day_trading(
        self,
        fmu_value: float,
        comps: Dict[str, Any],
        transaction_type: str = "buy",
        quantity: Optional[int] = None,
    ) -> tuple[str, Dict[str, float]]:
        """Calculate day trading fees with rebates applied."""
        rebated_fees = comps.get("rebated_statutory_fees", {})

        # Apply standard brokerage calculation (no rebates on brokerage)
        # Use standard rates for brokerage calculation
        brokerage_rates_ref = comps.get("brokerage_rates", "")
        if "Apply standard_rates" in brokerage_rates_ref:
            # Need to get standard rates for brokerage
            standard_rules = (
                self._fees.get("fme_equities_trading_fees", {})
                .get("shares_transaction_fees", {})
                .get("standard_rates", [])
            )
            standard_rule = resolve_effective_item(
                standard_rules, self.on, include_projected=self.include_projected
            )

            if standard_rule:
                tier, result = self._equity_itemized(
                    fmu_value, standard_rule["components"], transaction_type, quantity
                )

                # Replace the statutory fees with their rebated versions; do not
                # add to them.
                for fee_type, fee_info in rebated_fees.items():
                    chargeable_rate = fee_info.get("chargeable_levy_after_rebate", 0.0)
                    # Map day trading fee names to standard fee names
                    standard_name = self._map_day_trading_fee_name(fee_type)
                    if standard_name:
                        # Remove the old standard fee and replace with rebated version
                        old_fee_name = self._get_reverse_fee_name_mapping().get(
                            standard_name
                        )
                        if old_fee_name and old_fee_name in result:
                            del result[old_fee_name]
                        # Add rebated fee with old naming for compatibility
                        if old_fee_name:
                            result[old_fee_name] = chargeable_rate * fmu_value

                return tier, result

        # Fallback: calculate directly from day trading rates
        return self._equity_itemized_fallback_day_trading(
            fmu_value, rebated_fees, transaction_type
        )

    def _get_reverse_fee_name_mapping(self) -> Dict[str, str]:
        """Map new fee names back to old fee names for compatibility."""
        return {
            "cmr_transaction_fee": "cmr_investor_fee",
            "cmr_investor_compensation_fund_fee": "icf_broker_contribution",
            "fme_transaction_fee": "fme_fee",
            "cdr_transaction_fee": "cdr_fee",
        }

    def _map_day_trading_fee_name(self, day_trading_name: str) -> Optional[str]:
        """Map day trading fee names to standard fee names."""
        mapping = {
            "fme_transaction_levy": "fme_transaction_fee",
            "cmr_transaction_levy": "cmr_transaction_fee",
            "cdr_transaction_levy": "cdr_transaction_fee",
        }
        return mapping.get(day_trading_name)

    def _equity_itemized_fallback_day_trading(
        self,
        fmu_value: float,
        rebated_fees: Dict[str, Any],
        transaction_type: str = "buy",
    ) -> tuple[str, Dict[str, float]]:
        """Day-trading fees when the standard brokerage rates cannot be resolved.

        Unreachable with the shipped schedule: every date from 22 November 2021
        resolves standard rates and returns through
        ``_equity_itemized_day_trading``, and every earlier date raises
        ``ValueError`` from ``_get_rule`` first, because day-trading rebates did
        not exist. A fee engine that cannot
        resolve its own brokerage schedule has no defensible number to return,
        so this raises instead of approximating.
        """
        raise ValueError(
            "day-trading fees requested for "
            f"{self.on.isoformat()}, but the standard brokerage rates needed to "
            "compute them could not be resolved from fees.yaml, so no "
            "defensible rate exists. The day-trading rules in fees.yaml have "
            "changed shape: fix the schedule, or add a sourced rate here."
        )

    def _statutory_lines(
        self, statutory: Dict[str, Any], fmu_value: float
    ) -> Dict[str, float]:
        """The schedule's statutory levies on one trade, by line name: every
        numeric levy, FME's six first (``_levy_rates``)."""
        return {line: rate * fmu_value for line, rate in _levy_rates(statutory).items()}

    def _equity_itemized_exchange_scale(
        self,
        fmu_value: float,
        comps: Dict[str, Any],
        transaction_type: str = "buy",
        quantity: Optional[int] = None,
    ) -> tuple[str, Dict[str, float]]:
        """Fees before 2002, when the exchange's own commission scale applied.

        Every seat pays the scale; there is no negotiated discount. A per-share
        scale charges by the band of the share price, which needs the quantity;
        priced by value alone, a trade pays ``rate_above``. A tiered scale
        charges each slice of the consideration at its rate. The scale's
        minimum, on any trade of positive value worth at least its ``from_fmu``,
        is included in the brokerage. Stamp duties, the statutory levies
        in force and the physical-settlement cost are added on top.
        """
        scale = comps.get("commission_scale", {})
        bands = scale.get("per_share_bands")
        brokerage: Optional[float] = None
        if bands:
            if quantity:
                price = fmu_value / quantity
                for band in bands:
                    if price < band["price_below"]:
                        brokerage = band["per_share"] * quantity
                        break
            if brokerage is None:
                brokerage = scale.get("rate_above", 0.0) * fmu_value
        else:
            brokerage, lower = 0.0, 0.0
            for tier in scale.get("value_tiers", []):
                upper = tier.get("up_to_fmu", float("inf"))
                brokerage += max(0.0, min(fmu_value, upper) - lower) * tier["rate"]
                if fmu_value <= upper:
                    break
                lower = upper
        minimum = 0.0
        for step in scale.get("minimum", []):
            if fmu_value > 0 and fmu_value >= step["from_fmu"]:
                minimum = float(step["minimum_fmu"])
        brokerage = max(brokerage, minimum)

        result: Dict[str, float] = {"brokerage": brokerage}
        if self.include_vat_on_brokerage and brokerage > 0 and self.vat_rate > 0:
            result["vat_on_brokerage"] = brokerage * self.vat_rate
        result.update(self._statutory_lines(comps.get("statutory_fees", {}), fmu_value))
        result.update(self._transfer_duties(fmu_value, transaction_type))
        if self._physical_settlement:
            result["physical_settlement_cost"] = PHYSICAL_SETTLEMENT_RATE * fmu_value
        return "exchange_scale", result

    def _equity_itemized(
        self,
        fmu_value: float,
        comps: Dict[str, Any],
        transaction_type: str = "buy",
        quantity: Optional[int] = None,
    ) -> tuple[str, Dict[str, float]]:
        # Before 2002 the exchange's own commission scale applies.
        if comps.get("commission_regime") == "exchange_scale":
            return self._equity_itemized_exchange_scale(
                fmu_value, comps, transaction_type, quantity
            )

        statutory = comps.get("statutory_fees", {})
        odd_lots = comps.get("odd_lots") or {}

        # An odd lot worth up to the threshold pays the odd-lot commission, the
        # most the schedule allows, as FME charges each schedule's maximum
        # percentage elsewhere. It is a fixed amount: the negotiated discount
        # does not scale it. An odd lot worth more pays the schedule's odd-lot
        # rate on its whole value, at the negotiated discount. Board-lot trades,
        # and every trade in an era whose board lot is one share, take the
        # tiered percentage below.
        odd_lot = quantity is not None and 0 < quantity < self._board_lot
        if odd_lot and odd_lots:
            tier = "odd_lots"
            if fmu_value <= odd_lots["value_threshold_fmu"]:
                brokerage = float(odd_lots["max_commission_fmu"])
            else:
                brokerage = (
                    odd_lots["rate_above_threshold"] * fmu_value
                    * self.brokerage_rate_multiplier
                )
        else:
            # Regular tiered transaction
            small = comps.get("brokerage_max_tiered", {}).get("small_trades", {})
            threshold = small.get("threshold_fmu", 100000)

            if fmu_value <= threshold:
                tier = "small_trades"
                brokerage_cfg = comps.get("brokerage_max_tiered", {}).get(
                    "small_trades", {}
                )
            else:
                tier = "large_trades"
                brokerage_cfg = comps.get("brokerage_max_tiered", {}).get(
                    "large_trades", {}
                )

            max_rate = brokerage_cfg.get("brokerage_max", 0.0)
            brokerage = max_rate * fmu_value * self.brokerage_rate_multiplier

        result: Dict[str, float] = {"brokerage": brokerage}

        if self.include_vat_on_brokerage and brokerage > 0 and self.vat_rate > 0:
            result["vat_on_brokerage"] = brokerage * self.vat_rate

        result.update(self._statutory_lines(statutory, fmu_value))

        result.update(self._transfer_duties(fmu_value, transaction_type))

        # Physical certificate-handling cost in the pre-dematerialization eras.
        if self._physical_settlement:
            result["physical_settlement_cost"] = PHYSICAL_SETTLEMENT_RATE * fmu_value

        return tier, result


# ---------------------------------------------------------------------------
# Wiring: a per-participant, era-correct fee engine for MarketSimulation
# ---------------------------------------------------------------------------


def regulatory_brokerage_max(on: dt.date, *, include_projected: bool = False) -> float:
    """The published maximum brokerage rate for a small trade on ``on``.

    Read from the schedule rather than hardcoded, so it stays era-correct: the
    statutory schedules cap small trades at 1.80 % from 19 July 2002, 1.78 %
    from 29 October 2004 and 1.76 % from 26 February 2016, and the eras before
    19 July 2002 have no cap: the exchange's fixed commission scale applies to
    every seat.

    Returns ``0.0`` when the active rule has no tiered cap.
    """
    engine = FeeEngine(on=on, include_projected=include_projected)
    comps = engine._get_rule("shares_transaction_fees")["components"]
    tiered = comps.get("brokerage_max_tiered") or {}
    small = tiered.get("small_trades") or {}
    return float(small.get("brokerage_max", 0.0) or 0.0)


def statutory_levy_rates(
    on: dt.date, *, include_projected: bool = False
) -> Dict[str, float]:
    """The statutory levies one side pays on ``on``, each as a fraction of the
    consideration, keyed by the line it takes in
    :meth:`FeeEngine.equity_trade_cost`'s breakdown. Every numeric levy in the
    schedule is included; one that is not among FME's six keeps its own name.
    Stamp duties and VAT are not levies here."""
    engine = FeeEngine(on=on, include_projected=include_projected)
    comps = engine._get_rule("shares_transaction_fees")["components"]
    return _levy_rates(comps.get("statutory_fees") or {})


def statutory_fee_rate(on: dt.date, *, include_projected: bool = False) -> float:
    """The statutory levies one side pays on ``on``, as a fraction of the
    consideration: the sum of :func:`statutory_levy_rates` (0.34 % under the
    2016 schedule). Stamp duties and VAT are not included."""
    rates = statutory_levy_rates(on, include_projected=include_projected)
    return float(exact_sum(rates.values()))


def fee_schedule_dates(*, include_projected: bool = False) -> Tuple[dt.date, ...]:
    """Every date on which :class:`FeeEngine`'s charge on a trade can change,
    sorted.

    They are the dates the engine's inputs change on: each row of ``fees.yaml``
    starts (``effective_from``) or ends (the day after ``effective_to``); the
    central depository is commissioned (``DEMATERIALIZED_FROM``), which ends
    the physical-settlement cost; and each era starts, since the era's board
    lot decides what is an odd lot. Between two consecutive dates every
    charge is constant. A charge need not change on each date: a row can
    start without changing the trade being priced (the 2025 schedule keeps
    the 2016 values, for example).

    Rows marked projected count only with ``include_projected``, as in the
    engine.
    """
    dates: Set[dt.date] = {DEMATERIALIZED_FROM}
    dates.update(p.start for p in ERA_PROFILES if p.start is not None)

    def _as_date(value: Any) -> dt.date:
        return value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))

    def _walk(node: Any) -> None:
        if isinstance(node, dict):
            if "effective_from" in node:
                if node.get("status") == "projected" and not include_projected:
                    return
                dates.add(_as_date(node["effective_from"]))
                if node.get("effective_to"):
                    dates.add(_as_date(node["effective_to"]) + dt.timedelta(days=1))
            for child in node.values():
                _walk(child)
        elif isinstance(node, list):
            for child in node:
                _walk(child)

    _walk(load_yaml("fees"))
    return tuple(sorted(dates))


def participant_fee_engine(
    on: dt.date,
    archetype: Any,
    *,
    include_projected: bool = False,
    is_day_trading: bool = False,
    reference_cap: Optional[float] = None,
) -> "FeeEngine":
    """The engine that prices a participant of ``archetype`` on ``on``.

    The schedule in force on ``on``, with the archetype's negotiated terms:

    * ``brokerage_rate_multiplier`` = ``archetype.brokerage_rate`` divided by
      the small-trade cap of the schedule the rates are set against
      (``ARCHETYPE_RATE_REFERENCE_DATE``, 1.76 %). Retail and crowdfunding sit
      at that cap and every other archetype below it (market_maker 0.455,
      fund_manager 0.568), so the multiplier is the
      discount, and a participant pays the same share of whichever cap is in
      force: retail pays 1.80 % on a small trade from 19 July 2002, 1.78 % from
      29 October 2004 and 1.76 % from 26 February 2016. The exchange scales before
      19 July 2002 ignore it.
    * ``minimum_commission`` from the same archetype (0.0 for every shipped
      archetype). VAT comes from the schedule's dated table.

    ``reference_cap`` is that small-trade cap; when omitted it is read from the
    schedule on ``ARCHETYPE_RATE_REFERENCE_DATE``.
    """
    if reference_cap is None:
        reference_cap = regulatory_brokerage_max(
            ARCHETYPE_RATE_REFERENCE_DATE, include_projected=include_projected
        )
    return FeeEngine(
        on=on,
        include_projected=include_projected,
        is_day_trading=is_day_trading,
        brokerage_rate_multiplier=archetype.brokerage_rate / reference_cap,
        minimum_commission=archetype.minimum_commission_fmu,
    )


def fee_engine_factory(
    *,
    include_projected: bool = False,
    is_day_trading: bool = False,
):
    """Build the ``(trading_date, participant) -> FeeEngine`` hook the loop uses.

    ``MarketSimulation`` builds this hook unless it is given another, so every
    run charges the fees of the era: the exchange's fixed scales before 19 July
    2002, then the statutory schedule's degressive tiers (from 2016, 1.76 % up
    to 100,000 and at most 1.36 % above), the statutory levies, stamp duties and
    VAT where they applied (a 1980 buy pays transfer duty and
    physical-settlement cost, a 2003 trade physical settlement, a 2022 trade
    neither; every trade from 1958 pays the duty on its contract note; brokerage
    carries VAT only from 25 April 2020 to 15 December 2021).

    Why per participant
    -------------------
    The statutory schedule is archetype-blind: on a 50,000 buy at the default
    fee date the schedule's maximum is 1,060.00 for every archetype. Brokerage
    is negotiated, so one shared engine would charge a market maker and a
    retail investor the same commission. Each participant gets
    :func:`participant_fee_engine` for its archetype: 1,060.00 for retail and
    580.00 for the market maker on that buy.

    A non-monotonic schedule, as published
    --------------------------------------
    Total fee is not monotonic in trade value, and that is the published
    schedule, not a defect. An odd lot (fewer shares than one board lot) worth
    up to ``value_threshold_fmu`` (3,000) pays the fixed ``max_commission_fmu``
    (100), and one worth more pays the odd-lot rate; and the large-trade tier
    applies its lower rate to the whole consideration. Measured on the 2016
    schedule at the default fee date, when brokerage carries no VAT:

        30 shares, 3,000 -> 112.20 total     31 shares, 3,100 -> 67.10 total
        100,000 -> 1,760 brokerage           101,000 -> 1,373.60 brokerage

    Both cliffs let a trader pay less in absolute terms by trading more. They
    come from the schedule's fixed odd-lot commission and its
    whole-consideration tiering. Do not smooth them without a source saying the
    schedule is marginal, and be aware that a cost-aware behavior can exploit a
    cliff.

    Parameters
    ----------
    include_projected
        Resolve rules marked projected as well as enacted ones.
    is_day_trading
        Apply day-trading rebates. **Only valid from 22 November 2021**, when
        the exchange launched day trading: earlier dates have no day-trading
        rule and ``FeeEngine`` raises. Left ``False`` by default
        for exactly that reason.
    """
    # Engines depend only on (date, archetype), never on the seat, so one per
    # archetype per date is enough. The loop asks for one date at a time, so
    # the cache keeps that date's engines only, and a long run holds no more
    # engines than a short one. The reference cap is read once, when the
    # factory is built.
    reference_cap = regulatory_brokerage_max(
        ARCHETYPE_RATE_REFERENCE_DATE, include_projected=include_projected
    )
    cache: Dict[str, "FeeEngine"] = {}
    cache_date: List[Optional[dt.date]] = [None]

    def _factory(on: dt.date, participant: Any) -> "FeeEngine":
        archetype = participant.archetype
        if cache_date[0] != on:
            cache.clear()
            cache_date[0] = on
        engine = cache.get(archetype.name)
        if engine is None:
            engine = participant_fee_engine(
                on, archetype,
                include_projected=include_projected,
                is_day_trading=is_day_trading,
                reference_cap=reference_cap,
            )
            cache[archetype.name] = engine
        return engine

    return _factory
