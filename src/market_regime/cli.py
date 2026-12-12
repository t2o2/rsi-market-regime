import argparse
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from .calendars import last_completed_session
from .ingestion import ingest
from .markets import BACKFILL_START, expected_dates, markets
from .returns import GoldRolls
from .sources import DataError, Series
from .storage import CsvStore


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Ingest daily market data to a local CSV.")
    parser.add_argument("command", choices=("backfill", "update"))
    parser.add_argument("--data-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--start", type=date.fromisoformat, default=BACKFILL_START)
    parser.add_argument("--as-of", type=date.fromisoformat, help="Latest NYSE session to include")
    parser.add_argument("--gold-rolls", type=Path, help="JSON coverage and verified gold roll settlements")
    args = parser.parse_args(argv)
    if args.as_of is not None and args.as_of < BACKFILL_START:
        parser.error(f"--as-of must be on or after {BACKFILL_START}")
    if args.start < BACKFILL_START:
        parser.error(f"--start must be on or after {BACKFILL_START}")
    now = datetime.now(UTC)
    as_of = last_completed_session(now, args.as_of)
    if args.as_of is not None and as_of != args.as_of:
        parser.error(f"--as-of must be a completed NYSE session (resolved cutoff: {as_of})")

    try:
        universe = markets(now.date())
        rolls = GoldRolls.load(args.gold_rolls) if args.gold_rolls else None
        store = CsvStore(args.data_dir)
        result = ingest(
            store, universe, args.start, as_of, update=args.command == "update", gold_rolls=rolls,
        )
        print(f"{as_of}: {result.count} new or revised observations in {store.path}")
        latest = store.snapshot(as_of)
        for market in universe:
            if market.series in result.failures:
                continue
            dates = expected_dates(market, args.start, as_of)
            summaries = (market.series,)
            if market.series is Series.YIELD:
                summaries += (Series.BOND_RETURN,)
            if market.series is Series.GOLD and Series.GOLD_ADJUSTED not in result.failures:
                summaries += (Series.GOLD_ADJUSTED,)
            for series in summaries:
                observed = [day for day in dates if day in latest[series]]
                if observed:
                    print(f"{series}: {len(observed)} rows, {observed[0]} to {observed[-1]}")
        for note in sorted(set(result.notes)):
            print(note)
        for series, reason in result.failures.items():
            print(f"ingestion failed [{series}]: {reason}", file=sys.stderr)
        return int(bool(result.failures))
    except (DataError, OSError) as exc:
        print(f"ingestion failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
