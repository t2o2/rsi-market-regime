from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from .calendars import observation_dates
from .sources import DataError, Series, Source
from .storage import CsvStore, Observation, latest_observations

_REFRESH_DAYS = 14


def check_coverage(label, dates, readings):
    missing = [day for day in dates if day not in readings]
    if not missing:
        return
    last = max(readings, default=date.min)
    gaps = [day for day in missing if day < last]
    stale = [day for day in missing if day >= last]
    problems = []
    if gaps:
        examples = ", ".join(map(str, gaps[:8]))
        problems.append(f"{len(gaps)} gap(s) on {examples}")
    if stale:
        previous = last if readings else "no data"
        problems.append(f"stale or incomplete: expected through {stale[-1]}, found {previous}")
    raise DataError(f"{label}: {'; '.join(problems)}")


def check_equity(primary, reference, dates):
    check_coverage("Yahoo cross-check", dates, reference)
    disagreements = []
    for day in dates:
        close, other_close = primary[day].value, reference[day].value
        tolerance = max(Decimal("0.10"), other_close * Decimal("0.0001"))
        if abs(close - other_close) > tolerance:
            disagreements.append(f"{day} ({close} vs {other_close})")
    if disagreements:
        raise DataError(
            f"Yahoo cross-check: {len(disagreements)} close mismatch(es) on "
            + ", ".join(disagreements[:8])
        )


def ingest(
    store: CsvStore,
    providers: dict[Series, Source],
    start: date,
    as_of: date,
    *,
    update: bool = False,
    cross_check: Source | None = None,
) -> int:
    """Fetch and validate one batch, then atomically add any new observation versions."""
    if start > as_of:
        raise DataError("start is after the last completed session")
    if as_of > datetime.now(UTC).date():
        raise DataError("as-of date is in the future")
    expected = observation_dates(start, as_of)
    if not expected[Series.EQUITY]:
        raise DataError("requested window contains no NYSE sessions")

    with store.writer_lock():
        observations = store.read()
        latest = latest_observations(observations, date.max)
        fetch_start = start
        if update:
            through_date = latest_observations(observations, as_of)
            market_dates = [max(through_date[series], default=date.min) for series in (Series.EQUITY, Series.VIX)]
            if min(market_dates) == date.min:
                raise DataError("run backfill before update")
            fetch_start = max(start, min(market_dates) - timedelta(days=_REFRESH_DAYS))
        batch = fetch_batch(providers, cross_check, expected, fetch_start, as_of)
        retrieved_at = datetime.now(UTC)
        new = []
        for series, readings in batch.items():
            for day, reading in sorted(readings.items()):
                previous = latest[series].get(day)
                if previous and (previous.value, previous.source) == (reading.value, reading.source):
                    continue
                if previous and previous.retrieved_at >= retrieved_at:
                    raise DataError(f"{series} {day}: retrieval time moved backward")
                row = Observation(series, day, reading.value, reading.source, retrieved_at)
                new.append(row)
                latest[series][day] = row

        for series, dates in expected.items():
            limit = as_of if series in (Series.EQUITY, Series.VIX) else as_of - timedelta(days=1)
            in_range = {day: row for day, row in latest[series].items() if start <= day <= limit}
            check_coverage(f"{series} stored history", dates, in_range)
        if new:
            store.replace(observations + new)
        return len(new)


def fetch_batch(providers, cross_check, expected, start, as_of):
    with ThreadPoolExecutor() as pool:
        pending = {}
        batch = {series: {} for series in Series}
        for series, provider in providers.items():
            end = as_of if series in (Series.EQUITY, Series.VIX) else as_of - timedelta(days=1)
            if start <= end:
                pending[series] = pool.submit(provider.fetch, start, end)
        reference = pool.submit(cross_check.fetch, start, as_of) if cross_check else None
        failures = []
        for series, future in pending.items():
            try:
                readings = future.result()
                dates = [day for day in expected[series] if day >= start]
                if series in (Series.EQUITY, Series.VIX):
                    readings = {day: readings[day] for day in dates if day in readings}
                check_coverage(str(series), dates, readings)
                batch[series] = readings
            except DataError as exc:
                failures.append(f"{series} ({providers[series].name}): {exc}")
        if reference:
            try:
                other = reference.result()
                if batch[Series.EQUITY]:
                    dates = [day for day in expected[Series.EQUITY] if day >= start]
                    check_equity(batch[Series.EQUITY], other, dates)
            except DataError as exc:
                failures.append(f"^GSPC (yahoo): {exc}")
        if failures:
            raise DataError("\n".join(failures))
        return batch
