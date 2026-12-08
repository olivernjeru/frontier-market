"""
Index maintenance
=================

Keeps the four indices of :class:`~.engine.IndexEngine` current as the market
changes: corporate actions on their ex-date, delisted members, new listings
and six-monthly reviews. ``README.md`` in this package states the rules and
every assumption; the sources document cites the ground rules they follow.

One :class:`IndexMaintenance` drives one engine, session by session:

- :meth:`IndexMaintenance.before_day` runs before a session opens. It adjusts
  for capital changes going ex that day, replaces delisted members, and runs a
  review when one is due.
- :meth:`IndexMaintenance.after_day` runs after the close. It adds the session
  to the activity measures the next review ranks on, and adds securities that
  listed that day to the all-share index.

Every change keeps the index level continuous. The geometric index carries each
member's previous price, so a new member's first price relative starts from its
previous close. A capitalization-weighted index resets its divisor so that its
value at the reference prices does not change.

The simulation loop and the offline series of a synthetic world
(``synthetic.indices.build_all_reconstituted_series``) both use this class, so
an index has one methodology wherever it is computed.

All state is plain data (numbers, strings, lists and dicts; dates as ordinals),
so :meth:`~.engine.IndexEngine.snapshot_state` can copy it with the indices.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Dict, List, Mapping, Optional, Sequence

from ...infrastructure.exact_sum import exact_sum

if TYPE_CHECKING:
    from .engine import IndexEngine


#: A review takes effect at the first session on or after the first day of
#: these months.
REVIEW_MONTHS = (1, 7)
#: Eligibility for the 20- and 25-name indices: quoted for at least a year,
#: with at least this fraction of shares quoted.
MIN_QUOTED_DAYS = 365
MIN_FREE_FLOAT = 0.20
#: Length of the reserve list kept after each review.
RESERVE_SIZE = 5
#: Ranking mix of the 10-name index.
MIX_WEIGHTS: Dict[str, float] = {
    "float_cap": 0.40, "turnover": 0.30, "volume": 0.20, "deals": 0.10,
}
#: Index key -> (size, ranking). "market_cap" ranks eligible names by full
#: market capitalization; "mix" ranks by :data:`MIX_WEIGHTS`.
RULES: Dict[str, tuple] = {
    "index20": (20, "market_cap"),
    "index25": (25, "market_cap"),
    "index10": (10, "mix"),
}
#: Corporate actions that change a security's capital and so require an index
#: adjustment. A special dividend is adjusted too (price minus the dividend);
#: an ordinary cash dividend is not: these are price indices, so the
#: ex-dividend fall shows in the index.
CAPITAL_CHANGES = ("STOCK_SPLIT", "BONUS_ISSUE", "RIGHTS_ISSUE")


def rank_by_market_cap(tickers: Sequence[str], caps: Mapping[str, float]) -> List[str]:
    """Tickers with a positive capitalization, largest first (ties by ticker)."""
    return sorted(
        (t for t in tickers if caps.get(t, 0.0) > 0.0), key=lambda t: (-caps[t], t)
    )


def rank_by_mix(
    tickers: Sequence[str],
    measures: Mapping[str, Optional[Mapping[str, float]]],
    weights: Mapping[str, float] = MIX_WEIGHTS,
) -> List[str]:
    """Tickers ranked by a weighted mix of activity measures, best first.

    Each measure enters as the name's share of the total over ``tickers``. A
    measure given as ``None`` has no data and is left out; the remaining
    weights keep their proportions. Ties fall back to the ticker.
    """
    present = {k: w for k, w in weights.items() if measures.get(k) is not None}
    weight_sum = exact_sum(present.values())
    totals = {
        k: exact_sum(max(measures[k].get(t, 0.0), 0.0) for t in tickers) for k in present
    }

    def score(t: str) -> float:
        if weight_sum <= 0.0:
            return 0.0
        return exact_sum(
            w * max(measures[k].get(t, 0.0), 0.0) / totals[k]
            for k, w in present.items()
            if totals[k] > 0.0
        ) / weight_sum

    return sorted(tickers, key=lambda t: (-score(t), t))


@dataclass
class IndexMaintenance:
    """Maintenance state and rules for one :class:`~.engine.IndexEngine`.

    Attributes:
        shares: Shares outstanding per security, updated by capital changes.
        free_floats: Fraction of shares quoted per security.
        listed_on: Listing date ordinal, for securities that list after the
            first session (absent = listed from the start).
        quoted_since: Listing date ordinal where known, for the one-year
            eligibility test (absent = quoted long enough).
        delisted_on: Delisting date ordinal (absent = never delisted).
        use_deals: Whether the session's deals are counted. The offline series
            has no trades, so its 10-name ranking leaves deals out.
        last_close: Closing prices of the last session, the reference prices
            for changes made before the next session.
        window: Activity since the last review: shares traded, turnover and
            deals per security.
        reserve: Per index, the best-ranked non-members at the last review.
        pending: Securities that have not listed yet.
        next_review: Ordinal of the date from which the next review is due.
        changes: One entry per membership change: date, index, removed,
            added, reason.
    """

    shares: Dict[str, float]
    free_floats: Dict[str, float]
    listed_on: Dict[str, int]
    quoted_since: Dict[str, int]
    delisted_on: Dict[str, int]
    next_review: int
    use_deals: bool = True
    last_close: Dict[str, float] = field(default_factory=dict)
    window: Dict[str, Dict[str, float]] = field(
        default_factory=lambda: {"volume": {}, "turnover": {}, "deals": {}}
    )
    reserve: Dict[str, List[str]] = field(default_factory=dict)
    pending: List[str] = field(default_factory=list)
    changes: List[dict] = field(default_factory=list)

    # ------------------------------------------------------------ factory
    @classmethod
    def for_securities(
        cls,
        securities: Sequence[object],
        start: date,
        *,
        use_deals: bool = True,
    ) -> "IndexMaintenance":
        """Maintenance for a universe whose first session is ``start``.

        Reads ``ticker``, ``outstanding_shares`` and the optional
        ``listing_date`` / ``delisting_date`` of each security. Free floats
        default to 1.0 because synthetic securities do not carry one.
        """
        listed_on, quoted_since, delisted_on = {}, {}, {}
        for s in securities:
            ld = getattr(s, "listing_date", None)
            dd = getattr(s, "delisting_date", None)
            if ld is not None:
                quoted_since[s.ticker] = ld.toordinal()
                if ld > start:
                    listed_on[s.ticker] = ld.toordinal()
            if dd is not None:
                delisted_on[s.ticker] = dd.toordinal()
        return cls(
            shares={s.ticker: float(s.outstanding_shares) for s in securities},
            free_floats={s.ticker: 1.0 for s in securities},
            listed_on=listed_on,
            quoted_since=quoted_since,
            delisted_on=delisted_on,
            next_review=_next_review_after(start),
            use_deals=use_deals,
            pending=sorted(listed_on),
        )

    # ------------------------------------------------------------- status
    def is_listed(self, ticker: str, d: date) -> bool:
        """Whether ``ticker`` is listed and not delisted on ``d``."""
        o = d.toordinal()
        if self.listed_on.get(ticker, o) > o:
            return False
        dl = self.delisted_on.get(ticker)
        return dl is None or o < dl

    def eligible(self, key: str, d: date, ref: Mapping[str, float]) -> List[str]:
        """Securities eligible for index ``key`` at a review on ``d``.

        Listed, with a positive reference price. The 20- and 25-name indices
        also require a year of quotation and the minimum free float.
        """
        out = []
        for t in sorted(self.shares):
            if not self.is_listed(t, d) or ref.get(t, 0.0) <= 0.0:
                continue
            if key in ("index20", "index25"):
                since = self.quoted_since.get(t)
                if since is not None and d.toordinal() - since < MIN_QUOTED_DAYS:
                    continue
                if self.free_floats.get(t, 1.0) < MIN_FREE_FLOAT:
                    continue
            out.append(t)
        return out

    # ------------------------------------------------------------- sessions
    def before_day(self, engine: "IndexEngine", d: date, actions: Sequence[object] = ()) -> None:
        """Changes made before the session on ``d`` opens.

        In order: capital changes going ex on ``d``, delisted members, and the
        review when one is due. The first session has no reference prices yet
        and changes nothing.
        """
        if not self.last_close:
            return
        ref = dict(self.last_close)

        for action in actions:
            ticker = action.ticker
            kind = action.action_type.name
            special = kind == "CASH_DIVIDEND" and getattr(action, "special", False)
            if ((kind not in CAPITAL_CHANGES and not special)
                    or ticker not in self.shares or not self.is_listed(ticker, d)
                    or ref.get(ticker, 0.0) <= 0.0):
                continue
            if special:
                # Price minus the dividend, shares unchanged.
                new_price = action.adjusted_reference_price(ref[ticker])
                shares = int(self.shares[ticker])
                engine.adjust_for_corporate_action(
                    ticker, ref[ticker], new_price, shares, shares)
                ref[ticker] = new_price
                continue
            # The action adjusts each index holding the security (the
            # geometric index's previous price, a weighted index's divisor
            # and shares); the all-share index holds every listed security,
            # so its share count is the new count.
            action.apply_to_indices(engine, ref[ticker], int(self.shares[ticker]))
            ref[ticker] = action.adjusted_reference_price(ref[ticker])
            self.shares[ticker] = float(
                engine.all_share.shares_outstanding.get(ticker, self.shares[ticker])
            )

        gone = {t for t in self.delisted_on if not self.is_listed(t, d)}
        if gone:
            for key in RULES:
                members = list(getattr(engine, key).constituents)
                removed = [t for t in members if t in gone]
                if not removed:
                    continue
                kept = [t for t in members if t not in gone]
                added = []
                for _ in removed:
                    rep = self._replacement(key, d, ref, kept + added)
                    if rep is not None:
                        added.append(rep)
                engine.set_constituents(key, kept + added, ref, self.shares, self.free_floats)
                self._log(d, key, removed, added, "delisting")
            asi = list(engine.all_share.shares_outstanding)
            removed = [t for t in asi if t in gone]
            if removed:
                engine.set_all_share([t for t in asi if t not in gone], ref, self.shares)
                self._log(d, "all_share", removed, [], "delisting")

        if d.toordinal() >= self.next_review:
            self._review(engine, d, ref)
            self.next_review = _next_review_after(d)

        self.last_close = ref

    def after_day(
        self,
        engine: "IndexEngine",
        d: date,
        close: Mapping[str, float],
        volumes: Mapping[str, float],
        deals: Optional[Mapping[str, int]] = None,
    ) -> None:
        """Bookkeeping after the session on ``d`` closes.

        Adds the session's shares traded, turnover and deals to the review
        window, and adds securities that listed on ``d`` to the all-share
        index at their first closing price, so they count from the next
        session.
        """
        vol, turn = self.window["volume"], self.window["turnover"]
        for t, v in volumes.items():
            p = close.get(t, 0.0)
            if v > 0 and p > 0.0 and self.is_listed(t, d):
                vol[t] = vol.get(t, 0.0) + float(v)
                turn[t] = turn.get(t, 0.0) + float(v) * p
        if self.use_deals and deals:
            cnt = self.window["deals"]
            for t, n in deals.items():
                cnt[t] = cnt.get(t, 0.0) + float(n)

        joining = [t for t in self.pending if self.is_listed(t, d) and close.get(t, 0.0) > 0.0]
        if joining:
            members = list(engine.all_share.shares_outstanding) + joining
            engine.set_all_share(members, close, self.shares)
            self.pending = [t for t in self.pending if t not in joining]
            self._log(d, "all_share", [], joining, "listing")

        for t, p in close.items():
            if p > 0.0:
                self.last_close[t] = float(p)

    # ------------------------------------------------------------- helpers
    def _ranked(self, key: str, d: date, ref: Mapping[str, float]) -> List[str]:
        elig = self.eligible(key, d, ref)
        if RULES[key][1] == "market_cap":
            return rank_by_market_cap(elig, {t: ref[t] * self.shares[t] for t in elig})
        measures = {
            "float_cap": {
                t: ref[t] * self.shares[t] * self.free_floats.get(t, 1.0) for t in elig
            },
            "turnover": self.window["turnover"],
            "volume": self.window["volume"],
            "deals": self.window["deals"] if self.use_deals else None,
        }
        return rank_by_mix(elig, measures)

    def _review(self, engine: "IndexEngine", d: date, ref: Mapping[str, float]) -> None:
        """Every index takes the top names of its ranking; the next ones
        become its reserve list."""
        for key, (size, _) in RULES.items():
            ranked = self._ranked(key, d, ref)
            new = ranked[:size]
            if new:
                old = list(getattr(engine, key).constituents)
                if set(new) != set(old):
                    engine.set_constituents(key, new, ref, self.shares, self.free_floats)
                    self._log(
                        d, key, [t for t in old if t not in new],
                        [t for t in new if t not in old], "review",
                    )
            members = set(getattr(engine, key).constituents)
            self.reserve[key] = [t for t in ranked if t not in members][:RESERVE_SIZE]
        self.window = {"volume": {}, "turnover": {}, "deals": {}}

    def _replacement(
        self, key: str, d: date, ref: Mapping[str, float], members: Sequence[str]
    ) -> Optional[str]:
        """The reserve-list name with the largest market capitalization at the
        reference prices; without one, the best-ranked eligible non-member."""
        taken = set(members)
        reserve = [
            t for t in self.reserve.get(key, [])
            if t not in taken and self.is_listed(t, d) and ref.get(t, 0.0) > 0.0
        ]
        if reserve:
            pick = max(reserve, key=lambda t: (ref[t] * self.shares[t], t))
            self.reserve[key] = [t for t in self.reserve[key] if t != pick]
            return pick
        for t in self._ranked(key, d, ref):
            if t not in taken:
                return t
        return None

    def _log(self, d: date, key: str, removed, added, reason: str) -> None:
        self.changes.append({
            "date": d.isoformat(), "index": key,
            "removed": list(removed), "added": list(added), "reason": reason,
        })


def _next_review_after(d: date) -> int:
    """Ordinal of the first review month start strictly after ``d``."""
    year = d.year
    while True:
        for month in REVIEW_MONTHS:
            candidate = date(year, month, 1)
            if candidate > d:
                return candidate.toordinal()
        year += 1
