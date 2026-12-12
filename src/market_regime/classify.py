"""Publish walk-forward regime labels for the stored history.

The classifier is a library first (``market_regime.regime``); this module is the
command-line wrapper that reads the store, labels each market, writes one CSV row
per (date, market) and prints the label statistics.

A market whose data is missing, stale or holed fails on its own and is withheld;
the other markets still publish and the process exits non-zero (spec §2).
"""

from __future__ import annotations

import argparse
import csv
import sys
from datetime import UTC, date, datetime
from pathlib import Path

from .calendars import last_completed_session
from .regime import (
    BTC,
    DEFAULT_CONFIG,
    FIELDS,
    MARKET_BY_NAME,
    MARKETS,
    Config,
    MarketLabels,
    Record,
    label_market,
    load_observations,
    summary,
)
from .sources import DataError
from .storage import CsvStore

DEFAULT_DATA_DIR = Path("data/raw")
DEFAULT_OUT_DIR = Path("reports/labels")
OUTPUT_NAME = "labels.csv"


def write_records(records: list[Record], path: Path) -> None:
    """Write records in spec §3 field order, leaving an absent value empty."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        for record in records:
            writer.writerow(
                {name: ("" if value is None else value) for name, value in record.__dict__.items()}
            )


def selection(names: str | None) -> list[str]:
    """The markets to label, defaulting to the ones MARK-2 ingests."""
    if not names:
        return [spec.market for spec in MARKETS]
    chosen = [name.strip().upper() for name in names.split(",") if name.strip()]
    unknown = [name for name in chosen if name not in MARKET_BY_NAME]
    if unknown:
        raise ValueError(f"unknown market(s) {', '.join(unknown)}; known: {', '.join(MARKET_BY_NAME)}")
    return chosen


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Label market regimes and publish the 1-month return expectation."
    )
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR)
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument(
        "--markets", help=f"comma-separated subset of {', '.join(MARKET_BY_NAME)}"
    )
    parser.add_argument(
        "--as-of", type=date.fromisoformat, help="last session to label; defaults to the last completed NYSE session"
    )
    parser.add_argument("--no-write", action="store_true", help="print statistics without writing a CSV")
    args = parser.parse_args(argv)

    try:
        chosen = selection(args.markets)
    except ValueError as exc:
        parser.error(str(exc))
    config: Config = DEFAULT_CONFIG
    as_of = args.as_of or last_completed_session(datetime.now(UTC))
    store = CsvStore(args.data_dir)
    published: list[MarketLabels] = []
    failures: list[tuple[str, str]] = []
    for name in chosen:
        spec = MARKET_BY_NAME[name]
        try:
            built, closes, notes = load_observations(store, spec, as_of)
            published.append(label_market(spec, built, closes, config=config, notes=notes))
        except DataError as exc:
            failures.append((name, str(exc)))
            print(f"{name}: withheld, {exc}", file=sys.stderr)

    print(f"as of {as_of}, model {config.model_version}, {len(published)} market(s) published")
    for labels in published:
        stats = summary(labels)
        counts = " ".join(f"{label} {count}" for label, count in stats.counts.items())
        print(
            f"{stats.market:8} {stats.first} to {stats.last}  {sum(stats.counts.values()):5} records  "
            f"{counts}  changes {stats.changes} ({stats.changes_per_year:.1f}/yr, worst "
            f"{stats.worst_year}:{stats.worst_year_changes})  regimes {stats.regimes}  "
            f"median {stats.median_regime_days:.0f}d  short {stats.short_regime_share:.1%}  "
            f"refits {labels.refits}"
        )
        latest = labels.records[-1]
        print(
            f"         latest {latest.as_of_date} {latest.label} confidence {latest.confidence:.3f}"
            f"{' (ambiguous)' if latest.ambiguous else ''}  "
            f"1m {latest.exp_ret_1m:+.4f} [{latest.ret_1m_p10:+.4f}, {latest.ret_1m_p90:+.4f}]  "
            f"hist n={latest.hist_n_label} "
            f"{'' if latest.hist_ret_1m_label is None else f'{latest.hist_ret_1m_label:+.4f}'}"
        )
        for note in labels.notes:
            print(f"         note: {note}")

    # The spec's universe is seven markets; MARK-2 does not ingest Bitcoin.
    if BTC.market not in chosen:
        print(
            f"{BTC.market}: not ingested (MARK-2 retired the series), so the spec's "
            f"seven markets publish as six"
        )

    if published and not args.no_write:
        records = [record for labels in published for record in labels.records]
        destination = args.out_dir / OUTPUT_NAME
        write_records(records, destination)
        print(f"wrote {len(records)} records to {destination}")

    if failures:
        print(f"{len(failures)} market(s) withheld: {', '.join(name for name, _ in failures)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
