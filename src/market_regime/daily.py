"""What the scheduled GitHub Actions job may persist, and what it may print.

The job is defined by ``.github/workflows/daily.yml`` and by the "The scheduled
job" section of ``docs/specs/regime-signal-output.md``. It runs on a public
repository, so two side effects need a guard:

- **The cache.** Between runs it may keep the raw store, which is public market
  data, and the published signal rows dated after the sealed verification block
  (2021-01-04 to 2026-12-11). A run has to rebuild the earlier years in order to
  label the newest session, so :func:`prune` deletes those rows and the derived
  files before the cache is saved, and :func:`scan` fails the job if one is left.
  The raw store is exempt from the scan: it holds the sealed years' *prices*,
  which the labels are rebuilt from, but no label, band or forecast is cached.
- **The log.** The block stays sealed until MARK-24's verification, so the job
  runs under :mod:`market_regime.sealed_log` and :func:`main` enters that guard
  itself.

The third command, :func:`session`, is the job's gate: it reports the session a
run would publish and whether anything is new. A holiday (or a weekend manual
dispatch) therefore exits cleanly, publishes no row, and says so — while a gap
left by a failed run is still picked up, because the gate asks the published
history, not the weekday.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import pyarrow.parquet as pq

from . import sealed_log, signal, sleeve_signal
from .calendars import last_completed_session, sessions
from .segments import SEALED_END, is_sealed
from .sources import NEW_YORK, DataError
from .storage import writer_lock

# Files the publisher derives from the rows. Every run rewrites them, and they
# can carry a sealed session's payload while the seal is open (a pointer to the
# newest record, a rendered page), so they are never cached.
DERIVED = (signal.LATEST, sleeve_signal.LATEST, "dashboard.html")
# The fitted-model cache inside the output directory. A fit is derived from the
# whole stored history, sealed years included, and the output contract's cache
# rule allows rows only; the job therefore refits every run.
LOG_SUFFIX = ".log"


@dataclass(frozen=True)
class Pruned:
    """What one prune kept and dropped; counts only, never a date."""

    history_rows: int
    history_dropped: int
    sleeve_rows: int
    sleeve_dropped: int
    removed: tuple[str, ...]


@dataclass(frozen=True)
class Finding:
    """One file holding rows dated inside the sealed block.

    Deliberately carries no date: the message this becomes is printed to a
    public log, and the file and market are enough to act on.
    """

    path: str
    market: str
    rows: int


@dataclass(frozen=True)
class Scan:
    """The signal rows that may persist between runs, and any sealed one."""

    files: int
    rows: int
    findings: tuple[Finding, ...]

    @property
    def clean(self) -> bool:
        return not self.findings


@dataclass(frozen=True)
class Session:
    """What one run would do: the last completed session against what is out."""

    today: date
    cutoff: date
    newest: date | None
    trading: bool

    @property
    def publish(self) -> bool:
        """Whether the job should run the data steps."""
        return self.newest is None or self.cutoff > self.newest


# --- pruning ---------------------------------------------------------------


def _after_the_seal(records):
    """The rows this job may keep: strictly after the sealed block."""
    return [record for record in records if record.as_of_date > SEALED_END]


def _remove_derived(directory: Path) -> list[str]:
    removed: list[str] = []
    for name in DERIVED:
        path = directory / name
        if path.exists():
            path.unlink()
            removed.append(name)
    cache = directory / signal.MODEL_CACHE
    if cache.exists():
        shutil.rmtree(cache)
        removed.append(f"{signal.MODEL_CACHE}/")
    for path in sorted(directory.glob(f"*{LOG_SUFFIX}")):
        path.unlink()
        removed.append(path.name)
    return removed


def prune(directory: Path, *, lock_timeout: float = signal.LOCK_TIMEOUT) -> Pruned:
    """Drop every row of the sealed block, and every file derived from them.

    The writer lock is the publisher's own, so pruning a directory a run is
    writing into waits for it rather than cutting the files in half.
    """
    directory = Path(directory)
    with writer_lock(directory / signal.HISTORY_CSV, timeout=lock_timeout):
        market_path = directory / signal.HISTORY_CSV
        history = signal.read_history(market_path)
        live_history = _after_the_seal(history)
        if market_path.exists():
            # Rewrite both halves from the rows that may persist, so the parquet
            # cannot keep a row the CSV no longer has.
            signal.write_history(live_history, directory)

        sleeve_path = directory / sleeve_signal.HISTORY_CSV
        sleeves = sleeve_signal.read_history(sleeve_path)
        live_sleeves = _after_the_seal(sleeves)
        if sleeve_path.exists():
            sleeve_signal.write_history(live_sleeves, directory)

        removed = _remove_derived(directory)
    return Pruned(
        history_rows=len(live_history),
        history_dropped=len(history) - len(live_history),
        sleeve_rows=len(live_sleeves),
        sleeve_dropped=len(sleeves) - len(live_sleeves),
        removed=tuple(removed),
    )


# --- the cache scan --------------------------------------------------------

# Every file the job may cache that holds signal rows, and the column its
# market is named by. The raw store is not here: it is public market data and
# the scan would fail on every stored session of the sealed years.
FILES = (
    (signal.HISTORY_CSV, "market"),
    (signal.HISTORY_PARQUET, "market"),
    (sleeve_signal.HISTORY_CSV, "sleeve"),
    (sleeve_signal.HISTORY_PARQUET, "sleeve"),
    (signal.LATEST, "records"),
    (sleeve_signal.LATEST, "cells"),
)


def _history_rows(published) -> list[tuple[date, str]]:
    return [
        (record.as_of_date, record.sleeve if hasattr(record, "sleeve") else record.market)
        for record in published
    ]


def _parquet_rows(path: Path, column: str) -> list[tuple[date, str]]:
    try:
        table = pq.read_table(path, columns=["as_of_date", column])
    except (OSError, ValueError) as exc:
        raise DataError(f"{path}: unreadable parquet ({exc})") from exc
    return list(zip(table.column("as_of_date").to_pylist(), table.column(column).to_pylist()))


def _document(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DataError(f"{path}: unreadable JSON ({exc})") from exc


def _latest_rows(path: Path) -> list[tuple[date, str]]:
    document = _document(path)
    if not isinstance(document, dict) or "as_of_date" not in document:
        raise DataError(f"{path}: not a latest.json envelope")
    rows = []
    try:
        rows.append((date.fromisoformat(document["as_of_date"]), "envelope"))
        rows.extend(
            (date.fromisoformat(record["as_of_date"]), record["market"])
            for record in document["records"]
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise DataError(f"{path}: schema drift ({exc})") from exc
    return rows


def _sleeve_latest_rows(path: Path) -> list[tuple[date, str]]:
    document = _document(path)
    if not isinstance(document, list):
        raise DataError(f"{path}: latest_sleeves.json must be an array")
    try:
        return [(date.fromisoformat(cell["as_of_date"]), cell["sleeve"]) for cell in document]
    except (KeyError, TypeError, ValueError) as exc:
        raise DataError(f"{path}: schema drift ({exc})") from exc


def scan(directory: Path) -> Scan:
    """Read every cached signal row and look for one of the sealed block."""
    directory = Path(directory)
    files = rows = 0
    findings: list[Finding] = []
    for name, column in FILES:
        path = directory / name
        if not path.exists():
            continue
        files += 1
        if name == signal.LATEST:
            pairs = _latest_rows(path)
        elif name == sleeve_signal.LATEST:
            pairs = _sleeve_latest_rows(path)
        elif name == signal.HISTORY_CSV:
            pairs = _history_rows(signal.read_history(path))
        elif name == sleeve_signal.HISTORY_CSV:
            pairs = _history_rows(sleeve_signal.read_history(path))
        else:
            pairs = _parquet_rows(path, column)
        rows += len(pairs)
        sealed = Counter(market for day, market in pairs if is_sealed(day))
        findings.extend(Finding(name, market, count) for market, count in sorted(sealed.items()))
    return Scan(files=files, rows=rows, findings=tuple(findings))


# --- the session gate ------------------------------------------------------


def _newest_live(directory: Path) -> date | None:
    """The newest published row that may be cached, from the authoritative CSV."""
    records = signal.read_history(Path(directory) / signal.HISTORY_CSV)
    live = [record.as_of_date for record in _after_the_seal(records)]
    return max(live, default=None)


def session(directory: Path, *, now: datetime | None = None) -> Session:
    """Resolve the session this run would publish and whether there is one."""
    now = now or datetime.now(UTC)
    if now.utcoffset() is None:
        raise ValueError("now must include a timezone")
    now = now.astimezone(UTC)
    today = now.astimezone(NEW_YORK).date()
    return Session(
        today=today,
        cutoff=last_completed_session(now),
        newest=_newest_live(directory),
        trading=bool(sessions("NYSE", today, today)),
    )


# --- the command -----------------------------------------------------------


def _print_prune(result: Pruned) -> None:
    print(
        f"cache: kept {result.history_rows} history row(s), dropped "
        f"{result.history_dropped} sealed row(s); kept {result.sleeve_rows} sleeve row(s), "
        f"dropped {result.sleeve_dropped}"
    )
    print(f"cache: removed {', '.join(result.removed) if result.removed else 'nothing derived'}")


def _print_scan(result: Scan) -> int:
    if result.clean:
        print(
            f"cache scan: {result.rows} signal row(s) in {result.files} file(s), "
            f"none dated in the sealed verification block"
        )
        return 0
    for finding in result.findings:
        print(
            f"cache scan: {finding.path} holds {finding.rows} {finding.market} row(s) "
            f"dated in the sealed verification block",
            file=sys.stderr,
        )
    print(
        "cache scan failed: a sealed row would be cached. Run this job's prune step before "
        "saving the cache; nothing was saved.",
        file=sys.stderr,
    )
    return 1


def _print_session(result: Session, github_output: Path | None) -> None:
    print(f"today in New York: {result.today}")
    print(f"today is an NYSE session: {'yes' if result.trading else 'no'}")
    print(f"last completed NYSE session: {result.cutoff}")
    print(f"newest published row after the sealed block: {result.newest or 'none'}")
    if result.publish:
        print("gate: this run publishes")
    elif result.trading:
        print("gate: nothing new to publish; the last completed session is already published")
    else:
        print(
            "gate: nothing new to publish; today is not an NYSE session and the last "
            "completed session is already published"
        )
    if github_output is not None:
        with Path(github_output).open("a", encoding="utf-8") as handle:
            handle.write(f"publish={'true' if result.publish else 'false'}\n")


def main(argv: list[str] | None = None) -> int:
    with sealed_log.guard():
        return _main(argv)


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="market-regime-daily",
        description="Housekeeping for the scheduled daily job: prune and scan its cache, "
                    "and resolve the session a run would publish.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    prune_parser = commands.add_parser(
        "prune", help="drop the sealed block's rows and every file derived from them"
    )
    prune_parser.add_argument("--out-dir", type=Path, default=signal.DEFAULT_OUT_DIR)
    prune_parser.add_argument("--lock-timeout", type=float, default=signal.LOCK_TIMEOUT)

    scan_parser = commands.add_parser(
        "scan", help="fail if a cached signal file holds a row of the sealed block"
    )
    scan_parser.add_argument("--out-dir", type=Path, default=signal.DEFAULT_OUT_DIR)

    session_parser = commands.add_parser(
        "session", help="report the session a run would publish and whether anything is new"
    )
    session_parser.add_argument("--out-dir", type=Path, default=signal.DEFAULT_OUT_DIR)
    session_parser.add_argument(
        "--now", type=datetime.fromisoformat, help="the run's clock (default: now, in UTC)"
    )
    session_parser.add_argument(
        "--github-output", type=Path,
        help="append 'publish=true|false' to this file, for a workflow's $GITHUB_OUTPUT",
    )

    args = parser.parse_args(argv)
    try:
        if args.command == "prune":
            _print_prune(prune(args.out_dir, lock_timeout=args.lock_timeout))
            return 0
        if args.command == "scan":
            return _print_scan(scan(args.out_dir))
        result = session(args.out_dir, now=args.now)
        _print_session(result, args.github_output)
        return 0
    except (DataError, ValueError) as exc:
        print(f"daily {args.command} failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
