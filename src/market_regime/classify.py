"""Publish walk-forward regime labels for the stored history.

The classifier is a library first (``market_regime.regime``); this module is the
command-line wrapper that reads the store, labels each market, writes one CSV row
per (date, market) and prints the label statistics.

Research stops at ``segments.RESEARCH_CUTOFF``. The default ``--as-of`` is the
earlier of the last completed session and that cutoff, so a plain run cannot
label the sealed verification block; reaching past it needs ``--include-sealed``
(daily production and the verifier). Even then stdout stops at the cutoff:
statistics and the latest record come from records at or before it, and the
coverage notes and row count are left out because they would count sealed rows.
A withheld market keeps its reason, which names no label or return. That reason
may name a sealed session when the hole is there: a missing print is a fact
about the feed, not an outcome, and daily production needs it to page.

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
from .segments import RESEARCH_CUTOFF, capped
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
    """The markets to label, defaulting to the six labelled markets of spec §1."""
    if not names:
        return [spec.market for spec in MARKETS]
    chosen = [name.strip().upper() for name in names.split(",") if name.strip()]
    unknown = [name for name in chosen if name not in MARKET_BY_NAME]
    if unknown:
        raise ValueError(f"unknown market(s) {', '.join(unknown)}; known: {', '.join(MARKET_BY_NAME)}")
    return chosen


def research_records(labels: MarketLabels) -> list[Record]:
    """The records a research run may report: at or before the cutoff, never after.

    Labelling may run past the cutoff under ``--include-sealed``; every number
    this command prints or logs is computed from this list, so no aggregate over
    the sealed verification block can reach stdout.
    """
    return [record for record in labels.records if record.as_of_date <= RESEARCH_CUTOFF]


def resolve_as_of(requested: date | None, *, now: datetime, include_sealed: bool) -> date:
    """The last session a run may label, refusing a sealed one nobody opted into.

    The default is the earlier of the last completed NYSE session and the
    research cutoff, so an ordinary run stops at 2020-12-31 on its own. A caller
    that really means to label the sealed block -- the daily production job and
    the verifier -- passes ``include_sealed`` for an explicit date.
    """
    if requested is None:
        return capped(last_completed_session(now))
    if requested > RESEARCH_CUTOFF and not include_sealed:
        raise ValueError(
            f"--as-of {requested} is after the research cutoff {RESEARCH_CUTOFF}: research "
            f"runs stop there and the sealed verification block is not summarised. Pass "
            f"--include-sealed to label it anyway."
        )
    return requested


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
        "--as-of",
        type=date.fromisoformat,
        help="last session to label; defaults to the earlier of the last completed NYSE "
        f"session and the research cutoff {RESEARCH_CUTOFF}",
    )
    parser.add_argument(
        "--include-sealed",
        action="store_true",
        help="allow an --as-of after the research cutoff, for the daily production job and "
        "the verifier; printed statistics still stop at the cutoff",
    )
    parser.add_argument("--no-write", action="store_true", help="print statistics without writing a CSV")
    args = parser.parse_args(argv)

    try:
        chosen = selection(args.markets)
        as_of = resolve_as_of(
            args.as_of, now=datetime.now(UTC), include_sealed=args.include_sealed
        )
    except ValueError as exc:
        parser.error(str(exc))
    # A run past the cutoff may label sealed sessions, but nothing summary-shaped
    # may describe them: coverage notes and row counts would count sealed rows.
    extended = as_of > RESEARCH_CUTOFF
    config: Config = DEFAULT_CONFIG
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
            # Kept even when the run reaches past the cutoff: a hole or a stale
            # tail is a data fact, not a label, return or statistic. The reason
            # may therefore name a sealed session, which daily production needs
            # in order to fail loudly.
            print(f"{name}: withheld, {exc}", file=sys.stderr)

    print(f"as of {as_of}, model {config.model_version}, {len(published)} market(s) published")
    for labels in published:
        visible = research_records(labels)
        if not visible:
            print(f"{labels.market:8} no records at or before the research cutoff {RESEARCH_CUTOFF}")
            continue
        stats = summary(MarketLabels(market=labels.market, records=visible))
        counts = " ".join(f"{label} {count}" for label, count in stats.counts.items())
        # Every number on the line describes the records above, so the refit count
        # is the number of fits behind them, not the run's total.
        refits = len({record.fit_date for record in visible})
        print(
            f"{stats.market:8} {stats.first} to {stats.last}  {sum(stats.counts.values()):5} records  "
            f"{counts}  changes {stats.changes} ({stats.changes_per_year:.1f}/yr, worst "
            f"{stats.worst_year}:{stats.worst_year_changes})  regimes {stats.regimes}  "
            f"median {stats.median_regime_days:.0f}d  short {stats.short_regime_share:.1%}  "
            f"refits {refits}"
        )
        latest = visible[-1]
        print(
            f"         latest {latest.as_of_date} {latest.label} confidence {latest.confidence:.3f}"
            f"{' (ambiguous)' if latest.ambiguous else ''}  "
            f"1m {latest.exp_ret_1m:+.4f} [{latest.ret_1m_p10:+.4f}, {latest.ret_1m_p90:+.4f}]  "
            f"hist n={latest.hist_n_label} "
            f"{'' if latest.hist_ret_1m_label is None else f'{latest.hist_ret_1m_label:+.4f}'}"
        )
        # A note counts the prints a feed omitted over the whole run, sealed
        # sessions included, so it is a research-scope note only.
        if not extended:
            for note in labels.notes:
                print(f"         note: {note}")

    if extended:
        print(
            f"sealed: the run reaches past the research cutoff {RESEARCH_CUTOFF}; "
            f"every statistic above stops at it"
        )

    if published and not args.no_write:
        records = [record for labels in published for record in labels.records]
        destination = args.out_dir / OUTPUT_NAME
        write_records(records, destination)
        if extended:
            print(f"wrote every labelled row, sealed sessions included, to {destination}")
        else:
            print(f"wrote {len(records)} records to {destination}")

    if failures:
        print(f"{len(failures)} market(s) withheld: {', '.join(name for name, _ in failures)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
