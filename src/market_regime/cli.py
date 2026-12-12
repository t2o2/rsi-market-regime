import argparse
import os
import sys
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from .calendars import last_completed_session
from .ingestion import ingest
from .sources import Cboe, DataError, Fred, Series, Stooq, Yahoo
from .storage import CsvStore

_BACKFILL_START = date(1990, 1, 2)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Ingest daily market data to a local CSV.")
    parser.add_argument("command", choices=("backfill", "update"))
    parser.add_argument("--data-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--start", type=date.fromisoformat, default=_BACKFILL_START)
    parser.add_argument("--as-of", type=date.fromisoformat, help="Latest NYSE session to include")
    parser.add_argument(
        "--equity-source", choices=("stooq", "yahoo"), default="stooq",
        help="Use Stooq with a Yahoo cross-check, or explicitly choose Yahoo for research",
    )
    args = parser.parse_args(argv)
    if args.as_of is not None and args.as_of < _BACKFILL_START:
        parser.error(f"--as-of must be on or after {_BACKFILL_START}")
    if args.start < _BACKFILL_START:
        parser.error(f"--start must be on or after {_BACKFILL_START}")
    as_of = last_completed_session(datetime.now(UTC), args.as_of)
    if args.as_of is not None and as_of != args.as_of:
        parser.error(f"--as-of must be a completed NYSE session (resolved cutoff: {as_of})")

    try:
        yahoo = Yahoo()
        use_stooq = args.equity_source == "stooq"
        providers = {
            Series.EQUITY: Stooq(os.getenv("STOOQ_API_KEY", "")) if use_stooq else yahoo,
            Series.VIX: Cboe(),
            Series.CREDIT: Fred(Series.CREDIT),
            Series.CASH: Fred(Series.CASH),
        }
        store = CsvStore(args.data_dir)
        count = ingest(
            store, providers, args.start, as_of,
            update=args.command == "update", cross_check=yahoo if use_stooq else None,
        )
        latest = store.snapshot(as_of)
        print(f"{as_of}: {count} new or revised observations in {store.path}")
        for series, rows in latest.items():
            limit = as_of if series in (Series.EQUITY, Series.VIX) else as_of - timedelta(days=1)
            days = [day for day in rows if args.start <= day <= limit]
            if days:
                print(f"{series}: {len(days)} rows, {min(days)} to {max(days)}")
            else:
                print(f"{series}: 0 rows")
    except (DataError, OSError) as exc:
        print(f"ingestion failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
