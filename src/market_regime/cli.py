import argparse
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from .calendars import last_completed_session
from .ingestion import ingest
from .library import (
    as_of_snapshot, cross_checks, labelled_summaries, library_feeds, render_report, summarise,
)
from .markets import BACKFILL_START, GOLD_EXPORT, expected_dates, markets, window_start
from .sources import DataError, Series
from .storage import CsvStore, latest_observations

SCOPES = ("all", "labelled", "library")


def labelled_entries(universe) -> list[tuple[str, Series, str]]:
    """The labelled inputs, their derived series and their cross-check references."""
    entries: dict[Series, tuple[str, Series, str]] = {}
    for market in universe:
        entries[market.series] = ("labelled input", market.series, market.primary.name)
        if market.series is Series.YIELD:
            entries[Series.BOND_RETURN] = ("labelled input", Series.BOND_RETURN, "derived")
        for reference in market.references:
            entries.setdefault(
                reference.series,
                ("labelled cross-check", reference.series, reference.source.name),
            )
    return list(entries.values())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Ingest daily market data to a local CSV.")
    parser.add_argument("command", choices=("backfill", "update"))
    parser.add_argument("--data-dir", type=Path, default=Path("data/raw"))
    parser.add_argument("--start", type=date.fromisoformat,
                        help="First date to ingest; defaults to the latest first date among the inputs")
    parser.add_argument("--as-of", type=date.fromisoformat, help="Latest NYSE session to include")
    parser.add_argument("--gold-export", type=Path,
                        help=f"Daily gold export to ingest; defaults to {GOLD_EXPORT}")
    parser.add_argument("--scope", choices=SCOPES, default="all",
                        help="Ingest the labelled inputs, the raw feed library, or both (default)")
    parser.add_argument("--report", type=Path,
                        help="Write the per-feed ingestion summary as Markdown to this path")
    args = parser.parse_args(argv)
    now = datetime.now(UTC)
    as_of = last_completed_session(now, args.as_of)
    if args.as_of is not None and as_of != args.as_of:
        parser.error(f"--as-of must be a completed NYSE session (resolved cutoff: {as_of})")

    labelled = markets(now.date(), gold_export=args.gold_export) if args.scope != "library" else ()
    feeds = library_feeds() if args.scope != "labelled" else ()
    floor = window_start(labelled) if labelled else BACKFILL_START
    start = args.start or floor
    if start < floor:
        parser.error(f"--start {start} is before {floor}, the first date every input can cover")
    if as_of < start:
        parser.error(f"--as-of {as_of} is before the requested start {start}")
    universe = tuple(labelled) + tuple(feed.market for feed in feeds)

    try:
        store = CsvStore(args.data_dir)
        result = ingest(store, universe, start, as_of, update=args.command == "update")
        print(f"{as_of}: {result.count} new or revised observations in {store.path}")
        observations = store.read()
        latest = latest_observations(observations, as_of)
        expected = {market.series for market in universe}
        expected |= {ref.series for market in universe for ref in market.references}
        for market in labelled:
            if market.series in result.failures:
                continue
            dates = expected_dates(market, start, as_of)
            summaries = (market.series,)
            if market.series is Series.YIELD:
                summaries += (Series.BOND_RETURN,)
            for series in summaries:
                observed = [day for day in dates if day in latest[series]]
                if observed:
                    print(f"{series}: {len(observed)} rows, {observed[0]} to {observed[-1]}")

        snapshot = as_of_snapshot(
            observations, as_of, feeds=feeds, window_start=start, expected=expected,
            failures=result.failures, known_at=result.retrieved_at,
        )
        withheld = []
        for feed in feeds:
            reason = snapshot.withheld.get(feed.series)
            if reason is None or as_of < feed.start or feed.series in result.failures:
                continue
            print(f"feed withheld [{feed.series}]: {reason}", file=sys.stderr)
            withheld.append(feed.series)

        checks = cross_checks(
            latest, as_of, feeds=feeds, window_start=start, expected=expected,
        ) if feeds else []
        for check in checks:
            if check.failures:
                print(f"cross-check failed [{check.series}]: {'; '.join(check.failures)}",
                      file=sys.stderr)
            for note in check.notes:
                print(f"{check.label}: {note}")

        for note in sorted(set(result.notes)):
            print(note)
        for series, reason in result.failures.items():
            print(f"ingestion failed [{series}]: {reason}", file=sys.stderr)

        if args.report:
            rows = summarise(
                observations, as_of, feeds=feeds, window_start=start, expected=expected,
                failures=result.failures,
            )
            command = f"market-regime-ingest {args.command} --scope {args.scope} " \
                      f"--data-dir {args.data_dir} --start {start} --as-of {as_of}"
            report = render_report(
                rows, checks, as_of=as_of, store_path=str(store.path), command=command,
                labelled=labelled_summaries(latest, labelled_entries(labelled), as_of),
                failures=result.failures,
            )
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(report, encoding="utf-8")
            print(f"report: {args.report}")

        return int(bool(result.failures) or bool(withheld) or any(c.failures for c in checks))
    except (DataError, OSError) as exc:
        print(f"ingestion failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
