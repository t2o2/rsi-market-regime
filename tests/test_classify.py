"""Unit tests for the classify command's own wiring.

The label machinery is covered in ``test_regime.py``; this module checks only
the parts the CLI owns: market selection, CSV writing and the exit code when a
market has to be withheld.
"""

import csv
from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from market_regime.calendars import sessions
from market_regime.classify import main, selection, write_records
from market_regime.regime import FIELDS, Record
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


def test_selection_defaults_to_the_ingested_markets():
    assert selection(None) == ["US_EQ", "UST10Y", "USD", "GOLD", "OIL", "COMMOD"]
    assert "BTC" not in selection(None)


def test_selection_accepts_a_subset_and_is_case_insensitive():
    assert selection(" gold , usd ") == ["GOLD", "USD"]


def test_selection_rejects_an_unknown_market():
    with pytest.raises(ValueError, match="unknown market"):
        selection("US_EQ,NIKKEI")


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
