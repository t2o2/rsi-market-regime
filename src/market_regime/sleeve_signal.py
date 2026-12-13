"""Publish the daily sleeve forecasts: ``latest_sleeves.json`` and the sleeve history.

Scope spec §3 ("Sleeve files") fixes the record: one row per
``(as_of_date, sleeve, conditioning_regime)``, three regimes for each of the
fifteen §1.2 sleeves on every published date, with an explicit status for a cell
that cannot be estimated. The estimator itself is
:mod:`market_regime.sleeve_forecast`; this module is the publication contract
around it — the files, their types, and what a rerun may and may not change.

Three rules decide the behaviour here, and each has a test:

- **Every planned cell is published, explicitly.** Fifteen sleeves times three
  regimes is forty-five rows per date, including the ones that are unavailable.
  A blank cell is never silent: ``estimate_status`` says which of
  ``AVAILABLE``, ``PRE_INCEPTION``, ``INACTIVE``, ``INSUFFICIENT_HISTORY`` or
  ``INPUT_UNAVAILABLE`` it is, and only ``AVAILABLE`` carries numbers.
- **The absolute and excess bands rest on the same paired sample.** A window
  enters a cell only when the sleeve *and* SPY have both endpoints, so the
  absolute band can never be computed from windows the excess band excluded.
- **Published history is never edited in place.** A row that is already out
  keeps its values and its ``published_at``. A later MARK-4 scorecard changes
  ``forecast_validated`` / ``validation_status`` / ``scorecard_id`` for new rows
  only, and a revised input is reported as drift on the already-published rows
  rather than rewriting them (scope spec §3: "Preserve previously published
  rows").

``latest_sleeves.json`` is an array of cells for the run's date, exactly as §3
says. An empty array means the day's sleeve view was withheld — a missing
same-date ``US_EQ`` label, no sleeve inputs in the store, or a publisher failure
— and the reason travels in ``latest.json``'s notes and on stderr, because the
sleeve files are published as a coherent same-date update with the ``US_EQ``
record.
"""

from __future__ import annotations

import csv
import json
import math
import os
from bisect import bisect_left, insort
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Iterable, Mapping, Sequence

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from .calendars import sessions as calendar_sessions
from .harness.sleeve_scoring import (
    BENCHMARK,
    FAIL,
    INSUFFICIENT_EVIDENCE,
    NOT_SCORED,
    PASS,
)
from .sleeve_forecast import (
    DEFAULT_POLICY,
    REGIMES,
    Panel,
    SleeveAxis,
    SleevePolicy,
    build_panel,
    disjoint_origins,
    excess_targets,
    forward_targets,
    matured_origins,
)
from .sleeves import (
    Sleeve,
    SleeveStatus,
    benchmark_sleeve,
    held_snapshots,
    held_versions,
    manifest_id,
    sleeve_universe,
)
from .sources import DataError
from .storage import CsvStore, SnapshotStore

LATEST = "latest_sleeves.json"
HISTORY_CSV = "sleeve_history.csv"
HISTORY_PARQUET = "sleeve_history.parquet"
# Written in this order; the latest view goes last so a reader never sees the
# pointer before the history rows it summarises.
FILES = (HISTORY_CSV, HISTORY_PARQUET, LATEST)

CONDITIONING_MARKET = "US_EQ"
HORIZON_DAYS = 21
ESTIMATOR = "HISTORICAL_BY_REGIME"
# Where the MARK-4 harness writes its scorecard (README, "What one run produces").
DEFAULT_SCORECARD = Path("reports/mark-4/scorecard.json")
# The value of `input_snapshot_id` when the store carries no download identity for
# a sleeve (it was filled by hand, not by the ingestion job). Explicit, never a
# silent default: it says the row's prices cannot be traced to a download.
UNRECORDED_SNAPSHOT = "unrecorded"

FIELDS = (
    "as_of_date",
    "sleeve",
    "sleeve_group",
    "conditioning_market",
    "conditioning_regime",
    "current_regime",
    "benchmark",
    "horizon_days",
    "estimator",
    "exp_ret_1m",
    "ret_1m_p10",
    "ret_1m_p90",
    "exp_excess_1m",
    "excess_1m_p10",
    "excess_1m_p90",
    "n",
    "n_disjoint",
    "estimate_status",
    "forecast_validated",
    "validation_status",
    "scorecard_id",
    "model_version",
    "sleeve_method_version",
    "input_snapshot_id",
    "published_at",
)
# The analytical fields a recompute must reproduce, in the order the cell builder
# produces them; a disagreement is input drift. The three scorecard fields are §3's
# to change on later rows, and the lineage fields describe the run that produced
# the row, so neither is drift.
ANALYTICAL_FIELDS = (
    "sleeve_group",
    "conditioning_market",
    "conditioning_regime",
    "current_regime",
    "benchmark",
    "horizon_days",
    "estimator",
    "exp_ret_1m",
    "ret_1m_p10",
    "ret_1m_p90",
    "exp_excess_1m",
    "excess_1m_p10",
    "excess_1m_p90",
    "n",
    "n_disjoint",
    "estimate_status",
)
_CHANGED_BY_LATEST_SCORECARD = ("forecast_validated", "validation_status", "scorecard_id")
_LINEAGE = ("model_version", "sleeve_method_version", "input_snapshot_id")
assert set(ANALYTICAL_FIELDS) | set(_CHANGED_BY_LATEST_SCORECARD) | set(_LINEAGE) | {
    "as_of_date", "sleeve", "published_at"
} == set(FIELDS), "every published field is classified"
_STATUSES = ("AVAILABLE", "PRE_INCEPTION", "INACTIVE", "INSUFFICIENT_HISTORY", "INPUT_UNAVAILABLE")
_VALIDATION = (PASS, FAIL, INSUFFICIENT_EVIDENCE, NOT_SCORED)

_NULLABLE = frozenset(
    (
        "exp_ret_1m",
        "ret_1m_p10",
        "ret_1m_p90",
        "exp_excess_1m",
        "excess_1m_p10",
        "excess_1m_p90",
        "n",
        "n_disjoint",
        "scorecard_id",
    )
)
_DATE_FIELDS = frozenset(("as_of_date",))
_INT_FIELDS = frozenset(("horizon_days", "n", "n_disjoint"))
_BOOL_FIELDS = frozenset(("forecast_validated",))
_TEXT_FIELDS = frozenset(
    (
        "sleeve",
        "sleeve_group",
        "conditioning_market",
        "conditioning_regime",
        "current_regime",
        "benchmark",
        "estimator",
        "estimate_status",
        "validation_status",
        "scorecard_id",
        "model_version",
        "sleeve_method_version",
        "input_snapshot_id",
    )
)

_SCHEMA = pa.schema(
    [
        pa.field("as_of_date", pa.date32(), nullable=False),
        pa.field("sleeve", pa.string(), nullable=False),
        pa.field("sleeve_group", pa.string(), nullable=False),
        pa.field("conditioning_market", pa.string(), nullable=False),
        pa.field("conditioning_regime", pa.string(), nullable=False),
        pa.field("current_regime", pa.string(), nullable=False),
        pa.field("benchmark", pa.string(), nullable=False),
        pa.field("horizon_days", pa.int64(), nullable=False),
        pa.field("estimator", pa.string(), nullable=False),
        pa.field("exp_ret_1m", pa.float64(), nullable=True),
        pa.field("ret_1m_p10", pa.float64(), nullable=True),
        pa.field("ret_1m_p90", pa.float64(), nullable=True),
        pa.field("exp_excess_1m", pa.float64(), nullable=True),
        pa.field("excess_1m_p10", pa.float64(), nullable=True),
        pa.field("excess_1m_p90", pa.float64(), nullable=True),
        pa.field("n", pa.int64(), nullable=True),
        pa.field("n_disjoint", pa.int64(), nullable=True),
        pa.field("estimate_status", pa.string(), nullable=False),
        pa.field("forecast_validated", pa.bool_(), nullable=False),
        pa.field("validation_status", pa.string(), nullable=False),
        pa.field("scorecard_id", pa.string(), nullable=True),
        pa.field("model_version", pa.string(), nullable=False),
        pa.field("sleeve_method_version", pa.string(), nullable=False),
        pa.field("input_snapshot_id", pa.string(), nullable=False),
        pa.field("published_at", pa.timestamp("us", tz="UTC"), nullable=False),
    ]
)
assert tuple(f.name for f in _SCHEMA) == FIELDS, "the parquet schema must follow spec §3"


@dataclass(frozen=True, slots=True)
class Record:
    """One sleeve's cell for one date and one conditioning regime (spec §3)."""

    as_of_date: date
    sleeve: str
    sleeve_group: str
    conditioning_market: str
    conditioning_regime: str
    current_regime: str
    benchmark: str
    horizon_days: int
    estimator: str
    exp_ret_1m: float | None
    ret_1m_p10: float | None
    ret_1m_p90: float | None
    exp_excess_1m: float | None
    excess_1m_p10: float | None
    excess_1m_p90: float | None
    n: int | None
    n_disjoint: int | None
    estimate_status: str
    forecast_validated: bool
    validation_status: str
    scorecard_id: str | None
    model_version: str
    sleeve_method_version: str
    input_snapshot_id: str
    published_at: datetime

    def __post_init__(self) -> None:
        """Refuse a half-filled row: a status and its numbers must agree (§3)."""
        if self.conditioning_regime not in REGIMES:
            raise DataError(f"{self.conditioning_regime}: not a published regime")
        if self.current_regime not in REGIMES:
            raise DataError(f"{self.current_regime}: not a published regime")
        if self.conditioning_market != CONDITIONING_MARKET:
            raise DataError(
                f"{self.conditioning_market}: the sleeve cells condition on {CONDITIONING_MARKET}"
            )
        if self.estimator != ESTIMATOR or self.benchmark != BENCHMARK:
            raise DataError("the sleeve record must name the SPY benchmark and its estimator")
        if self.horizon_days != HORIZON_DAYS:
            raise DataError(f"the sleeve horizon is {HORIZON_DAYS} sessions")
        if self.estimate_status not in _STATUSES:
            raise DataError(f"{self.estimate_status}: not a §3 estimate status")
        if self.validation_status not in _VALIDATION:
            raise DataError(f"{self.validation_status}: not a §4 validation status")
        numbers = (
            self.exp_ret_1m,
            self.ret_1m_p10,
            self.ret_1m_p90,
            self.exp_excess_1m,
            self.excess_1m_p10,
            self.excess_1m_p90,
        )
        if self.estimate_status == "AVAILABLE":
            if any(value is None for value in numbers):
                raise DataError("an AVAILABLE cell must carry both estimates and their bands")
            if self.n is None or self.n_disjoint is None:
                raise DataError("an AVAILABLE cell must carry its sample counts")
        elif any(value is not None for value in numbers):
            raise DataError(
                f"a {self.estimate_status} cell carries no numeric estimate (§3)"
            )
        if self.estimate_status == "INPUT_UNAVAILABLE":
            if self.n is not None or self.n_disjoint is not None:
                raise DataError(
                    "a cell whose input failed has no reliable count, so n and n_disjoint are null"
                )
        elif self.n is None or self.n_disjoint is None:
            raise DataError(
                f"a {self.estimate_status} cell publishes its matured counts"
            )
        if self.forecast_validated != (self.validation_status == PASS):
            raise DataError("forecast_validated is true only for a PASS (§3)")
        if self.validation_status == NOT_SCORED and self.scorecard_id is not None:
            raise DataError("a NOT_SCORED cell carries no scorecard id")


def key(record: Record) -> tuple[date, str, str]:
    """The release's unique key: date, sleeve ticker and conditioning regime."""
    return (record.as_of_date, record.sleeve, record.conditioning_regime)


def same(left, right) -> bool:
    """Whether two analytical values are the same for drift purposes.

    Floats compare with a relative tolerance: a vendor's multiplicative
    back-adjustment can move the last bits of a ratio without changing the return.
    That must not be reported as drift, or the row would be rebuilt every night.
    A real input change moves a cell by orders of magnitude more.
    """
    if left is None or right is None:
        return left is right
    if isinstance(left, float) or isinstance(right, float):
        return math.isclose(left, right, rel_tol=1e-12, abs_tol=1e-15)
    return left == right


def _order(record: Record) -> tuple[date, str, int]:
    return (record.as_of_date, record.sleeve, REGIMES.index(record.conditioning_regime))


# --- serialisation ---------------------------------------------------------


def text(value) -> str:
    """One field as it appears in the CSV — JSON-compatible scalars, empty when null."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return repr(value)
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    return str(value)


def row(record: Record) -> dict[str, str]:
    """A record's published form, so writing and comparing agree exactly."""
    return {name: text(getattr(record, name)) for name in FIELDS}


def _parse(name: str, cell: str):
    if cell == "":
        if name in _NULLABLE:
            return None
        raise ValueError(f"{name} is empty")
    if name in _DATE_FIELDS:
        return date.fromisoformat(cell)
    if name == "published_at":
        return datetime.fromisoformat(cell)
    if name in _BOOL_FIELDS:
        if cell not in ("true", "false"):
            raise ValueError(f"{name} is not a boolean: {cell!r}")
        return cell == "true"
    if name in _INT_FIELDS:
        return int(cell)
    if name in _TEXT_FIELDS:
        return cell
    return float(cell)


def read_history(path: Path, *, through: date | None = None) -> list[Record]:
    """Read a published sleeve history, refusing anything but the exact schema.

    ``through`` stops at the first row dated after the given session. The file is
    sorted by date, so a reader that wants one session's release — a replayed
    dashboard view, say — can stop instead of loading the whole append-only
    history.
    """
    if not path.exists():
        return []
    records: list[Record] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle, strict=True)
        header = tuple(next(reader, []))
        if header != FIELDS:
            raise DataError(f"{path} schema drift: unexpected sleeve history columns")
        try:
            for cells in reader:
                if len(cells) != len(FIELDS):
                    raise ValueError(f"expected {len(FIELDS)} cells, found {len(cells)}")
                record = Record(
                    **{name: _parse(name, cell) for name, cell in zip(FIELDS, cells)}
                )
                if through is not None and record.as_of_date > through:
                    break
                records.append(record)
        except (csv.Error, ValueError) as exc:
            raise DataError(f"{path} row {reader.line_num}: {exc}") from exc
    return records


def cell(document: Mapping) -> Record:
    """One JSON cell of ``latest_sleeves.json``, refused unless it is §3's shape.

    The JSON half of the contract needs the CSV half's strictness: a missing key,
    a string where a count belongs, a naive timestamp or a ``nan`` is schema drift,
    not something to coerce. The values then go through :class:`Record`, which
    refuses a status that disagrees with its numbers, so a half-filled cell cannot
    reach a reader.
    """
    if not isinstance(document, Mapping):
        raise DataError("a sleeve cell must be a JSON object")
    missing = set(FIELDS) - set(document)
    unexpected = set(document) - set(FIELDS)
    if missing or unexpected:
        raise DataError(
            f"a sleeve cell has schema drift: missing {sorted(missing)}, "
            f"unexpected {sorted(unexpected)}"
        )
    values: dict[str, object] = {}
    for name in FIELDS:
        value = document[name]
        if value is None:
            if name not in _NULLABLE:
                raise DataError(f"a sleeve cell cannot have a null {name}")
        elif name in _DATE_FIELDS:
            try:
                value = date.fromisoformat(value)
            except (TypeError, ValueError):
                raise DataError(f"a sleeve cell's {name} is not a date: {value!r}") from None
        elif name == "published_at":
            try:
                moment = datetime.fromisoformat(value)
            except (TypeError, ValueError):
                raise DataError(
                    f"a sleeve cell's published_at is not a timestamp: {value!r}"
                ) from None
            if moment.utcoffset() is None:
                raise DataError("a sleeve cell's published_at has no timezone")
            value = moment.astimezone(UTC)
        elif name in _BOOL_FIELDS:
            if not isinstance(value, bool):
                raise DataError(f"a sleeve cell's {name} must be a boolean: {value!r}")
        elif name in _INT_FIELDS:
            if isinstance(value, bool) or not isinstance(value, int):
                raise DataError(f"a sleeve cell's {name} must be an integer: {value!r}")
        elif name in _TEXT_FIELDS:
            if not isinstance(value, str) or not value:
                raise DataError(f"a sleeve cell's {name} must be a non-empty string")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise DataError(f"a sleeve cell's {name} must be a number: {value!r}")
            if not math.isfinite(value):
                raise DataError(f"a sleeve cell's {name} must be finite: {value!r}")
            value = float(value)
        values[name] = value
    return Record(**values)


def read_latest(path: Path) -> list[Record] | None:
    """Read ``latest_sleeves.json``: ``None`` when absent, ``[]`` when withheld.

    The two are different facts — the file has never been written here, versus the
    run wrote it and withheld the day's view — and a reader should be able to say
    which. The envelope is §3's array of cells, in release order.
    """
    if not path.exists():
        return None
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DataError(f"{path} is not readable JSON: {exc}") from exc
    if not isinstance(document, list):
        raise DataError(f"{path} schema drift: the sleeve view must be a JSON array")
    records: list[Record] = []
    for index, entry in enumerate(document):
        try:
            records.append(cell(entry))
        except DataError as exc:
            raise DataError(f"{path}[{index}]: {exc}") from exc
    return records


@dataclass(frozen=True)
class Drift:
    """A published row a recompute disagrees with; the published row wins."""

    as_of_date: date
    sleeve: str
    conditioning_regime: str
    fields: tuple[str, ...]

    def describe(self) -> str:
        return (
            f"{self.as_of_date} {self.sleeve} {self.conditioning_regime}: "
            f"{', '.join(self.fields)}"
        )


@dataclass(frozen=True)
class Merge:
    merged: list[Record]
    added: list[Record]
    drift: list[Drift]


def merge_history(computed: Iterable[Record], existing: Iterable[Record]) -> Merge:
    """Append rows that are new; keep every row that is already published.

    The key is ``(as_of_date, sleeve, conditioning_regime)``. A recompute that
    disagrees with a published row on an analytical field is *drift*: the input
    moved under a fixed estimator, and §3 says the published row stays. Lineage
    and the three scorecard fields are allowed to differ, because the row records
    the version and the MARK-4 verdict that produced it, and a later scorecard is
    expected to leave earlier rows alone.
    """
    published = {key(record): record for record in existing}
    merged_list = list(published.values())
    added: list[Record] = []
    drift: list[Drift] = []
    for record in computed:
        previous = published.get(key(record))
        if previous is None:
            added.append(record)
            continue
        differing = tuple(
            name
            for name in ANALYTICAL_FIELDS
            if not same(getattr(previous, name), getattr(record, name))
        )
        if differing:
            drift.append(
                Drift(record.as_of_date, record.sleeve, record.conditioning_regime, differing)
            )
    merged_list.extend(added)
    merged_list.sort(key=_order)
    return Merge(merged_list, sorted(added, key=_order), drift)


def _temporary(path: Path) -> Path:
    handle = NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-", delete=False)
    handle.close()
    return Path(handle.name)


def write_history(records: Sequence[Record], directory: Path) -> None:
    """Rewrite both history files from the merged rows, each one atomically."""
    directory.mkdir(parents=True, exist_ok=True)
    csv_path, parquet_path = directory / HISTORY_CSV, directory / HISTORY_PARQUET

    temporary = _temporary(csv_path)
    try:
        with temporary.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(row(record) for record in records)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(csv_path)
    finally:
        temporary.unlink(missing_ok=True)

    table = pa.Table.from_pylist(
        [{name: getattr(record, name) for name in FIELDS} for record in records], schema=_SCHEMA
    )
    temporary = _temporary(parquet_path)
    try:
        pq.write_table(table, temporary)
        temporary.replace(parquet_path)
    finally:
        temporary.unlink(missing_ok=True)


def cell_json(record: Record) -> dict:
    """One cell as JSON: ISO dates, ``null`` for every missing number (§3)."""
    return {
        name: (
            value.isoformat()
            if isinstance(value, (date, datetime))
            else value
        )
        for name, value in ((name, getattr(record, name)) for name in FIELDS)
    }


def write_latest(records: Sequence[Record], directory: Path) -> None:
    """Write ``latest_sleeves.json``: the array of cells for the run's date."""
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / LATEST
    temporary = _temporary(destination)
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump([cell_json(record) for record in records], handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


# --- the MARK-4 verdict ----------------------------------------------------


@dataclass(frozen=True)
class Validation:
    """What the latest MARK-4 scorecard says, and why it was or was not used."""

    scorecard_id: str | None
    statuses: Mapping[str, str]
    note: str

    def status(self, ticker: str) -> str:
        return self.statuses.get(ticker, NOT_SCORED)

    def passed(self, ticker: str) -> bool:
        return self.status(ticker) == PASS


def validation(
    scorecard: Mapping | Path | str | None,
    *,
    classifier_version: str,
    policy: SleevePolicy = DEFAULT_POLICY,
    entries: Sequence[Sleeve] | None = None,
) -> Validation:
    """Use only a MARK-4 scorecard that already matches this publication (§3).

    A scorecard scored before a classifier, universe-manifest or sleeve-policy
    change describes a different estimator, so its verdict does not transfer.
    Until one matches, every cell publishes ``NOT_SCORED`` with a null
    ``scorecard_id`` — the absence of a verdict, never a claim that the
    estimate failed.
    """
    if scorecard is None:
        return Validation(None, {}, "no MARK-4 scorecard was available at publication")
    if isinstance(scorecard, (str, Path)):
        path = Path(scorecard)
        if not path.exists():
            return Validation(None, {}, f"{path} does not exist, so no sleeve verdict is available")
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DataError(f"{path}: cannot read the MARK-4 scorecard: {exc}") from exc
    else:
        document = dict(scorecard)
    block = document.get("sleeves")
    if not isinstance(block, Mapping) or not block:
        return Validation(None, {}, "the MARK-4 scorecard holds no sleeve block")
    if block.get("status") != "SCORED":
        return Validation(
            None,
            {},
            "the MARK-4 scorecard did not score the sleeves: "
            f"{block.get('status')} ({block.get('reason')})",
        )
    expected = {
        "method_version": policy.method_version,
        "manifest_id": manifest_id(
            None if entries is None else tuple(entries) + (benchmark_sleeve(),)
        ),
        "benchmark": BENCHMARK,
        "horizon_days": policy.horizon,
        "classifier_model_version": classifier_version,
    }
    mismatched = [
        f"{name} {block.get(name)!r} != {wanted!r}"
        for name, wanted in expected.items()
        if block.get(name) != wanted
    ]
    if mismatched:
        return Validation(
            None,
            {},
            "the MARK-4 scorecard does not match this publication: " + "; ".join(mismatched),
        )
    statuses = block.get("validation_status", {})
    if not isinstance(statuses, Mapping):
        raise DataError("the MARK-4 scorecard's validation_status is not a mapping")
    unknown = sorted({str(status) for status in statuses.values()} - set(_VALIDATION))
    if unknown:
        raise DataError(f"the MARK-4 scorecard carries unknown status(es): {', '.join(unknown)}")
    return Validation(
        block.get("scorecard_id"),
        {str(ticker): str(status) for ticker, status in statuses.items()},
        f"the MARK-4 scorecard {block.get('scorecard_id')} matches this publication",
    )


# --- the archived labels ---------------------------------------------------


@dataclass(frozen=True)
class Archive:
    """The published ``US_EQ`` label history one publication conditions on."""

    sessions: tuple[date, ...]
    labels: tuple[str, ...]
    model_version: str

    def __post_init__(self) -> None:
        length = len(self.sessions)
        if length == 0:
            raise DataError("the US_EQ label archive is empty")
        if len(self.labels) != length:
            raise DataError("the US_EQ label archive's labels do not cover its sessions")
        if any(later <= earlier for earlier, later in zip(self.sessions, self.sessions[1:])):
            raise DataError("the US_EQ label archive is not strictly ordered by session")
        unknown = sorted({label for label in self.labels if label not in REGIMES})
        if unknown:
            raise DataError(
                "the US_EQ label archive carries a label outside the §2 enum: "
                + ", ".join(unknown)
            )
        expected = calendar_sessions("NYSE", self.sessions[0], self.sessions[-1])
        if list(expected) != list(self.sessions):
            missing = sorted(set(expected) - set(self.sessions))
            extra = sorted(set(self.sessions) - set(expected))
            raise DataError(
                f"the US_EQ label archive is not the NYSE calendar from {self.sessions[0]} "
                f"to {self.sessions[-1]}: "
                + (f"missing {missing[0]}" if missing else "")
                + ("; " if missing and extra else "")
                + (f"not a session {extra[0]}" if extra else "")
            )

    def position(self, day: date) -> int | None:
        index = bisect_left(self.sessions, day)
        if index < len(self.sessions) and self.sessions[index] == day:
            return index
        return None


def archived_labels(
    records: Iterable, *, version: str, as_of: date
) -> Archive:
    """The current version's published ``US_EQ`` rows, up to and including ``as_of``.

    The label for an origin is the one this version published for it, carried
    forward unchanged: the monthly refit that produced it is never replayed
    against a later model (scope spec §3, "Maturity").
    """
    chosen: dict[date, object] = {}
    for record in records:
        if record.market != CONDITIONING_MARKET or record.model_version != version:
            continue
        if record.as_of_date > as_of:
            continue
        chosen[record.as_of_date] = record
    if not chosen:
        raise DataError(
            f"no published {CONDITIONING_MARKET} label under model version {version}"
        )
    ordered = sorted(chosen.values(), key=lambda record: record.as_of_date)
    return Archive(
        tuple(record.as_of_date for record in ordered),
        tuple(record.label for record in ordered),
        version,
    )


# --- the cell sweep --------------------------------------------------------


@dataclass
class _Sample:
    """One regime's matured paired windows, maintained in origin order."""

    absolute: list[float] = field(default_factory=list)
    excess: list[float] = field(default_factory=list)
    sum_absolute: float = 0.0
    sum_excess: float = 0.0
    count: int = 0
    disjoint: int = 0
    last_exit: int | None = None

    def add(self, source: int, absolute: float, excess: float, policy: SleevePolicy) -> None:
        insort(self.absolute, absolute)
        insort(self.excess, excess)
        self.sum_absolute += absolute
        self.sum_excess += excess
        self.count += 1
        entry = source + policy.lag
        if self.last_exit is None or entry >= self.last_exit:
            self.disjoint += 1
            self.last_exit = source + policy.target_offset

    def publishes(self, policy: SleevePolicy) -> bool:
        return (
            self.count >= policy.minimum_windows
            and self.disjoint >= policy.minimum_disjoint
        )


@dataclass(frozen=True)
class Cell:
    """One regime's published values at one origin."""

    regime: str
    exp_ret_1m: float | None
    ret_1m_p10: float | None
    ret_1m_p90: float | None
    exp_excess_1m: float | None
    excess_1m_p10: float | None
    excess_1m_p90: float | None
    n: int
    n_disjoint: int
    published: bool


@dataclass(frozen=True)
class Sweep:
    """Per-origin cells for one sleeve, on the panel's session axis."""

    ticker: str
    cells: Mapping[str, tuple[Cell, ...]]

    def at(self, origin: int) -> Mapping[str, Cell]:
        return {regime: cells[origin] for regime, cells in self.cells.items()}


def sweep(
    panel: Panel, axis: SleeveAxis, policy: SleevePolicy = DEFAULT_POLICY
) -> Sweep:
    """Every regime's cell at every origin, in one pass over the axis.

    The reference implementation is :func:`market_regime.sleeve_forecast.cell_estimate`,
    which walks the matured sample per origin. This is the same arithmetic in
    O(n log n): windows mature in origin order, so each one is inserted once into
    a sorted sample per regime and the quantiles are read off that sample. A test
    asserts the two agree at every origin, in every regime.
    """
    length = len(panel.sessions)
    absolute_targets = forward_targets(axis.adjusted, lag=policy.lag, horizon=policy.horizon)
    benchmark_targets = forward_targets(
        panel.benchmark, lag=policy.lag, horizon=policy.horizon
    )
    excess = excess_targets(absolute_targets, benchmark_targets)
    eligible_from = panel.first_eligible(axis)
    samples = {regime: _Sample() for regime in REGIMES}
    cells: dict[str, list[Cell]] = {regime: [] for regime in REGIMES}
    for index in range(length):
        source = index - policy.target_offset
        if (
            source >= 0
            and source >= eligible_from
            and panel.labels[source] in REGIMES
            and np.isfinite(excess[source])
        ):
            samples[panel.labels[source]].add(
                source, float(absolute_targets[source]), float(excess[source]), policy
            )
        for regime in REGIMES:
            sample = samples[regime]
            published = sample.publishes(policy)
            cells[regime].append(
                Cell(
                    regime=regime,
                    exp_ret_1m=sample.sum_absolute / sample.count if published else None,
                    ret_1m_p10=_quantile(sample.absolute, 0.10) if published else None,
                    ret_1m_p90=_quantile(sample.absolute, 0.90) if published else None,
                    exp_excess_1m=sample.sum_excess / sample.count if published else None,
                    excess_1m_p10=_quantile(sample.excess, 0.10) if published else None,
                    excess_1m_p90=_quantile(sample.excess, 0.90) if published else None,
                    n=sample.count,
                    n_disjoint=sample.disjoint,
                    published=published,
                )
            )
    return Sweep(axis.ticker, {regime: tuple(cells[regime]) for regime in REGIMES})


def sweep_reference(
    panel: Panel, axis: SleeveAxis, policy: SleevePolicy = DEFAULT_POLICY
) -> Sweep:
    """The same cells from the estimator's reference sample builder.

    Kept next to :func:`sweep` so the incremental pass can be checked against a
    second implementation without reaching into the estimator's private helpers
    from a test. The sample is the estimator's own matured-origin rule applied to
    the *excess* path — the paired sample §3 requires — and both bands are read
    off that one sample with numpy's linear quantile.
    """
    absolute_targets = forward_targets(axis.adjusted, lag=policy.lag, horizon=policy.horizon)
    benchmark_targets = forward_targets(
        panel.benchmark, lag=policy.lag, horizon=policy.horizon
    )
    excess = excess_targets(absolute_targets, benchmark_targets)
    eligible_from = panel.first_eligible(axis)
    cells: dict[str, list[Cell]] = {regime: [] for regime in REGIMES}
    for origin in range(len(panel.sessions)):
        for regime in REGIMES:
            chosen = matured_origins(
                excess, panel.labels, origin, regime, policy, eligible_from=eligible_from
            )
            disjoint = disjoint_origins(chosen, lag=policy.lag, horizon=policy.horizon)
            published = (
                len(chosen) >= policy.minimum_windows
                and disjoint >= policy.minimum_disjoint
            )
            absolute = np.asarray([absolute_targets[source] for source in chosen], dtype=float)
            paired = np.asarray([excess[source] for source in chosen], dtype=float)
            cells[regime].append(
                Cell(
                    regime=regime,
                    exp_ret_1m=float(absolute.mean()) if published else None,
                    ret_1m_p10=float(np.quantile(absolute, 0.10)) if published else None,
                    ret_1m_p90=float(np.quantile(absolute, 0.90)) if published else None,
                    exp_excess_1m=float(paired.mean()) if published else None,
                    excess_1m_p10=float(np.quantile(paired, 0.10)) if published else None,
                    excess_1m_p90=float(np.quantile(paired, 0.90)) if published else None,
                    n=len(chosen),
                    n_disjoint=disjoint,
                    published=published,
                )
            )
    return Sweep(axis.ticker, {regime: tuple(cells[regime]) for regime in REGIMES})


# --- the plan --------------------------------------------------------------


@dataclass(frozen=True)
class Run:
    """What one sleeve publication did, and what it left out."""

    as_of: date
    published_at: datetime
    cells: list[Record]
    added: int
    drift: list[Drift]
    withheld: list[tuple[str, str]]
    notes: list[str]
    # True when the publication itself failed rather than simply having nothing to
    # publish: the market half still publishes, and the run exits non-zero.
    failed: bool = False

    @property
    def exit_code(self) -> int:
        """Non-zero when a feed or the publication itself failed for this session."""
        return int(self.failed or bool(self.withheld))


@dataclass(frozen=True)
class Plan:
    """A computed sleeve publication, before any file is written."""

    run: Run
    history: list[Record] | None
    latest: list[Record]


def unavailable(
    *, as_of: date, published_at: datetime, reason: str, failed: bool = False
) -> Plan:
    """A withheld sleeve view: no numbers, no history write, the reason kept.

    ``failed`` is false for a view that had nothing to publish — no sleeve inputs
    in the store, or no same-date conditioning label — because that is a state of
    the deployment, not a defect. A publication that raised is ``failed`` and the
    run exits non-zero.
    """
    return Plan(
        Run(
            as_of=as_of,
            published_at=published_at,
            cells=[],
            added=0,
            drift=[],
            withheld=[],
            notes=[f"sleeves: withheld, {reason}"],
            failed=failed,
        ),
        None,
        [],
    )


def _spot_values(
    rows: Iterable,
    as_of: date,
    entries: Sequence[Sleeve],
    known_at: datetime,
) -> dict[str, dict[date, float]]:
    """The adjusted closes a run at ``known_at`` knew, on their own sessions.

    This is a vintage read, not a coverage read. The store keeps every
    ``(series, date, retrieved_at)`` version, so a correction (including one that
    arrives with a corporate action) is a *new version* of an old print, and a
    replay must not see a version retrieved after its run. ``held_versions`` is the
    point-in-time reader the sleeve ingestion uses: it takes the newest version of
    each print retrieved at or before ``known_at`` and drops every later one.
    """
    held = held_versions(list(rows), as_of, known_at=known_at)
    return {
        entry.ticker: {
            day: float(observation.value)
            for day, observation in held.get(entry.adjusted, {}).items()
        }
        for entry in entries
    }


def _quantile(sorted_values: Sequence[float], q: float) -> float:
    """Linear interpolation at zero-indexed position ``(n-1)q`` (scope spec §3)."""
    position = (len(sorted_values) - 1) * q
    low = int(position)
    high = min(low + 1, len(sorted_values) - 1)
    weight = position - low
    return float(sorted_values[low] + (sorted_values[high] - sorted_values[low]) * weight)


def plan_sleeves(
    store: CsvStore,
    directory: Path,
    *,
    records: Iterable,
    as_of: date,
    published_at: datetime,
    version: str,
    known_at: datetime | None = None,
    withheld_markets: Mapping[str, str] | Sequence[tuple[str, str]] = (),
    scorecard: Mapping | Path | str | None = DEFAULT_SCORECARD,
    policy: SleevePolicy = DEFAULT_POLICY,
    entries: Sequence[Sleeve] | None = None,
) -> Plan:
    """Compute the sleeve cells for every archived session up to ``as_of``.

    ``records`` is the merged market history under the run's model version; the
    sleeve cells condition on its ``US_EQ`` rows. The whole history is recomputed
    on every run so a revised input is *visible* as drift, and the published rows
    win; a run appends only the sessions the history does not hold yet. Nothing is
    written here: :func:`write_sleeves` does that under the market publisher's
    lock, so both files are one release.

    ``known_at`` is the instant the run knew its data — the live run's retrieval
    instant, or the 19:00 New York cutoff of the simulated session for a replay.
    Prices are read as of that instant, so a version of an old print retrieved
    later (a correction, or the re-adjusted path behind a corporate action) cannot
    reach a replay. It defaults to ``published_at``, which is what a live run
    needs: everything in the store was retrieved before the files were written.
    The snapshot identity uses the same instant, so it names the download the
    prices came from.
    """
    if known_at is None:
        known_at = published_at
    if known_at.utcoffset() is None:
        raise ValueError("known_at must include a timezone")
    if policy.horizon != HORIZON_DAYS or policy.lag != 1:
        raise DataError(
            f"the published cell is the {HORIZON_DAYS}-session target from the next close "
            f"(s+1 to s+22); the policy's {policy.lag}/{policy.horizon} is a research variant "
            "and cannot be published under §3"
        )
    reason = dict(withheld_markets).get(CONDITIONING_MARKET)
    if reason is not None:
        return unavailable(
            as_of=as_of,
            published_at=published_at,
            reason=f"the {CONDITIONING_MARKET} label for {as_of} was withheld: {reason}",
        )
    try:
        archive = archived_labels(records, version=version, as_of=as_of)
    except DataError as exc:
        return unavailable(as_of=as_of, published_at=published_at, reason=str(exc))
    if archive.position(as_of) is None:
        return unavailable(
            as_of=as_of,
            published_at=published_at,
            reason=f"no published {CONDITIONING_MARKET} label for {as_of}, so the sleeve "
            "view has no conditioning state",
        )

    universe = tuple(
        entry for entry in (entries if entries is not None else sleeve_universe())
        if entry.series is not benchmark_sleeve().series
    )
    if not universe:
        raise DataError("the sleeve publication needs at least one sleeve")
    registry = universe + (benchmark_sleeve(),)
    rows = store.read()
    prices = _spot_values(rows, as_of, registry, known_at)
    if not any(prices[entry.ticker] for entry in universe):
        return unavailable(
            as_of=as_of,
            published_at=published_at,
            reason="the store holds no US equity sleeve adjusted closes",
        )

    validation_view = validation(
        scorecard, classifier_version=version, policy=policy, entries=universe
    )
    absent = {entry.ticker for entry in registry if not prices[entry.ticker]}
    panel = build_panel(
        sessions=archive.sessions,
        labels=archive.labels,
        prices=prices,
        entries=universe,
        benchmark=BENCHMARK,
        absent=absent,
    )
    sweeps = {axis.ticker: sweep(panel, axis, policy) for axis in panel.sleeves}

    # The live view of the run's own session, checked against the §A.1 rules: the
    # close must have been released by the run's instant, it must be that session's
    # close (never forward filled), and a SPY failure takes every live sleeve with it.
    # Historical rows use price presence on their own session, on the vintage read
    # above, which is what the store can prove about each of those sessions.
    data_dir = store.path.parent
    snapshots = SnapshotStore(data_dir).read()
    identities_by_series = held_snapshots(snapshots, as_of, known_at=known_at)
    identities = {
        entry.ticker: identities_by_series.get(entry.adjusted) or UNRECORDED_SNAPSHOT
        for entry in universe
    }
    live_origin = archive.position(as_of)
    benchmark_live = np.isfinite(panel.benchmark[live_origin])
    live_failure: dict[str, str] = {}
    for axis in panel.sleeves:
        entry = axis.sleeve
        if entry.status_on(as_of) is not SleeveStatus.AVAILABLE:
            continue
        if entry.released_at(as_of) > known_at:
            live_failure[axis.ticker] = (
                f"the {as_of} close was not released by {known_at.isoformat()}, so the "
                "run cannot use it (Catalogue §A.1)"
            )
        elif not benchmark_live:
            live_failure[axis.ticker] = (
                f"the {BENCHMARK} benchmark has no adjusted close on {as_of}"
            )
        elif not np.isfinite(axis.adjusted[live_origin]):
            live_failure[axis.ticker] = (
                f"{axis.ticker} has no adjusted close on {as_of}; a same-day close is "
                "required and is never forward filled"
            )

    existing = read_history(directory / HISTORY_CSV)
    published = {key(record): record for record in existing}
    method_version = policy.method_version
    computed: list[Record] = []
    for origin, day in enumerate(archive.sessions):
        for axis in panel.sleeves:
            computed.extend(
                _cells(
                    archive,
                    panel,
                    axis,
                    origin,
                    sweeps[axis.ticker],
                    validation=validation_view,
                    version=version,
                    method_version=method_version,
                    published_at=published_at,
                    identities=identities,
                    live_failure=live_failure if day == as_of else {},
                    published=published,
                    always=as_of,
                )
            )
    merge = merge_history(computed, existing)
    cells = sorted(
        (record for record in computed if record.as_of_date == as_of), key=_order
    )
    notes = _notes(merge, cells, validation_view, live_failure)
    failed = [(ticker, reason) for ticker, reason in sorted(live_failure.items())]
    run = Run(
        as_of=as_of,
        published_at=published_at,
        cells=cells,
        added=len(merge.added),
        drift=merge.drift,
        withheld=failed,
        notes=notes,
    )
    return Plan(run, merge.merged, cells)


def _notes(
    merge: Merge,
    cells: Sequence[Record],
    validation_view: Validation,
    live_failure: Mapping[str, str],
) -> list[str]:
    notes: list[str] = [f"sleeves: {validation_view.note}"]
    if merge.drift:
        first = merge.drift[0]
        notes.append(
            f"sleeves: {len(merge.drift)} published cell(s) disagree with this recompute and "
            f"were left as published (first {first.describe()}); a revised input cannot "
            "rewrite the sleeve history"
        )
    unavailable = [
        record for record in cells if record.estimate_status == "INPUT_UNAVAILABLE"
    ]
    if unavailable:
        notes.append(
            f"sleeves: {len(unavailable)} of {len(cells)} cell(s) on {cells[0].as_of_date} "
            "are INPUT_UNAVAILABLE"
        )
    by_reason: dict[str, list[str]] = {}
    for ticker, reason in live_failure.items():
        by_reason.setdefault(reason, []).append(ticker)
    for reason, tickers in sorted(by_reason.items(), key=lambda pair: pair[1][0]):
        notes.append(
            f"sleeves: {' '.join(sorted(tickers))} unavailable on the run's session: {reason}"
        )
    return notes


def _unchanged(previous: Record, values: tuple) -> bool:
    return all(
        same(getattr(previous, name), value)
        for name, value in zip(ANALYTICAL_FIELDS, values)
    )


def _values(
    archive: Archive,
    panel: Panel,
    axis: SleeveAxis,
    origin: int,
    cells: Mapping[str, Cell],
    live_failure: Mapping[str, str],
) -> tuple[tuple, ...]:
    """The analytical values of one sleeve's three cells, without building records."""
    day = archive.sessions[origin]
    entry = axis.sleeve
    lifecycle = entry.status_on(day)
    absent = live_failure.get(entry.ticker) or (
        None
        if np.isfinite(axis.adjusted[origin]) and np.isfinite(panel.benchmark[origin])
        else "no sleeve or benchmark close on this session"
    )
    out = []
    for regime in REGIMES:
        cell = cells[regime]
        if lifecycle is SleeveStatus.AVAILABLE and absent is None and cell.published:
            status = "AVAILABLE"
            absolute = (cell.exp_ret_1m, cell.ret_1m_p10, cell.ret_1m_p90)
            excess = (cell.exp_excess_1m, cell.excess_1m_p10, cell.excess_1m_p90)
            windows: int | None = cell.n
            disjoint: int | None = cell.n_disjoint
        else:
            absolute = (None, None, None)
            excess = (None, None, None)
            if lifecycle is SleeveStatus.PRE_INCEPTION:
                status, windows, disjoint = "PRE_INCEPTION", cell.n, cell.n_disjoint
            elif lifecycle is SleeveStatus.INACTIVE:
                status, windows, disjoint = "INACTIVE", cell.n, cell.n_disjoint
            elif absent is not None:
                status, windows, disjoint = "INPUT_UNAVAILABLE", None, None
            else:
                status, windows, disjoint = "INSUFFICIENT_HISTORY", cell.n, cell.n_disjoint
        out.append(
            (
                entry.group.value,
                CONDITIONING_MARKET,
                regime,
                archive.labels[origin],
                BENCHMARK,
                HORIZON_DAYS,
                ESTIMATOR,
                absolute[0],
                absolute[1],
                absolute[2],
                excess[0],
                excess[1],
                excess[2],
                windows,
                disjoint,
                status,
            )
        )
    return tuple(out)


def _record(
    day: date,
    entry: Sleeve,
    values: tuple,
    *,
    validation: Validation,
    version: str,
    method_version: str,
    published_at: datetime,
    input_snapshot_id: str,
) -> Record:
    """One cell's row, one value per §3 field."""
    if len(values) != len(ANALYTICAL_FIELDS):
        raise AssertionError("the analytical value tuple and the field list disagree")
    status = values[ANALYTICAL_FIELDS.index("estimate_status")]
    scored = validation.status(entry.ticker) != NOT_SCORED
    return Record(
        as_of_date=day,
        sleeve=entry.ticker,
        sleeve_group=values[0],
        conditioning_market=values[1],
        conditioning_regime=values[2],
        current_regime=values[3],
        benchmark=values[4],
        horizon_days=values[5],
        estimator=values[6],
        exp_ret_1m=values[7],
        ret_1m_p10=values[8],
        ret_1m_p90=values[9],
        exp_excess_1m=values[10],
        excess_1m_p10=values[11],
        excess_1m_p90=values[12],
        n=values[13],
        n_disjoint=values[14],
        estimate_status=status,
        forecast_validated=validation.passed(entry.ticker),
        validation_status=validation.status(entry.ticker),
        # §3: null until a matching scorecard scores this sleeve.
        scorecard_id=validation.scorecard_id if scored else None,
        model_version=version,
        sleeve_method_version=method_version,
        input_snapshot_id=input_snapshot_id,
        published_at=published_at,
    )


def _cells(
    archive: Archive,
    panel: Panel,
    axis: SleeveAxis,
    origin: int,
    sweep: Sweep,
    *,
    validation: Validation,
    version: str,
    method_version: str,
    published_at: datetime,
    identities: Mapping[str, str],
    live_failure: Mapping[str, str],
    published: Mapping[tuple[date, str, str], Record],
    always: date,
) -> list[Record]:
    """The three cells of one sleeve at one origin, skipping rows that cannot change.

    A recompute runs over the whole history so a revised input is visible, but a
    row that already matches the published one is not rebuilt: the steady-state
    nightly compares values instead of allocating the whole history. The run's own
    session is always built, because it is the view ``latest_sleeves.json`` needs.
    """
    day = archive.sessions[origin]
    entry = axis.sleeve
    rows: list[Record] = []
    for values in _values(archive, panel, axis, origin, sweep.at(origin), live_failure):
        previous = published.get((day, entry.ticker, values[2]))
        if day != always and previous is not None and _unchanged(previous, values):
            continue
        rows.append(
            _record(
                day,
                entry,
                values,
                validation=validation,
                version=version,
                method_version=method_version,
                published_at=published_at,
                input_snapshot_id=identities.get(entry.ticker, UNRECORDED_SNAPSHOT),
            )
        )
    return rows


def write_sleeves(plan: Plan, directory: Path) -> None:
    """Write the sleeve files for a plan, history first and the latest view last."""
    if plan.history is not None:
        write_history(plan.history, directory)
    write_latest(plan.latest, directory)
