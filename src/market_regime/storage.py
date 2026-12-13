import csv
import fcntl
import os
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from pathlib import Path
from tempfile import NamedTemporaryFile

from .sources import POSITIVE, DataError, Reading, Series

_COLUMNS = ("series", "observation_date", "value", "source", "retrieved_at")

# How often a waiting lock looks again. Short enough that a run starts as soon as
# the holder releases it, long enough not to spin a core.
LOCK_POLL_SECONDS = 0.05


class LockTimeout(DataError):
    """A writer lock was not free within the caller's bound."""


@contextmanager
def writer_lock(path: Path, timeout: float | None = None):
    """Take the single-writer lock that guards one file in a directory.

    The lock is the ``.lock`` file beside ``path``, held with ``flock`` on an open
    descriptor, so a crashed holder releases it with its process.

    ``timeout`` bounds the wait. ``None`` waits indefinitely, which is what the
    data store wants: ingestion is cheap to retry and must never half-write.
    A caller that can afford to fail takes a bound instead, and gets a
    :class:`LockTimeout` naming the file and the wait when it expires.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(".lock")
    with lock_path.open("a") as lock:
        if timeout is None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        else:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise LockTimeout(
                            f"timed out after {timeout:g}s waiting for {lock_path}; "
                            "another run holds it. Nothing was written."
                        ) from None
                    time.sleep(min(LOCK_POLL_SECONDS, remaining))
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


@dataclass(frozen=True)
class Observation:
    series: Series
    date: date
    value: Decimal
    source: str
    retrieved_at: datetime


def unchanged(previous: Observation, reading: Reading) -> bool:
    """Whether a download repeats a stored print, so no new version is written."""
    if previous.source != reading.source:
        return False
    if reading.source == "yahoo:adjusted":
        # Yahoo recomputes ETF adjusted histories with small floating-point
        # differences between requests. Retain material corrections.
        return abs(previous.value - reading.value) <= reading.value * Decimal("0.000005")
    return previous.value == reading.value


class CsvStore:
    def __init__(self, directory: Path):
        self.path = directory / "observations.csv"

    @contextmanager
    def writer_lock(self):
        with writer_lock(self.path):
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
                        or (row.series in POSITIVE and row.value <= 0)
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


class ActionKind(StrEnum):
    """How the vendor encodes a corporate action. The issuer's own description lives in
    `market_regime.sleeves`, which reconciles the two."""

    DIVIDEND = "DIVIDEND"
    SPLIT = "SPLIT"


_ACTION_COLUMNS = (
    "series", "effective_date", "kind", "amount", "numerator", "denominator", "source",
    "snapshot", "retrieved_at",
)


@dataclass(frozen=True)
class StoredAction:
    """One vendor-reported corporate action, captured with its vintage.

    `snapshot` is the identity of the download it came from and `retrieved_at` the instant
    this run saw it, so a replay uses the version the run knew and never a later revision.
    """

    series: Series
    effective: date
    kind: ActionKind
    amount: Decimal | None
    numerator: Decimal | None
    denominator: Decimal | None
    source: str
    snapshot: str
    retrieved_at: datetime

    def content(self) -> tuple:
        return (self.series, self.effective, self.kind, self.amount, self.numerator,
                self.denominator, self.source)


class ActionStore:
    """Append-only corporate-action metadata beside the observation store.

    The observation file keeps a version per retrieval; this file does the same for the
    actions, including the download identity, so a corporate action published after a
    simulated run date is simply a later vintage and stays invisible to that run.
    """

    def __init__(self, directory: Path):
        self.path = directory / "actions.csv"

    @contextmanager
    def writer_lock(self):
        with writer_lock(self.path):
            yield

    def read(self) -> list[StoredAction]:
        try:
            handle = self.path.open(newline="", encoding="utf-8")
        except FileNotFoundError:
            return []
        with handle:
            reader = csv.reader(handle, strict=True)
            actions = []
            seen = set()
            try:
                if tuple(next(reader, [])) != _ACTION_COLUMNS:
                    raise DataError(f"{self.path} schema drift: unexpected action columns")
                for (series, day, kind, amount, numerator, denominator, source, snapshot,
                     stamp) in reader:
                    row = StoredAction(
                        Series(series), date.fromisoformat(day), ActionKind(kind),
                        None if amount == "" else Decimal(amount),
                        None if numerator == "" else Decimal(numerator),
                        None if denominator == "" else Decimal(denominator),
                        source, snapshot, datetime.fromisoformat(stamp),
                    )
                    if row.retrieved_at.utcoffset() != UTC.utcoffset(None):
                        raise ValueError("retrieved_at must be UTC")
                    if not row.source or not row.snapshot:
                        raise ValueError("action without a source or snapshot identity")
                    if row.kind is ActionKind.DIVIDEND:
                        if row.amount is None or row.amount <= 0:
                            raise ValueError("dividend without a positive amount")
                        if row.numerator is not None or row.denominator is not None:
                            raise ValueError("dividend carries a split ratio")
                    elif row.numerator is None or row.denominator is None:
                        raise ValueError("split without a numerator and denominator")
                    elif row.amount is not None or row.numerator <= 0 or row.denominator <= 0:
                        raise ValueError("split carries a dividend amount or a non-positive ratio")
                    key = (row.series, row.effective, row.kind, row.retrieved_at)
                    if key in seen:
                        raise ValueError("duplicate action version")
                    seen.add(key)
                    actions.append(row)
            except (csv.Error, InvalidOperation, ValueError) as exc:
                raise DataError(f"{self.path} row {reader.line_num}: {exc}") from exc
            return actions

    def replace(self, actions: list[StoredAction]) -> None:
        """Publish a complete action history while holding the writer lock."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = NamedTemporaryFile(
            dir=self.path.parent, prefix=".actions-", delete=False,
            mode="w", newline="", encoding="utf-8",
        )
        temporary = Path(handle.name)
        try:
            with handle:
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(_ACTION_COLUMNS)
                writer.writerows(
                    (
                        row.series, row.effective, row.kind.value,
                        "" if row.amount is None else row.amount,
                        "" if row.numerator is None else row.numerator,
                        "" if row.denominator is None else row.denominator,
                        row.source, row.snapshot, row.retrieved_at.isoformat(),
                    )
                    for row in actions
                )
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)


_SNAPSHOT_COLUMNS = ("series", "snapshot", "retrieved_at")


@dataclass(frozen=True)
class StoredSnapshot:
    """The identity of one download, with the instant that produced it.

    §3 of the scope spec publishes an `input_snapshot_id` per sleeve row; this record is
    what makes that id resolvable to the exact payload behind the prices of a session.
    """

    series: Series
    snapshot: str
    retrieved_at: datetime


class SnapshotStore:
    """Append-only download identities beside the observation and action stores."""

    def __init__(self, directory: Path):
        self.path = directory / "snapshots.csv"

    @contextmanager
    def writer_lock(self):
        with writer_lock(self.path):
            yield

    def read(self) -> list[StoredSnapshot]:
        try:
            handle = self.path.open(newline="", encoding="utf-8")
        except FileNotFoundError:
            return []
        with handle:
            reader = csv.reader(handle, strict=True)
            rows = []
            seen = set()
            try:
                if tuple(next(reader, [])) != _SNAPSHOT_COLUMNS:
                    raise DataError(f"{self.path} schema drift: unexpected snapshot columns")
                for series, snapshot, stamp in reader:
                    row = StoredSnapshot(
                        Series(series), snapshot, datetime.fromisoformat(stamp),
                    )
                    if not row.snapshot:
                        raise ValueError("snapshot without an identity")
                    if row.retrieved_at.utcoffset() != UTC.utcoffset(None):
                        raise ValueError("retrieved_at must be UTC")
                    key = (row.series, row.snapshot, row.retrieved_at)
                    if key in seen:
                        raise ValueError("duplicate snapshot version")
                    seen.add(key)
                    rows.append(row)
            except (csv.Error, InvalidOperation, ValueError) as exc:
                raise DataError(f"{self.path} row {reader.line_num}: {exc}") from exc
            return rows

    def replace(self, rows: list[StoredSnapshot]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        handle = NamedTemporaryFile(
            dir=self.path.parent, prefix=".snapshots-", delete=False,
            mode="w", newline="", encoding="utf-8",
        )
        temporary = Path(handle.name)
        try:
            with handle:
                writer = csv.writer(handle, lineterminator="\n")
                writer.writerow(_SNAPSHOT_COLUMNS)
                writer.writerows(
                    (row.series, row.snapshot, row.retrieved_at.isoformat()) for row in rows
                )
                handle.flush()
                os.fsync(handle.fileno())
            temporary.replace(self.path)
        finally:
            temporary.unlink(missing_ok=True)
