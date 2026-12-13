"""The scheduled job's housekeeping: what it may cache, and what it may print.

Every date here is made up. The rows after the sealed block (2026-12-14 onward)
are synthetic, and no price, label or return of the real 2021-2026 window is
recorded in this file or in any fixture (AGENTS.md, "The repo is public").

The load-bearing tests are ``test_a_cached_live_row_keeps_its_stamp``, which
proves a rebuild cannot re-date or move a published row, and
``test_the_scan_fails_on_a_planted_row``, which is the guard between the job's
workspace and the Actions cache.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import numpy as np

from market_regime import daily, sealed_log, signal, sleeve_signal
from market_regime.calendars import sessions
from market_regime.features import Metric
from market_regime.regime import Config, MarketSpec, Record
from market_regime.segments import SEALED_END, SEALED_START
from market_regime.sources import NEW_YORK, Series
from market_regime.storage import CsvStore, Observation

# The first session after the block, and one comfortably inside it (the
# boundary dates have their own redaction test).
LIVE = date(2026, 12, 14)
INSIDE = date(2026, 12, 10)
STAMP = datetime(2026, 12, 15, 0, 30, tzinfo=UTC)
LATER = datetime(2026, 12, 16, 0, 30, tzinfo=UTC)


def record(day, *, market="US_EQ", published_at=STAMP, label="BULL", confidence=0.71):
    return Record(
        as_of_date=day,
        market=market,
        label=label,
        confidence=confidence,
        ambiguous=confidence < 0.5,
        p_bull=confidence,
        p_bear=round((1 - confidence) / 2, 6),
        p_turbulent=round((1 - confidence) / 2, 6),
        days_in_regime=3,
        previous_label="BEAR",
        exp_ret_1m=0.012,
        ret_1m_p10=-0.02,
        ret_1m_p90=0.05,
        hist_ret_1m_label=0.008,
        hist_n_label=12,
        horizon_days=21,
        close=123.45,
        model_version="mr-test+000000000000",
        fit_date=day.replace(day=1),
        forecast_validated=False,
        published_at=published_at,
    )


def sleeve_record(day, *, sleeve="XLK", published_at=STAMP):
    return sleeve_signal.Record(
        as_of_date=day,
        sleeve=sleeve,
        sleeve_group="SECTOR",
        conditioning_market="US_EQ",
        conditioning_regime="BULL",
        current_regime="BULL",
        benchmark=sleeve_signal.BENCHMARK,
        horizon_days=sleeve_signal.HORIZON_DAYS,
        estimator=sleeve_signal.ESTIMATOR,
        exp_ret_1m=0.01,
        ret_1m_p10=-0.01,
        ret_1m_p90=0.03,
        exp_excess_1m=0.002,
        excess_1m_p10=-0.02,
        excess_1m_p90=0.02,
        n=48,
        n_disjoint=8,
        estimate_status="AVAILABLE",
        forecast_validated=False,
        validation_status=sleeve_signal.NOT_SCORED,
        scorecard_id=None,
        model_version="mr-test+000000000000",
        sleeve_method_version="sleeve-test",
        input_snapshot_id="snapshot-test",
        published_at=published_at,
    )


# --- pruning ---------------------------------------------------------------


def test_prune_keeps_only_the_rows_after_the_sealed_block(tmp_path):
    out = tmp_path / "output"
    signal.write_history(
        [record(date(2020, 12, 31)), record(SEALED_START), record(SEALED_END), record(LIVE)],
        out,
    )
    sleeve_signal.write_history([sleeve_record(SEALED_END), sleeve_record(LIVE)], out)

    result = daily.prune(out)

    assert (result.history_rows, result.history_dropped) == (1, 3)
    assert (result.sleeve_rows, result.sleeve_dropped) == (1, 1)
    assert [row.as_of_date for row in signal.read_history(out / signal.HISTORY_CSV)] == [LIVE]
    assert [row.as_of_date for row in sleeve_signal.read_history(out / sleeve_signal.HISTORY_CSV)] == [LIVE]


def test_prune_rewrites_the_parquet_from_the_csv(tmp_path):
    out = tmp_path / "output"
    signal.write_history([record(INSIDE), record(LIVE)], out)

    daily.prune(out)

    import pyarrow.parquet as pq

    table = pq.read_table(out / signal.HISTORY_PARQUET)
    assert table.column("as_of_date").to_pylist() == [LIVE]


def test_prune_removes_the_pointer_the_fit_cache_and_a_log(tmp_path):
    out = tmp_path / "output"
    signal.write_history([record(LIVE)], out)
    (out / signal.LATEST).write_text("{}", encoding="utf-8")
    (out / sleeve_signal.LATEST).write_text("[]", encoding="utf-8")
    (out / "dashboard.html").write_text("<html></html>", encoding="utf-8")
    (out / "daily-signal.log").write_text("=== run ===\n", encoding="utf-8")
    (out / signal.MODEL_CACHE / "mr-test").mkdir(parents=True)
    (out / signal.MODEL_CACHE / "mr-test" / "US_EQ.npz").write_bytes(b"fit")

    result = daily.prune(out)

    assert set(result.removed) == {
        signal.LATEST, sleeve_signal.LATEST, "dashboard.html", "daily-signal.log",
        f"{signal.MODEL_CACHE}/",
    }
    for name in result.removed:
        assert not (out / name.rstrip("/")).exists()


def test_prune_of_an_empty_directory_writes_nothing(tmp_path):
    out = tmp_path / "output"
    result = daily.prune(out)
    assert result == daily.Pruned(0, 0, 0, 0, ())
    assert not (out / signal.HISTORY_CSV).exists()


# --- the scan --------------------------------------------------------------


def test_the_scan_passes_on_a_cache_holding_only_live_rows(tmp_path, capsys):
    out = tmp_path / "output"
    signal.write_history([record(LIVE)], out)
    sleeve_signal.write_history([sleeve_record(LIVE)], out)
    daily.prune(out)

    assert daily.main(["scan", "--out-dir", str(out)]) == 0
    captured = capsys.readouterr()
    assert "none dated in the sealed verification block" in captured.out


def test_the_scan_fails_on_a_planted_row(tmp_path, capsys, monkeypatch):
    """A row of the block in the workspace must fail the job, not be cached."""
    monkeypatch.setenv(sealed_log.ENVIRONMENT_VARIABLE, "1")
    out = tmp_path / "output"
    signal.write_history([record(LIVE), record(INSIDE, market="GOLD")], out)

    assert daily.main(["scan", "--out-dir", str(out)]) == 1

    captured = capsys.readouterr()
    assert signal.HISTORY_CSV in captured.err
    assert "GOLD" in captured.err
    assert str(INSIDE) not in captured.out + captured.err, "a failure names no sealed date"


def test_the_scan_fails_on_a_planted_sleeve_row(tmp_path, capsys):
    out = tmp_path / "output"
    sleeve_signal.write_history([sleeve_record(INSIDE)], out)

    assert daily.main(["scan", "--out-dir", str(out)]) == 1
    assert sleeve_signal.HISTORY_CSV in capsys.readouterr().err


def test_the_scan_fails_on_a_pointer_that_still_names_the_block(tmp_path, capsys):
    out = tmp_path / "output"
    out.mkdir(parents=True)
    (out / signal.LATEST).write_text(
        '{"as_of_date": "2026-12-14", "records": [{"as_of_date": "2026-12-10", '
        '"market": "US_EQ"}]}',
        encoding="utf-8",
    )

    assert daily.main(["scan", "--out-dir", str(out)]) == 1
    assert signal.LATEST in capsys.readouterr().err


# --- the live rows survive a rebuild ---------------------------------------


def synthetic_store(directory, days):
    """A deterministic synthetic price path: never a real observation."""
    generator = np.random.default_rng(11)
    returns = 0.0005 + 0.01 * generator.standard_normal(len(days))
    levels = 100 * np.exp(np.cumsum(returns))
    directory.mkdir(parents=True, exist_ok=True)
    store = CsvStore(directory)
    store.replace(
        [
            Observation(Series.EQUITY, day, float(level), "test", datetime(2027, 1, 4, tzinfo=UTC))
            for day, level in zip(days, levels)
        ]
    )
    return store


def evening(day):
    return datetime.combine(day, time(19, 30), tzinfo=NEW_YORK)


def test_a_cached_live_row_keeps_its_stamp_and_a_rebuild_matches_it(tmp_path):
    """The cache may hold a live row; neither prune nor a rebuild may move it."""
    spec = MarketSpec(
        "US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 1,
    )
    days = sessions("NYSE", date(2025, 6, 2), date(2026, 12, 15))
    store = synthetic_store(tmp_path / "data", days)
    out = tmp_path / "output"
    fast = Config(seeds=(1, 2), max_iter=10, band_paths=200)

    def publish(now):
        return signal.publish(
            store, out, (spec,), as_of=LIVE, now=now, config=fast, sleeves=False,
            scorecard=None,
        )

    first = publish(evening(LIVE))
    assert first.added > 1, "the run rebuilds the whole label history"
    everything = signal.read_history(out / signal.HISTORY_CSV)
    live = [row for row in everything if row.as_of_date > SEALED_END]
    assert [row.as_of_date for row in live] == [LIVE]
    stamp, label = live[0].published_at, live[0].label

    daily.prune(out)
    cached = signal.read_history(out / signal.HISTORY_CSV)
    assert cached == live, "prune keeps a live row exactly as it was"

    # The next run rebuilds the sealed years again (that is the design) and must
    # reproduce the live row it already published, not re-date or move it.
    second = publish(evening(LIVE + timedelta(days=1)))
    assert second.added == len(everything) - 1, "only the live row is already out"
    rebuilt = [row for row in signal.read_history(out / signal.HISTORY_CSV)
               if row.as_of_date == LIVE]
    assert rebuilt == cached
    assert rebuilt[0].published_at == stamp
    assert rebuilt[0].label == label

    daily.prune(out)
    assert signal.read_history(out / signal.HISTORY_CSV) == cached


# --- the session gate ------------------------------------------------------


def test_the_gate_skips_a_session_that_is_already_published(tmp_path, capsys):
    out = tmp_path / "output"
    signal.write_history([record(LIVE)], out)
    github_output = tmp_path / "gate.txt"

    code = daily.main([
        "session", "--out-dir", str(out), "--now", "2026-12-15T00:30:00+00:00",
        "--github-output", str(github_output),
    ])

    assert code == 0
    assert github_output.read_text(encoding="utf-8") == "publish=false\n"
    assert "nothing new to publish" in capsys.readouterr().out


def test_the_gate_says_a_holiday_has_nothing_to_publish(tmp_path, capsys, monkeypatch):
    """Thanksgiving 2026: a non-session day whose last session is already out."""
    monkeypatch.setenv(sealed_log.ENVIRONMENT_VARIABLE, "1")
    out = tmp_path / "output"
    signal.write_history([record(LIVE)], out)

    code = daily.main([
        "session", "--out-dir", str(out),
        "--now", f"{date(2026, 11, 26).isoformat()}T19:30:00-05:00",
    ])

    assert code == 0
    captured = capsys.readouterr()
    assert "today is an NYSE session: no" in captured.out
    assert "not an NYSE session and the last completed session is already published" in captured.out
    assert str(date(2026, 11, 26)) not in captured.out, "the holiday's own date is sealed"
    assert str(date(2026, 11, 25)) not in captured.out, "the last completed session is sealed"
    assert "[sealed]" in captured.out


def test_the_gate_never_skips_a_session_that_is_not_published(tmp_path):
    out = tmp_path / "output"
    out.mkdir(parents=True)
    result = daily.session(out, now=datetime(2026, 12, 15, 0, 30, tzinfo=UTC))
    assert result.trading
    assert result.publish, "an empty cache has to build the history"


# --- the log ---------------------------------------------------------------


def test_the_guard_redacts_the_block_and_leaves_other_dates_alone():
    line = f"{date(2020, 12, 31)} {SEALED_START} {INSIDE} {SEALED_END} {LIVE}"
    assert sealed_log.redact(line) == (
        f"{date(2020, 12, 31)} [sealed] [sealed] [sealed] {LIVE}"
    )
    assert sealed_log.redact("2026-12-32 is not a date") == "2026-12-32 is not a date"


def test_the_guard_rewrites_a_partial_line_when_it_exits(capsys):
    with sealed_log.guard(True):
        print(f"as of {INSIDE}", end="")
    captured = capsys.readouterr()
    assert str(INSIDE) not in captured.out
    assert "[sealed]" in captured.out


def test_the_guard_is_off_unless_the_job_asks_for_it(capsys, monkeypatch):
    monkeypatch.delenv(sealed_log.ENVIRONMENT_VARIABLE, raising=False)
    with sealed_log.guard():
        print(f"as of {INSIDE}")
    assert f"as of {INSIDE}" in capsys.readouterr().out


def test_the_signal_command_prints_no_sealed_date_or_value(tmp_path, capsys, monkeypatch):
    """The command the workflow runs, with the job's guard on."""
    monkeypatch.setenv(sealed_log.ENVIRONMENT_VARIABLE, "1")
    run = signal.Run(
        as_of=SEALED_END,
        published_at=STAMP,
        model_version="mr-test+000000000000",
        records=[
            record(INSIDE, label="TURBULENT", confidence=0.61),
            record(LIVE, label="BULL"),
        ],
        withheld=[],
        notes=[f"US_EQ: catch-up published 2 sessions, {INSIDE} to {LIVE}"],
        added=2,
    )
    monkeypatch.setattr(signal, "publish", lambda *args, **kwargs: run)

    code = signal.main(["--out-dir", str(tmp_path / "output"), "--no-write", "--workers", "1"])

    assert code == 0
    captured = capsys.readouterr()
    printed = captured.out + captured.err
    assert str(INSIDE) not in printed
    assert "2026-12-10" not in printed
    assert "TURBULENT" not in printed, "a sealed session's values are not printed"
    assert "1 market(s) published a sealed session" in printed
    assert "BULL" in printed, "a live session's label is still printed"
