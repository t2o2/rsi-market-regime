"""Unit tests for the classify command's own wiring.

The label machinery is covered in ``test_regime.py``; this module checks only
the parts the CLI owns: market selection, CSV writing, the research cutoff and
the exit code when a market has to be withheld.

Every series here is synthetic. Dates after the research cutoff are used only to
prove that nothing sealed is summarised, never to assert an outcome.
"""

import csv
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from market_regime.calendars import sessions
from market_regime.classify import main, research_view, resolve_as_of, selection, write_records
from market_regime.regime import FIELDS, MarketLabels, Record
from market_regime.segments import RESEARCH_CUTOFF
from market_regime.sources import Series
from market_regime.storage import CsvStore, Observation


def record(market="US_EQ", day=date(2020, 3, 2), hist=None):
    return Record(
        as_of_date=day,
        market=market,
        label="BULL",
        confidence=0.71,
        ambiguous=False,
        p_bull=0.71,
        p_bear=0.2,
        p_turbulent=0.09,
        days_in_regime=4,
        previous_label="BEAR",
        exp_ret_1m=0.0123,
        ret_1m_p10=-0.04,
        ret_1m_p90=0.06,
        hist_ret_1m_label=hist,
        hist_n_label=0 if hist is None else 7,
        horizon_days=21,
        close=3090.23,
        model_version="mr-v0.1.0+test",
        fit_date=date(2020, 3, 1),
    )


def test_selection_defaults_to_the_six_labelled_markets():
    assert selection(None) == ["US_EQ", "UST10Y", "USD", "GOLD", "OIL", "COMMOD"]


def test_selection_accepts_a_subset_and_is_case_insensitive():
    assert selection(" gold , usd ") == ["GOLD", "USD"]


def test_selection_rejects_an_unknown_market():
    with pytest.raises(ValueError, match="unknown market"):
        selection("US_EQ,NIKKEI")


def test_research_view_keeps_only_sessions_at_or_before_the_cutoff():
    labels = MarketLabels(
        market="US_EQ",
        records=[record(day=date(2020, 12, 30)), record(day=RESEARCH_CUTOFF), record(day=date(2021, 1, 4))],
        refits=3,
        notes=["note"],
    )
    visible = research_view(labels)
    assert [row.as_of_date for row in visible.records] == [date(2020, 12, 30), RESEARCH_CUTOFF]
    assert visible.refits == 3 and visible.notes == ["note"]
    assert len(labels.records) == 3, "the publication keeps the sealed rows"


def test_write_records_round_trips_every_field(tmp_path):
    destination = tmp_path / "nested" / "labels.csv"
    write_records([record(), record(hist=0.02)], destination)
    rows = list(csv.DictReader(destination.open(encoding="utf-8")))
    assert list(rows[0]) == list(FIELDS)
    assert len(rows) == 2
    assert rows[0]["market"] == "US_EQ"
    assert rows[0]["close"] == "3090.23"
    assert rows[0]["hist_ret_1m_label"] == "", "an absent estimate is empty, not zero"
    assert rows[1]["hist_ret_1m_label"] == "0.02"
    assert rows[0]["ambiguous"] == "False"


def test_an_empty_store_withholds_every_market_and_exits_non_zero(tmp_path, capsys):
    code = main(["--data-dir", str(tmp_path), "--as-of", "2020-03-02", "--no-write"])
    captured = capsys.readouterr()
    assert code == 1
    assert "withheld" in captured.err
    assert "0 market(s) published" in captured.out


def test_an_unknown_market_stops_the_command(tmp_path):
    with pytest.raises(SystemExit):
        main(["--data-dir", str(tmp_path), "--markets", "US_EQ,DAX"])


def test_the_default_as_of_is_the_earlier_of_the_last_session_and_the_cutoff():
    """A plain run stops at the research cutoff, opt-in flag or not."""
    after = datetime(2026, 12, 12, 22, tzinfo=UTC)
    assert resolve_as_of(None, now=after, include_sealed=False) == RESEARCH_CUTOFF
    assert resolve_as_of(None, now=after, include_sealed=True) == RESEARCH_CUTOFF
    before = datetime(2020, 3, 3, 22, tzinfo=UTC)
    assert resolve_as_of(None, now=before, include_sealed=False) == date(2020, 3, 2)


def test_an_as_of_after_the_cutoff_names_both_dates_when_refused():
    requested = date(2021, 6, 30)
    now = datetime(2026, 12, 12, 22, tzinfo=UTC)
    with pytest.raises(ValueError) as error:
        resolve_as_of(requested, now=now, include_sealed=False)
    message = str(error.value)
    assert "2021-06-30" in message and str(RESEARCH_CUTOFF) in message
    assert "--include-sealed" in message
    assert resolve_as_of(requested, now=now, include_sealed=True) == requested


def test_a_later_as_of_without_the_opt_in_stops_the_command(tmp_path, capsys):
    with pytest.raises(SystemExit) as error:
        main(["--data-dir", str(tmp_path), "--as-of", "2021-06-30", "--no-write"])
    assert error.value.code == 2
    message = capsys.readouterr().err
    assert "2021-06-30" in message and "2020-12-31" in message
    assert "--include-sealed" in message


def spanning_store(tmp_path):
    """Synthetic NYSE history that straddles the research cutoff.

    It starts late in 2015 so the five-year first fit lands inside the research
    window, and runs into 2021 so the opt-in has sealed sessions to label. Two
    monthly refits keep the run cheap.
    """
    days = sessions("NYSE", date(2015, 11, 2), date(2021, 1, 15))
    stamp = datetime(2021, 1, 16, tzinfo=UTC)
    values = 100 * np.exp(np.cumsum(np.linspace(0.0004, -0.0002, len(days))))
    store = CsvStore(tmp_path)
    store.replace(
        [
            Observation(Series.EQUITY, day, float(value), "test", stamp)
            for day, value in zip(days, values)
        ]
    )
    return store, days, values


def labelled_days(path):
    with path.open(encoding="utf-8") as handle:
        return [date.fromisoformat(row["as_of_date"]) for row in csv.DictReader(handle)]


def test_a_default_run_cannot_label_past_the_cutoff(tmp_path, capsys):
    spanning_store(tmp_path)
    out = tmp_path / "out"
    code = main(["--data-dir", str(tmp_path), "--out-dir", str(out), "--markets", "US_EQ"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert f"as of {RESEARCH_CUTOFF}" in captured.out
    days = labelled_days(out / "labels.csv")
    assert days, "the run must still label up to the cutoff"
    assert max(days) == RESEARCH_CUTOFF


def test_the_sealed_opt_in_labels_records_but_prints_no_sealed_statistics(tmp_path, capsys):
    spanning_store(tmp_path)
    out = tmp_path / "out"
    code = main(
        [
            "--data-dir", str(tmp_path),
            "--out-dir", str(out),
            "--markets", "US_EQ",
            "--as-of", "2021-01-15",
            "--include-sealed",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    days = labelled_days(out / "labels.csv")
    assert max(days) == date(2021, 1, 15), "the opt-in must label the sealed sessions"

    # No statistic or latest line may name a sealed session; the only place one
    # appears is the as-of the caller asked for.
    body = [line for line in captured.out.splitlines() if not line.startswith("as of ")]
    assert body
    assert not [line for line in body if "2021-" in line], captured.out
    stats = next(line for line in body if line.startswith("US_EQ"))
    assert f"to {RESEARCH_CUTOFF}" in stats
    latest = next(line for line in body if "latest" in line)
    assert f"latest {RESEARCH_CUTOFF}" in latest


def nyse_sessions(years=5, extra_days=45):
    """Just enough history for a five-year first fit and a couple of refits."""
    end = date(2000 + years, 1, 3) + timedelta(days=extra_days)
    return sessions("NYSE", date(2000, 1, 3), end)


def filled_store(tmp_path, extra=()):
    """NYSE history for US equities, plus any extra series."""
    days = nyse_sessions()
    stamp = datetime.now(UTC)
    values = 100 * np.exp(np.cumsum(np.linspace(0.0004, -0.0002, len(days))))
    rows = [
        Observation(Series.EQUITY, day, float(value), "test", stamp)
        for day, value in zip(days, values)
    ]
    rows.extend(extra)
    store = CsvStore(tmp_path)
    store.replace(rows)
    return store, days, values, stamp


def test_one_failing_market_does_not_stop_the_others(tmp_path, capsys):
    """Spec §2: a bad market is withheld, the others still publish, exit is non-zero."""
    days = nyse_sessions()
    stamp = datetime.now(UTC)
    # USD is a dense feed, so one missing session is a hole it must fail on.
    holed = [
        Observation(Series.USD, day, 95.0 + index, "test", stamp)
        for index, day in enumerate(days)
        if day != days[120]
    ]
    _, _, values, _ = filled_store(tmp_path, holed)
    by_date = dict(zip(days, values))
    out = tmp_path / "out"
    code = main(
        [
            "--data-dir", str(tmp_path),
            "--out-dir", str(out),
            "--markets", "US_EQ,USD",
            "--as-of", days[-1].isoformat(),
        ]
    )
    captured = capsys.readouterr()
    assert code == 1, "a withheld market must not report success"
    assert "USD" in captured.err
    assert "missing session" in captured.err
    assert "1 market(s) withheld: USD" in captured.err
    rows = list(csv.DictReader((out / "labels.csv").open(encoding="utf-8")))
    assert rows, "the healthy market must still publish"
    assert {row["market"] for row in rows} == {"US_EQ"}
    # The close must be the value stored on the row's own date, not one from the
    # 21-session warm-up tail.
    for row in rows:
        day = date.fromisoformat(row["as_of_date"])
        assert float(row["close"]) == pytest.approx(float(by_date[day])), day
