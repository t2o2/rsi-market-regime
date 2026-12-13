"""The MARK-6 dashboard: one static page over the published signal files.

Scope spec §3, "Dashboard (MARK-6)", asks for five things, and this module is all
five: a table of today's label, confidence and expected 1-month return with its
band; the price history of each market shaded by its published label; the sleeve
table ranked by expected excess return; the sleeve-by-regime matrix; and the
latest MARK-4 scorecard.

**It reads only what was published.** The inputs are ``latest.json``,
``history.csv``, the sleeve files and MARK-4's scorecard. No store, no refit, no
re-derivation of a label: the page can only show rows that are already in the
append-only history, which is what makes it usable as a record rather than a
second opinion. A ``latest.json`` record whose values disagree with its history
row stops the run — the pointer and the row are one publication, and a page that
silently picked one would be inventing a third.

**The sleeve view is one release with its ``US_EQ`` row.** The sleeve cells are
conditioned on the ``US_EQ`` label of their own session, so the page shows them
only while the two dates agree; a sleeve file left over from an earlier run is
suppressed with the reason, never paired with a newer label. The latest view is
``latest_sleeves.json``; a replay rebuilds it from the sleeve history at or
before the replayed session, the same way the market rows are rebuilt.

**It never looks ahead.** The view is the newest published session. ``--as-of``
renders an earlier session from the same immutable history, and rows after it are
dropped, which is also how the no-look-ahead rule is tested.

**It never fills a gap.** A market withheld on the last run keeps its row and
shows the reason; a market that is in neither ``records`` nor ``withheld`` (a
``--markets`` subset run) is marked "not published"; a market with no price
series (``UST10Y``, whose input is a derived daily return, so §3's ``close`` is
null) shows its label history without a price line. A sleeve release from another
session, or an empty one, is a printed reason rather than a table borrowed from
elsewhere. Nothing is interpolated.

**It fails loudly.** A missing or unreadable publication, an unknown
``schema_version``, schema drift in either file, a sleeve file that is not the
contract's shape or a release that is not the forty-five planned cells, a record
that is not in the history, a malformed scorecard: each raises and the command
exits non-zero without writing a page. The absence of a scorecard is not waved
through either: the page exists to show it.

The output is a single self-contained ``dashboard.html``: inline CSS, inline SVG,
no JavaScript, no external asset, so it opens from a checkout with no network and
no server. It is written through a temporary file and an atomic rename, under the
publisher's own lock (``history.lock``), so a page is never rendered from a
half-written history and never published half-written.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import sys
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import signal, sleeve_signal
from .calendars import last_completed_session, sessions
from .regime import FIELDS, MARKET_NAMES, Record
from .sleeve_forecast import DEFAULT_POLICY, REGIMES
from .sleeves import sleeve_universe
from .sources import DataError
from .storage import LockTimeout, writer_lock

# The page beside the published files, in the same gitignored output directory.
DASHBOARD = "dashboard.html"

# MARK-4 writes its scorecard here and commits it when the issue asks for that
# (reports/README.md). The dashboard reads that file, so a new report is a new
# page and there is no second copy to drift.
DEFAULT_SCORECARD = Path("reports/mark-4/scorecard.json")

# Rendering takes seconds; waiting longer than this means another writer is doing
# real work, and a page rendered after a long wait would be stale on arrival.
LOCK_TIMEOUT = 60.0

LABELS = ("BULL", "BEAR", "TURBULENT")
_LATEST_KEYS = frozenset(
    ("schema_version", "as_of_date", "published_at", "model_version", "records", "withheld", "notes")
)
_STATUS_CLASS = {
    "PASS": "chip-pass",
    "FAIL": "chip-fail",
    "INCOMPLETE": "chip-grey",
    "UNAVAILABLE": "chip-grey",
    "OUT_OF_WINDOW": "chip-grey",
    "REPORTED": "chip-grey",
}


# --- reading the publication ---------------------------------------------


@dataclass(frozen=True)
class SleeveView:
    """The published sleeve cells this page shows, or why it shows none.

    ``cells`` is empty exactly when ``reason`` says why: the file is absent, the
    run wrote an empty view, or its session is not the one this page describes.
    A suppressed view is a fact to print, not a gap to fill.
    """

    as_of: date | None
    cells: tuple[sleeve_signal.Record, ...]
    reason: str | None

    @property
    def shown(self) -> bool:
        return bool(self.cells)


@dataclass(frozen=True)
class View:
    """One session of the published signal, ready to render."""

    as_of: date
    published_at: datetime
    model_version: str
    records: tuple[Record, ...]
    history: tuple[Record, ...]
    withheld: tuple[tuple[str, str], ...]
    missing: tuple[str, ...]
    notes: tuple[str, ...]
    sleeves: SleeveView
    # True when ``--as-of`` selected an earlier session than the newest published.
    replay: bool


def _date(value, where: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise DataError(f"{where}: {name} is not a date: {value!r}") from None


def _timestamp(value, where: str, name: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        raise DataError(f"{where}: {name} is not a timestamp: {value!r}") from None
    if parsed.utcoffset() is None:
        raise DataError(f"{where}: {name} has no timezone: {value!r}")
    return parsed.astimezone(UTC)


def _strings(values, where: str, name: str) -> tuple[str, ...]:
    if not isinstance(values, list) or not all(isinstance(item, str) for item in values):
        raise DataError(f"{where}: {name} must be a list of strings")
    return tuple(values)


def read_latest(path: Path) -> dict:
    """Read ``latest.json`` and refuse anything that is not the contract's shape."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DataError(
            f"{path} does not exist. The dashboard renders a published signal; "
            f"run `uv run market-regime-signal` first."
        ) from None
    except (OSError, json.JSONDecodeError) as exc:
        raise DataError(f"{path} is not readable JSON: {exc}") from exc

    if not isinstance(document, dict):
        raise DataError(f"{path} schema drift: the envelope must be a JSON object")
    missing, unexpected = _LATEST_KEYS - set(document), set(document) - _LATEST_KEYS
    if missing or unexpected:
        raise DataError(
            f"{path} schema drift: missing {sorted(missing)}, unexpected {sorted(unexpected)}"
        )
    if document["schema_version"] != signal.SCHEMA_VERSION:
        raise DataError(
            f"{path} schema_version {document['schema_version']!r} is not the version this "
            f"dashboard understands ({signal.SCHEMA_VERSION}); see docs/specs/regime-signal-output.md"
        )
    if not isinstance(document["model_version"], str) or not document["model_version"]:
        raise DataError(f"{path}: model_version must be a non-empty string")
    if not isinstance(document["records"], list):
        raise DataError(f"{path} schema drift: records must be a list")
    for index, record in enumerate(document["records"]):
        if not isinstance(record, dict):
            raise DataError(f"{path} schema drift: records[{index}] is not an object")
        missing = set(FIELDS) - set(record)
        unexpected = set(record) - set(FIELDS)
        if missing or unexpected:
            raise DataError(
                f"{path} records[{index}] schema drift: missing {sorted(missing)}, "
                f"unexpected {sorted(unexpected)}"
            )
    if not isinstance(document["withheld"], list):
        raise DataError(f"{path} schema drift: withheld must be a list")
    for index, entry in enumerate(document["withheld"]):
        if not isinstance(entry, dict) or set(entry) != {"market", "reason"}:
            raise DataError(
                f"{path} schema drift: withheld[{index}] must be "
                f'{{"market": ..., "reason": ...}}'
            )
        if not isinstance(entry["market"], str) or not isinstance(entry["reason"], str):
            raise DataError(f"{path}: withheld[{index}] must hold two strings")
    _strings(document["notes"], str(path), "notes")
    _date(document["as_of_date"], str(path), "as_of_date")
    _timestamp(document["published_at"], str(path), "published_at")
    return document


def _market_order(market: str) -> tuple[int, str]:
    """Spec §1's universe order first, then anything the code does not know about."""
    return (MARKET_NAMES.index(market) if market in MARKET_NAMES else len(MARKET_NAMES), market)


# --- reading the sleeve publication ---------------------------------------


def load_sleeves(
    directory: Path,
    *,
    session: date,
    us_eq: Record | None,
    withheld: dict[str, str],
    notes: tuple[str, ...],
    replay: bool,
) -> SleeveView:
    """Read the sleeve cells for ``session`` and check they are one release with it.

    A live view reads the pointer ``latest_sleeves.json``. A replay reads the
    sleeve history at or before the replayed session, because the pointer
    describes the newest run and showing it for an earlier date would put a later
    release on an earlier view.

    The cells condition on the ``US_EQ`` label of their own date (scope spec §3),
    so they are shown only while their session is the ``US_EQ`` record's session
    and their ``current_regime`` is that record's label. A mismatch is not a
    reason to guess: the sleeve view is suppressed and the reason is printed.
    Anything malformed — a wrong shape, a cell for another date, a missing or
    duplicated planned cell — raises, because that is a broken publication rather
    than a stale one.
    """
    if replay:
        history = directory / sleeve_signal.HISTORY_CSV
        rows = sleeve_signal.read_history(history, through=session)
        if not rows:
            return SleeveView(
                None, (), f"no sleeve cells were published on or before {session}"
            )
        newest = max(row.as_of_date for row in rows)
        cells = [row for row in rows if row.as_of_date == newest]
    else:
        cells = sleeve_signal.read_latest(directory / sleeve_signal.LATEST)
        if cells is None:
            return SleeveView(
                None,
                (),
                f"{sleeve_signal.LATEST} is not in {directory}: no sleeve view was "
                f"published there",
            )
        if not cells:
            note = next((note for note in notes if note.startswith("sleeves:")), None)
            reason = (
                note.removeprefix("sleeves: ").removeprefix("withheld, ")
                if note
                else "the run published an empty sleeve view"
            )
            return SleeveView(None, (), reason)

    days = {row.as_of_date for row in cells}
    if len(days) != 1:
        raise DataError(
            f"the sleeve view holds cells for more than one session: {sorted(days)}"
        )
    expected = {
        (entry.ticker, regime) for entry in sleeve_universe() for regime in REGIMES
    }
    keys = {key[1:] for key in (sleeve_signal.key(row) for row in cells)}
    if keys != expected or len(cells) != len(expected):
        raise DataError(
            f"the sleeve view is not one row per planned cell: "
            f"{len(cells)} rows, missing {sorted(expected - keys)}, "
            f"unexpected {sorted(keys - expected)}"
        )

    day = days.pop()
    if us_eq is None:
        reason = (
            f"US_EQ was withheld on this run ({withheld['US_EQ']}), so the sleeve cells "
            f"have no conditioning label"
            if "US_EQ" in withheld
            else f"this view has no US_EQ record for {session}, so the sleeve cells "
            f"have no conditioning label"
        )
        return SleeveView(day, (), reason)
    if day != us_eq.as_of_date:
        return SleeveView(
            day,
            (),
            f"the sleeve view is dated {day}, but the US_EQ record in this view is dated "
            f"{us_eq.as_of_date}; a release is one session and the page will not pair two",
        )
    regimes = {row.current_regime for row in cells}
    if regimes != {us_eq.label}:
        return SleeveView(
            day,
            (),
            f"the sleeve cells condition on US_EQ = {', '.join(sorted(regimes))}, but "
            f"the US_EQ record in this view says {us_eq.label}; the two files disagree "
            f"about the session",
        )
    ordered = tuple(
        sorted(
            cells,
            key=lambda row: (row.sleeve, REGIMES.index(row.conditioning_regime)),
        )
    )
    return SleeveView(day, ordered, None)


def load(directory: Path, *, as_of: date | None = None) -> View:
    """Read one view: the envelope's pointer, checked against the immutable history."""
    latest_path = directory / signal.LATEST
    latest = read_latest(latest_path)
    published = _date(latest["as_of_date"], str(latest_path), "as_of_date")

    if as_of is not None:
        if as_of > published:
            raise DataError(
                f"--as-of {as_of} is after the newest published session ({published}); "
                f"there is nothing published for it"
            )
        if not sessions("NYSE", as_of, as_of):
            raise DataError(f"--as-of {as_of} is not an NYSE session")
    chosen = as_of or published

    history_path = directory / signal.HISTORY_CSV
    everything = signal.read_history(history_path)
    if not everything:
        raise DataError(f"{history_path} is empty or missing; {latest_path} points at no rows")
    current = [record for record in everything if record.model_version == latest["model_version"]]
    stored = {(record.as_of_date, record.market): record for record in current}

    # The pointer and its row are one publication: a value that is in latest.json
    # but not in the history was never published, and must not be displayed.
    published_records: list[Record] = []
    for index, entry in enumerate(latest["records"]):
        day = _date(entry["as_of_date"], str(latest_path), f"records[{index}].as_of_date")
        row = stored.get((day, entry["market"]))
        if row is None:
            raise DataError(
                f"{latest_path} records[{index}] ({day} {entry['market']}) is not in "
                f"{history_path} under model version {latest['model_version']}"
            )
        before = {name: signal.text(entry[name]) for name in FIELDS}
        if before != signal.row(row):
            raise DataError(
                f"{latest_path} records[{index}] ({day} {entry['market']}) disagrees with its "
                f"row in {history_path}; the two are one publication and the page will not "
                f"choose between them"
            )
        published_records.append(row)

    withheld = tuple((entry["market"], entry["reason"]) for entry in latest["withheld"])
    names = {record.market for record in published_records} & {market for market, _ in withheld}
    if names:
        raise DataError(
            f"{latest_path} lists {', '.join(sorted(names))} as both published and withheld"
        )

    visible = [record for record in current if record.as_of_date <= chosen]
    newest: dict[str, Record] = {}
    for record in visible:
        if record.market not in newest or record.as_of_date > newest[record.market].as_of_date:
            newest[record.market] = record
    # Which markets the table shows depends on what the view means. A live view
    # shows the markets this run published: a market it withheld belongs in the
    # withheld rows, not with yesterday's numbers. A replay shows what was
    # published for that session, which is the newest row at or before it per
    # market: a market published on S and withheld on S+1 has an S row and must
    # render it, or the page would contradict its own history panel.
    if as_of:
        records = tuple(sorted(newest.values(), key=lambda item: _market_order(item.market)))
        reasons: tuple[tuple[str, str], ...] = ()
    else:
        published_names = {record.market for record in published_records}
        records = tuple(
            sorted(
                (record for market, record in newest.items() if market in published_names),
                key=lambda item: _market_order(item.market),
            )
        )
        reasons = withheld
    shown = {record.market for record in records}
    missing = tuple(
        market
        for market in MARKET_NAMES
        if market not in shown and market not in {name for name, _ in reasons}
    )
    us_eq = next((record for record in records if record.market == "US_EQ"), None)
    sleeves = load_sleeves(
        directory,
        session=chosen,
        us_eq=us_eq,
        withheld=dict(reasons),
        notes=() if as_of else tuple(latest["notes"]),
        replay=as_of is not None,
    )

    return View(
        as_of=chosen,
        published_at=_timestamp(latest["published_at"], str(latest_path), "published_at"),
        model_version=latest["model_version"],
        records=records,
        history=tuple(sorted(visible, key=lambda record: (record.as_of_date, record.market))),
        withheld=reasons,
        missing=missing,
        notes=() if as_of else tuple(latest["notes"]),
        sleeves=sleeves,
        replay=bool(as_of and as_of < published),
    )


# --- reading the scorecard ------------------------------------------------


@dataclass(frozen=True)
class Scorecard:
    """The parts of MARK-4's scorecard the page shows, validated on the way in."""

    verdict: str
    created_at: datetime
    trial_id: str
    policy_hash: str
    sections: tuple[tuple[str, str, str, dict, int], ...]
    criteria_scored: int
    criteria_passed: int
    criteria_failed: int
    criteria: tuple[dict, ...]


def _required(document, keys, path: Path, where: str = "") -> None:
    missing = set(keys) - set(document)
    if missing:
        raise DataError(f"{path}{where} schema drift: missing {sorted(missing)}")


def read_scorecard(path: Path) -> Scorecard:
    """Read MARK-4's latest scorecard, refusing a shape the page cannot trust."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise DataError(
            f"the scorecard {path} does not exist. The dashboard shows MARK-4's latest "
            f"scorecard; point --scorecard at one, or publish a report first."
        ) from None
    except (OSError, json.JSONDecodeError) as exc:
        raise DataError(f"the scorecard {path} is not readable JSON: {exc}") from exc

    if not isinstance(document, dict):
        raise DataError(f"the scorecard {path} schema drift: it must be a JSON object")
    _required(document, ("schema_version", "created_at", "summary", "criteria"), path)
    summary = document["summary"]
    if not isinstance(summary, dict):
        raise DataError(f"the scorecard {path} schema drift: summary must be an object")
    _required(
        summary,
        ("verdict", "sections", "criteria_scored", "criteria_passed", "criteria_failed"),
        path,
        ".summary",
    )
    if not isinstance(summary["sections"], dict) or not summary["sections"]:
        raise DataError(f"the scorecard {path} schema drift: summary.sections is empty")
    sections = []
    for key, section in summary["sections"].items():
        if not isinstance(section, dict):
            raise DataError(f"the scorecard {path} schema drift: section {key!r} is not an object")
        _required(section, ("title", "status", "counts", "total"), path, f".summary.sections.{key}")
        counts = section["counts"]
        if not isinstance(counts, dict) or not all(
            isinstance(count, int) for count in counts.values()
        ):
            raise DataError(
                f"the scorecard {path} schema drift: section {key!r} counts must be integers"
            )
        sections.append((key, section["title"], section["status"], counts, section["total"]))
    if not isinstance(document["criteria"], list):
        raise DataError(f"the scorecard {path} schema drift: criteria must be a list")
    criteria = []
    for index, row in enumerate(document["criteria"]):
        if not isinstance(row, dict):
            raise DataError(f"the scorecard {path} schema drift: criteria[{index}] is not an object")
        _required(row, ("criterion", "status"), path, f".criteria[{index}]")
        criteria.append(row)

    return Scorecard(
        verdict=str(summary["verdict"]),
        created_at=_timestamp(document["created_at"], f"the scorecard {path}", "created_at"),
        trial_id=str(document.get("trial_id", "")),
        policy_hash=str(document.get("policy_hash", "")),
        sections=tuple(sections),
        criteria_scored=int(summary["criteria_scored"]),
        criteria_passed=int(summary["criteria_passed"]),
        criteria_failed=int(summary["criteria_failed"]),
        criteria=tuple(criteria),
    )


# --- rendering ------------------------------------------------------------


def _instant(moment: datetime) -> str:
    """A timestamp to the second; microseconds say nothing a reader needs."""
    return moment.astimezone(UTC).replace(microsecond=0).isoformat()


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def percent(value: float) -> str:
    """A decimal return as a signed percentage, which is how a reader reads it."""
    return f"{value * 100:+.2f}%"


def number(value, places: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value:.{places}f}"


def metric(value) -> str:
    """A scorecard value, which is a number, a threshold pair, or nothing."""
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int, float)):
        return f"{value:.4f}"
    if isinstance(value, list):
        return ", ".join(metric(item) for item in value)
    return esc(value)


def chip(status: str) -> str:
    return f'<span class="chip {_STATUS_CLASS.get(status, "chip-grey")}">{esc(status)}</span>'


def label_chip(label: str, *, ambiguous: bool = False) -> str:
    css = {"BULL": "label-bull", "BEAR": "label-bear", "TURBULENT": "label-turbulent"}.get(
        label, "label-unknown"
    )
    tag = '<span class="tag">ambiguous</span>' if ambiguous else ""
    return f'<span class="label {css}">{esc(label)}</span>{tag}'


def _style() -> str:
    return """
:root{
  --bg:#fbfaf7; --panel:#ffffff; --ink:#1b2430; --muted:#5b6877; --line:#e2ded4;
  --bull:#1f7a5a; --bear:#a8631b; --turbulent:#a23450; --accent:#2b4a6f;
  --banner:#f6f1e3; --banner-line:#c9a94f; --today:#eef2f8;
}
@media (prefers-color-scheme: dark){
  :root{
    --bg:#111519; --panel:#181d24; --ink:#e6e9ee; --muted:#98a5b3; --line:#2a313b;
    --bull:#4cc596; --bear:#e0a352; --turbulent:#ee7b93; --accent:#9db8d8;
    --banner:#241f14; --banner-line:#8a7434; --today:#1b222c;
  }
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;
  font-variant-numeric:tabular-nums;}
.wrap{max-width:1120px;margin:0 auto;padding:32px 20px 56px}
code,.mono{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:.86em}
.masthead{border-bottom:1px solid var(--line);padding-bottom:18px;margin-bottom:22px}
.eyebrow{margin:0 0 6px;color:var(--muted);font-size:12px;letter-spacing:.09em;text-transform:uppercase}
h1{margin:0;font-size:30px;line-height:1.15;font-weight:650;letter-spacing:-.01em}
.asof{margin:10px 0 0;color:var(--muted);font-size:14px}
.asof strong{color:var(--ink);font-weight:620}
h2{margin:38px 0 12px;font-size:17px;font-weight:650;letter-spacing:.01em}
h2 .hint{font-weight:400;color:var(--muted);font-size:13px;margin-left:8px}
p{margin:0 0 10px}
.muted{color:var(--muted)}
.banner{border:1px solid var(--banner-line);background:var(--banner);border-radius:10px;
  padding:12px 16px;margin:0 0 16px;font-size:14px}
.banner ul{margin:6px 0 0;padding-left:20px}
.banner li{margin:2px 0}
.banner-stale,.banner-withheld{border-color:#c0504a}
.banner-replay{border-color:var(--accent)}
.chip{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11px;font-weight:650;
  letter-spacing:.05em;border:1px solid currentColor;line-height:1.6}
.chip-pass{color:var(--bull)} .chip-fail{color:var(--turbulent)} .chip-grey{color:var(--muted)}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);
  border-radius:10px;overflow:hidden;font-size:14px}
caption{text-align:left;color:var(--muted);font-size:13px;padding:0 0 8px}
th,td{padding:9px 12px;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
thead th{font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:var(--muted);
  font-weight:600;background:transparent}
tbody tr:last-child th,tbody tr:last-child td{border-bottom:none}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
.market{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-weight:600}
.label{display:inline-block;padding:1px 9px;border-radius:6px;font-size:11px;font-weight:700;
  letter-spacing:.06em;border:1px solid currentColor}
.label-bull{color:var(--bull)} .label-bear{color:var(--bear)}
.label-turbulent{color:var(--turbulent)} .label-unknown,.label-none,.label-withheld{color:var(--muted)}
.tag{display:inline-block;margin-left:6px;padding:0 6px;border-radius:4px;font-size:11px;
  color:var(--muted);border:1px dashed var(--line)}
.estimate .value{font-weight:620}
.estimate .band{color:var(--muted);font-size:13px}
.estimate.unvalidated .value,.estimate.unvalidated .band{color:var(--muted);opacity:.75}
.sleeve-name{color:var(--muted);font-size:12px;margin-left:6px;font-weight:400}
.sleeve-context{color:var(--muted);font-size:14px;margin:0 0 10px}
.sleeve-context .label{margin:0 2px;vertical-align:baseline}
.sample,.status{color:var(--muted);font-size:12px}
.status{display:block}
th.today,td.today{background:var(--today)}
thead th.today{color:var(--accent);border-bottom:2px solid var(--accent)}
#sleeve-matrix h3{margin:22px 0 8px;font-size:14px;font-weight:650}
tr.withheld-row td.reason,tr.unpublished-row td.reason,tr.unavailable-row td.reason{
  color:var(--muted);font-size:13px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(430px,1fr));gap:14px}
.panel{margin:0;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.panel figcaption{display:flex;justify-content:space-between;gap:12px;align-items:baseline;
  font-size:13px;margin-bottom:6px}
.panel .meta{color:var(--muted);font-size:12px;text-align:right}
.chart{display:block;width:100%;height:auto}
.chart .price-path{fill:none;stroke:var(--ink);stroke-width:1.6;opacity:.85;
  stroke-linejoin:round;vector-effect:non-scaling-stroke}
.chart .baseline{stroke:var(--line);stroke-width:1}
.ribbon{fill-opacity:.55}
.ribbon-bull{fill:var(--bull)} .ribbon-bear{fill:var(--bear)}
.ribbon-turbulent{fill:var(--turbulent)}
.legend{list-style:none;display:flex;gap:18px;margin:0 0 12px;padding:0;font-size:12px;color:var(--muted)}
.legend span.swatch{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
.swatch-bull{background:var(--bull)} .swatch-bear{background:var(--bear)}
.swatch-turbulent{background:var(--turbulent)}
.notes{font-size:13px;color:var(--muted)}
.notes li{margin:3px 0}
footer{margin-top:40px;padding-top:14px;border-top:1px solid var(--line);
  color:var(--muted);font-size:12px}
@media (max-width:560px){ .grid{grid-template-columns:1fr} h1{font-size:24px} }
""".strip()


def _header(view: View) -> list[str]:
    kind = "Replayed view" if view.replay else "Regime signal"
    stamp = (
        " · rebuilt from the published history"
        if view.replay
        else ' · published <time datetime="'
        f'{_instant(view.published_at)}">{_instant(view.published_at)}</time>'
    )
    return [
        '<header class="masthead">',
        '<p class="eyebrow">Market regime · internal research</p>',
        f"<h1>{kind}</h1>",
        '<p class="asof">As of '
        f'<strong><time datetime="{view.as_of.isoformat()}">{view.as_of.isoformat()}</time></strong>'
        f'{stamp} · model <code>{esc(view.model_version)}</code></p>',
        "</header>",
    ]


def _banners(view: View, last_session: date) -> list[str]:
    out: list[str] = []
    if view.replay:
        out.append(
            f'<div class="banner banner-replay" id="replay"><strong>Replay.</strong> '
            f"This view was rebuilt from the published history as of {view.as_of}. Rows after "
            f"{view.as_of} are not shown, and neither are the last run's withholding reasons or "
            f"notes, which describe the last run and not this session. A scorecard written after "
            f"this session is withheld for the same reason.</div>"
        )
    if view.as_of > last_session:
        raise DataError(
            f"the publication is dated {view.as_of}, after the last completed session "
            f"({last_session}); a signal cannot describe a session that has not finished"
        )
    if view.as_of < last_session and not view.replay:
        behind = len(sessions("NYSE", view.as_of + timedelta(days=1), last_session))
        out.append(
            f'<div class="banner banner-stale" id="staleness"><strong>Stale.</strong> '
            f"The latest published session is {view.as_of}, {behind} sessions behind the last "
            f"completed NYSE session ({last_session}). Check the daily job's log before "
            f"treating these labels as current.</div>"
        )
    if view.withheld:
        reasons = "".join(
            f"<li><code>{esc(market)}</code> — {esc(reason)}</li>" for market, reason in view.withheld
        )
        out.append(
            f'<div class="banner banner-withheld" id="withheld">'
            f"<strong>{len(view.withheld)} market(s) withheld.</strong> The run published "
            f"without them; nothing was filled in.<ul>{reasons}</ul></div>"
        )
    return out


def _market_table(view: View) -> list[str]:
    out = [
        '<section aria-labelledby="markets-heading">',
        '<h2 id="markets-heading">Today\'s regime<span class="hint">'
        "label, confidence and expected 1-month log return</span></h2>",
        "<table>",
        "<caption>One row per market in the v1 universe. An estimate is greyed out and tagged "
        "while <code>forecast_validated</code> is false (scope spec §3).</caption>",
        "<thead><tr>"
        '<th scope="col">Market</th><th scope="col">As of</th><th scope="col">Label</th>'
        '<th scope="col" class="num">Confidence</th>'
        '<th scope="col">Expected 1-month return [p10, p90]</th>'
        '<th scope="col">History, same regime</th>'
        '<th scope="col" class="num">Days in regime</th>'
        "</tr></thead>",
        "<tbody>",
    ]
    withheld = dict(view.withheld)
    rows = {record.market: record for record in view.records}
    shown = list(MARKET_NAMES) + sorted(set(rows) - set(MARKET_NAMES))
    for market in shown:
        record = rows.get(market)
        if record is not None:
            validated = bool(record.forecast_validated)
            css = "estimate" if validated else "estimate unvalidated"
            tag = "" if validated else '<span class="tag">unvalidated</span>'
            headline = (
                f"headline {esc(record.headline_estimator)}"
                if record.headline_estimator
                else "headline estimator unset"
            )
            history = (
                "—"
                if record.hist_ret_1m_label is None
                else f"{percent(record.hist_ret_1m_label)}"
            )
            # A sparse feed (Brent on a UK holiday) publishes its last print, so
            # the row's own date can trail the session the view describes.
            trailing = (
                ' <span class="tag">last print</span>'
                if record.as_of_date < view.as_of
                else ""
            )
            count = "—" if record.hist_n_label is None else str(record.hist_n_label)
            out.append(
                f'<tr class="market-row" data-market="{esc(market)}">'
                f'<th scope="row" class="market">{esc(market)}</th>'
                f'<td class="asof">{record.as_of_date.isoformat()}{trailing}</td>'
                f"<td>{label_chip(record.label, ambiguous=record.ambiguous)}</td>"
                f'<td class="num">{number(record.confidence)}</td>'
                f'<td class="{css}"><span class="value">{percent(record.exp_ret_1m)}</span> '
                f'<span class="band">[{percent(record.ret_1m_p10)}, '
                f"{percent(record.ret_1m_p90)}]</span> "
                f'<span class="muted">{headline}</span>{tag}</td>'
                f'<td class="num">{history} <span class="muted">(n={count})</span></td>'
                f'<td class="num">{record.days_in_regime}</td>'
                "</tr>"
            )
        elif market in withheld:
            out.append(
                f'<tr class="market-row withheld-row" data-market="{esc(market)}">'
                f'<th scope="row" class="market">{esc(market)}</th>'
                f'<td class="asof">—</td>'
                f'<td><span class="label label-withheld">withheld</span></td>'
                f'<td class="num">—</td>'
                f'<td colspan="3" class="reason">{esc(withheld[market])}</td>'
                "</tr>"
            )
        else:
            reason = (
                f"no published row for this market on or before {view.as_of}"
                if view.replay
                else "not in this run's records and not listed as withheld: no record to show"
            )
            out.append(
                f'<tr class="market-row unpublished-row" data-market="{esc(market)}">'
                f'<th scope="row" class="market">{esc(market)}</th>'
                f'<td class="asof">—</td>'
                f'<td><span class="label label-none">not published</span></td>'
                f'<td class="num">—</td>'
                f'<td colspan="3" class="reason">{esc(reason)}</td>'
                "</tr>"
            )
    out += ["</tbody>", "</table>", "</section>"]
    return out


def _sleeve_reason(record: sleeve_signal.Record) -> str:
    """Why a cell carries no number, in words a reader does not need the spec for."""
    floors = (
        f"fewer than {DEFAULT_POLICY.minimum_windows} matured windows or "
        f"{DEFAULT_POLICY.minimum_disjoint} disjoint windows in this cell"
    )
    return {
        "PRE_INCEPTION": "the sleeve had not launched by this session",
        "INACTIVE": "the sleeve had stopped trading by this session",
        "INSUFFICIENT_HISTORY": floors,
        "INPUT_UNAVAILABLE": "the sleeve's or SPY's same-session close was missing",
    }.get(record.estimate_status, record.estimate_status)


def _sample(record: sleeve_signal.Record) -> str:
    """The counts behind a cell; a failed input has none it can vouch for (§3)."""
    if record.n is None:
        return "no count"
    return f"n={record.n} · {record.n_disjoint} disjoint"


def _sleeve_rows(
    cells: tuple[sleeve_signal.Record, ...], regime: str
) -> list[sleeve_signal.Record]:
    """The current-regime cells, ranked by excess return then ticker (§3 MARK-6).

    Only ``AVAILABLE`` cells carry an excess estimate, so the others cannot be
    ranked; they follow in ticker order, where a reader sees the reason instead.
    """
    current = [row for row in cells if row.conditioning_regime == regime]
    ranked = sorted(
        (row for row in current if row.exp_excess_1m is not None),
        key=lambda row: (-row.exp_excess_1m, row.sleeve),
    )
    return ranked + sorted(
        (row for row in current if row.exp_excess_1m is None),
        key=lambda row: row.sleeve,
    )


def _estimate(
    row: sleeve_signal.Record,
    value: float,
    low: float,
    high: float,
    *,
    tag: bool = False,
) -> tuple[str, str]:
    """One estimate and its band, greyed out with a tag while C5 is not a pass."""
    css = "estimate" if row.forecast_validated else "estimate unvalidated"
    badge = (
        '<span class="tag">unvalidated</span>'
        if tag and not row.forecast_validated
        else ""
    )
    return (
        f'<span class="value">{percent(value)}</span> '
        f'<span class="band">[{percent(low)}, {percent(high)}]</span>{badge}',
        css,
    )


def _sleeve_table(view: View, us_eq: Record) -> list[str]:
    """The ranked sleeve table of §3's MARK-6 dashboard."""
    names = {entry.ticker: entry.name for entry in sleeve_universe()}
    rows = _sleeve_rows(view.sleeves.cells, us_eq.label)
    out = [
        "<table>",
        "<caption>One row per sleeve, ranked by expected excess return over SPY for today's "
        "<code>US_EQ</code> label; equal estimates are ordered by ticker. Each cell's "
        "absolute return, excess return, their empirical p10/p90 bands and sample come "
        "from the same paired windows, and its C5 verdict from the MARK-4 scorecard the "
        "row was published with. A sleeve with no estimate is listed last with the reason, "
        "and an unvalidated estimate is greyed out, never hidden (scope spec §3, §6 Q8)."
        "</caption>",
        "<thead><tr>"
        '<th scope="col" class="num">#</th>'
        '<th scope="col">Sleeve</th>'
        '<th scope="col">Group</th>'
        '<th scope="col">Expected 1M return [p10, p90]</th>'
        '<th scope="col">Excess over SPY [p10, p90]</th>'
        '<th scope="col">Sample</th>'
        '<th scope="col">C5</th>'
        "</tr></thead>",
        "<tbody>",
    ]
    rank = 0
    for row in rows:
        name = names.get(row.sleeve)
        label = (
            f'<span class="market">{esc(row.sleeve)}</span>'
            + (f'<span class="sleeve-name">{esc(name)}</span>' if name else "")
        )
        if row.estimate_status == "AVAILABLE":
            rank += 1
            absolute, absolute_css = _estimate(
                row, row.exp_ret_1m, row.ret_1m_p10, row.ret_1m_p90, tag=True
            )
            excess, excess_css = _estimate(
                row, row.exp_excess_1m, row.excess_1m_p10, row.excess_1m_p90
            )
            out.append(
                f'<tr class="sleeve-row" data-sleeve="{esc(row.sleeve)}">'
                f'<td class="num rank">{rank}</td>'
                f'<th scope="row" class="sleeve">{label}</th>'
                f"<td>{esc(row.sleeve_group)}</td>"
                f'<td class="{absolute_css}">{absolute}</td>'
                f'<td class="{excess_css}">{excess}</td>'
                f'<td class="sample">{esc(_sample(row))}</td>'
                f"<td>{chip(row.validation_status)}</td>"
                "</tr>"
            )
        else:
            out.append(
                f'<tr class="sleeve-row unavailable-row" data-sleeve="{esc(row.sleeve)}" '
                f'data-status="{esc(row.estimate_status)}">'
                '<td class="num rank">—</td>'
                f'<th scope="row" class="sleeve">{label}</th>'
                f"<td>{esc(row.sleeve_group)}</td>"
                f'<td colspan="2" class="reason"><span class="muted">—</span> '
                f"<strong>{esc(row.estimate_status)}</strong> — "
                f"{esc(_sleeve_reason(row))}</td>"
                f'<td class="sample">{esc(_sample(row))}</td>'
                f"<td>{chip(row.validation_status)}</td>"
                "</tr>"
            )
    out += ["</tbody>", "</table>"]
    return out


def _sleeve_matrix(
    view: View, us_eq: Record, rows: list[sleeve_signal.Record], *, absolute: bool
) -> list[str]:
    """One sleeve-by-regime view: three regime columns, today's highlighted."""
    fields = (
        ("exp_ret_1m", "ret_1m_p10", "ret_1m_p90")
        if absolute
        else ("exp_excess_1m", "excess_1m_p10", "excess_1m_p90")
    )
    cells = {
        (row.sleeve, row.conditioning_regime): row for row in view.sleeves.cells
    }
    kind = "absolute" if absolute else "excess"
    what = (
        "expected absolute 1-month total return"
        if absolute
        else "expected excess return over SPY"
    )
    out = [
        f'<h3 id="matrix-{kind}-heading">{esc(kind.capitalize())} view</h3>',
        f'<table id="matrix-{kind}" aria-labelledby="matrix-{kind}-heading">',
        f"<caption>The {what} of each sleeve under each <code>US_EQ</code> regime: the "
        "mean of matured 21-session windows, its empirical p10/p90 band and the sample. "
        "The highlighted column is today's published label. A cell that cannot be "
        "estimated is blank with its status (scope spec §3).</caption>",
        '<thead><tr><th scope="col">Sleeve</th>',
    ]
    for regime in REGIMES:
        today = regime == us_eq.label
        css = "num today" if today else "num"
        mark = ' <span class="tag">today</span>' if today else ""
        out.append(f'<th scope="col" class="{css}">{esc(regime)}{mark}</th>')
    out += ["</tr></thead>", "<tbody>"]
    for row in rows:
        out.append(
            f'<tr class="matrix-row" data-sleeve="{esc(row.sleeve)}">'
            f'<th scope="row" class="market">{esc(row.sleeve)}</th>'
        )
        for regime in REGIMES:
            cell = cells[(row.sleeve, regime)]
            today = regime == us_eq.label
            attributes = f'data-regime="{esc(regime)}"'
            if today:
                attributes += ' data-today="true"'
            if cell.estimate_status == "AVAILABLE":
                value, low, high = (getattr(cell, name) for name in fields)
                css = (
                    "num estimate"
                    if cell.forecast_validated
                    else "num estimate unvalidated"
                )
                if today:
                    css += " today"
                out.append(
                    f'<td class="{css}" {attributes}>'
                    f'<span class="value">{percent(value)}</span> '
                    f'<span class="band">[{percent(low)}, {percent(high)}]</span> '
                    f'<span class="status">{esc(_sample(cell))}</span></td>'
                )
            else:
                css = "num today" if today else "num"
                out.append(
                    f'<td class="{css}" {attributes}><span class="muted">—</span> '
                    f'<span class="status">{esc(cell.estimate_status)}</span></td>'
                )
        out.append("</tr>")
    out += ["</tbody>", "</table>"]
    return out


def _sleeve_section(view: View) -> list[str]:
    """The ranked sleeve table and the sleeve-by-regime matrix (§3 MARK-6)."""
    us_eq = next((record for record in view.records if record.market == "US_EQ"), None)
    out = [
        '<section id="sleeves" aria-labelledby="sleeves-heading">',
        '<h2 id="sleeves-heading">Sleeves<span class="hint">'
        "expected 1-month total return over SPY, conditioned on the US_EQ label</span></h2>",
    ]
    if us_eq is not None:
        out.append(
            '<p class="sleeve-context">Today\'s <code>US_EQ</code> label is '
            f"{label_chip(us_eq.label, ambiguous=us_eq.ambiguous)} on "
            f'<time datetime="{us_eq.as_of_date.isoformat()}">{us_eq.as_of_date}</time>.'
            + (
                ""
                if not view.sleeves.shown
                else " The table below is that column of the matrix."
            )
            + "</p>"
        )
    if us_eq is None or not view.sleeves.shown:
        reason = view.sleeves.reason or "no US_EQ record to condition the sleeves on"
        out.append(
            '<p class="muted" id="sleeves-withheld"><strong>Sleeve view withheld.</strong> '
            f"{esc(reason)}</p>"
        )
        out.append("</section>")
        return out
    out += _sleeve_table(view, us_eq)
    out.append("</section>")

    rows = _sleeve_rows(view.sleeves.cells, us_eq.label)
    docket = f"as of {view.sleeves.as_of}" + (
        " (from the sleeve history)" if view.replay else ""
    )
    out += [
        '<section id="sleeve-matrix" aria-labelledby="matrix-heading">',
        '<h2 id="matrix-heading">Sleeve by regime<span class="hint">'
        f"{docket} · all three US_EQ labels</span></h2>",
        '<p class="muted">Every cell is one sleeve conditioned on one regime. The three '
        "columns are the published states; today's is highlighted and is what the ranked "
        'table reads. A cell with no estimate shows its status rather than a number.</p>',
    ]
    out += _sleeve_matrix(view, us_eq, rows, absolute=False)
    out += _sleeve_matrix(view, us_eq, rows, absolute=True)
    out.append("</section>")
    return out


def _runs(rows: list[Record]) -> list[tuple[str, int, int]]:
    runs: list[tuple[str, int, int]] = []
    for index, record in enumerate(rows):
        if runs and runs[-1][0] == record.label:
            label, start, _ = runs[-1]
            runs[-1] = (label, start, index)
        else:
            runs.append((record.label, index, index))
    return runs


def _chart(rows: list[Record]) -> str:
    """One market's price line over a ribbon of its published labels, as inline SVG."""
    width, height = 1000.0, 160.0
    top, bottom = 10.0, 118.0
    ribbon_top, ribbon_height = 132.0, 20.0
    step = width / len(rows)
    runs = _runs(rows)
    aria = (
        f"{rows[0].market}: {len(rows)} published sessions, "
        f"{rows[0].as_of_date} to {rows[-1].as_of_date}, {len(runs)} regime runs"
    )
    parts = [
        f'<svg class="chart" viewBox="0 0 {width:g} {height:g}" role="img" '
        f'aria-label="{esc(aria)}" preserveAspectRatio="none">'
    ]
    for label, start, end in runs:
        css = {
            "BULL": "ribbon-bull",
            "BEAR": "ribbon-bear",
            "TURBULENT": "ribbon-turbulent",
        }.get(label, "ribbon-unknown")
        parts.append(
            f'<rect class="ribbon {css}" x="{start * step:.2f}" y="{ribbon_top:g}" '
            f'width="{(end - start + 1) * step:.2f}" height="{ribbon_height:g}"><title>'
            f"{esc(label)} {rows[start].as_of_date} to {rows[end].as_of_date}</title></rect>"
        )
    if any(record.close is not None for record in rows):
        closes = [record.close for record in rows if record.close is not None]
        low, high = min(closes), max(closes)
        span = (high - low) or 1.0
        low, high = low - span * 0.04, high + span * 0.04
        points, previous = [], None
        for index, record in enumerate(rows):
            if record.close is None:
                previous = None
                continue
            x = (index + 0.5) * step
            y = bottom - (record.close - low) / (high - low) * (bottom - top)
            points.append(("M" if previous is None else "L") + f"{x:.2f},{y:.2f}")
            previous = index
        parts.append(f'<path class="price-path" d="{" ".join(points)}"/>')
        parts.append(
            f'<line class="baseline" x1="0" y1="{ribbon_top - 4:g}" x2="{width:g}" '
            f'y2="{ribbon_top - 4:g}"/>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _history_panels(view: View) -> list[str]:
    by_market: dict[str, list[Record]] = {}
    for record in view.history:
        by_market.setdefault(record.market, []).append(record)
    ordered = sorted(by_market, key=_market_order)

    out = [
        '<section aria-labelledby="history-heading">',
        '<h2 id="history-heading">Price history shaded by regime'
        '<span class="hint">published history of the current model version</span></h2>',
        '<ul class="legend">'
        '<li><span class="swatch swatch-bull"></span>BULL</li>'
        '<li><span class="swatch swatch-bear"></span>BEAR</li>'
        '<li><span class="swatch swatch-turbulent"></span>TURBULENT</li>'
        "</ul>",
        '<div class="grid">',
    ]
    for market in ordered:
        rows = sorted(by_market[market], key=lambda record: record.as_of_date)
        runs = len(_runs(rows))
        meta = (
            f"{len(rows)} sessions · {rows[0].as_of_date} to {rows[-1].as_of_date} · "
            f"{runs} regime run(s)"
        )
        out.append(
            f'<figure class="panel" data-market="{esc(market)}">'
            f'<figcaption><span class="market">{esc(market)}</span>'
            f'<span class="meta">{meta}</span></figcaption>'
            f"{_chart(rows)}"
        )
        if all(record.close is None for record in rows):
            out.append(
                '<p class="muted">no price series: this market\'s input is a derived daily '
                "return, so spec §3 publishes <code>close</code> as null</p>"
            )
        out.append("</figure>")
    for market in view.missing:
        out.append(
            f'<figure class="panel" data-market="{esc(market)}">'
            f'<figcaption><span class="market">{esc(market)}</span>'
            '<span class="meta">no published history</span></figcaption>'
            '<p class="muted">No published row for this market in this view.</p>'
            "</figure>"
        )
    out += ["</div>", "</section>"]
    return out


def _market_criteria(card: Scorecard) -> list[str]:
    """C1–C3 per market: the market-level verdict a portfolio manager needs."""
    rows: dict[str, dict[str, dict]] = {}
    for row in card.criteria:
        market = row.get("market")
        if not market or row.get("criterion") not in ("C1", "C2", "C3"):
            continue
        if row.get("status") == "REPORTED":
            continue
        rows.setdefault(str(market), {})[str(row["criterion"])] = row
    if not rows:
        return []
    out = [
        "<h3>Market-level criteria</h3>",
        "<table>",
        "<caption>C1 forecast skill, C2 calibration and C3 volatility separation from the "
        "scorecard's own rows.</caption>",
        "<thead><tr><th scope=\"col\">Market</th>"
        + "".join(f'<th scope="col">{name}</th>' for name in ("C1", "C2", "C3"))
        + "</tr></thead><tbody>",
    ]
    for market in sorted(rows, key=_market_order):
        cells = []
        for criterion in ("C1", "C2", "C3"):
            row = rows[market].get(criterion)
            if row is None:
                cells.append('<td class="muted">—</td>')
                continue
            detail = f" {metric(row.get('value'))}"
            reason = row.get("reason") or ""
            title = f' title="{esc(reason)}"' if reason else ""
            cells.append(f"<td{title}>{chip(str(row['status']))}{esc(detail)}</td>")
        out.append(
            f"<tr><th scope=\"row\" class=\"market\">{esc(market)}</th>{''.join(cells)}</tr>"
        )
    out += ["</tbody>", "</table>"]
    return out


def _failing_criteria(card: Scorecard) -> list[str]:
    failing = [
        row
        for row in card.criteria
        if str(row.get("status")) in ("FAIL", "UNAVAILABLE") and row.get("criterion")
    ]
    if not failing:
        return ['<p class="muted">No criterion failed or was unavailable.</p>']
    out = [
        "<h3>What did not pass</h3>",
        "<table>",
        '<caption>Failing and unavailable rows, as the scorecard recorded them; a failure is '
        "a finding, not a threshold to tune.</caption>",
        '<thead><tr><th scope="col">Criterion</th><th scope="col">Market</th>'
        '<th scope="col">Window</th><th scope="col" class="num">Value</th>'
        '<th scope="col" class="num">Threshold</th><th scope="col">Why</th>'
        "</tr></thead><tbody>",
    ]
    for row in failing:
        out.append(
            f"<tr><td>{chip(str(row['status']))} <strong>{esc(row['criterion'])}</strong></td>"
            f'<td class="market">{esc(row.get("market") or "all")}</td>'
            f"<td>{esc(row.get('window') or '—')}</td>"
            f'<td class="num">{metric(row.get("value"))}</td>'
            f'<td class="num">{metric(row.get("threshold"))}</td>'
            f'<td class="muted">{esc(row.get("reason") or row.get("note") or "")}</td></tr>'
        )
    out += ["</tbody>", "</table>"]
    return out


def _scorecard_section(card: Scorecard, view: View) -> list[str]:
    if view.replay and card.created_at.astimezone(UTC).date() > view.as_of:
        return [
            '<section id="scorecard" aria-labelledby="scorecard-heading">',
            '<h2 id="scorecard-heading">Latest scorecard — MARK-4</h2>',
            f'<p class="muted">Withheld from this replay: the scorecard was written on '
            f"{card.created_at.astimezone(UTC).date()}, after the replayed session "
            f"({view.as_of}). Showing it here would put a later verdict on an earlier view.</p>",
            "</section>",
        ]
    out = [
        '<section id="scorecard" aria-labelledby="scorecard-heading">',
        '<h2 id="scorecard-heading">Latest scorecard — MARK-4<span class="hint">'
        "backtest and evaluation, capped at the research cutoff</span></h2>",
        f'<p>Verdict {chip(card.verdict)} · {card.criteria_passed} of '
        f"{card.criteria_scored} scored criteria passed"
        f" ({card.criteria_failed} failed) · report {esc(_instant(card.created_at))}"
        + (f" · <code>{esc(card.trial_id)}</code>" if card.trial_id else "")
        + (f" · policy <code>{esc(card.policy_hash[:12])}</code>" if card.policy_hash else "")
        + "</p>",
        "<table>",
        "<caption>The scorecard's sections, as scored.</caption>",
        "<thead><tr><th scope=\"col\">Section</th><th scope=\"col\">Status</th>"
        + "".join(
            f'<th scope="col" class="num">{name}</th>'
            for name in ("Pass", "Fail", "Unavailable", "Out of window", "Total")
        )
        + "</tr></thead><tbody>",
    ]
    for key, title, status, counts, total in card.sections:
        out.append(
            f'<tr><th scope="row">{esc(key)}. {esc(title)}</th><td>{chip(str(status))}</td>'
            + "".join(
                f'<td class="num">{int(counts.get(name, 0))}</td>'
                for name in ("PASS", "FAIL", "UNAVAILABLE", "OUT_OF_WINDOW")
            )
            + f'<td class="num">{int(total)}</td></tr>'
        )
    out += ["</tbody>", "</table>"]
    out += _market_criteria(card)
    out += _failing_criteria(card)
    out.append("</section>")
    return out


def _notes(view: View) -> list[str]:
    if not view.notes:
        return []
    return [
        '<section aria-labelledby="notes-heading">',
        '<h2 id="notes-heading">Notes from the run</h2>',
        '<ul class="notes">',
        *(f"<li>{esc(note)}</li>" for note in view.notes),
        "</ul>",
        "</section>",
    ]


def render(view: View, card: Scorecard, *, now: datetime, last_session: date) -> str:
    """The whole page, as one self-contained document."""
    title = f"Market regime — {view.as_of.isoformat()}"
    body: list[str] = []
    body += _header(view)
    body += _banners(view, last_session)
    body += _market_table(view)
    body += _sleeve_section(view)
    body += _history_panels(view)
    body += _scorecard_section(card, view)
    body += _notes(view)
    body.append(
        f"<footer>Generated {_instant(now)} by "
        f"<code>market-regime-dashboard</code> from <code>{signal.LATEST}</code> "
        f"(schema {signal.SCHEMA_VERSION}) and <code>{signal.HISTORY_CSV}</code> for model "
        f"<code>{esc(view.model_version)}</code>, the sleeve files and MARK-4's scorecard. "
        f"It reads nothing else: no store, no refit, and no row that is not already "
        f"published.</footer>"
    )
    return "\n".join(
        [
            "<!doctype html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{esc(title)}</title>",
            f"<style>{_style()}</style>",
            "</head>",
            "<body>",
            '<div class="wrap">',
            *body,
            "</div>",
            "</body>",
            "</html>",
            "",
        ]
    )


# --- the run --------------------------------------------------------------


def write(page: str, path: Path) -> None:
    """Replace the page atomically, so a reader never opens a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-", delete=False)
    handle.close()
    temporary = Path(handle.name)
    try:
        temporary.write_text(page, encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def build(
    directory: Path,
    scorecard: Path = DEFAULT_SCORECARD,
    *,
    now: datetime,
    as_of: date | None = None,
    lock_timeout: float | None = LOCK_TIMEOUT,
) -> Path:
    """Render the dashboard for ``directory`` and return the page's path.

    The publisher's lock is taken before anything is read, so the three files are
    one publication rather than a torn mix of two, and ``dashboard.html`` is never
    older than the rows it draws.
    """
    if now.utcoffset() is None:
        raise ValueError("now must include a timezone")
    destination = directory / DASHBOARD
    with writer_lock(directory / signal.HISTORY_CSV, timeout=lock_timeout):
        view = load(directory, as_of=as_of)
        card = read_scorecard(Path(scorecard))
        write(
            render(view, card, now=now, last_session=last_completed_session(now)),
            destination,
        )
    return destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render the MARK-6 dashboard from a published signal directory."
    )
    parser.add_argument("--out-dir", type=Path, default=signal.DEFAULT_OUT_DIR)
    parser.add_argument(
        "--scorecard", type=Path, default=DEFAULT_SCORECARD,
        help=f"MARK-4's latest scorecard (default {DEFAULT_SCORECARD})",
    )
    parser.add_argument(
        "--as-of", type=date.fromisoformat,
        help="replay the view as of an earlier published session, without looking past it",
    )
    parser.add_argument(
        "--lock-timeout", type=float, default=LOCK_TIMEOUT, metavar="SECONDS",
        help=f"how long to wait for the publisher's lock on --out-dir "
             f"(default {LOCK_TIMEOUT:g}; it exits non-zero rather than wait longer)",
    )
    args = parser.parse_args(argv)

    try:
        path = build(
            args.out_dir,
            args.scorecard,
            now=datetime.now(UTC),
            as_of=args.as_of,
            lock_timeout=args.lock_timeout,
        )
    except (DataError, LockTimeout) as exc:
        print(f"dashboard failed: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
