"""Cutoff-aware data access, the content manifest, and snapshot provisioning.

The research harness may only read observations up to the policy cutoff. That is
enforced here in the strongest form available on one machine: ``load_snapshot``
reads the store and **refuses it** if any observation is dated after the cutoff.
A silent date filter would let a sealed row into memory, and a sealed row in
memory is a sealed outcome one bug away from a report; refusing the store makes
the seal a precondition of the run instead of a convention.

The cost of that rule is that a mixed store cannot be scored. Two operator
paths touch such a store, and only those two: ``provision`` keeps the rows at or
before the cutoff and writes a new store, and the one-time sealed check
(``verification.verify``) reads it with the verification block's own end date.
The research run then reads only the provisioned copy, whose file hash it
records.

Nothing here labels or scores. It is the data layer the runner builds on.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Mapping

from ..features import Observations
from ..regime import MarketSpec, load_observations
from ..sources import DataError, Series
from ..storage import CsvStore, Observation, latest_observations

PROVENANCE_NAME = "provenance.json"


class SnapshotStore:
    """A ``CsvStore``-shaped view of an already validated snapshot."""

    def __init__(self, rows: tuple[Observation, ...]):
        self._rows = rows

    def snapshot(
        self, observed_through: date, *, known_at: datetime | None = None
    ) -> dict[Series, dict[date, Observation]]:
        return latest_observations(list(self._rows), observed_through, known_at=known_at)


@dataclass(frozen=True)
class Snapshot:
    """A validated, pre-cutoff observation store."""

    directory: Path
    cutoff: date
    rows: tuple[Observation, ...]
    manifest_hash: str
    source_hash: str
    row_counts: dict[Series, int]
    last_dates: dict[Series, date]

    def store(self) -> SnapshotStore:
        return SnapshotStore(self.rows)

    def describe(self) -> dict:
        return {
            "directory": str(self.directory),
            "cutoff": self.cutoff.isoformat(),
            "manifest_hash": self.manifest_hash,
            "source_hash": self.source_hash,
            "series": {
                str(series): {
                    "rows": self.row_counts[series],
                    "last": self.last_dates[series].isoformat(),
                }
                for series in sorted(self.row_counts, key=str)
            },
        }


def _content_hash(rows: tuple[Observation, ...]) -> str:
    """SHA-256 over ``series|date|value``; a re-download of the same data matches."""
    digest = hashlib.sha256()
    for series, day, value in sorted(
        ((row.series, row.date, row.value) for row in rows), key=lambda item: (str(item[0]), item[1], item[2])
    ):
        digest.update(f"{series}|{day.isoformat()}|{value}\n".encode("utf-8"))
    return digest.hexdigest()


def snapshot_from_rows(
    rows: tuple[Observation, ...], *, cutoff: date, directory: Path = Path("<in-memory>")
) -> Snapshot:
    """A validated snapshot built from rows already in memory.

    Used by the withholding drill, which needs a deliberately holed copy of a
    market's series without writing a sealed row anywhere.
    """
    counts: dict[Series, int] = {}
    last: dict[Series, date] = {}
    for row in rows:
        counts[row.series] = counts.get(row.series, 0) + 1
        last[row.series] = max(last.get(row.series, row.date), row.date)
    return Snapshot(
        directory=Path(directory),
        cutoff=cutoff,
        rows=tuple(rows),
        manifest_hash=_content_hash(tuple(rows)),
        source_hash="",
        row_counts=counts,
        last_dates=last,
    )


def market_view(directory: Path, spec, cutoff: date) -> Snapshot:
    """Only the series one market needs, so a worker's footprint stays small.

    The parent validates the whole store once; each worker then reads just its
    own market's series and its calendar series. That is a memory measure, not a
    weakening of the seal: the rows a worker loads are checked against the
    cutoff again, and the parent has already refused a store holding any sealed
    row at all.
    """
    store = CsvStore(Path(directory))
    wanted = {spec.series, spec.calendar_series}
    rows = tuple(row for row in store.read() if row.series in wanted)
    if not rows:
        raise DataError(f"{Path(directory)} holds no {spec.series} observations")
    late = [row.date for row in rows if row.date > cutoff]
    if late:
        raise DataError(
            f"{spec.market}: {len(late)} observation(s) after the {cutoff} cutoff, "
            f"first {min(late)}: the sealed verification block is not readable"
        )
    return snapshot_from_rows(rows, cutoff=cutoff, directory=Path(directory))


def load_snapshot(directory: Path, *, cutoff: date, check_seal: bool = True) -> Snapshot:
    """Read and validate a store, refusing any sealed observation."""
    directory = Path(directory)
    store = CsvStore(directory)
    rows = tuple(store.read())
    if not rows:
        raise DataError(
            f"{directory} holds no observations; point --data-dir at a provisioned snapshot"
        )
    if check_seal:
        late = [row.date for row in rows if row.date > cutoff]
        if late:
            raise DataError(
                f"{directory} holds {len(late)} observation(s) after the {cutoff} cutoff, "
                f"first {min(late)}: the research harness does not read the sealed "
                f"verification block. Provision a pre-cutoff snapshot with "
                f"`market-regime-harness provision`."
            )
    snapshot = snapshot_from_rows(rows, cutoff=cutoff, directory=directory)
    return Snapshot(
        directory=snapshot.directory,
        cutoff=snapshot.cutoff,
        rows=snapshot.rows,
        manifest_hash=snapshot.manifest_hash,
        source_hash=hashlib.sha256((directory / "observations.csv").read_bytes()).hexdigest(),
        row_counts=snapshot.row_counts,
        last_dates=snapshot.last_dates,
    )


def provision(source: Path, *, cutoff: date, destination: Path) -> dict:
    """Copy a store's rows at or before ``cutoff`` into a new store.

    Operator action: it is the only code path that reads sealed rows, and it
    only ever drops them. The output is canonical, so two provisionings of the
    same source are byte-identical.
    """
    source = Path(source)
    destination = Path(destination)
    target = destination / "observations.csv"
    if target.exists():
        raise DataError(
            f"{target} already exists; provisioning never overwrites a snapshot. "
            f"Choose a new --out directory or delete the old snapshot deliberately."
        )
    rows = CsvStore(source).read()
    if not rows:
        raise DataError(f"{source} holds no observations to provision")
    kept = [row for row in rows if row.date <= cutoff]
    if not kept:
        raise DataError(f"{source} holds no observation at or before {cutoff}")
    kept.sort(key=lambda row: (str(row.series), row.date, row.retrieved_at))
    destination.mkdir(parents=True, exist_ok=True)
    CsvStore(destination).replace(kept)
    snapshot = load_snapshot(destination, cutoff=cutoff)
    report = {
        "source": str(source),
        "destination": str(destination),
        "cutoff": cutoff.isoformat(),
        "rows_read": len(rows),
        "rows_kept": len(kept),
        "rows_dropped": len(rows) - len(kept),
        "source_hash": hashlib.sha256((source / "observations.csv").read_bytes()).hexdigest(),
        "manifest_hash": snapshot.manifest_hash,
        "snapshot_hash": snapshot.source_hash,
    }
    provenance = dict(report, created_at=datetime.now(UTC).isoformat())
    (destination / PROVENANCE_NAME).write_text(
        json.dumps(provenance, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return report


@dataclass(frozen=True)
class MarketPanel:
    """One market's stored series, validated and ready to label."""

    market: str
    built: Observations
    closes: Mapping[date, float] | None
    notes: list[str]


def market_panel(
    snapshot: Snapshot, spec: MarketSpec, policy, *, as_of: date | None = None
) -> MarketPanel:
    """Read one market through the classifier's own loader, never past the cutoff."""
    target = as_of or policy.cutoff
    policy.require_readable([target])
    built, closes, notes = load_observations(snapshot.store(), spec, target)
    return MarketPanel(market=spec.market, built=built, closes=closes, notes=list(notes))


def cash_rates(snapshot: Snapshot) -> dict[date, float]:
    """The 3-month T-bill rate in percent, per observation date (spec §1)."""
    rows = [row for row in snapshot.rows if row.series is Series.CASH]
    if not rows:
        raise DataError(
            "the snapshot holds no DTB3 cash observations; the C4 test and its "
            "excess-return signal need the 3-month T-bill rate"
        )
    rates: dict[date, float] = {}
    for row in rows:
        value = float(row.value)
        if value != value or value in (float("inf"), float("-inf")):
            raise DataError(f"DTB3 value on {row.date} is not finite")
        rates[row.date] = value
    return rates


def rate_on_or_before(rates: Mapping[date, float], day: date) -> float | None:
    """The latest published rate at or before ``day``; ``None`` if none exists yet."""
    eligible = [stamp for stamp in rates if stamp <= day]
    if not eligible:
        return None
    return rates[max(eligible)]
