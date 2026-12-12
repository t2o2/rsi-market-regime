import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from market_regime.calendars import last_completed_session, observation_dates
from market_regime.cli import main
from market_regime.ingestion import ingest
from market_regime.sources import Cboe, DataError, Fred, Series, Stooq, Yahoo
from market_regime.storage import CsvStore

FIXTURES = Path(__file__).parent / "fixtures"
START = date(2024, 1, 2)
END = date(2024, 1, 5)


def fixture(name):
    return (FIXTURES / name).read_text()


def sources():
    return {
        Series.EQUITY: Stooq("test-key", download=lambda _: fixture("stooq.csv")),
        Series.VIX: Cboe(download=lambda _: fixture("cboe.csv")),
        Series.CREDIT: Fred(Series.CREDIT, download=lambda _: fixture("BAA10Y.csv")),
        Series.CASH: Fred(Series.CASH, download=lambda _: fixture("DTB3.csv")),
    }


def test_backfill_update_and_idempotent_retry(tmp_path):
    store = CsvStore(tmp_path)
    providers = sources()
    yahoo = Yahoo(download=lambda _: fixture("yahoo.json"))
    assert ingest(store, providers, START, END - timedelta(days=1), cross_check=yahoo) == 10
    assert ingest(store, providers, START, END, update=True, cross_check=yahoo) == 4
    saved = store.path.read_bytes()
    assert ingest(store, providers, START, END, update=True, cross_check=yahoo) == 0
    assert store.path.read_bytes() == saved

    rows = store.snapshot(END)
    assert {series: len(points) for series, points in rows.items()} == {
        Series.EQUITY: 4, Series.VIX: 4, Series.CREDIT: 3, Series.CASH: 3,
    }
    assert rows[Series.EQUITY][END].value == Decimal("4697.24")
    assert rows[Series.VIX][END].source == "cboe"
    assert END not in rows[Series.CASH]


def test_revision_is_visible_only_after_retrieval(tmp_path):
    store = CsvStore(tmp_path)
    providers = sources()
    ingest(store, providers, START, END)
    original = store.snapshot(END)[Series.VIX][END]
    before_retrieval = original.retrieved_at - timedelta(microseconds=1)
    providers[Series.VIX] = Cboe(
        download=lambda _: fixture("cboe.csv").replace("13.350000", "13.360000")
    )
    assert ingest(store, providers, START, END, update=True) == 1
    assert not store.snapshot(END, known_at=before_retrieval)[Series.VIX]
    assert store.snapshot(END, known_at=original.retrieved_at)[Series.VIX][END] == original
    assert END not in store.snapshot(END - timedelta(days=1))[Series.VIX]
    assert store.snapshot(END)[Series.VIX][END].value == Decimal("13.36")


@pytest.mark.parametrize(
    ("omitted", "message"),
    [("01/03/2024", "gap.*2024-01-03"), ("01/05/2024", "stale.*2024-01-05")],
)
def test_bad_update_keeps_previous_snapshot(tmp_path, omitted, message):
    store = CsvStore(tmp_path)
    providers = sources()
    ingest(store, providers, START, END)
    saved = store.path.read_bytes()
    providers[Series.VIX] = Cboe(
        download=lambda _: "\n".join(
            line for line in fixture("cboe.csv").splitlines() if not line.startswith(omitted)
        )
    )
    with pytest.raises(DataError, match=message):
        ingest(store, providers, START, END, update=True)
    assert store.path.read_bytes() == saved


def test_fred_missing_print_on_bond_session_fails(tmp_path):
    providers = sources()
    providers[Series.CREDIT] = Fred(
        Series.CREDIT, download=lambda _: "observation_date,BAA10Y\n2024-01-02,1.5\n"
        "2024-01-03,.\n2024-01-04,1.4\n"
    )
    with pytest.raises(DataError, match="BAA10Y.*gap.*2024-01-03"):
        ingest(CsvStore(tmp_path), providers, START, END)


def test_calendars_account_for_holidays_and_publication_cutoff():
    start, end = date(2024, 10, 11), date(2024, 10, 15)
    calendar = observation_dates(start, end)
    assert date(2024, 10, 14) in calendar[Series.EQUITY]
    assert calendar[Series.CASH] == [start]
    assert last_completed_session(datetime(2024, 11, 29, 23, 59, tzinfo=UTC)) == date(2024, 11, 27)
    assert last_completed_session(datetime(2024, 11, 30, tzinfo=UTC)) == date(2024, 11, 29)


@pytest.mark.parametrize(
    ("provider", "payload", "message"),
    [
        (Cboe, "Date,Close\n01/02/2024,13.20\n", "schema"),
        (Cboe, "DATE,OPEN,HIGH,LOW,CLOSE\n01/02/2024,13,14,12,NaN\n", "invalid"),
        (Cboe, "DATE,OPEN,HIGH,LOW,CLOSE\n" + "01/02/2024,13,14,12,13\n" * 2, "duplicate"),
        (Yahoo, '{"chart":{"result":[{"timestamp":[]}],"error":null}}', "schema"),
        (Stooq, "<html>browser verification</html>", "schema"),
    ],
)
def test_bad_provider_payload_fails(provider, payload, message):
    kwargs = {"key": "test"} if provider is Stooq else {}
    with pytest.raises(DataError, match=message):
        provider(download=lambda _: payload, **kwargs).fetch(START, END)


def test_yahoo_cross_check_fails_on_disagreement(tmp_path):
    store = CsvStore(tmp_path)
    yahoo = Yahoo(download=lambda _: fixture("yahoo.json").replace("4697.240234375", "4800"))
    with pytest.raises(DataError, match="cross-check.*2024-01-05"):
        ingest(store, sources(), START, END, cross_check=yahoo)
    assert not store.path.exists()


def test_stooq_requests_the_sp500_daily_series():
    def download(url):
        request = urlsplit(url)
        assert (request.scheme, request.netloc, request.path) == ("https", "stooq.com", "/q/d/l/")
        assert parse_qs(request.query) == {
            "s": ["^spx"], "i": ["d"], "d1": ["20240102"], "d2": ["20240105"],
            "apikey": ["test-key"],
        }
        return fixture("stooq.csv")

    readings = Stooq("test-key", download=download).fetch(START, END)
    assert readings[END].value == Decimal("4697.24")
    assert readings[END].source == "stooq"


def test_cboe_archive_supplies_a_close_with_its_own_provenance():
    start, end = date(1999, 12, 30), date(1999, 12, 31)
    cboe = Cboe(
        download=lambda _: "DATE,OPEN,HIGH,LOW,CLOSE\n12/30/1999,24.76,24.76,24.76,24.76\n",
        download_archive=lambda _: (FIXTURES / "cboe-archive.xls").read_bytes(),
    )
    readings = cboe.fetch(start, end)
    assert set(readings) == {start, end}
    assert readings[start].source == "cboe"
    assert readings[end].source == "cboe-archive"
    assert readings[end].value == Decimal("24.64")


@pytest.mark.skipif(os.getenv("MARKET_REGIME_LIVE") != "1", reason="live provider smoke test")
def test_live_ingestion(tmp_path, capsys):
    equity_source = "stooq" if os.getenv("STOOQ_API_KEY") else "yahoo"
    end = last_completed_session(datetime.now(UTC))
    args = [
        "--start", (end - timedelta(days=14)).isoformat(),
        "--as-of", end.isoformat(),
        "--equity-source", equity_source,
        "--data-dir", str(tmp_path),
    ]
    assert main(["backfill", *args]) == 0
    assert main(["update", *args]) == 0
    assert "0 new or revised observations" in capsys.readouterr().out
