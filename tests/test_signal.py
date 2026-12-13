"""Tests for the published regime signal (spec §3 output form).

The prices here are synthetic and exist only to exercise the publisher: writing
``latest.json``, merging the append-only history, and refusing to rewrite what
was already published. They never fit a shipped model and never touch the
hold-out (see AGENTS.md).

The load-bearing tests are ``test_later_sessions_never_rewrite_published_rows``
and ``test_a_late_revision_cannot_rewrite_a_published_row``: published history is
point-in-time, so a row that is already out never moves.
"""

import csv
import fcntl
import json
import subprocess
import sys
import zlib
from datetime import UTC, date, datetime, time, timedelta

import numpy as np
import pyarrow.parquet as pq
import pytest

from market_regime import signal
from market_regime.calendars import sessions
from market_regime.features import Metric
from market_regime.regime import FIELDS, Config, MarketSpec, Record
from market_regime.sleeve_forecast import DEFAULT_POLICY
from market_regime.sleeves import sleeve_registry
from market_regime.sources import NEW_YORK, DataError, Series
from market_regime.storage import CsvStore, Observation

FAST = Config(seeds=(1, 2), max_iter=10, band_paths=200)

US_EQ = MarketSpec("US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 1)
USD = MarketSpec("USD", Series.USD, Series.USD, Metric.PRICE, 21, 252.0, 21, 1)
GOLD = MarketSpec("GOLD", Series.GOLD, Series.GOLD, Metric.PRICE, 21, 252.0, 21, 1)


def business_days(count, start=date(2000, 1, 3)):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


def price_path(count=900, seed=5):
    """A three-regime path: calm up, calm down, and a volatile slump."""
    rng = np.random.default_rng(seed)
    days = business_days(count)
    drift, volatility = [], []
    for index in range(count):
        position = index / count
        if position < 0.4:
            drift.append(0.0006), volatility.append(0.008)
        elif position < 0.7:
            drift.append(-0.0004), volatility.append(0.010)
        else:
            drift.append(-0.0025), volatility.append(0.030)
    returns = np.array(drift) + np.array(volatility) * rng.standard_normal(count)
    return days, 100 * np.exp(np.cumsum(returns))


def store_with(directory, rows, retrieved_at=None):
    """``rows`` maps a series to ``(day, value)`` pairs.

    ``retrieved_at`` is the vintage of every row: left out, the wall clock (the
    market tests never read by vintage); a callable ``(series, day) -> datetime``
    when a test needs each print dated to its own session.
    """
    stamp = datetime.now(UTC) if retrieved_at is None else retrieved_at
    directory.mkdir(parents=True, exist_ok=True)
    store = CsvStore(directory)
    store.replace(
        [
            Observation(
                series,
                day,
                float(value),
                "test",
                stamp(series, day) if callable(stamp) else stamp,
            )
            for series, pairs in rows.items()
            for day, value in pairs
        ]
    )
    return store


def store_observations(directory, rows):
    """A store over existing observations, keeping their vintages."""
    directory.mkdir(parents=True, exist_ok=True)
    store = CsvStore(directory)
    store.replace(list(rows))
    return store


def session_close(day):
    """A session's close, in UTC: after 16:00 New York and before its 19:00 cutoff."""
    return datetime.combine(day, time(21, 0), tzinfo=UTC)


@pytest.fixture(scope="module")
def path():
    return price_path()


@pytest.fixture
def prices(path):
    days, values = path
    return dict(zip(days, values))


@pytest.fixture
def market(tmp_path, prices):
    """A store holding the whole equity path, plus its last NYSE session."""
    days = sorted(prices)
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    store = store_with(tmp_path / "data", {Series.EQUITY: list(prices.items())})
    return store, as_of


def evening(day):
    """The run clock: the session is final and its 19:00 cutoff has passed."""
    return datetime.combine(day, time(19, 30), tzinfo=NEW_YORK)


def publish(
    store, out_dir, *, as_of, specs=(US_EQ,), model_version=None, workers=1, **kwargs
):
    return signal.publish(
        store,
        out_dir,
        specs,
        as_of=as_of,
        now=evening(as_of),
        config=FAST,
        model_version=model_version,
        workers=workers,
        scorecard=None,
        **kwargs,
    )


def history_rows(out_dir):
    with (out_dir / "history.csv").open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def prices_of(store):
    """Every stored equity observation, keyed by date."""
    return store.snapshot(date.max)[Series.EQUITY]


def latest(out_dir):
    return json.loads((out_dir / "latest.json").read_text(encoding="utf-8"))


# --- the record contract --------------------------------------------------


def test_the_field_order_is_the_spec_table():
    """Spec §3's table, in order. MARK-6 reads these names."""
    assert list(FIELDS) == [
        "as_of_date", "market", "label", "confidence", "ambiguous",
        "p_bull", "p_bear", "p_turbulent", "days_in_regime", "previous_label",
        "exp_ret_1m", "ret_1m_p10", "ret_1m_p90", "hist_ret_1m_label", "hist_n_label",
        "headline_estimator", "forecast_validated", "horizon_days", "close",
        "model_version", "fit_date", "published_at",
    ]


def test_a_published_record_carries_the_run_timestamp(market, tmp_path):
    store, as_of = market
    run = publish(store, tmp_path / "out", as_of=as_of)
    stamps = {record.published_at for record in run.records}
    assert len(stamps) == 1, "one run publishes at one instant"
    stamp = stamps.pop()
    assert stamp.tzinfo is not None
    assert stamp == evening(as_of).astimezone(UTC)
    assert stamp.date() >= as_of


def test_the_forecast_is_published_as_unvalidated(market, tmp_path):
    """MARK-4 has no report yet, so the two fields it owns stay unset.

    ``forecast_validated`` reads false because nothing has validated the
    estimate. It is not a claim that the estimate failed; see the run notes.
    """
    store, as_of = market
    run = publish(store, tmp_path / "out", as_of=as_of)
    assert {record.headline_estimator for record in run.records} == {None}
    assert {record.forecast_validated for record in run.records} == {False}
    assert any("MARK-4" in note for note in latest(tmp_path / "out")["notes"])


def test_the_retired_crypto_market_is_no_longer_reported(market, tmp_path):
    """MARK-16 took crypto out of v1, so the classifier has no BTC spec to report.

    The note used to name a market the classifier defined; once it stopped
    defining one, a note about it would describe nothing.
    """
    store, as_of = market
    run = publish(store, tmp_path / "out", as_of=as_of)
    assert not [note for note in run.notes if "BTC" in note]


# --- latest.json ----------------------------------------------------------


def test_latest_json_holds_one_record_per_published_market(market, tmp_path):
    store, as_of = market
    run = publish(store, tmp_path / "out", as_of=as_of)
    published = latest(tmp_path / "out")
    assert published["schema_version"] == signal.SCHEMA_VERSION
    assert published["as_of_date"] == as_of.isoformat()
    assert published["model_version"] == run.model_version
    assert published["withheld"] == []
    records = published["records"]
    assert len(records) == 1
    assert tuple(records[0]) == FIELDS
    assert records[0]["market"] == "US_EQ"
    assert records[0]["as_of_date"] == as_of.isoformat()
    assert records[0]["label"] in ("BULL", "BEAR", "TURBULENT")
    assert records[0]["published_at"] == run.records[0].published_at.isoformat()
    # JSON has no NaN: an absent estimate is null, never a sentinel.
    json.loads(json.dumps(published, allow_nan=False))


def test_latest_json_is_written_for_the_whole_run_not_per_market(tmp_path):
    days, prices = price_path()
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    store = store_with(
        tmp_path / "data",
        {
            Series.EQUITY: list(zip(days, prices)),
            Series.USD: [(day, 95.0 + index) for index, day in enumerate(days)],
        },
    )
    publish(store, tmp_path / "out", as_of=as_of, specs=(US_EQ, USD))
    records = latest(tmp_path / "out")["records"]
    assert [record["market"] for record in records] == ["US_EQ", "USD"]


def test_a_sparse_market_publishes_its_last_print_not_a_filled_date(tmp_path):
    """Spec §1: a session with no print carries no record, and is not filled."""
    days, prices = price_path()
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    store = store_with(tmp_path / "data", {Series.GOLD: list(zip(days[:-1], prices[:-1]))})
    run = publish(store, tmp_path / "out", as_of=as_of, specs=(GOLD,))
    record = run.records[0]
    assert record.market == "GOLD"
    assert record.as_of_date == days[-2] < as_of, "the newest published row is the newest print"
    published = latest(tmp_path / "out")
    assert published["as_of_date"] == as_of.isoformat()
    assert published["records"][0]["as_of_date"] == days[-2].isoformat()


def test_a_withheld_market_is_absent_and_the_run_says_why(tmp_path):
    """Spec §2: a bad market is withheld, the others still publish."""
    days, prices = price_path()
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    sessions_ = sessions("NYSE", days[0], as_of)
    holed = [(day, 95.0 + index) for index, day in enumerate(sessions_) if day != sessions_[120]]
    store = store_with(
        tmp_path / "data",
        {Series.EQUITY: list(zip(days, prices)), Series.USD: holed},
    )
    run = publish(store, tmp_path / "out", as_of=as_of, specs=(US_EQ, USD))
    assert [record.market for record in run.records] == ["US_EQ"]
    assert [name for name, _ in run.withheld] == ["USD"]
    published = latest(tmp_path / "out")
    assert [record["market"] for record in published["records"]] == ["US_EQ"]
    assert published["withheld"][0]["market"] == "USD"
    assert "missing session" in published["withheld"][0]["reason"]
    assert run.exit_code == 1


# --- history --------------------------------------------------------------


def test_history_csv_and_parquet_carry_the_same_rows(market, tmp_path):
    store, as_of = market
    publish(store, tmp_path / "out", as_of=as_of)
    out = tmp_path / "out"
    rows = history_rows(out)
    table = pq.read_table(out / "history.parquet")
    assert list(table.column_names) == list(FIELDS)
    assert table.num_rows == len(rows)
    assert str(table.schema.field("as_of_date").type) == "date32[day]"
    assert str(table.schema.field("confidence").type) == "double"
    assert str(table.schema.field("ambiguous").type) == "bool"
    assert table.schema.field("published_at").type.tz == "UTC"
    # Nullable columns really are nullable, which is what a consumer keys on.
    assert table.schema.field("hist_ret_1m_label").nullable
    assert table.schema.field("headline_estimator").nullable
    by_date = {row["as_of_date"]: row for row in rows}
    published = table.to_pylist()
    assert len(published) == len(by_date)
    for record in published:
        row = by_date[record["as_of_date"].isoformat()]
        assert row["market"] == record["market"]
        assert row["label"] == record["label"]
        assert float(row["confidence"]) == record["confidence"]
        assert (row["previous_label"] or None) == record["previous_label"]
        assert row["ambiguous"] == ("true" if record["ambiguous"] else "false")


def test_history_is_one_row_per_date_and_market(market, tmp_path):
    store, as_of = market
    run = publish(store, tmp_path / "out", as_of=as_of)
    rows = history_rows(tmp_path / "out")
    assert len(rows) == run.added
    keys = {(row["as_of_date"], row["market"]) for row in rows}
    assert len(keys) == len(rows)


def test_the_first_run_writes_the_whole_labelled_history(market, tmp_path):
    """A backfill is stamped with the time it published, not the session date."""
    store, as_of = market
    run = publish(store, tmp_path / "out", as_of=as_of)
    rows = history_rows(tmp_path / "out")
    assert len(rows) == run.added > 1
    assert rows[0]["as_of_date"] < rows[-1]["as_of_date"]
    assert {row["published_at"] for row in rows} == {run.records[0].published_at.isoformat()}


def test_rerunning_the_same_session_changes_nothing(market, tmp_path):
    store, as_of = market
    out = tmp_path / "out"
    publish(store, out, as_of=as_of)
    before = (out / "history.csv").read_bytes()
    latest_before = (out / "latest.json").read_bytes()
    second = publish(store, out, as_of=as_of)
    assert second.added == 0
    assert (out / "history.csv").read_bytes() == before
    # latest.json is a snapshot of this run, so only its envelope may differ: the
    # record keeps the history's stamp instead of being re-dated by the rerun.
    first = json.loads(latest_before)
    again = latest(out)
    assert again["records"] == first["records"]
    assert again["published_at"] >= first["published_at"]
    assert again["records"][0]["published_at"] == first["records"][0]["published_at"]


def test_later_sessions_never_rewrite_published_rows(market, tmp_path):
    """The file-level look-ahead guard: a row that is out stays exactly as it was."""
    store, as_of = market
    out = tmp_path / "out"
    days = sorted(prices_of(store))
    earlier = days[-60]
    earlier = sessions("NYSE", earlier - timedelta(days=10), earlier)[-1]
    publish(store, out, as_of=earlier)
    first = history_rows(out)
    assert first and all(row["as_of_date"] <= earlier.isoformat() for row in first)

    publish(store, out, as_of=as_of)
    second = {row["as_of_date"]: row for row in history_rows(out)}
    assert len(second) > len(first), "the new session must be appended"
    for row in first:
        assert second[row["as_of_date"]] == row, row["as_of_date"]


def test_a_missed_week_is_caught_up_on_the_next_run(market, tmp_path):
    """A day or a week of missed runs costs nothing but a larger append.

    The publisher recomputes the whole history each time, so the run after a gap
    publishes every session that was skipped, each dated to its own session and
    stamped with the time it actually became public.
    """
    store, as_of = market
    out = tmp_path / "out"
    days = sorted(prices_of(store))
    first = sessions("NYSE", days[-14], days[-8])[-1]
    publish(store, out, as_of=first)
    published = {row["as_of_date"] for row in history_rows(out)}
    missed = [day for day in sessions("NYSE", first, as_of) if day > first and day.isoformat() not in published]
    assert len(missed) > 1, "the gap must span several sessions"

    run = publish(store, out, as_of=as_of)
    rows = {(row["as_of_date"], row["market"]): row for row in history_rows(out)}
    for day in missed:
        row = rows[(day.isoformat(), "US_EQ")]
        assert row["published_at"] == run.published_at.isoformat(), day
    # The gap is reported, not silent.
    note = " ".join(note for note in run.notes if "catch-up" in note)
    assert "US_EQ" in note and str(missed[0]) in note and str(missed[-1]) in note
    assert latest(out)["records"][0]["as_of_date"] == as_of.isoformat()


def test_a_first_backfill_is_not_reported_as_a_catch_up(market, tmp_path):
    store, as_of = market
    run = publish(store, tmp_path / "out", as_of=as_of)
    assert not [note for note in run.notes if "catch-up" in note]


def test_a_late_revision_withholds_only_the_affected_market(tmp_path):
    """A revised past print stops its own market loudly; the others keep publishing.

    The alternative -- refusing the whole run -- would let one vendor revision
    stop six markets, which contradicts "a market fails alone".
    """
    days, prices = price_path()
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    dollar = [(day, 95.0 + index) for index, day in enumerate(days)]
    store = store_with(
        tmp_path / "data", {Series.EQUITY: list(zip(days, prices)), Series.USD: dollar}
    )
    out = tmp_path / "out"
    publish(store, out, as_of=as_of, specs=(US_EQ, USD))
    before = [(row["as_of_date"], row["market"], row["label"], row["confidence"])
              for row in history_rows(out)]

    # A vendor revision to one past close of US equities only.
    stored = prices_of(store)
    revised = [
        (day, float(store.snapshot(date.max)[Series.USD][day].value))
        for day in days
    ]
    revised_equity = [
        (day, float(stored[day].value) * (1.05 if day == days[-30] else 1.0))
        for day in sorted(stored)
    ]
    store_with(tmp_path / "data", {Series.EQUITY: revised_equity, Series.USD: revised})

    second = publish(store, out, as_of=as_of, specs=(US_EQ, USD))
    assert [name for name, _ in second.withheld] == ["US_EQ"]
    assert "already published" in second.withheld[0][1]
    assert [record.market for record in second.records] == ["USD"]
    assert second.exit_code == 1

    # Nothing the withheld market had published moved.
    after = [(row["as_of_date"], row["market"], row["label"], row["confidence"])
             for row in history_rows(out)]
    assert [row for row in after if row[1] == "US_EQ"] == [row for row in before if row[1] == "US_EQ"]
    assert latest(out)["withheld"][0]["market"] == "US_EQ"


def test_a_new_model_version_is_appended_beside_the_old_rows(market, tmp_path):
    """Published history is never edited in place; a recompute adds a new version."""
    store, as_of = market
    out = tmp_path / "out"
    first = publish(store, out, as_of=as_of)
    second = publish(store, out, as_of=as_of, model_version="mr-v9.9.9+test")
    rows = history_rows(out)
    assert len(rows) == first.added + second.added
    assert {row["model_version"] for row in rows} == {first.model_version, second.model_version}
    versions = {row["as_of_date"]: row["model_version"] for row in rows}
    assert versions[as_of.isoformat()] == "mr-v9.9.9+test", "the later publication order wins the date"


def test_a_full_history_merges_and_round_trips(tmp_path):
    """The real history is tens of thousands of rows; merging must stay linear.

    A whole-history rerun used to rebuild the published-row index once per
    record, which is quadratic and never finishes on the real store. This walks
    the same path with 24k rows and no model fitting, so the cost is visible here
    rather than in a fifteen-minute publication.
    """
    days = business_days(4000, start=date(2000, 1, 3))
    markets = ("US_EQ", "UST10Y", "USD", "GOLD", "OIL", "COMMOD")
    published_at = datetime(2026, 12, 12, 19, 30, tzinfo=UTC)
    rows = [
        Record(
            as_of_date=day,
            market=market,
            label="BULL",
            confidence=0.7,
            ambiguous=False,
            p_bull=0.7,
            p_bear=0.2,
            p_turbulent=0.1,
            days_in_regime=3,
            previous_label="BEAR",
            exp_ret_1m=0.01,
            ret_1m_p10=-0.04,
            ret_1m_p90=0.05,
            hist_ret_1m_label=None,
            hist_n_label=0,
            horizon_days=21,
            close=None,
            # A row only reaches the files through `signal.stamp`, which fills the
            # two MARK-4 fields; the parquet schema refuses a half-stamped record.
            headline_estimator=None,
            forecast_validated=False,
            model_version="mr-v0.1.0+test",
            fit_date=day.replace(day=1),
            published_at=published_at,
        )
        for day in days
        for market in markets
    ]
    assert len(rows) == 24_000
    merged, added = signal.merge_history(rows, [])
    assert (len(merged), len(added)) == (24_000, 24_000)
    signal.write_history(merged, tmp_path)
    assert signal.read_history(tmp_path / signal.HISTORY_CSV) == merged
    # A rerun over the same rows is a no-op at the row level.
    again, added_again = signal.merge_history(rows, merged)
    assert added_again == [] and again == merged


def test_history_schema_drift_fails_loudly(market, tmp_path):
    store, as_of = market
    out = tmp_path / "out"
    out.mkdir()
    (out / "history.csv").write_text("date,market,label\n2020-01-02,US_EQ,BULL\n", encoding="utf-8")
    with pytest.raises(DataError, match="schema drift"):
        publish(store, out, as_of=as_of)


def test_no_temporary_files_are_left_behind(market, tmp_path):
    store, as_of = market
    out = tmp_path / "out"
    publish(store, out, as_of=as_of)
    assert sorted(path.name for path in out.iterdir()) == [
        ".models", "history.csv", "history.lock", "history.parquet", "latest.json",
        "latest_sleeves.json",
    ]
    for path in out.rglob("*"):
        assert not path.name.startswith(".") or path.name == ".models", path


# --- the cost of a run ----------------------------------------------------


def test_a_rerun_refits_nothing_and_simulates_no_bands(market, tmp_path, monkeypatch):
    """The nightly cost must scale with what is new, not with the history.

    Every month of every market was refitted and every band re-simulated on each
    run, which is what made a nightly publication take over an hour. After one
    publication the fits are cached and the bands are already published.
    """
    from market_regime import regime

    store, as_of = market
    out = tmp_path / "out"
    first = publish(store, out, as_of=as_of)
    assert first.added > 0

    calls = {"fit": 0, "band": 0}
    fitted, banded = regime.hmm.fit, regime.hmm.GaussianHMM.band

    def count_fit(*args, **kwargs):
        calls["fit"] += 1
        return fitted(*args, **kwargs)

    def count_band(self, *args, **kwargs):
        calls["band"] += 1
        return banded(self, *args, **kwargs)

    monkeypatch.setattr(regime.hmm, "fit", count_fit)
    monkeypatch.setattr(regime.hmm.GaussianHMM, "band", count_band)

    second = publish(store, out, as_of=as_of)
    assert second.added == 0
    assert calls == {"fit": 0, "band": 0}


def test_a_revised_input_refits_the_months_it_touches(market, tmp_path, monkeypatch):
    """A cache hit needs a byte-identical prefix, so a correction cannot hide."""
    from market_regime import regime

    store, as_of = market
    out = tmp_path / "out"
    publish(store, out, as_of=as_of)

    stored = prices_of(store)
    days = sorted(stored)
    revised = [(day, float(stored[day].value) * (1.02 if day == days[-40] else 1.0)) for day in days]
    store_with(tmp_path / "data", {Series.EQUITY: revised})

    calls = {"fit": 0}
    fitted = regime.hmm.fit

    def count_fit(*args, **kwargs):
        calls["fit"] += 1
        return fitted(*args, **kwargs)

    monkeypatch.setattr(regime.hmm, "fit", count_fit)
    run = publish(store, out, as_of=as_of)
    assert calls["fit"] > 0, "a revised print must not be served from the cache"
    assert [name for name, _ in run.withheld] == ["US_EQ"]


def test_the_worker_count_does_not_change_the_output(tmp_path):
    """Fitting in processes is a speed knob, not a behavioural one."""
    days, prices = price_path()
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    store = store_with(
        tmp_path / "data",
        {
            Series.EQUITY: list(zip(days, prices)),
            Series.USD: [(day, 95.0 + index) for index, day in enumerate(days)],
        },
    )
    serial = publish(store, tmp_path / "serial", as_of=as_of, specs=(US_EQ, USD), workers=1)
    parallel = publish(store, tmp_path / "parallel", as_of=as_of, specs=(US_EQ, USD), workers=2)
    assert [record.market for record in serial.records] == [record.market for record in parallel.records]
    assert serial.added == parallel.added
    strip = lambda row: {key: value for key, value in row.items() if key != "published_at"}
    assert [strip(row) for row in history_rows(tmp_path / "serial")] == [
        strip(row) for row in history_rows(tmp_path / "parallel")
    ]


# --- the command ----------------------------------------------------------


def test_a_session_whose_cutoff_has_not_passed_is_refused(market, tmp_path):
    store, as_of = market
    with pytest.raises(DataError, match="not a completed session"):
        signal.publish(
            store,
            tmp_path / "out",
            (US_EQ,),
            as_of=as_of + timedelta(days=7),
            now=evening(as_of),
            config=FAST,
        )


def test_a_too_early_as_of_stops_the_command(market, tmp_path):
    """A session whose cutoff has not passed is not eligible yet."""
    store, _ = market
    with pytest.raises(SystemExit):
        signal.main(
            [
                "--data-dir", str(store.path.parent),
                "--out-dir", str(tmp_path / "out"),
                "--markets", "US_EQ",
                "--as-of", (date.today() + timedelta(days=30)).isoformat(),
            ]
        )


def test_the_command_exits_non_zero_when_every_market_is_withheld(tmp_path, capsys):
    """An empty signal is written and explained, not hidden behind a stale file."""
    data = tmp_path / "data"
    data.mkdir()
    CsvStore(data).replace([])
    code = signal.main(
        [
            "--data-dir", str(data),
            "--out-dir", str(tmp_path / "out"),
            "--markets", "US_EQ",
            "--as-of", "2010-01-04",
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "withheld" in captured.err
    published = latest(tmp_path / "out")
    assert published["records"] == []
    assert published["withheld"][0]["market"] == "US_EQ"
    assert "no observations" in published["withheld"][0]["reason"]


def test_an_unknown_market_stops_the_command(tmp_path):
    with pytest.raises(SystemExit):
        signal.main(["--data-dir", str(tmp_path), "--markets", "DAX"])


def test_the_command_publishes_and_reports_what_it_wrote(tmp_path, capsys):
    days, prices = price_path(count=1_330)
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    store = store_with(tmp_path / "data", {Series.EQUITY: list(zip(days, prices))})
    code = signal.main(
        [
            "--data-dir", str(store.path.parent),
            "--out-dir", str(tmp_path / "out"),
            "--markets", "US_EQ",
            "--as-of", as_of.isoformat(),
        ]
    )
    captured = capsys.readouterr()
    assert code == 0
    assert "US_EQ" in captured.out
    assert (tmp_path / "out" / "latest.json").exists()


# --- the sleeve half of spec §3 --------------------------------------------


@pytest.fixture(scope="module")
def sleeve_market(tmp_path_factory):
    """A store holding the equity path plus every sleeve on the NYSE calendar.

    The sleeve estimator and the published record both require the true NYSE
    session axis (a Presidents' Day print would move a month-end), so this
    fixture builds its own calendar rather than the business-day one above.
    """
    days = tuple(sessions("NYSE", date(2000, 1, 3), date(2004, 12, 31)))
    rng = np.random.default_rng(11)
    drift, volatility = [], []
    for index in range(len(days)):
        position = index / len(days)
        if position < 0.4:
            drift.append(0.0006), volatility.append(0.008)
        elif position < 0.7:
            drift.append(-0.0004), volatility.append(0.010)
        else:
            drift.append(-0.0025), volatility.append(0.030)
    returns = np.array(drift) + np.array(volatility) * rng.standard_normal(len(days))
    prices = 100 * np.exp(np.cumsum(returns))
    directory = tmp_path_factory.mktemp("sleeves") / "data"
    rows = {Series.EQUITY: list(zip(days, (float(value) for value in prices)))}
    dollar = np.random.default_rng(13)
    levels = 100 * np.exp(np.cumsum(0.0001 + 0.005 * dollar.standard_normal(len(days))))
    rows[Series.USD] = list(zip(days, (float(value) for value in levels)))
    for entry in sleeve_registry():
        rng = np.random.default_rng(zlib.crc32(entry.ticker.encode("utf-8")))
        returns = 0.0002 + 0.01 * rng.standard_normal(len(days))
        levels = 100 * np.exp(np.cumsum(returns))
        rows[entry.adjusted] = list(zip(days, (float(level) for level in levels)))
    # Every print carries the vintage of its own session, as a live ingest does,
    # so the publisher's `known_at` bound can be tested.
    store = store_with(directory, rows, retrieved_at=lambda series, day: session_close(day))
    return store, days[-1]


def sleeve_cells(out_dir):
    return json.loads((out_dir / "latest_sleeves.json").read_text(encoding="utf-8"))


def sleeve_history(out_dir):
    with (out_dir / "sleeve_history.csv").open(newline="", encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def test_the_sleeve_files_are_published_with_the_market_record(sleeve_market, tmp_path):
    store, as_of = sleeve_market
    out = tmp_path / "out"
    run = publish(store, out, as_of=as_of)
    cells = sleeve_cells(out)
    assert len(cells) == 45
    assert {cell["as_of_date"] for cell in cells} == {as_of.isoformat()}
    record = latest(out)["records"][0]
    assert all(cell["current_regime"] == record["label"] for cell in cells)
    assert all(cell["model_version"] == record["model_version"] for cell in cells)
    assert all(cell["benchmark"] == "SPY" for cell in cells)
    assert all(cell["conditioning_market"] == "US_EQ" for cell in cells)
    assert {cell["sleeve"] for cell in cells} == {
        entry.ticker for entry in sleeve_registry() if entry.ticker != "SPY"
    }
    assert all(
        cell["sleeve_method_version"] == DEFAULT_POLICY.method_version for cell in cells
    )
    history = sleeve_history(out)
    assert len(history) == 45 * len({row["as_of_date"] for row in history})
    assert {row["as_of_date"] for row in history} >= {as_of.isoformat()}
    assert run.sleeves is not None
    assert run.exit_code == 0


def test_a_missing_etf_leaves_the_market_files_alone(sleeve_market, tmp_path):
    store, as_of = sleeve_market
    complete = tmp_path / "complete"
    broken = tmp_path / "broken"
    good = publish(store, complete, as_of=as_of)

    rows = store.read()
    # Drop XLE's adjusted closes, leaving every other feed and every vintage intact.
    from market_regime.sleeves import sleeve_universe

    xle = next(entry for entry in sleeve_universe() if entry.ticker == "XLE")
    trimmed = store_observations(
        tmp_path / "data-missing", [row for row in rows if row.series is not xle.adjusted]
    )
    bad = publish(trimmed, broken, as_of=as_of)

    assert bad.records == good.records, "the market rows do not read sleeve data"
    before = {(cell["sleeve"], cell["conditioning_regime"]): cell for cell in sleeve_cells(complete)}
    after = {(cell["sleeve"], cell["conditioning_regime"]): cell for cell in sleeve_cells(broken)}
    assert set(before) == set(after)
    for key, cell in before.items():
        if key[0] == "XLE":
            assert after[key]["estimate_status"] == "INPUT_UNAVAILABLE"
            assert after[key]["n"] is None and after[key]["exp_ret_1m"] is None
        else:
            assert after[key]["estimate_status"] == cell["estimate_status"], key
            assert after[key]["exp_excess_1m"] == cell["exp_excess_1m"], key
    assert bad.exit_code == 1
    assert [ticker for ticker, _ in bad.sleeves.withheld] == ["XLE"]


def test_no_sleeves_writes_the_market_files_only(market, tmp_path):
    store, as_of = market
    out = tmp_path / "out"
    run = publish(store, out, as_of=as_of, sleeves=False)
    assert run.sleeves is None
    assert (out / "latest.json").exists()
    assert not (out / "latest_sleeves.json").exists()
    assert not (out / "sleeve_history.csv").exists()


def test_a_missing_spy_leaves_the_market_files_alone(sleeve_market, tmp_path):
    store, as_of = sleeve_market
    complete = tmp_path / "complete"
    broken = tmp_path / "broken"
    good = publish(store, complete, as_of=as_of)

    without_spy = store_observations(
        tmp_path / "data-no-spy",
        [row for row in store.read() if row.series is not Series.SPY_ADJ],
    )
    bad = publish(without_spy, broken, as_of=as_of)

    assert bad.records == good.records, "the market rows do not read sleeve data"
    cells = sleeve_cells(broken)
    assert len(cells) == 45
    statuses = {cell["estimate_status"] for cell in cells}
    # A sleeve that has not launched keeps its lifecycle status: it has no estimate
    # for a failed benchmark to make unavailable.
    assert statuses == {"INPUT_UNAVAILABLE", "PRE_INCEPTION"}
    assert all(
        cell["n"] is None and cell["exp_excess_1m"] is None
        for cell in cells
        if cell["estimate_status"] == "INPUT_UNAVAILABLE"
    )
    assert bad.exit_code == 1


def test_a_missing_same_date_us_eq_print_withholds_the_sleeve_view(sleeve_market, tmp_path):
    store, as_of = sleeve_market
    out = tmp_path / "out"
    rows = store.read()
    missing = store_observations(
        tmp_path / "data-no-last",
        [
            row
            for row in rows
            if not (row.series is Series.EQUITY and row.date == as_of)
        ],
    )
    run = publish(missing, out, as_of=as_of, specs=(US_EQ, USD))
    assert [market for market, _ in run.withheld] == ["US_EQ"]
    assert [record.market for record in run.records] == ["USD"], (
        "a market that does not depend on the US_EQ label still publishes"
    )
    assert run.sleeves.cells == []
    assert sleeve_cells(out) == []
    assert not (out / "sleeve_history.csv").exists()
    assert any("US_EQ label for" in note and "withheld" in note for note in run.notes)


# --- one writer at a time -------------------------------------------------


def validate(processes):
    """Wait for the runs and return ``(code, stderr)`` for each, in order."""
    results = []
    for process in processes:
        stdout, stderr = process.communicate(timeout=300)
        results.append((process.returncode, stdout, stderr))
    return results


def cli(*, data_dir, out_dir, market, as_of, lock_timeout=None):
    command = [
        sys.executable, "-m", "market_regime.signal",
        "--data-dir", str(data_dir),
        "--out-dir", str(out_dir),
        "--markets", market,
        "--as-of", as_of.isoformat(),
    ]
    if lock_timeout is not None:
        command += ["--lock-timeout", str(lock_timeout)]
    return command


def test_two_runs_on_one_output_directory_both_land(tmp_path):
    """The lock is what keeps the scheduled run and a manual run from erasing each other.

    Two real publisher processes write into the same ``--out-dir`` at the same
    time, from different stores. Each takes the lock before it reads the existing
    history, so the second one merges on top of the first and the published
    history carries both markets. Without the lock the later writer's read wins
    and one market's rows disappear.
    """
    days, prices = price_path(count=1_420)
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    equity = store_with(tmp_path / "equity", {Series.EQUITY: list(zip(days, prices))})
    dollar = store_with(
        tmp_path / "dollar",
        {Series.USD: [(day, 90.0 * value / prices[0]) for day, value in zip(days, prices)]},
    )
    out = tmp_path / "out"

    processes = [
        subprocess.Popen(
            cli(data_dir=store.path.parent, out_dir=out, market=name, as_of=as_of),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for store, name in ((equity, "US_EQ"), (dollar, "USD"))
    ]
    results = validate(processes)
    assert [code for code, _, _ in results] == [0, 0], results

    rows = history_rows(out)
    assert {row["market"] for row in rows} == {"US_EQ", "USD"}
    table = pq.read_table(out / "history.parquet").to_pylist()
    assert {row["market"] for row in table} == {"US_EQ", "USD"}
    assert len(table) == len(rows), "the two history files must agree"


def test_a_run_that_cannot_take_the_lock_writes_nothing(market, tmp_path):
    """The wait is bounded: no fallback publishes without the lock."""
    store, as_of = market
    out = tmp_path / "out"
    publish(store, out, as_of=as_of)
    published = ("history.csv", "history.parquet", "latest.json")
    before = {name: (out / name).read_bytes() for name in published}
    lock_path = out / "history.lock"
    assert lock_path.is_file(), "a published run must leave its lock file in place"

    with lock_path.open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        try:
            result = subprocess.run(
                cli(
                    data_dir=store.path.parent, out_dir=out, market="US_EQ",
                    as_of=as_of, lock_timeout=1,
                ),
                capture_output=True, text=True, timeout=120,
            )
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)

    assert result.returncode != 0, result.stdout
    assert str(lock_path) in result.stderr, result.stderr
    assert "timed out after 1s" in result.stderr, result.stderr
    assert {name: (out / name).read_bytes() for name in published} == before


def test_a_corrupt_model_cache_refits_instead_of_aborting(market, tmp_path):
    """A damaged .npz is a cache miss, not a failed run.

    The fits are reproducible, so refitting is always correct; a half-written
    cache file must not take the whole publication down with a traceback.
    """
    store, as_of = market
    out = tmp_path / "out"
    first = publish(store, out, as_of=as_of)
    assert first.added > 0
    before = history_rows(out)
    cache = out / ".models" / first.model_version / "US_EQ.npz"
    assert cache.is_file(), "the first run must have written the monthly fits"
    cache.write_bytes(b"not a numpy archive")

    second = publish(store, out, as_of=as_of)
    assert second.added == 0
    assert history_rows(out) == before
    with np.load(cache, allow_pickle=False) as data:
        assert len(data["fit_dates"]) >= 1, "the run must have refitted and rewritten the cache"
