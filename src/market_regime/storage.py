import csv
import fcntl
import os
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from tempfile import NamedTemporaryFile

from .sources import DataError, Series

_COLUMNS = ("series", "observation_date", "value", "source", "retrieved_at")


@dataclass(frozen=True)
class Observation:
    series: Series
    date: date
    value: Decimal
    source: str
    retrieved_at: datetime


class CsvStore:
    def __init__(self, directory: Path):
        self.path = directory / "observations.csv"

    @contextmanager
    def writer_lock(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def read(self) -> list[Observation]:
        try:
            handle = self.path.open(newline="", encoding="utf-8")
        except FileNotFoundError:
            return []
        with handle:
            reader = csv.reader(handle, strict=True)
            observations = []
            seen = set()
            try:
                if tuple(next(reader, [])) != _COLUMNS:
                    raise DataError(f"{self.path} schema drift: unexpected observation columns")
                for series, day, value, source, stamp in reader:
                    row = Observation(
                        Series(series), date.fromisoformat(day), Decimal(value), source,
                        datetime.fromisoformat(stamp),
                    )
                    if (
                        not row.value.is_finite()
                        or (row.series in (Series.EQUITY, Series.VIX) and row.value <= 0)
                        or not row.source
                        or row.retrieved_at.utcoffset() != UTC.utcoffset(None)
                        or row.date > row.retrieved_at.date()
                    ):
                        raise ValueError("invalid value or provenance")
                    key = (row.series, row.date, row.retrieved_at)
                    if key in seen:
                        raise ValueError("duplicate observation version")
                    seen.add(key)
                    observations.append(row)
            except (csv.Error, InvalidOperation, ValueError) as exc:
                raise DataError(f"{self.path} row {reader.line_num}: {exc}") from exc
            return observations

    def snapshot(
        self, observed_through: date, *, known_at: datetime | None = None
    ) -> dict[Series, dict[date, Observation]]:
        return latest_observations(self.read(), observed_through, known_at=known_at)

    def replace(self, observations: list[Observation]) -> None:
        """Publish a complete observation history while holding the writer lock."""
        handle = NamedTemporaryFile(
            dir=self.path.parent, prefix=".observations-", delete=False,
            mode="w", newline="", encoding="utf-8",
        )
        temporary = Path(handle.name)
        try:
            with handle:
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(_COLUMNS)
                writer.writerows(
                    (row.series, row.date, row.value, row.source, row.retrieved_at.isoformat())
                    for row in observations
                )
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)


def latest_observations(
    observations: list[Observation], observed_through: date, *, known_at: datetime | None = None
) -> dict[Series, dict[date, Observation]]:
    if known_at is not None and known_at.utcoffset() is None:
        raise ValueError("known_at must include a timezone")
    latest = {series: {} for series in Series}
    for row in observations:
        if row.date > observed_through or (known_at is not None and row.retrieved_at > known_at):
            continue
        previous = latest[row.series].get(row.date)
        if previous is None or row.retrieved_at > previous.retrieved_at:
            latest[row.series][row.date] = row
    return latest
