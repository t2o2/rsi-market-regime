"""Publish the daily regime signal: ``latest.json`` and the append-only history.

Spec §3 fixes the output form: one machine-readable record per market and date,
in ``latest.json`` for the current session and in ``history.csv`` /
``history.parquet`` for the whole published record. This module owns the second
half of that contract — the files, their types, and what a rerun may and may not
change. The labels themselves come from :mod:`market_regime.regime`.

Three rules decide the behaviour here, and each has a test:

- **Published history is never edited in place.** A row that is already out
  keeps its values and its ``published_at``. A daily run appends the sessions it
  has not published yet and touches nothing else.
- **A recompute is a new ``model_version``.** If a run would produce different
  values for a row already published under the *same* model version, the input
  changed underneath a fixed model. That market is withheld and the run exits
  non-zero, naming the first offending date, rather than rewriting the row: bump
  ``regime.MODEL_RELEASE`` so the recompute is its own version and both stay in
  the file, or publish into a fresh ``--out-dir``. The other markets still
  publish.
- **Nothing is published before its data is final.** A session is eligible only
  once its 19:00 New York cutoff has passed, the same rule ingestion uses.

``published_at`` is when the row entered the published files, not the session it
describes. A first backfill therefore stamps the whole history with one
timestamp, and that is the honest reading: nobody could have read those rows
earlier. A row-level vintage of *inputs* is a separate problem (see the README's
reproducibility note) and is not claimed here.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import pyarrow as pa
import pyarrow.parquet as pq

from . import sealed_log, sleeve_signal
from .calendars import PUBLICATION_CUTOFF, last_completed_session
from .classify import selection
from .regime import (
    DEFAULT_CONFIG,
    FIELDS,
    MARKET_BY_NAME,
    Config,
    MarketLabels,
    MarketSpec,
    ModelCache,
    Record,
    fit_markets,
    label_market,
    load_observations,
    refit_plan,
)
from .segments import SEALED_END
from .sources import DataError
from .storage import CsvStore, writer_lock

# Bumped when the layout of the files below changes shape, so a consumer (MARK-6)
# can refuse a version it does not know.
SCHEMA_VERSION = 1

DEFAULT_DATA_DIR = Path("data/raw")
DEFAULT_OUT_DIR = Path("output")
# The fitted-model cache beside the published files. Derived from the whole
# stored history, so the scheduled job deletes it instead of caching it
# (``market_regime.daily.prune``).
MODEL_CACHE = ".models"
LATEST = "latest.json"
HISTORY_CSV = "history.csv"
HISTORY_PARQUET = "history.parquet"
# Publication order: each file is replaced atomically, and latest.json goes last
# so a reader never sees the pointer before the history it describes.
FILES = (HISTORY_CSV, HISTORY_PARQUET, LATEST)
# How long a run waits for another run's lock on the same output directory before
# giving up without writing. Ten minutes covers a full backfill and still bounds a
# stuck holder; ``--lock-timeout`` is the knob, mostly for tests.
LOCK_TIMEOUT = 600.0

# The two fields MARK-4 owns. Until it publishes an evaluation report there is no
# estimator to name and nothing has been validated, so they are published as
# unset and false. That is not a claim the estimate failed: it is the absence of
# a verdict, and ``latest.json``'s notes say so.
UNVALIDATED_ESTIMATOR = None
UNVALIDATED_FLAG = False

# Exactly the nullable columns of ``_SCHEMA``: reading is as strict as writing, so
# an empty cell in a hand-edited history fails loudly instead of turning into None.
_NULLABLE = frozenset(("previous_label", "hist_ret_1m_label", "headline_estimator", "close", "published_at"))
_DATE_FIELDS = frozenset(("as_of_date", "fit_date"))
_INT_FIELDS = frozenset(("days_in_regime", "hist_n_label", "horizon_days"))
_BOOL_FIELDS = frozenset(("ambiguous", "forecast_validated"))
_TEXT_FIELDS = frozenset(("market", "label", "previous_label", "headline_estimator", "model_version"))

_SCHEMA = pa.schema(
    [
        pa.field("as_of_date", pa.date32(), nullable=False),
        pa.field("market", pa.string(), nullable=False),
        pa.field("label", pa.string(), nullable=False),
        pa.field("confidence", pa.float64(), nullable=False),
        pa.field("ambiguous", pa.bool_(), nullable=False),
        pa.field("p_bull", pa.float64(), nullable=False),
        pa.field("p_bear", pa.float64(), nullable=False),
        pa.field("p_turbulent", pa.float64(), nullable=False),
        pa.field("days_in_regime", pa.int64(), nullable=False),
        pa.field("previous_label", pa.string(), nullable=True),
        pa.field("exp_ret_1m", pa.float64(), nullable=False),
        pa.field("ret_1m_p10", pa.float64(), nullable=False),
        pa.field("ret_1m_p90", pa.float64(), nullable=False),
        pa.field("hist_ret_1m_label", pa.float64(), nullable=True),
        pa.field("hist_n_label", pa.int64(), nullable=False),
        pa.field("headline_estimator", pa.string(), nullable=True),
        pa.field("forecast_validated", pa.bool_(), nullable=False),
        pa.field("horizon_days", pa.int64(), nullable=False),
        pa.field("close", pa.float64(), nullable=True),
        pa.field("model_version", pa.string(), nullable=False),
        pa.field("fit_date", pa.date32(), nullable=False),
        pa.field("published_at", pa.timestamp("us", tz="UTC"), nullable=False),
    ]
)
assert tuple(field.name for field in _SCHEMA) == FIELDS, "the parquet schema must follow spec §3"


@dataclass(frozen=True)
class Run:
    """One publication: what went out, and what was left out."""

    as_of: date
    published_at: datetime
    model_version: str
    records: list[Record]
    withheld: list[tuple[str, str]]
    notes: list[str]
    added: int
    # The sleeve half of §3, published as one release with the market rows. None
    # when ``--no-sleeves`` asked for the market files only.
    sleeves: sleeve_signal.Run | None = None

    @property
    def exit_code(self) -> int:
        sleeve_failure = 0 if self.sleeves is None else self.sleeves.exit_code
        return int(bool(self.withheld) or bool(sleeve_failure))


def load_markets(
    store: CsvStore,
    specs: tuple[MarketSpec, ...] | list[MarketSpec],
    as_of: date,
) -> tuple[dict[str, tuple], list[tuple[str, str]]]:
    """Read every market's observations, keeping the failures instead of stopping."""
    loaded: dict[str, tuple] = {}
    failures: list[tuple[str, str]] = []
    for spec in specs:
        try:
            built, closes, notes = load_observations(store, spec, as_of)
            if not refit_plan(built.dates, spec.minimum_history_years):
                raise DataError(
                    f"{spec.market}: {len(built.dates)} observations are not enough for a "
                    f"{spec.minimum_history_years}-year first fit"
                )
            loaded[spec.market] = (built, closes, notes)
        except DataError as exc:
            failures.append((spec.market, str(exc)))
    return loaded, failures


def stamp(labels: MarketLabels, published_at: datetime, model_version: str) -> list[Record]:
    """Stamp a labelled run as published at one instant."""
    return [
        replace(
            record,
            headline_estimator=UNVALIDATED_ESTIMATOR,
            forecast_validated=UNVALIDATED_FLAG,
            model_version=model_version,
            published_at=published_at,
        )
        for record in labels.records
    ]


# --- serialisation -------------------------------------------------------


def text(value) -> str:
    """One field as it appears in ``history.csv`` — JSON-compatible scalars."""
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


def read_history(path: Path) -> list[Record]:
    """Read a published ``history.csv``, refusing anything but the exact schema."""
    if not path.exists():
        return []
    records: list[Record] = []
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle, strict=True)
        header = tuple(next(reader, []))
        if header != FIELDS:
            raise DataError(f"{path} schema drift: unexpected history columns")
        try:
            for cells in reader:
                if len(cells) != len(FIELDS):
                    raise ValueError(f"expected {len(FIELDS)} cells, found {len(cells)}")
                records.append(Record(**{name: _parse(name, cell) for name, cell in zip(FIELDS, cells)}))
        except (csv.Error, ValueError) as exc:
            raise DataError(f"{path} row {reader.line_num}: {exc}") from exc
    return records


def merge_history(
    computed: list[Record], existing: list[Record]
) -> tuple[list[Record], list[Record]]:
    """Append the rows that are new; refuse to move a row already published.

    Returns the merged history and, separately, the rows this run appended, so the
    publisher can say how much of a gap it just filled.

    A row is identified by ``(as_of_date, market, model_version)``. ``published_at``
    is not part of the comparison: a recompute naturally stamps a new time, and it
    never makes a published row newer than it is.
    """
    def key(record: Record) -> tuple[date, str, str]:
        return (record.as_of_date, record.market, record.model_version)

    published = {key(record): record for record in existing}
    for record in computed:
        previous = published.get(key(record))
        if previous is None:
            continue
        before, after = row(previous), row(record)
        before.pop("published_at"), after.pop("published_at")
        if before != after:
            raise DataError(
                f"{record.as_of_date} {record.market} was already published under model version "
                f"{record.model_version} and the recompute disagrees with it. Published history is "
                f"point-in-time: bump MODEL_RELEASE in regime.py so the recompute is a new version, "
                f"or publish into a fresh --out-dir. This market was withheld."
            )
    added = [record for record in computed if key(record) not in published]
    # Deterministic order, so a rerun is a byte-for-byte no-op and a diff shows
    # only what really moved.
    merged = sorted(existing + added, key=key)
    return merged, added


# --- files ---------------------------------------------------------------


def _temporary(path: Path) -> Path:
    handle = NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-", delete=False)
    handle.close()
    return Path(handle.name)


def write_history(records: list[Record], directory: Path) -> None:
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


def _json(value):
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


def envelope(run: Run) -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "as_of_date": run.as_of.isoformat(),
        "published_at": run.published_at.isoformat(),
        "model_version": run.model_version,
        "records": [{name: _json(getattr(record, name)) for name in FIELDS} for record in run.records],
        "withheld": [{"market": market, "reason": reason} for market, reason in run.withheld],
        "notes": run.notes,
    }


def write_latest(run: Run, directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / LATEST
    temporary = _temporary(destination)
    try:
        with temporary.open("w", encoding="utf-8") as handle:
            json.dump(envelope(run), handle, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)


# --- the run --------------------------------------------------------------


def run_notes(
    specs: tuple[MarketSpec, ...] | list[MarketSpec],
    labelled: list[MarketLabels],
    withheld: list[tuple[str, str]],
) -> list[str]:
    """Standing caveats a consumer should read next to the records."""
    notes: list[str] = []
    notes.append(
        "forecast: headline_estimator is unset and forecast_validated is false because MARK-4 has "
        "published no evaluation report; the estimate is unvalidated, not rejected"
    )
    for labels in labelled:
        notes.extend(labels.notes)
    notes.extend(f"{market}: withheld, {reason}" for market, reason in withheld)
    return notes


def catch_up_notes(added: list[Record]) -> list[str]:
    """Say so when a run filled a gap instead of publishing one new session.

    The publisher always recomputes the whole history, so a day or a week of
    missed runs costs nothing but a larger append. That is worth reporting: a
    reader of ``latest.json`` should be able to tell that five sessions appeared
    at once, and on which dates.
    """
    sessions: dict[str, list[date]] = {}
    for record in added:
        sessions.setdefault(record.market, []).append(record.as_of_date)
    notes: list[str] = []
    for market, days in sorted(sessions.items()):
        if len(days) > 1:
            days = sorted(days)
            notes.append(
                f"{market}: catch-up published {len(days)} sessions, {days[0]} to {days[-1]}"
            )
    return notes


def publish(
    store: CsvStore,
    directory: Path,
    specs: tuple[MarketSpec, ...] | list[MarketSpec],
    *,
    as_of: date,
    now: datetime,
    config: Config = DEFAULT_CONFIG,
    model_version: str | None = None,
    workers: int = 1,
    write: bool = True,
    lock_timeout: float | None = LOCK_TIMEOUT,
    sleeves: bool = True,
    scorecard: Path | str | None = sleeve_signal.DEFAULT_SCORECARD,
    known_at: datetime | None = None,
) -> Run:
    """Label every market for ``as_of`` and publish the signal files.

    The sleeve cells of spec §3 are published by the same call, under the same
    lock, as one release with the market rows: the sleeve history is written after
    the market history and before ``latest.json``. ``sleeves=False`` publishes the
    market files alone.

    ``known_at`` bounds the price vintages the sleeve cells may read; it defaults
    to the publication instant, which is what a live run needs. A replay passes
    the simulated session's 19:00 New York cutoff so a version retrieved later
    cannot reach it (see ``sleeve_signal.plan_sleeves``).

    The cost of a run scales with what is new, not with the length of the history:
    the monthly fits come from ``ModelCache`` unless an input moved, and a band is
    simulated only for a row that is not published yet. Everything else — the
    filter, the labels, the expectations and the comparison against published rows
    — is recomputed in full on every run, so a revised input still surfaces.

    A run that writes takes the output directory's writer lock *before* it reads
    the published history, and holds it until ``latest.json`` is out. A second run
    therefore reads what the first one wrote and merges on top of it instead of
    erasing it, and a holder that never finishes makes it wait and then fail with
    ``LockTimeout`` rather than publish without the lock. ``--no-write`` writes
    nothing and takes no lock.
    """
    lock = writer_lock(directory / HISTORY_CSV, timeout=lock_timeout) if write else nullcontext()
    with lock:
        return _publish(
            store, directory, specs, as_of=as_of, now=now, config=config,
            model_version=model_version, workers=workers, write=write,
            sleeves=sleeves, scorecard=scorecard, known_at=known_at,
        )


def _publish(
    store: CsvStore,
    directory: Path,
    specs: tuple[MarketSpec, ...] | list[MarketSpec],
    *,
    as_of: date,
    now: datetime,
    config: Config = DEFAULT_CONFIG,
    model_version: str | None = None,
    workers: int = 1,
    write: bool = True,
    sleeves: bool = True,
    scorecard: Path | str | None = sleeve_signal.DEFAULT_SCORECARD,
    known_at: datetime | None = None,
) -> Run:
    """Publish under the caller's lock; the public entry point is :func:`publish`."""
    if now.utcoffset() is None:
        raise ValueError("now must include a timezone")
    cutoff = last_completed_session(now)
    if as_of > cutoff:
        raise DataError(
            f"{as_of} is not a completed session: the "
            f"{PUBLICATION_CUTOFF.strftime('%H:%M')} New York cutoff has not passed "
            f"(latest completed session: {cutoff})"
        )
    version = model_version or config.model_version
    published_at = now.astimezone(UTC)
    existing = read_history(directory / HISTORY_CSV)

    loaded, withheld = load_markets(store, specs, as_of)
    cache = ModelCache(directory / MODEL_CACHE / version) if write else None
    models = fit_markets(
        [(spec, loaded[spec.market][0]) for spec in specs if spec.market in loaded],
        config=config,
        cache=cache,
        workers=workers,
    )

    # Rows of the current version are the ones whose published band may be reused.
    out = {
        (record.as_of_date, record.market): record
        for record in existing
        if record.model_version == version
    }
    labelled: list[MarketLabels] = []
    appended: list[Record] = []
    for spec in specs:
        if spec.market not in loaded:
            continue
        built, closes, market_notes = loaded[spec.market]
        try:
            labels = label_market(
                spec,
                built,
                closes,
                config=config,
                notes=market_notes,
                models=models[spec.market],
                published={
                    record.as_of_date: record
                    for (day, market), record in out.items()
                    if market == spec.market
                },
            )
            computed = stamp(labels, published_at, version)
            # Clean copy or withheld market: the disagreement is per market.
            _, added = merge_history(computed, existing)
        except DataError as exc:
            withheld.append((spec.market, str(exc)))
            continue
        labelled.append(labels)
        appended.extend(added)
        # Publish each market as it finishes rather than only at the end: a
        # backfill takes long enough to be interrupted, and the markets that are
        # done should not be thrown away with it.
        if write and added:
            write_history(
                sorted(
                    existing + appended,
                    key=lambda record: (record.as_of_date, record.market, record.model_version),
                ),
                directory,
            )

    merged = sorted(existing + appended, key=lambda record: (record.as_of_date, record.market, record.model_version))
    stored = {(record.as_of_date, record.market, record.model_version): record for record in merged}
    latest: list[Record] = []
    for labels in labelled:
        if not labels.records:
            continue
        newest = max(labels.records, key=lambda record: record.as_of_date)
        latest.append(stored[(newest.as_of_date, newest.market, version)])

    run = Run(
        as_of=as_of,
        published_at=published_at,
        model_version=version,
        records=latest,
        withheld=withheld,
        notes=run_notes(specs, labelled, withheld) + catch_up_notes(appended if existing else []),
        added=len(appended),
    )
    sleeve_plan = None
    if sleeves:
        try:
            sleeve_plan = sleeve_signal.plan_sleeves(
                store,
                directory,
                records=merged,
                as_of=as_of,
                published_at=published_at,
                version=version,
                known_at=known_at,
                withheld_markets=withheld,
                scorecard=scorecard,
            )
        except DataError as exc:
            sleeve_plan = sleeve_signal.unavailable(
                as_of=as_of,
                published_at=published_at,
                reason=f"the sleeve publication failed: {exc}",
                failed=True,
            )
        run = replace(
            run,
            notes=run.notes + sleeve_plan.run.notes,
            sleeves=sleeve_plan.run,
        )
    if write:
        write_history(merged, directory)
        if sleeve_plan is not None:
            # Sleeve history first, then the latest view; latest.json stays the very
            # last file so a reader never sees a pointer before its rows.
            sleeve_signal.write_sleeves(sleeve_plan, directory)
        write_latest(run, directory)
    return run


def main(argv: list[str] | None = None) -> int:
    """Run the command, keeping the sealed block out of a public log when asked.

    With ``MARKET_REGIME_SEALED_LOG`` set (the scheduled job sets it), the guard
    in :mod:`market_regime.sealed_log` rewrites every sealed date in the output
    as ``[sealed]``. A record published for a sealed session is summarised
    instead of printed: its label, confidence and band are the outcomes the
    window is sealed for, and a public log must not carry them.
    """
    with sealed_log.guard():
        return _main(argv)


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Publish the daily regime signal: latest.json plus history.csv and history.parquet."
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--markets", help=f"comma-separated subset of {', '.join(MARKET_BY_NAME)}")
    parser.add_argument(
        "--as-of", type=date.fromisoformat, help="last session to publish; defaults to the last completed NYSE session"
    )
    parser.add_argument(
        "--workers", type=int, default=0,
        help="processes for the monthly fits; 0 fits one process per market",
    )
    parser.add_argument("--no-write", action="store_true", help="print the summary without writing files")
    parser.add_argument(
        "--no-sleeves", action="store_true",
        help="publish the market files only, skipping the sleeve cells of spec §3",
    )
    parser.add_argument(
        "--scorecard", type=Path, default=sleeve_signal.DEFAULT_SCORECARD,
        help="MARK-4 scorecard that carries the sleeve verdicts "
             f"(default {sleeve_signal.DEFAULT_SCORECARD})",
    )
    parser.add_argument(
        "--lock-timeout", type=float, default=LOCK_TIMEOUT, metavar="SECONDS",
        help=f"how long to wait for another run's lock on --out-dir "
             f"(default {LOCK_TIMEOUT:g}; it exits non-zero rather than wait longer)",
    )
    args = parser.parse_args(argv)

    try:
        chosen = selection(args.markets)
    except ValueError as exc:
        parser.error(str(exc))
    now = datetime.now(UTC)
    cutoff = last_completed_session(now)
    as_of = args.as_of or cutoff
    if as_of > cutoff:
        parser.error(
            f"--as-of {as_of} is not a completed session "
            f"(the {PUBLICATION_CUTOFF.strftime('%H:%M')} New York cutoff has not passed; "
            f"latest is {cutoff})"
        )

    specs = [MARKET_BY_NAME[name] for name in chosen]
    workers = args.workers or min(os.cpu_count() or 1, len(specs))
    started = time.monotonic()
    try:
        run = publish(
            CsvStore(args.data_dir),
            args.out_dir,
            specs,
            as_of=as_of,
            now=now,
            workers=workers,
            write=not args.no_write,
            lock_timeout=args.lock_timeout,
            sleeves=not args.no_sleeves,
            scorecard=args.scorecard,
        )
    except DataError as exc:
        print(f"signal failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"as of {run.as_of}, model {run.model_version}: {len(run.records)} market(s) published, "
        f"{len(run.withheld)} withheld, {run.added} new row(s) in the history, "
        f"{time.monotonic() - started:.1f}s"
    )
    printable = [
        record for record in run.records
        if not sealed_log.enabled() or record.as_of_date > SEALED_END
    ]
    for record in printable:
        print(
            f"  {record.market:8} {record.label:9} confidence {record.confidence:.3f}"
            f"{' (ambiguous)' if record.ambiguous else ''}  "
            f"1m {record.exp_ret_1m:+.4f} [{record.ret_1m_p10:+.4f}, {record.ret_1m_p90:+.4f}]"
        )
    held = len(run.records) - len(printable)
    if held:
        print(f"  {held} market(s) published a sealed session; their values are not printed")
    for note in run.notes:
        print(f"note: {note}")
    for market, reason in run.withheld:
        print(f"{market}: withheld, {reason}", file=sys.stderr)
    if run.sleeves is not None:
        for ticker, reason in run.sleeves.withheld:
            print(f"sleeve {ticker}: withheld, {reason}", file=sys.stderr)
        print(
            f"  sleeves: {len(run.sleeves.cells)} cell(s) for {run.sleeves.as_of}, "
            f"{run.sleeves.added} new row(s), {len(run.sleeves.withheld)} unavailable input(s), "
            f"{len(run.sleeves.drift)} drifted row(s)"
        )
    if not args.no_write:
        written = [args.out_dir / name for name in FILES]
        if run.sleeves is not None:
            written = [
                path for path in (args.out_dir / name for name in sleeve_signal.FILES)
                if path.exists()
            ] + written
        print(f"wrote {', '.join(str(path) for path in written)}")
    return run.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
