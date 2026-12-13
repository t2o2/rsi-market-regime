from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal

from .library import consistency_checks, coverage_checks, library_feeds
from .markets import Market, check_reference, expected_dates, reference_dates, validated_prices
from .returns import treasury_returns
from .sources import DataError, Reading, Series
from .storage import CsvStore, Observation, latest_observations


@dataclass
class Result:
    count: int = 0
    failures: dict[Series, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    # The instant this run's rows were stamped with, so its reader sees its own prints.
    retrieved_at: datetime | None = None


def _bond_index(prices, returns):
    days = sorted(prices)
    value = Decimal(1)
    index = {days[0]: Reading(value, "fred:DGS10:par-bond")}
    for day in days[1:]:
        value *= 1 + returns[day].value
        index[day] = Reading(value, returns[day].source)
    return index


def _unchanged(previous: Observation, reading: Reading) -> bool:
    if previous.source != reading.source:
        return False
    if reading.source == "yahoo:adjusted":
        # Yahoo recomputes ETF adjusted histories with small floating-point
        # differences between requests. Retain material corrections.
        return abs(previous.value - reading.value) <= reading.value * Decimal("0.000005")
    return previous.value == reading.value


def _primary_data(market, days, raw, result, previous):
    prices = validated_prices(
        str(market.series), days, raw, sparse=market.sparse,
        max_no_prints=market.max_no_prints, tolerate_no_prints=market.tolerate_no_prints,
        staleness_bdays=market.staleness_bdays,
    )
    withdrawn = next((day for day in days if day in previous and day not in prices), None)
    if withdrawn is not None:
        raise DataError(f"{market.series}: previously stored observation withdrawn on {withdrawn}")
    if len(prices) < len(days):
        result.notes.append(f"{market.series}: {len(days) - len(prices)} explicit no-print sessions omitted")
    return prices


def _reference_data(ref, days, raw, result):
    if ref.series is Series.WTI_FUTURES:
        # The vendor file contains explicit blanks and omitted dates, including
        # old holiday sessions. WTI spot remains the required coverage benchmark.
        raw = {day: raw.get(day) for day in days}
    prices = validated_prices(str(ref.series), days, raw, sparse=ref.sparse)
    if len(prices) < len(days):
        result.notes.append(f"{ref.series}: {len(days) - len(prices)} no-print sessions omitted")
    return prices


def _staged(latest, batches, retrieved_at):
    """The store as this run would leave it, before anything is published."""
    staged = {series: dict(rows) for series, rows in latest.items()}
    for batch in batches:
        for series, readings in batch.items():
            target = staged.setdefault(series, {})
            for day, reading in readings.items():
                target[day] = Observation(series, day, reading.value, reading.source, retrieved_at)
    return staged


def _reject_failed_checks(universe, batches, latest, as_of, start, retrieved_at, result):
    """Publish no row for a library feed whose staged values fail a cross-check.

    MARK-2 refuses a market that fails its own validation, and the library feeds get the
    same treatment: the feed keeps its previous rows, gains none from this run, and is
    named in the failures so the run exits nonzero. A feed already stored badly is
    withheld by the as-of reader as well.
    """
    staged = _staged(latest, batches, retrieved_at)
    ingested = {market.series for market in universe}
    ingested |= {reference.series for market in universe for reference in market.references}
    # A feed that failed this run must not validate another feed through an older stored
    # print, so its rows leave the candidate view. The dependent check then reports the
    # missing counterpart and its feed is rejected too.
    for series in result.failures:
        staged.pop(series, None)
    rejected: dict[Series, str] = {}
    for check in consistency_checks(
        staged, as_of, window_start=start, expected=ingested,
    ) + coverage_checks(staged, as_of, feeds=[feed for feed in library_feeds() if feed.series in ingested]):
        if not check.requires <= ingested or not check.failures:
            continue
        if check.series in rejected or check.series in result.failures:
            continue
        rejected[check.series] = f"{check.label}: {check.failures[0]}"
    for series, reason in rejected.items():
        for batch in batches:
            batch.pop(series, None)
        result.failures[series] = reason


def _process_market(market, days, primary_future, reference_jobs, result, previous):
    raw = primary_future.result()
    primary = _primary_data(market, days, raw, result, previous)
    batch = {market.series: primary}
    comparable = primary
    if market.series is Series.YIELD:
        returns = treasury_returns(primary)
        batch[Series.BOND_RETURN] = returns
        comparable = _bond_index(primary, returns)
    references = {
        ref.series: _reference_data(ref, ref_days, future.result(), result)
        for ref, ref_days, future in reference_jobs
    }
    for ref, _, _ in reference_jobs:
        other_oil = None
        if ref.series is Series.WTI:
            other_oil = references.get(Series.WTI_FUTURES)
        elif ref.series is Series.WTI_FUTURES:
            other_oil = references.get(Series.WTI)
        result.notes.extend(check_reference(ref, comparable, references[ref.series], other_oil=other_oil))
        batch[ref.series] = references[ref.series]
    return batch


def ingest(
    store: CsvStore,
    universe: list[Market] | tuple[Market, ...],
    start: date,
    as_of: date,
    *,
    update: bool = False,
) -> Result:
    """Validate independently and atomically persist the healthy markets' revisions."""
    if start > as_of:
        raise DataError("start is after the last completed session")
    if as_of > datetime.now(UTC).date():
        raise DataError("as-of date is in the future")
    result = Result()
    with store.writer_lock():
        observations = store.read()
        if update and not observations:
            raise DataError("run backfill before update")
        latest = latest_observations(observations, date.max)
        with ThreadPoolExecutor(max_workers=12) as pool:
            jobs = []
            for market in universe:
                days = expected_dates(market, start, as_of)
                if not days:
                    continue
                primary = pool.submit(market.primary.fetch, days[0], days[-1])
                describe = getattr(market.primary, "describe", None)
                if describe:
                    result.notes.append(describe())
                refs = []
                for ref in market.references:
                    ref_days = reference_dates(ref, days[0], days[-1])
                    if ref_days:
                        refs.append((ref, ref_days, pool.submit(ref.source.fetch, ref_days[0], ref_days[-1])))
                jobs.append((market, days, primary, refs))
            if not jobs:
                raise DataError("requested window contains no source sessions")
            batches = []
            for market, days, primary, refs in jobs:
                try:
                    batches.append(
                        _process_market(market, days, primary, refs, result, latest[market.series])
                    )
                except DataError as exc:
                    result.failures[market.series] = str(exc)
        retrieved_at = datetime.now(UTC)
        result.retrieved_at = retrieved_at
        if any(market.tolerate_no_prints for market in universe):
            _reject_failed_checks(universe, batches, latest, as_of, start, retrieved_at, result)
        new = []
        for batch in batches:
            for series, readings in batch.items():
                for day, reading in sorted(readings.items()):
                    previous = latest[series].get(day)
                    if previous and _unchanged(previous, reading):
                        continue
                    if previous and previous.retrieved_at >= retrieved_at:
                        raise DataError(f"{series} {day}: retrieval time moved backward")
                    row = Observation(series, day, reading.value, reading.source, retrieved_at)
                    new.append(row)
                    latest[series][day] = row
        if new:
            store.replace(observations + new)
        result.count = len(new)
    return result
