"""MARK-14: the published sleeve cells of scope spec §3.

Every price here is synthetic and dated on or before 2020-12-31. The fixtures
exist to exercise the publisher — the statuses, the paired sample, the
append-only history — and never fit a shipped model or touch the sealed window
(AGENTS.md).

The load-bearing tests are ``test_a_truncated_replay_reproduces_every_cell``,
``test_a_later_scorecard_leaves_published_rows_unchanged`` and
``test_a_revised_input_is_reported_as_drift_and_never_rewrites_a_row``:
published sleeve cells are point-in-time, so a row that is already out never
moves.
"""

from __future__ import annotations

import csv
import json
import zlib
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from decimal import Decimal
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
import pytest

from market_regime import sleeve_signal
from market_regime.calendars import sessions
from market_regime.library import cutoff_at
from market_regime.sleeve_forecast import DEFAULT_POLICY, build_panel
from market_regime.sleeves import (
    Sleeve,
    SleeveGroup,
    benchmark_sleeve,
    manifest_id,
    sleeve_universe,
)
from market_regime.sources import DataError, Series
from market_regime.storage import ActionKind, ActionStore, CsvStore, Observation, StoredAction

STAMP = datetime(2020, 12, 31, 22, 0, tzinfo=UTC)
VERSION = "mr-test+0123456789ab"
START, END = date(2018, 7, 2), date(2020, 12, 31)


def axis() -> tuple[date, ...]:
    return tuple(sessions("NYSE", START, END))


def label_path(days, *, version=VERSION):
    """A US_EQ label archive cycling BULL, BEAR and TURBULENT in three blocks."""

    @dataclass(frozen=True)
    class Label:
        market: str
        as_of_date: date
        label: str
        model_version: str

    regimes = ("BULL", "BEAR", "TURBULENT")
    return [
        Label("US_EQ", day, regimes[(index * 3) // len(days)], version)
        for index, day in enumerate(days)
    ]


def price_path(ticker: str, days, *, start=None, stop=None, drift=0.0002, vol=0.01):
    """A deterministic synthetic adjusted-close path, one print per session."""
    seed = zlib.crc32(ticker.encode("utf-8"))
    rng = np.random.default_rng(seed)
    chosen = list(days)
    if start is not None:
        chosen = [day for day in chosen if day >= start]
    if stop is not None:
        chosen = [day for day in chosen if day <= stop]
    returns = drift + vol * rng.standard_normal(len(chosen))
    levels = 100.0 * np.exp(np.cumsum(returns))
    return dict(zip(chosen, (float(level) for level in levels)))


def session_close(day: date) -> datetime:
    """When a session's close was released in New York, in UTC.

    16:00 New York is 20:00 or 21:00 UTC; 21:00 is the later of the two and still
    precedes every 19:00 New York cutoff, so it is the timestamp a live ingest
    would carry for that print.
    """
    return datetime.combine(day, time(21, 0), tzinfo=UTC)


def cutoff_on(day: date) -> datetime:
    """The 19:00 New York cutoff of a session, in UTC (the run instant for a replay)."""
    return cutoff_at(day)


def store_with(directory: Path, prices: dict[str, dict[date, float]], *, retrieved_at=None) -> CsvStore:
    """A store holding each ticker's close and *adjusted* close.

    ``retrieved_at`` decides each print's vintage: left out, the session's own
    close (a live ingest); a datetime, that instant for every print; a callable
    ``(ticker, day) -> datetime``, one instant per print so a test can model a
    correction that arrived after a run.
    """
    from market_regime.sleeves import sleeve_registry

    series_for = {
        entry.ticker: (entry.series, entry.adjusted) for entry in sleeve_registry()
    }
    directory.mkdir(parents=True, exist_ok=True)
    store = CsvStore(directory)
    stamp = (lambda ticker, day: session_close(day)) if retrieved_at is None else retrieved_at
    store.replace(
        [
            Observation(
                series,
                day,
                value,
                "test",
                stamp(ticker, day) if callable(stamp) else stamp,
            )
            for ticker, series in prices.items()
            for day, value in series.items()
            for series in series_for.get(ticker, (Series(ticker),))
        ]
    )
    return store


def store_observations(directory: Path, rows) -> CsvStore:
    """A store over existing observations, keeping their vintages."""
    directory.mkdir(parents=True, exist_ok=True)
    store = CsvStore(directory)
    store.replace(list(rows))
    return store


def revised_versions(store: CsvStore, versions):
    """Append later *versions* of existing prints in one write, as a correction does.

    The store is append-only in production: the earlier version stays, so a run
    bounded at the earlier instant reads it and a later run reads the revision.
    Rewriting the whole store instead would delete the history the replay needs.
    """
    observations = [
        Observation(series, day, value, "test", retrieved_at)
        for entry, day, value, retrieved_at in versions
        for series in (entry.series, entry.adjusted)
    ]
    store.replace(store.read() + observations)
    return store


def revised_version(store: CsvStore, entry, day: date, value: float, retrieved_at: datetime):
    return revised_versions(store, [(entry, day, value, retrieved_at)])


def full_prices(days, *, skip=(), extra=None):
    """Adjusted closes for the whole universe, minus ``skip``, plus ``extra``."""
    prices = {
        entry.ticker: price_path(entry.ticker, days)
        for entry in sleeve_universe()
        if entry.ticker not in skip
    }
    prices[benchmark_sleeve().ticker] = price_path(benchmark_sleeve().ticker, days)
    prices.update(extra or {})
    return prices


@pytest.fixture(scope="module")
def days():
    return axis()


@pytest.fixture
def directory(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    return out


def plan(
    store, directory, records, *, as_of, scorecard=None, entries=None, stamp=STAMP,
    known_at=None,
):
    return sleeve_signal.plan_sleeves(
        store,
        directory,
        records=records,
        as_of=as_of,
        published_at=stamp,
        known_at=known_at,
        version=VERSION,
        scorecard=scorecard,
        entries=entries,
    )


def by_key(records):
    return {(record.sleeve, record.conditioning_regime): record for record in records}


# --- the schema ------------------------------------------------------------


def test_the_field_order_is_the_spec_table():
    assert sleeve_signal.FIELDS == (
        "as_of_date", "sleeve", "sleeve_group", "conditioning_market",
        "conditioning_regime", "current_regime", "benchmark", "horizon_days",
        "estimator", "exp_ret_1m", "ret_1m_p10", "ret_1m_p90", "exp_excess_1m",
        "excess_1m_p10", "excess_1m_p90", "n", "n_disjoint", "estimate_status",
        "forecast_validated", "validation_status", "scorecard_id", "model_version",
        "sleeve_method_version", "input_snapshot_id", "published_at",
    )
    assert tuple(field.name for field in sleeve_signal._SCHEMA) == sleeve_signal.FIELDS


def test_every_sleeve_publishes_three_explicit_cells(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days), as_of=days[-1])
    cells = result.run.cells
    assert len(cells) == 45
    assert len({sleeve_signal.key(record) for record in cells}) == 45
    assert {record.sleeve for record in cells} == {entry.ticker for entry in sleeve_universe()}
    assert {record.conditioning_regime for record in cells} == set(("BULL", "BEAR", "TURBULENT"))
    assert [record.conditioning_regime for record in cells[:3]] == ["BULL", "BEAR", "TURBULENT"]
    assert all(record.estimate_status == "AVAILABLE" for record in cells)
    assert all(record.conditioning_market == "US_EQ" for record in cells)
    assert all(record.benchmark == "SPY" and record.horizon_days == 21 for record in cells)
    assert all(record.estimator == "HISTORICAL_BY_REGIME" for record in cells)
    assert all(record.sleeve_method_version == DEFAULT_POLICY.method_version for record in cells)
    # Every row carries today's published label; exactly one column is the current one.
    assert {record.current_regime for record in cells} == {label_path(days)[-1].label}
    assert sum(
        record.conditioning_regime == record.current_regime for record in cells
    ) == len(sleeve_universe())
    for record in cells:
        assert record.exp_ret_1m is not None
        assert record.ret_1m_p10 <= record.ret_1m_p90
        assert record.exp_excess_1m is not None
        assert record.excess_1m_p10 <= record.excess_1m_p90
        assert record.n >= DEFAULT_POLICY.minimum_windows
        assert record.n_disjoint >= DEFAULT_POLICY.minimum_disjoint


def test_the_history_round_trips_and_keeps_the_release_order(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days), as_of=days[-1])
    sleeve_signal.write_sleeves(result, directory)
    read_back = sleeve_signal.read_history(directory / sleeve_signal.HISTORY_CSV)
    assert read_back == result.history
    order = [
        (record.as_of_date, record.sleeve, sleeve_signal.REGIMES.index(record.conditioning_regime))
        for record in read_back
    ]
    assert order == sorted(order)
    # One row per planned cell, every published session in the archive.
    assert len(read_back) == len(days) * 45
    assert len({sleeve_signal.key(record) for record in read_back}) == len(read_back)
    table = pq.read_table(directory / sleeve_signal.HISTORY_PARQUET)
    assert tuple(table.column_names) == sleeve_signal.FIELDS
    assert table.num_rows == len(read_back)
    latest = json.loads((directory / sleeve_signal.LATEST).read_text(encoding="utf-8"))
    assert isinstance(latest, list) and len(latest) == 45
    assert latest[0]["as_of_date"] == days[-1].isoformat()
    assert set(latest[0]) == set(sleeve_signal.FIELDS)


def test_history_schema_drift_fails_loudly(days, tmp_path):
    directory = tmp_path / "out"
    directory.mkdir()
    (directory / sleeve_signal.HISTORY_CSV).write_text("date,sleeve\n2020-12-31,XLE\n", encoding="utf-8")
    store = store_with(tmp_path / "data", full_prices(days))
    with pytest.raises(DataError, match="schema drift"):
        plan(store, directory, label_path(days), as_of=days[-1])


# --- the statuses ----------------------------------------------------------


def short_axis() -> tuple[date, ...]:
    return tuple(sessions("NYSE", date(2020, 10, 1), date(2020, 12, 31)))


def test_insufficient_history_is_explicit_and_never_blank(tmp_path):
    days = short_axis()
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days), as_of=days[-1])
    assert result.run.cells
    assert all(record.estimate_status == "INSUFFICIENT_HISTORY" for record in result.run.cells)
    for record in result.run.cells:
        assert record.exp_ret_1m is None and record.exp_excess_1m is None
        assert record.ret_1m_p10 is None and record.excess_1m_p90 is None
        assert isinstance(record.n, int) and record.n < DEFAULT_POLICY.minimum_windows
        assert isinstance(record.n_disjoint, int)
    sleeve_signal.write_sleeves(result, directory)
    with (directory / sleeve_signal.HISTORY_CSV).open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert all(row["estimate_status"] == "INSUFFICIENT_HISTORY" for row in rows)
    assert all(row["exp_ret_1m"] == "" and row["n"] != "" for row in rows)


def test_pre_inception_cells_have_zero_counts(days, tmp_path):
    """A sleeve that had not launched carries PRE_INCEPTION with n = 0, never a blank."""
    first_print = days[20]
    entry = Sleeve(Series.XLE, Series.XLE_ADJ, "Energy", SleeveGroup.SECTOR, first_print)
    universe = tuple(entry if other.ticker == "XLE" else other for other in sleeve_universe())
    prices = full_prices(days)
    prices["XLE"] = price_path("XLE", days, start=first_print)
    store = store_with(tmp_path / "data", prices)
    directory = tmp_path / "out"
    result = plan(
        store, directory, label_path(days), as_of=days[-1], entries=universe
    )
    cells = [record for record in result.run.cells if record.sleeve == "XLE"]
    assert [cell.estimate_status for cell in cells] == ["AVAILABLE"] * 3
    history = [record for record in result.history if record.sleeve == "XLE"]
    before = [record for record in history if record.as_of_date < first_print]
    assert before
    assert all(record.estimate_status == "PRE_INCEPTION" for record in before)
    assert all(record.n == 0 and record.n_disjoint == 0 for record in before)
    assert all(record.exp_ret_1m is None for record in before)
    # The first eligible session is at or after the manifest's first print.
    assert min(record.as_of_date for record in history if record.n and record.n > 0) >= first_print


def test_inactive_cells_keep_the_historical_eligibility(days, tmp_path):
    """A fund that stopped trading is INACTIVE after it, with its matured sample intact."""
    cessation = days[350]
    entry = Sleeve(
        Series.XLE, Series.XLE_ADJ, "Energy", SleeveGroup.SECTOR,
        date(2000, 1, 1), cessation=cessation,
    )
    universe = tuple(entry if other.ticker == "XLE" else other for other in sleeve_universe())
    prices = full_prices(days)
    prices["XLE"] = price_path("XLE", days, stop=cessation)
    store = store_with(tmp_path / "data", prices)
    directory = tmp_path / "out"
    result = plan(store, directory, label_path(days), as_of=days[-1], entries=universe)
    history = [record for record in result.history if record.sleeve == "XLE"]
    after = [record for record in history if record.as_of_date > cessation]
    assert after
    assert all(record.estimate_status == "INACTIVE" for record in after)
    # The realised windows before the cessation are still counted, not zeroed out.
    assert all(record.n is not None for record in after)
    assert max(record.n for record in after) > 0
    assert all(record.exp_ret_1m is None for record in after)
    on_time = [record for record in history if record.as_of_date <= cessation]
    assert any(record.estimate_status == "AVAILABLE" for record in on_time)


def test_a_missing_etf_marks_only_its_own_cells(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days, skip={"XLE"}))
    result = plan(store, directory, label_path(days), as_of=days[-1])
    cells = by_key(result.run.cells)
    for regime in ("BULL", "BEAR", "TURBULENT"):
        assert cells[("XLE", regime)].estimate_status == "INPUT_UNAVAILABLE"
        assert cells[("XLE", regime)].n is None and cells[("XLE", regime)].n_disjoint is None
        assert cells[("XLF", regime)].estimate_status == "AVAILABLE"
    assert [ticker for ticker, _ in result.run.withheld] == ["XLE"]
    assert result.run.exit_code == 1
    history = [record for record in result.history if record.sleeve == "XLE"]
    assert all(record.estimate_status == "INPUT_UNAVAILABLE" for record in history)


def test_a_missing_spy_makes_every_estimate_unavailable(days, tmp_path):
    prices = full_prices(days)
    del prices["SPY"]
    store = store_with(tmp_path / "data", prices)
    directory = tmp_path / "out"
    result = plan(store, directory, label_path(days), as_of=days[-1])
    assert result.run.cells and all(
        record.estimate_status == "INPUT_UNAVAILABLE" for record in result.run.cells
    )
    assert all(record.n is None and record.n_disjoint is None for record in result.run.cells)
    assert all(record.exp_excess_1m is None for record in result.run.cells)
    assert {ticker for ticker, _ in result.run.withheld} == {
        entry.ticker for entry in sleeve_universe()
    }
    assert result.run.exit_code == 1


def test_a_missing_us_eq_label_withholds_the_whole_view(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days)[:-1], as_of=days[-1])
    assert result.run.cells == [] and result.latest == [] and result.history is None
    assert result.run.exit_code == 0
    assert "no published US_EQ label" in result.run.notes[0]
    sleeve_signal.write_sleeves(result, directory)
    assert json.loads((directory / sleeve_signal.LATEST).read_text(encoding="utf-8")) == []
    assert not (directory / sleeve_signal.HISTORY_CSV).exists()


def test_a_withheld_us_eq_label_withholds_the_whole_view(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = sleeve_signal.plan_sleeves(
        store,
        directory,
        records=label_path(days),
        as_of=days[-1],
        published_at=STAMP,
        version=VERSION,
        withheld_markets=[("US_EQ", "the equity feed is stale")],
        scorecard=None,
    )
    assert result.run.cells == [] and result.latest == []
    assert "stale" in result.run.notes[0]


# --- the paired sample -----------------------------------------------------


def test_absolute_and_excess_bands_rest_on_the_same_paired_sample(days, tmp_path):
    """A missing SPY endpoint removes the window from both bands, not just excess."""
    prices = full_prices(days)
    hole = days[300]
    del prices["SPY"][hole]
    store = store_with(tmp_path / "data", prices)
    directory = tmp_path / "out"
    result = plan(store, directory, label_path(days), as_of=days[-1])
    panel = build_panel(
        sessions=days,
        labels=[record.label for record in label_path(days)],
        prices={**{entry.ticker: prices[entry.ticker] for entry in sleeve_universe()},
                "SPY": prices["SPY"]},
        entries=sleeve_universe(),
    )
    reference = sleeve_signal.sweep_reference(panel, panel.sleeves[0])
    cell = by_key(result.run.cells)[("XLB", "BULL")]
    origin = len(days) - 1
    expected = reference.at(origin)["BULL"]
    assert expected.published
    assert cell.n == expected.n
    assert cell.n_disjoint == expected.n_disjoint
    assert cell.exp_ret_1m == pytest.approx(expected.exp_ret_1m, rel=1e-12)
    assert cell.exp_excess_1m == pytest.approx(expected.exp_excess_1m, rel=1e-12)
    assert cell.ret_1m_p10 == pytest.approx(expected.ret_1m_p10, rel=1e-12)
    assert cell.excess_1m_p90 == pytest.approx(expected.excess_1m_p90, rel=1e-12)
    # The hole removes exactly the window that ends on it from the paired count.
    assert cell.n < len(days)


def test_the_incremental_sweep_matches_the_reference(days):
    """The O(n log n) pass agrees with the reference at every origin, all regimes."""
    rng = np.random.default_rng(7)
    prices = {}
    for entry in sleeve_universe():
        values = price_path(entry.ticker, days)
        holes = rng.choice(len(days), size=8, replace=False)
        for index in holes:
            del values[days[index]]
        prices[entry.ticker] = values
    prices["SPY"] = price_path("SPY", days)
    panel = build_panel(
        sessions=days,
        labels=[record.label for record in label_path(days)],
        prices={**prices, "SPY": prices["SPY"]},
        entries=sleeve_universe(),
    )
    axis = panel.sleeves[0]
    fast = sleeve_signal.sweep(panel, axis)
    reference = sleeve_signal.sweep_reference(panel, axis)
    for origin in range(len(days)):
        for regime in ("BULL", "BEAR", "TURBULENT"):
            left = fast.at(origin)[regime]
            right = reference.at(origin)[regime]
            assert left.n == right.n
            assert left.n_disjoint == right.n_disjoint
            assert left.published == right.published
            for name in (
                "exp_ret_1m", "ret_1m_p10", "ret_1m_p90",
                "exp_excess_1m", "excess_1m_p10", "excess_1m_p90",
            ):
                fast_value, slow_value = getattr(left, name), getattr(right, name)
                assert (fast_value is None) == (slow_value is None), (origin, regime, name)
                if fast_value is not None:
                    assert fast_value == pytest.approx(slow_value, rel=1e-10, abs=1e-14)


# --- published history is point-in-time ------------------------------------


def test_a_truncated_replay_reproduces_every_cell(days, tmp_path):
    """A replay frozen at a date, and at the vintages of that date, is identical.

    The store is versioned by ``(series, date, retrieved_at)``. The replay therefore
    has to be cut twice: by observation date *and* by the vintage a run on that date
    could have seen. The store here also carries a later revision of an old print —
    the shape a source correction or a corporate action's re-adjusted path takes — so
    a replay that read the newest version regardless of its retrieval time would
    disagree.
    """
    prices = full_prices(days)
    entries = {entry.ticker: entry for entry in sleeve_universe()}
    cut = days[400]
    run_at = cutoff_on(cut)
    corrected = days[300]

    report_directory = tmp_path / "report"
    report_directory.mkdir()
    store = store_with(tmp_path / "data", prices)
    published = plan(
        store, report_directory, label_path(days), as_of=cut, known_at=run_at,
    )
    sleeve_signal.write_sleeves(published, report_directory)

    # The revision arrives after the simulated run as a new version of an old print.
    revised_version(
        store, entries["XLE"], corrected, prices["XLE"][corrected] * 1.7,
        session_close(days[500]),
    )
    replay_directory = tmp_path / "replay"
    replay_directory.mkdir()
    replay = plan(
        store,
        replay_directory,
        [record for record in label_path(days) if record.as_of_date <= cut],
        as_of=cut,
        known_at=run_at,
    )

    # A store truncated by date and by vintage, which is what a real replay holds.
    truncated = store_observations(
        tmp_path / "truncated",
        [row for row in store.read() if row.date <= cut and row.retrieved_at <= run_at],
    )
    cut_directory = tmp_path / "cut"
    cut_directory.mkdir()
    again = plan(
        truncated,
        cut_directory,
        [record for record in label_path(days) if record.as_of_date <= cut],
        as_of=cut,
        known_at=run_at,
        stamp=datetime(2021, 1, 4, 22, 0, tzinfo=UTC),
    )

    original = [record for record in published.history if record.as_of_date == cut]
    assert len(original) == 45
    for replayed in (
        [record for record in replay.history if record.as_of_date == cut],
        [record for record in again.history if record.as_of_date == cut],
    ):
        assert len(replayed) == 45
        for before, after in zip(original, replayed):
            for name in sleeve_signal.ANALYTICAL_FIELDS:
                assert getattr(before, name) == getattr(after, name), name
            assert before.conditioning_regime == after.conditioning_regime
            assert before.current_regime == after.current_regime


def test_a_revision_retrieved_after_the_run_cannot_move_the_replay(days, tmp_path):
    """The blocking case: a re-adjusted close that arrived after the run is invisible.

    The revision is a new version of XLE's adjusted path for an old session, as a
    vendor correction or a corporate action's back-adjustment appears. Before the
    run's cutoff it must be ignored; a later run's instant must see it, or the
    filter would be untestable.
    """
    prices = full_prices(days)
    entries = {entry.ticker: entry for entry in sleeve_universe()}
    cut = days[400]
    run_at = cutoff_on(cut)
    corrected = days[300]
    later = session_close(days[500])

    clean = store_with(tmp_path / "clean", prices)
    revised = store_with(tmp_path / "revised", prices)
    revised_version(revised, entries["XLE"], corrected, prices["XLE"][corrected] * 1.7, later)
    ActionStore(tmp_path / "revised").replace([
        StoredAction(
            Series.XLE, corrected, ActionKind.SPLIT, None,
            numerator=Decimal(17), denominator=Decimal(10),
            source="test", snapshot="late", retrieved_at=later,
        )
    ])

    records = label_path(days)
    before = plan(clean, tmp_path / "before", records, as_of=cut, known_at=run_at)
    replay = plan(revised, tmp_path / "replay", records, as_of=cut, known_at=run_at)
    assert replay.history == before.history
    assert replay.run.cells == before.run.cells

    live = plan(
        revised, tmp_path / "live", records, as_of=cut, known_at=session_close(days[501])
    )
    assert live.run.cells != before.run.cells, (
        "the revision must be visible to a run whose instant includes it"
    )


def test_a_store_without_sleeves_withholds_the_view(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", {"SPY": price_path("SPY", days)})
    result = plan(store, directory, label_path(days), as_of=days[-1])
    assert result.run.cells == [] and result.run.exit_code == 0
    assert "no US equity sleeve adjusted closes" in result.run.notes[0]
    sleeve_signal.write_sleeves(result, directory)
    assert json.loads((directory / sleeve_signal.LATEST).read_text(encoding="utf-8")) == []


def test_the_input_snapshot_id_is_the_download_identity(days, tmp_path):
    from market_regime.sleeves import sleeve_universe
    from market_regime.storage import SnapshotStore, StoredSnapshot

    directory = tmp_path / "out"
    data = tmp_path / "data"
    store = store_with(data, full_prices(days))
    entry = next(row for row in sleeve_universe() if row.ticker == "XLE")
    SnapshotStore(data).replace([
        StoredSnapshot(entry.adjusted, "snapshot-xle-1", session_close(days[-1])),
    ])
    result = plan(store, directory, label_path(days), as_of=days[-1])
    cells = by_key(result.run.cells)
    assert {cells[("XLE", regime)].input_snapshot_id for regime in ("BULL", "BEAR", "TURBULENT")} == {
        "snapshot-xle-1"
    }
    assert cells[("XLF", "BULL")].input_snapshot_id == sleeve_signal.UNRECORDED_SNAPSHOT


def test_a_later_scorecard_leaves_published_rows_unchanged(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    records = label_path(days)
    first = plan(store, directory, records, as_of=days[-1], scorecard=None)
    sleeve_signal.write_sleeves(first, directory)
    before = (directory / sleeve_signal.HISTORY_CSV).read_bytes()
    assert all(record.validation_status == "NOT_SCORED" for record in first.run.cells)
    assert all(record.scorecard_id is None for record in first.run.cells)

    scorecard = {
        "sleeves": {
            "status": "SCORED",
            "method_version": DEFAULT_POLICY.method_version,
            "manifest_id": manifest_id(),
            "benchmark": "SPY",
            "horizon_days": 21,
            "classifier_model_version": VERSION,
            "scorecard_id": "mark4-sleeves/deadbeefdeadbeef",
            "validation_status": {
                "XLE": "PASS", "XLF": "FAIL", "XLK": "INSUFFICIENT_EVIDENCE",
            },
        }
    }
    second = plan(store, directory, records, as_of=days[-1], scorecard=scorecard)
    assert second.run.added == 0
    assert second.run.drift == []
    assert second.history == first.history
    statuses = by_key(second.run.cells)
    assert statuses[("XLE", "BULL")].validation_status == "PASS"
    assert statuses[("XLE", "BULL")].forecast_validated is True
    assert statuses[("XLE", "BULL")].scorecard_id == "mark4-sleeves/deadbeefdeadbeef"
    assert statuses[("XLF", "BULL")].validation_status == "FAIL"
    assert statuses[("XLF", "BULL")].forecast_validated is False
    assert statuses[("XLB", "BULL")].validation_status == "NOT_SCORED"
    sleeve_signal.write_sleeves(second, directory)
    assert (directory / sleeve_signal.HISTORY_CSV).read_bytes() == before


def test_a_scorecard_from_another_classifier_is_not_used(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    scorecard = {
        "sleeves": {
            "status": "SCORED",
            "method_version": DEFAULT_POLICY.method_version,
            "manifest_id": manifest_id(),
            "benchmark": "SPY",
            "horizon_days": 21,
            "classifier_model_version": "mr-old+ffffffffffff",
            "scorecard_id": "mark4-sleeves/old",
            "validation_status": {"XLE": "PASS"},
        }
    }
    result = plan(store, directory, label_path(days), as_of=days[-1], scorecard=scorecard)
    assert all(record.validation_status == "NOT_SCORED" for record in result.run.cells)
    assert all(record.scorecard_id is None for record in result.run.cells)
    assert "does not match this publication" in " ".join(result.run.notes)


def test_a_revised_input_is_reported_as_drift_and_never_rewrites_a_row(days, tmp_path):
    directory = tmp_path / "out"
    data = tmp_path / "data"
    prices = full_prices(days)
    store = store_with(data, prices)
    records = label_path(days)
    first = plan(store, directory, records, as_of=days[-1])
    sleeve_signal.write_sleeves(first, directory)
    before = (directory / sleeve_signal.HISTORY_CSV).read_bytes()

    revised = dict(prices)
    revised["XLE"] = dict(prices["XLE"])
    revised["XLE"][days[100]] = revised["XLE"][days[100]] * 1.05
    store_with(data, revised)
    second = plan(store, directory, records, as_of=days[-1])
    assert second.run.drift
    assert all("exp_excess_1m" in drift.fields or "exp_ret_1m" in drift.fields
               for drift in second.run.drift)
    assert second.history == first.history
    assert second.run.added == 0
    sleeve_signal.write_sleeves(second, directory)
    assert (directory / sleeve_signal.HISTORY_CSV).read_bytes() == before


def test_a_revised_label_after_publication_does_not_move_a_published_row(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    records = label_path(days)
    first = plan(store, directory, records, as_of=days[-1])
    sleeve_signal.write_sleeves(first, directory)
    before = (directory / sleeve_signal.HISTORY_CSV).read_bytes()

    target = days[-40]
    following = {"BULL": "BEAR", "BEAR": "TURBULENT", "TURBULENT": "BULL"}
    revised = [
        record.__class__(
            record.market,
            record.as_of_date,
            following[record.label] if record.as_of_date == target else record.label,
            record.model_version,
        )
        for record in records
    ]
    second = plan(store, directory, revised, as_of=days[-1])
    assert second.run.drift
    assert second.history == first.history
    sleeve_signal.write_sleeves(second, directory)
    assert (directory / sleeve_signal.HISTORY_CSV).read_bytes() == before


def test_an_action_first_retrieved_after_the_run_leaves_the_replay_alone(days, tmp_path):
    """A corporate action published after a simulated run cannot reach back into it.

    An action reaches this publisher as re-adjusted closes with a later retrieval
    instant, so the test writes both: the action row and the version of every
    pre-ex-date XLE print it implies, appended after the run. The replay, bounded at
    the run cutoff, must reproduce the pre-action cells; a run whose instant includes
    the action must see them.
    """
    prices = full_prices(days)
    entries = {entry.ticker: entry for entry in sleeve_universe()}
    cut = days[400]
    run_at = cutoff_on(cut)
    effective = days[300]
    later = datetime(2021, 6, 1, 12, tzinfo=UTC)

    before = plan(
        store_with(tmp_path / "before", prices),
        tmp_path / "before-out",
        label_path(days),
        as_of=cut,
        known_at=run_at,
    )

    data = tmp_path / "after"
    store = store_with(data, prices)
    # A 2:1 split restates the closes before its ex-date; the originals stay.
    revised_versions(store, [
        (entries["XLE"], day, value / 2.0, later)
        for day, value in prices["XLE"].items()
        if day < effective
    ])
    ActionStore(data).replace([
        StoredAction(
            Series.XLE, effective, ActionKind.SPLIT, None,
            numerator=Decimal(2), denominator=Decimal(1),
            source="test", snapshot="late", retrieved_at=later,
        )
    ])

    after = plan(store, tmp_path / "after-out", label_path(days), as_of=cut, known_at=run_at)
    assert after.history == before.history
    assert after.run.cells == before.run.cells

    live = plan(
        store, tmp_path / "live-out", label_path(days), as_of=cut,
        known_at=datetime(2021, 6, 2, 12, tzinfo=UTC),
    )
    assert live.run.cells != before.run.cells, (
        "a run whose instant includes the action must see the restated path"
    )


def test_a_rerun_is_a_no_op(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    records = label_path(days)
    first = plan(store, directory, records, as_of=days[-1])
    sleeve_signal.write_sleeves(first, directory)
    snapshot = {name: (directory / name).read_bytes() for name in sleeve_signal.FILES}
    second = plan(store, directory, records, as_of=days[-1])
    sleeve_signal.write_sleeves(second, directory)
    assert second.run.added == 0 and second.run.drift == []
    assert {name: (directory / name).read_bytes() for name in sleeve_signal.FILES} == snapshot


def test_a_later_session_appends_and_touches_nothing_else(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    records = label_path(days)
    first = plan(store, directory, records, as_of=days[-3])
    sleeve_signal.write_sleeves(first, directory)
    second = plan(store, directory, records, as_of=days[-1])
    assert second.run.added == 2 * 45
    assert second.history[: len(first.history)] == first.history
    assert {record.as_of_date for record in second.history} == set(days)
    assert max(record.as_of_date for record in first.history) == days[-3]


def test_the_published_at_of_a_row_never_moves(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    records = label_path(days)
    first = plan(store, directory, records, as_of=days[-1])
    sleeve_signal.write_sleeves(first, directory)
    read_back = sleeve_signal.read_history(directory / sleeve_signal.HISTORY_CSV)
    later = datetime(2021, 3, 1, 12, tzinfo=UTC)
    second = plan(store, directory, records, as_of=days[-1], stamp=later)
    assert all(record.published_at == STAMP for record in second.history)
    assert all(record.published_at == STAMP for record in read_back)


def test_a_sleeve_method_change_is_lineage_not_drift(days, tmp_path):
    """The method version is on every row, so a new one is not a rewrite of old rows."""
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    records = label_path(days)
    first = plan(store, directory, records, as_of=days[-1])
    sleeve_signal.write_sleeves(first, directory)
    other = sleeve_signal.SleevePolicy(identifier="v2-sleeve-historical")
    second = sleeve_signal.plan_sleeves(
        store, directory, records=records, as_of=days[-1], published_at=STAMP,
        version=VERSION, scorecard=None, policy=other,
    )
    assert all(record.sleeve_method_version == DEFAULT_POLICY.method_version
               for record in second.history)


def test_the_estimate_statuses_are_the_spec_enum(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days), as_of=days[-1])
    for record in result.run.cells:
        assert record.estimate_status in (
            "AVAILABLE", "PRE_INCEPTION", "INACTIVE", "INSUFFICIENT_HISTORY",
            "INPUT_UNAVAILABLE",
        )
        assert record.validation_status in (
            "PASS", "FAIL", "INSUFFICIENT_EVIDENCE", "NOT_SCORED",
        )


# --- reading a published view back ----------------------------------------


def scored():
    """A matching MARK-4 sleeve scorecard, so the rows carry a string id."""
    return {
        "sleeves": {
            "status": "SCORED",
            "method_version": DEFAULT_POLICY.method_version,
            "manifest_id": manifest_id(),
            "benchmark": "SPY",
            "horizon_days": 21,
            "classifier_model_version": VERSION,
            "scorecard_id": "mark4-sleeves/deadbeefdeadbeef",
            "validation_status": {"XLE": "PASS", "XLF": "FAIL"},
        }
    }


def test_a_scored_row_round_trips_its_scorecard_id(days, tmp_path):
    """``scorecard_id`` is a string on the row and in the CSV a replay reads."""
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days), as_of=days[-1], scorecard=scored())
    sleeve_signal.write_sleeves(result, directory)
    read_back = sleeve_signal.read_history(directory / sleeve_signal.HISTORY_CSV)
    assert {record.scorecard_id for record in read_back if record.sleeve == "XLE"} == {
        "mark4-sleeves/deadbeefdeadbeef"
    }
    assert {record.scorecard_id for record in read_back if record.sleeve == "XLB"} == {None}
    assert read_back == result.history


def test_the_latest_view_round_trips_through_json(days, tmp_path):
    """Every cell the publisher wrote re-reads as the record it published."""
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days), as_of=days[-1], scorecard=scored())
    sleeve_signal.write_sleeves(result, directory)
    assert sleeve_signal.read_latest(directory / sleeve_signal.LATEST) == result.latest


def test_an_absent_sleeve_view_is_not_an_empty_one(tmp_path):
    """``None`` says the file was never written; ``[]`` says the run withheld it."""
    assert sleeve_signal.read_latest(tmp_path / "latest_sleeves.json") is None
    (tmp_path / "latest_sleeves.json").write_text("[]", encoding="utf-8")
    assert sleeve_signal.read_latest(tmp_path / "latest_sleeves.json") == []


def test_the_json_cell_is_read_as_strictly_as_the_csv(days, tmp_path):
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days), as_of=days[-1])
    sleeve_signal.write_sleeves(result, directory)
    path = directory / sleeve_signal.LATEST
    document = json.loads(path.read_text(encoding="utf-8"))

    document[0]["n"] = "sixty"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(DataError, match="must be an integer"):
        sleeve_signal.read_latest(path)

    document = json.loads(json.dumps(sleeve_signal.cell_json(result.latest[0])))
    document["sleeve"] = None
    path.write_text(json.dumps([document]), encoding="utf-8")
    with pytest.raises(DataError, match="cannot have a null sleeve"):
        sleeve_signal.read_latest(path)

    document = json.loads(json.dumps(sleeve_signal.cell_json(result.latest[0])))
    document["estimate_status"] = "PRE_INCEPTION"
    path.write_text(json.dumps([document]), encoding="utf-8")
    with pytest.raises(DataError, match="carries no numeric estimate"):
        sleeve_signal.read_latest(path)


def test_the_history_stops_at_the_requested_session(days, tmp_path):
    """A replay reads the rows it can use instead of the whole append-only file."""
    directory = tmp_path / "out"
    store = store_with(tmp_path / "data", full_prices(days))
    result = plan(store, directory, label_path(days), as_of=days[-1])
    sleeve_signal.write_sleeves(result, directory)
    cut = days[len(days) // 2]
    read = sleeve_signal.read_history(directory / sleeve_signal.HISTORY_CSV, through=cut)
    assert read, "a session in the middle of the history has rows"
    assert max(record.as_of_date for record in read) == cut
    assert len(read) == 45 * (days.index(cut) + 1)
