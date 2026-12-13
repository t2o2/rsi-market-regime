"""Point-in-time total-return inputs for the US equity sleeves.

`docs/specs/v1-scope-and-regime-taxonomy.md` §1.2 names the 15 sleeves and the SPY
benchmark; `docs/specs/raw-feed-catalogue.md` §A.1 gives their verified first prints and
the ingestion requirements. This module holds the registry, the vendor-action
reconciliation, the point-in-time reader and the ingestion job.

Nothing here produces a forecast. The sleeve estimates in §3 belong to MARK-4 and MARK-5;
this module only guarantees that their inputs exist, are dated and are point-in-time.

The two facts the numbers rest on:

* an ETF's raw close and its adjusted close are stored side by side, always with the
  source, the retrieval instant and the download identity they came from;
* the adjusted close must already reflect every corporate action exactly once. Yahoo
  encodes XLF's September 2016 in-kind distribution of XLRE shares as a `1231:1000`
  split, so the distribution scales the pre-ex-date closes and is *not* also deducted as
  a dividend. `reconcile_adjustments` proves both, and a mismatch fails the sleeve
  loudly instead of publishing a total return that is off by the distribution.
"""

from __future__ import annotations

import json
from bisect import bisect_left
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from decimal import Decimal
from enum import StrEnum
from functools import cache
from hashlib import sha256
from typing import Collection, Iterable, Mapping, Sequence

from .calendars import business_days_between, sessions
from .library import cutoff_at, held_versions
from .markets import BACKFILL_START, validated_prices
from .sources import (
    NEW_YORK, DataError, Reading, Series, SleeveDownload, SleeveEvent, YahooSleeve,
)
from .storage import (
    ActionKind, ActionStore, CsvStore, Observation, SnapshotStore, StoredAction,
    StoredSnapshot, latest_observations, unchanged,
)

# The catalogue's limit for a daily feed, in business days. On a session date the reader
# is stricter than this: the latest print must be that session's close, because §A.1
# forbids forward filling an ETF close. The business-day limit still covers a run dated on
# a non-session, when the previous session's close is the freshest possible one.
STALENESS_DAYS = 3
# The NYSE close; the sleeve's session value is final after it and well before the 19:00
# publication cutoff, so an ETF close on t is available to the run on t.
SLEEVE_CLOSE = time(16)
# The vendor factor and the stored adjustment factor must agree to this share of one
# another before a corporate action counts as applied exactly once. Real 2000-2020 XLF
# dividends agree to 8e-7, so 0.1% catches an action applied zero or twice while tolerating
# vendor rounding.
ACTION_TOLERANCE = Decimal("0.001")
# The vendor's split factor against the issuer's own distribution. XLF's 1231:1000 split
# and 0.139146 XLRE shares per XLF share reconciles to 0.04% at the pre-ex-date reference
# close; the 1% allowance covers the trust valuing the distribution a session later, while
# the 18.8% factor itself leaves no room to confuse a settled action with a missing one.
DISTRIBUTION_TOLERANCE = Decimal("0.01")
# The versioned universe manifest. The verification date is the MARK-11 download in
# Catalogue §A.1; the identity hash below moves whenever a ticker, date or rule changes.
MANIFEST_VERSION = "sleeves-v1"
MANIFEST_DATE = date(2026, 12, 12)


class SleeveGroup(StrEnum):
    """§3's `sleeve_group`, plus the benchmark, which is never published as a sleeve."""

    SECTOR = "SECTOR"
    STYLE = "STYLE"
    SIZE = "SIZE"
    EQUAL_WEIGHT = "EQUAL_WEIGHT"
    BENCHMARK = "BENCHMARK"


class SleeveStatus(StrEnum):
    """§3's `estimate_status`, as far as the inputs can decide it."""

    AVAILABLE = "AVAILABLE"
    PRE_INCEPTION = "PRE_INCEPTION"
    INACTIVE = "INACTIVE"
    INPUT_UNAVAILABLE = "INPUT_UNAVAILABLE"


@dataclass(frozen=True)
class Sleeve:
    """One ETF and the rules Catalogue §A.1 attaches to it."""

    series: Series
    adjusted: Series
    name: str
    group: SleeveGroup
    first_print: date
    cessation: date | None = None
    calendar: str = "NYSE"
    close_at: time = SLEEVE_CLOSE
    staleness_days: int = STALENESS_DAYS
    note: str = ""

    @property
    def ticker(self) -> str:
        return self.series.value

    @property
    def eligibility(self) -> date:
        """Later of 2000-01-01 and the verified first print (§1.2, §A.1)."""
        return max(BACKFILL_START, self.first_print)

    def eligible_on(self, day: date) -> bool:
        return day >= self.eligibility

    def trades_on(self, day: date) -> bool:
        """Whether `day` is a session of this sleeve's calendar."""
        return bool(sessions(self.calendar, day, day))

    def active_on(self, day: date) -> bool:
        """Eligible, and not past a documented cessation. Realised history is never cut."""
        return self.eligible_on(day) and (self.cessation is None or day <= self.cessation)

    def status_on(self, day: date) -> SleeveStatus:
        if not self.eligible_on(day):
            return SleeveStatus.PRE_INCEPTION
        if self.cessation is not None and day > self.cessation:
            return SleeveStatus.INACTIVE
        return SleeveStatus.AVAILABLE

    def released_at(self, day: date) -> datetime:
        """When the session's closes were final in New York, so a 19:00 run can use them."""
        return datetime.combine(day, self.close_at, tzinfo=NEW_YORK).astimezone(UTC)


def _sleeve(
    series: Series, adjusted: Series, name: str, group: SleeveGroup, first_print: date,
    *, note: str = "", cessation: date | None = None,
) -> Sleeve:
    return Sleeve(series, adjusted, name, group, first_print, cessation=cessation, note=note)


@cache
def sleeve_universe() -> tuple[Sleeve, ...]:
    """The 15 sleeves of §1.2, in the catalogue's order, with its verified first prints."""
    december_1998 = date(1998, 12, 22)
    return (
        # The nine original Select Sector SPDRs, all first printed on the same session.
        _sleeve(Series.XLB, Series.XLB_ADJ, "Materials", SleeveGroup.SECTOR, december_1998),
        _sleeve(Series.XLE, Series.XLE_ADJ, "Energy", SleeveGroup.SECTOR, december_1998),
        _sleeve(Series.XLF, Series.XLF_ADJ, "Financials", SleeveGroup.SECTOR, december_1998,
                note="distributed XLRE shares in kind on 2016-09-19"),
        _sleeve(Series.XLI, Series.XLI_ADJ, "Industrials", SleeveGroup.SECTOR, december_1998),
        _sleeve(Series.XLK, Series.XLK_ADJ, "Technology", SleeveGroup.SECTOR, december_1998),
        _sleeve(Series.XLP, Series.XLP_ADJ, "Consumer staples", SleeveGroup.SECTOR,
                december_1998),
        _sleeve(Series.XLU, Series.XLU_ADJ, "Utilities", SleeveGroup.SECTOR, december_1998),
        _sleeve(Series.XLV, Series.XLV_ADJ, "Health care", SleeveGroup.SECTOR,
                december_1998),
        _sleeve(Series.XLY, Series.XLY_ADJ, "Consumer discretionary", SleeveGroup.SECTOR,
                december_1998),
        # Real estate left the Financials sector in September 2016 and launched in 2015.
        _sleeve(Series.XLRE, Series.XLRE_ADJ, "Real estate", SleeveGroup.SECTOR,
                date(2015, 10, 8), note="launched 2015-10-08, so it is eligible from then"),
        _sleeve(Series.XLC, Series.XLC_ADJ, "Communication services", SleeveGroup.SECTOR,
                date(2018, 6, 19), note="launched 2018-06-19, so it is eligible from then"),
        # Style and size: a matched Russell 1000 pair, then small caps with distributions.
        _sleeve(Series.IWD, Series.IWD_ADJ, "Russell 1000 Value", SleeveGroup.STYLE,
                date(2000, 5, 26)),
        _sleeve(Series.IWF, Series.IWF_ADJ, "Russell 1000 Growth", SleeveGroup.STYLE,
                date(2000, 5, 26)),
        _sleeve(Series.IWM, Series.IWM_ADJ, "Russell 2000 small cap", SleeveGroup.SIZE,
                date(2000, 5, 26),
                note="the ETF, not ^RUT, because it reflects fund distributions"),
        _sleeve(Series.RSP, Series.RSP_ADJ, "S&P 500 equal weight", SleeveGroup.EQUAL_WEIGHT,
                date(2003, 5, 1)),
    )


@cache
def benchmark_sleeve() -> Sleeve:
    """SPY, the total-return leg of the `US_EQ` benchmark for sleeve excess returns."""
    return _sleeve(
        Series.SPY, Series.SPY_ADJ, "S&P 500 total-return proxy", SleeveGroup.BENCHMARK,
        date(1993, 1, 29),
        note="a benchmark feed, not a sleeve: the `US_EQ` label still comes from ^GSPC",
    )


def sleeve_registry() -> tuple[Sleeve, ...]:
    """The sleeves and the benchmark; the ingestion job's default universe."""
    return sleeve_universe() + (benchmark_sleeve(),)


def manifest_id(entries: Collection[Sleeve] | None = None) -> str:
    """Identity of the dated universe manifest a stored sleeve row belongs to."""
    universe = tuple(entries) if entries is not None else sleeve_registry()
    payload = json.dumps({
        "version": MANIFEST_VERSION,
        "verified": MANIFEST_DATE.isoformat(),
        "entries": [
            [entry.ticker, entry.adjusted.value, entry.name, entry.group.value,
             entry.first_print.isoformat(),
             "" if entry.cessation is None else entry.cessation.isoformat(),
             entry.calendar, entry.close_at.isoformat(), entry.staleness_days]
            for entry in universe
        ],
    }, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def expected_sleeve_dates(entry: Sleeve, start: date, as_of: date) -> list[date]:
    """Sessions a sleeve is expected to print on, from its own eligibility to `as_of`.

    A late launch therefore keeps its real first session instead of shortening the window
    the core markets use, and a documented cessation ends the expectation at its last
    session while leaving the realised history in place.
    """
    first = max(start, entry.eligibility)
    end = as_of if entry.cessation is None else min(as_of, entry.cessation)
    if first > end:
        return []
    return sessions(entry.calendar, first, end)


# --- Corporate actions --------------------------------------------------------------
#
# Yahoo restates actions, so a vendor event is evidence of an adjustment, not of what the
# issuer did. The issuer's own distributions are recorded here, dated, and reconciled
# against the vendor's factor. Every event is then checked against the stored closes by
# the factor it must produce in the close/adjusted-close ratio: a cash dividend lowers that
# ratio by (1 - amount/previous close), and a split leaves it unchanged because it scales
# both series. That is what makes "applied exactly once" checkable.


@dataclass(frozen=True)
class IssuerDistribution:
    """A distribution the issuer made in kind, checked against the vendor's encoding.

    `shares_per_unit` of `reference` were distributed for each sleeve share. The value is
    taken at the reference's close on the last session before the ex-date: the same
    point-in-time basis as the sleeve's own close, and never a later quote.
    """

    series: Series
    ex_date: date
    declared_on: date
    shares_per_unit: Decimal
    reference: Series
    source: str
    record_date: date | None = None
    pay_date: date | None = None


@cache
def issuer_distributions() -> tuple[IssuerDistribution, ...]:
    """Documented in-kind distributions. Every date here precedes the sealed window."""
    return (
        IssuerDistribution(
            Series.XLF,
            date(2016, 9, 19),
            date(2016, 9, 16),
            Decimal("0.139146"),
            Series.XLRE,
            "Select Sector SPDR Trust N-CSR for the year ended 2016-09-30: XLF declared the "
            "special dividend on 2016-09-16 and, for each XLF share, an eligible shareholder "
            "received 0.139146 shares of XLRE; record date 2016-09-21, paid 2016-09-22",
            record_date=date(2016, 9, 21),
            pay_date=date(2016, 9, 22),
        ),
    )


def distributions_for(entry: Sleeve) -> tuple[IssuerDistribution, ...]:
    return tuple(row for row in issuer_distributions() if row.series is entry.series)


def _previous_session(days: Sequence[date], day: date) -> date | None:
    index = bisect_left(days, day)
    return days[index - 1] if index else None


def reconcile_adjustments(
    entry: Sleeve,
    closes: Mapping[date, Decimal],
    adjusted: Mapping[date, Decimal],
    actions: Iterable[SleeveEvent | StoredAction],
    *,
    references: Mapping[Series, Mapping[date, Decimal]] | None = None,
    distributions: Sequence[IssuerDistribution] | None = None,
    tolerance: Decimal = ACTION_TOLERANCE,
    distribution_tolerance: Decimal = DISTRIBUTION_TOLERANCE,
) -> tuple[str, ...]:
    """Failures of the "every action is applied exactly once" rule, as readable lines."""
    days = sorted(set(closes) & set(adjusted))
    if len(days) < 2:
        return ()
    failures: list[str] = []
    by_day: dict[date, list[SleeveEvent | StoredAction]] = {}
    for action in actions:
        by_day.setdefault(action.effective, []).append(action)

    first = min(closes) if closes else None
    last = max(closes) if closes else None
    for day in sorted(by_day):
        if day not in closes or day not in adjusted:
            # An action inside the fetched window that does not fall on a stored session
            # cannot be reconciled, and an unresolved action fails the sleeve (§A.1).
            # One dated outside the window is not this window's to check.
            if first is not None and first <= day <= last:
                kinds = "/".join(sorted({str(row.kind) for row in by_day[day]}))
                failures.append(
                    f"{entry.ticker} {day}: the {kinds} action is dated a day that is not "
                    "a stored session in the close and adjusted-close series, so it cannot "
                    "be reconciled; an unresolved action fails the sleeve"
                )
            continue
        previous = _previous_session(days, day)
        if previous is None:
            continue
        price = closes[previous]
        dividends = [row for row in by_day[day] if row.kind == ActionKind.DIVIDEND]
        splits = [row for row in by_day[day] if row.kind == ActionKind.SPLIT]
        expected = Decimal(1)
        bad_dividend = False
        for row in dividends:
            if row.amount is None or row.amount <= 0 or row.amount >= price:
                failures.append(
                    f"{entry.ticker} {day}: the cash dividend {row.amount} cannot be "
                    f"applied against the previous close {price}"
                )
                bad_dividend = True
                break
            expected *= (price - row.amount) / price
        if bad_dividend:
            continue
        observed = (closes[day] / adjusted[day]) / (closes[previous] / adjusted[previous])
        if dividends and abs(observed / expected - 1) > tolerance:
            applications = (
                observed.ln() / expected.ln() if expected != 1 else Decimal(0)
            )
            if abs(applications) < Decimal("0.005"):
                applications = Decimal(0)
            failures.append(
                f"{entry.ticker} {day}: the cash dividend is applied {applications:.2f} "
                f"times in the adjusted close (close/adjusted factor {observed:.6f}, "
                f"expected {expected:.6f}); it must be applied exactly once"
            )
        elif splits and abs(observed / expected - 1) > tolerance:
            row = splits[0]
            failures.append(
                f"{entry.ticker} {day}: the vendor split {row.numerator}:{row.denominator} "
                f"must scale the close and the adjusted close equally, but the "
                f"close/adjusted factor moves by {observed / expected:.6f} instead of 1.0"
            )

    for distribution in (distributions if distributions is not None else distributions_for(entry)):
        if distribution.series is not entry.series or distribution.ex_date not in closes:
            continue
        previous = _previous_session(days, distribution.ex_date)
        if previous is None:
            continue
        splits_at_ex = [
            row for row in by_day.get(distribution.ex_date, [])
            if row.kind == ActionKind.SPLIT
        ]
        if not splits_at_ex:
            failures.append(
                f"{entry.ticker} {distribution.ex_date}: the issuer's distribution of "
                f"{distribution.shares_per_unit} {distribution.reference} per share has no "
                "vendor action on the ex-date, so it is not applied"
            )
            continue
        split = splits_at_ex[0]
        if (
            split.numerator is None or split.denominator is None
            or split.numerator <= 0 or split.denominator <= 0
        ):
            failures.append(
                f"{entry.ticker} {distribution.ex_date}: the vendor action on the ex-date "
                f"has no usable split ratio ({split.numerator}:{split.denominator}), so the "
                "issuer's distribution cannot be reconciled; an unresolved action fails "
                "the sleeve"
            )
            continue
        factor = split.denominator / split.numerator
        # Undo the vendor's split scaling to recover the as-traded close the issuer's
        # distribution was measured against.
        price = closes[previous] / factor
        values = (references or {}).get(distribution.reference, {})
        earlier = [day for day in values if day < distribution.ex_date]
        if not earlier:
            failures.append(
                f"{entry.ticker} {distribution.ex_date}: cannot reconcile the distribution: "
                f"no {distribution.reference} close before the ex-date"
            )
            continue
        value = distribution.shares_per_unit * values[max(earlier)]
        if value <= 0 or value >= price:
            failures.append(
                f"{entry.ticker} {distribution.ex_date}: the distribution is worth {value}, "
                f"which cannot be taken from an as-traded close of {price}"
            )
            continue
        economic = (price - value) / price
        if abs(economic / factor - 1) > distribution_tolerance:
            failures.append(
                f"{entry.ticker} {distribution.ex_date}: the vendor's "
                f"{split.numerator}:{split.denominator} factor {factor:.6f} does not "
                f"reconcile with {distribution.shares_per_unit} "
                f"{distribution.reference} per share, worth {value:.4f} against an "
                f"as-traded close of {price:.4f} (economic factor {economic:.6f})"
            )
    return tuple(failures)


def total_return(closes: Mapping[date, Decimal], start: date, end: date) -> Decimal:
    """Simple total return between two closes on the adjusted-close basis, or fail.

    The sleeves' 21-session excess return in §3 is `A[s+22]/A[s+1] - 1`; this helper keeps
    that arithmetic in one place so a missing endpoint is a data error, never a skip.
    """
    missing = [day for day in (start, end) if day not in closes]
    if missing:
        raise DataError(
            "no adjusted close for " + ", ".join(str(day) for day in missing)
        )
    return closes[end] / closes[start] - 1


# --- Point-in-time reader -----------------------------------------------------------


def staleness_days(entry: Sleeve, observation_day: date, run_date: date) -> int:
    return business_days_between(observation_day, run_date)


def held_actions(
    actions: Iterable[StoredAction], run_date: date, *, known_at: datetime | None = None,
) -> tuple[tuple[StoredAction, ...], tuple[tuple[StoredAction, str], ...]]:
    """The actions a run on `run_date` knew, and those it could not prove it knew.

    A live run passes the instant it retrieved its data, so `known_at` decides. A replay
    takes the first version the store saw: an action first downloaded after the run's
    cutoff is reported as pending instead of being applied to that run's history, which is
    what keeps a corporate action published after a simulated run date out of it.
    """
    cutoff = cutoff_at(run_date)
    versions: dict[tuple[Series, date, ActionKind], list[StoredAction]] = {}
    for row in actions:
        if row.effective > run_date:
            continue
        versions.setdefault((row.series, row.effective, row.kind), []).append(row)
    visible: list[StoredAction] = []
    pending: list[tuple[StoredAction, str]] = []
    for rows in versions.values():
        if known_at is not None:
            eligible = [row for row in rows if row.retrieved_at <= known_at]
            if not eligible:
                latest = max(rows, key=lambda row: row.retrieved_at)
                pending.append((latest, "retrieved after this run"))
                continue
            visible.append(max(eligible, key=lambda row: row.retrieved_at))
        else:
            first = min(rows, key=lambda row: row.retrieved_at)
            if first.retrieved_at >= cutoff:
                pending.append((
                    first,
                    f"first retrieved {first.retrieved_at:%Y-%m-%d %H:%M} UTC, after the "
                    "run cutoff",
                ))
            else:
                visible.append(first)
    visible.sort(key=lambda row: (row.effective, row.series, row.kind))
    pending.sort(key=lambda item: (item[0].effective, item[0].series))
    return tuple(visible), tuple(pending)


@dataclass(frozen=True)
class SleeveState:
    sleeve: Sleeve
    status: SleeveStatus
    reason: str | None = None
    close: Observation | None = None
    adjusted: Observation | None = None
    actions: tuple[StoredAction, ...] = ()
    # The download identity behind the prices, for §3's `input_snapshot_id`.
    input_snapshot: str | None = None


@dataclass(frozen=True)
class SleeveSnapshot:
    run_date: date
    states: tuple[SleeveState, ...]
    withheld: Mapping[Series, str]
    reconstructed: frozenset[Series]
    manifest: str
    pending_actions: tuple[tuple[StoredAction, str], ...] = ()
    benchmark: SleeveState | None = None

    @property
    def estimates_withheld(self) -> bool:
        """§3: a SPY failure makes every sleeve estimate unavailable, prices included."""
        return self.benchmark is not None and self.benchmark.status is not SleeveStatus.AVAILABLE

    @property
    def benchmark_reason(self) -> str | None:
        return None if self.benchmark is None else self.benchmark.reason

    def state(self, series: Series) -> SleeveState | None:
        return next((state for state in self.states if state.sleeve.series is series), None)


def _released(
    entry: Sleeve,
    held: Mapping[date, Observation],
    run_date: date,
    cutoff: datetime,
    reconstructed: set[Series],
    series: Series,
    *,
    replay: bool,
) -> tuple[Observation | None, str | None]:
    candidates = []
    for day, observation in held.items():
        released = entry.released_at(day)
        if released < cutoff:
            candidates.append((released, day, observation))
    if not candidates:
        return None, f"nothing released before {cutoff:%Y-%m-%d %H:%M} New York"
    _, day, observation = max(candidates, key=lambda item: (item[0], item[1]))
    # Catalogue §A.1: an unavailable same-day close fails the dependent live output, and
    # forward-filling an ETF close is a data error. On a session date the only acceptable
    # print is that session's own close; an older print is withheld, never carried forward.
    if entry.trades_on(run_date) and day != run_date:
        return None, (
            f"no close for {run_date}: the latest released print is {day}, an earlier "
            "session; a same-day close is required and is never forward filled"
        )
    age = staleness_days(entry, day, run_date)
    if age > entry.staleness_days:
        return None, f"stale: {day} is {age} business days old (limit {entry.staleness_days})"
    if replay and observation.retrieved_at >= cutoff:
        # A backfilled store cannot prove what was on screen at the run; say so instead of
        # presenting the print as a replay vintage. A live run passes its own retrieval
        # instant and its own prints are exactly what it captured.
        reconstructed.add(series)
    return observation, None


def held_snapshots(
    snapshots: Iterable[StoredSnapshot], run_date: date, *,
    known_at: datetime | None = None,
) -> dict[Series, str]:
    """The download identity behind each sleeve's prices, as the run knew it.

    Identities are written only when a run publishes a new price row, so they are the
    change points of the stored series rather than a log of every request. The latest one
    before the run is what produced the values the run sees; a store first filled after
    the cutoff falls back to its earliest identity and its prints are flagged
    `reconstructed`, the same way the prices are.
    """
    cutoff = known_at if known_at is not None else cutoff_at(run_date)
    versions: dict[Series, list[StoredSnapshot]] = {}
    for row in snapshots:
        versions.setdefault(row.series, []).append(row)
    held: dict[Series, str] = {}
    for series, rows in versions.items():
        proven = [row for row in rows if row.retrieved_at <= cutoff]
        chosen = (
            max(proven, key=lambda row: row.retrieved_at)
            if proven else min(rows, key=lambda row: row.retrieved_at)
        )
        held[series] = chosen.snapshot
    return held


def sleeve_snapshot(
    observations: Iterable[Observation],
    actions: Iterable[StoredAction],
    run_date: date,
    *,
    known_at: datetime | None = None,
    entries: Collection[Sleeve] | None = None,
    failures: Mapping[Series, str] | None = None,
    snapshots: Iterable[StoredSnapshot] = (),
) -> SleeveSnapshot:
    """What a 19:00 New York run on `run_date` knew about each sleeve.

    A sleeve before its first eligible session is `PRE_INCEPTION` and one after a
    documented cessation is `INACTIVE`; neither is a failure. A missing, stale or failed
    close is `INPUT_UNAVAILABLE` for that sleeve only, named by feed. The benchmark is
    checked the same way, and its failure sets `estimates_withheld` for the whole sleeve
    table without touching any other feed.
    """
    registry = tuple(entries) if entries is not None else sleeve_registry()
    held = held_versions(observations, run_date, known_at=known_at)
    visible, pending = held_actions(actions, run_date, known_at=known_at)
    identities = held_snapshots(snapshots, run_date, known_at=known_at)
    cutoff = cutoff_at(run_date)
    failures = failures or {}
    reconstructed: set[Series] = set()
    states: list[SleeveState] = []
    withheld: dict[Series, str] = {}
    for entry in registry:
        entry_actions = tuple(row for row in visible if row.series is entry.series)
        lifecycle = entry.status_on(run_date)
        if lifecycle is not SleeveStatus.AVAILABLE:
            reason = (
                f"first eligible {entry.eligibility}"
                if lifecycle is SleeveStatus.PRE_INCEPTION
                else f"trading stopped {entry.cessation}"
            )
            states.append(SleeveState(entry, lifecycle, reason, actions=entry_actions))
            continue
        values: dict[Series, Observation | None] = {}
        reason = None
        for series in (entry.series, entry.adjusted):
            if series in failures:
                reason = f"failed this run: {failures[series]}"
                break
            value, problem = _released(
                entry, held.get(series, {}), run_date, cutoff, reconstructed, series,
                replay=known_at is None,
            )
            if problem is not None:
                reason = f"{series}: {problem}"
                break
            values[series] = value
        if reason is not None:
            withheld[entry.series] = reason
            states.append(SleeveState(
                entry, SleeveStatus.INPUT_UNAVAILABLE, reason, actions=entry_actions,
            ))
            continue
        states.append(SleeveState(
            entry, SleeveStatus.AVAILABLE, None,
            close=values[entry.series], adjusted=values[entry.adjusted],
            actions=entry_actions, input_snapshot=identities.get(entry.series),
        ))
    benchmark = next(
        (state for state in states if state.sleeve.series is Series.SPY), None,
    )
    return SleeveSnapshot(
        run_date, tuple(states), withheld, frozenset(reconstructed),
        manifest_id(registry), pending, benchmark,
    )


# --- Ingestion ----------------------------------------------------------------------


@dataclass
class SleeveResult:
    count: int = 0
    actions: int = 0
    failures: dict[Series, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    retrieved_at: datetime | None = None
    # The download identities this run added, one per sleeve whose prices changed.
    snapshots: dict[Series, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Batch:
    entry: Sleeve
    days: list[date]
    download: SleeveDownload
    closes: dict[date, Reading]
    adjusted: dict[date, Reading]


def _action_changes(
    batch: _Batch, stored: Sequence[StoredAction], retrieved_at: datetime,
) -> list[StoredAction]:
    """New action versions for one sleeve, rejecting a silently withdrawn action."""
    latest: dict[tuple[date, ActionKind], StoredAction] = {}
    for row in stored:
        if row.series is not batch.entry.series:
            continue
        key = (row.effective, row.kind)
        if key not in latest or row.retrieved_at > latest[key].retrieved_at:
            latest[key] = row
    downloaded = {
        (event.effective, ActionKind(event.kind)): event for event in batch.download.events
    }
    withdrawn = [
        key for key, row in latest.items()
        if batch.days[0] <= row.effective <= batch.days[-1] and key not in downloaded
    ]
    if withdrawn:
        listed = ", ".join(f"{day} {kind.value}" for day, kind in sorted(withdrawn))
        raise DataError(f"previously stored corporate action withdrawn: {listed}")
    new = []
    for key, event in sorted(downloaded.items()):
        row = StoredAction(
            batch.entry.series, event.effective, ActionKind(event.kind), event.amount,
            event.numerator, event.denominator, f"yahoo:{batch.entry.ticker}",
            batch.download.snapshot, retrieved_at,
        )
        current = latest.get(key)
        if current is not None and current.content() == row.content():
            continue
        new.append(row)
    return new


def ingest_sleeves(
    store: CsvStore,
    action_store: ActionStore,
    entries: Collection[Sleeve] | None = None,
    start: date = BACKFILL_START,
    as_of: date | None = None,
    *,
    update: bool = False,
    sources: Mapping[Series, object] | None = None,
    snapshot_store: SnapshotStore | None = None,
) -> SleeveResult:
    """Validate, reconcile and publish the sleeve closes and their corporate actions.

    Each sleeve is fetched in one request, so its two closes and the actions that explain
    them share a snapshot. A failing sleeve is named and keeps its previous rows; the
    healthy sleeves still publish, and the five core markets are a separate job that this
    one never touches.
    """
    if as_of is None:
        raise DataError("as_of is required")
    if start > as_of:
        raise DataError("start is after the last completed session")
    if as_of > datetime.now(UTC).date():
        raise DataError("as-of date is in the future")
    registry = tuple(entries) if entries is not None else sleeve_registry()
    resolved = (
        {entry.series: YahooSleeve(entry.ticker) for entry in registry}
        if sources is None else dict(sources)
    )
    missing = [entry.ticker for entry in registry if entry.series not in resolved]
    if missing:
        raise DataError("no sleeve source for " + ", ".join(missing))
    snapshot_store = snapshot_store or SnapshotStore(store.path.parent)
    result = SleeveResult()
    with store.writer_lock():
        observations = store.read()
        if update and not observations:
            raise DataError("run backfill before update")
        stored_actions = action_store.read()
        stored_snapshots = snapshot_store.read()
        latest = latest_observations(observations, date.max)
        jobs = []
        for entry in registry:
            days = expected_sleeve_dates(entry, start, as_of)
            if days:
                jobs.append((entry, days, resolved[entry.series]))
        if not jobs:
            raise DataError("requested window contains no sleeve sessions")
        batches: list[_Batch] = []
        with ThreadPoolExecutor(max_workers=8) as pool:
            futures = {
                entry.series: pool.submit(source.fetch, days[0], days[-1])
                for entry, days, source in jobs
            }
            for entry, days, _ in jobs:
                try:
                    download = futures[entry.series].result()
                    closes = validated_prices(
                        entry.ticker, days, download.close,
                        staleness_bdays=entry.staleness_days,
                    )
                    adjusted = validated_prices(
                        entry.adjusted.value, days, download.adjusted,
                        staleness_bdays=entry.staleness_days,
                    )
                except DataError as exc:
                    result.failures[entry.series] = f"{entry.ticker}: {exc}"
                    continue
                batches.append(_Batch(entry, days, download, closes, adjusted))
        # Reconcile against the store this run would leave behind, so a reference close
        # from the same download (XLRE for XLF's distribution) is visible.
        priced: dict[Series, dict[date, Decimal]] = {
            series: {day: row.value for day, row in rows.items()}
            for series, rows in latest.items()
        }
        for batch in batches:
            for series, readings in (
                (batch.entry.series, batch.closes), (batch.entry.adjusted, batch.adjusted),
            ):
                priced.setdefault(series, {}).update(
                    {day: reading.value for day, reading in readings.items()}
                )
        healthy: list[_Batch] = []
        for batch in batches:
            try:
                failures = reconcile_adjustments(
                    batch.entry, priced[batch.entry.series], priced[batch.entry.adjusted],
                    batch.download.events, references=priced,
                )
                if failures:
                    raise DataError("; ".join(failures))
            except DataError as exc:
                result.failures[batch.entry.series] = f"{batch.entry.ticker}: {exc}"
                continue
            healthy.append(batch)
        retrieved_at = datetime.now(UTC)
        result.retrieved_at = retrieved_at
        new_actions: list[StoredAction] = []
        for batch in healthy:
            try:
                new_actions.extend(_action_changes(batch, stored_actions, retrieved_at))
            except DataError as exc:
                result.failures[batch.entry.series] = f"{batch.entry.ticker}: {exc}"
        new_rows: list[Observation] = []
        published = [batch for batch in healthy if batch.entry.series not in result.failures]
        for batch in published:
            for series, readings in (
                (batch.entry.series, batch.closes), (batch.entry.adjusted, batch.adjusted),
            ):
                for day, reading in sorted(readings.items()):
                    previous = latest[series].get(day)
                    if previous and unchanged(previous, reading):
                        continue
                    if previous and previous.retrieved_at >= retrieved_at:
                        raise DataError(f"{series} {day}: retrieval time moved backward")
                    row = Observation(series, day, reading.value, reading.source, retrieved_at)
                    new_rows.append(row)
                    latest[series][day] = row
        kept_actions = [
            row for row in new_actions if row.series not in result.failures
        ]
        latest_snapshot: dict[Series, StoredSnapshot] = {}
        for row in stored_snapshots:
            current = latest_snapshot.get(row.series)
            if current is None or row.retrieved_at > current.retrieved_at:
                latest_snapshot[row.series] = row
        published_series = {row.series for row in new_rows}
        new_snapshots = []
        for batch in published:
            # A run that repeats a payload publishes no price row, so it adds no identity:
            # the stored values keep their original download as provenance.
            if not published_series & {batch.entry.series, batch.entry.adjusted}:
                continue
            current = latest_snapshot.get(batch.entry.series)
            if current is not None and current.snapshot == batch.download.snapshot:
                continue
            new_snapshots.append(StoredSnapshot(
                batch.entry.series, batch.download.snapshot, retrieved_at,
            ))
        if kept_actions:
            action_store.replace(stored_actions + kept_actions)
        if new_snapshots:
            snapshot_store.replace(stored_snapshots + new_snapshots)
        if new_rows:
            store.replace(observations + new_rows)
        result.count = len(new_rows)
        result.actions = len(kept_actions)
        result.snapshots = {row.series: row.snapshot for row in new_snapshots}
        result.notes.append(f"{len(published)} sleeve(s) validated against their actions")
    return result


# --- Report -------------------------------------------------------------------------


@dataclass(frozen=True)
class SleeveSummary:
    series: Series
    group: str
    name: str
    rows: int
    first: date | None
    last: date | None
    age: int | None
    status: str
    reason: str | None


def summarise_sleeves(
    snapshot: SleeveSnapshot, observations: Iterable[Observation],
) -> list[SleeveSummary]:
    """Row counts and the reader's status, for the ingestion report."""
    latest = latest_observations(list(observations), snapshot.run_date)
    summaries = []
    for state in snapshot.states:
        stored = sorted(latest.get(state.sleeve.series, {}))
        last = stored[-1] if stored else None
        summaries.append(SleeveSummary(
            series=state.sleeve.series,
            group=state.sleeve.group.value,
            name=state.sleeve.name,
            rows=len(stored),
            first=stored[0] if stored else None,
            last=last,
            age=staleness_days(state.sleeve, last, snapshot.run_date) if last else None,
            status=state.status.value,
            reason=state.reason,
        ))
    return summaries
