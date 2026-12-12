import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from market_regime.calendars import last_completed_session, sessions
from market_regime.cli import main
from market_regime.ingestion import ingest
from market_regime.markets import (
    BACKFILL_START, GOLD_EXPORT, Market, Reference, expected_dates, markets, window_start,
)
from market_regime.returns import treasury_returns
from market_regime.sources import (
    DataError, Fred, GoldSeries, Reading, Series, TradingViewExport, Yahoo,
)
from market_regime.storage import CsvStore

FIXTURES = Path(__file__).parent / "fixtures"
GOLD_FIXTURE = FIXTURES / "gold-export.csv"
START = date(2024, 1, 2)
END = date(2024, 1, 5)


def fixture(name):
    return (FIXTURES / name).read_text()


def reading(value, source="fixture"):
    return Reading(Decimal(value), source)


class Recorded:
    name = "fixture"

    def __init__(self, data):
        self.data = data

    def fetch(self, start, end):
        return {day: value for day, value in self.data.items() if start <= day <= end}


def equity():
    return Market(Series.EQUITY, Yahoo("^GSPC", download=lambda _: fixture("yahoo.json")))


def cash():
    return Market(Series.CASH, Fred("DTB3", download=lambda _: fixture("DTB3.csv")), calendar="SIFMAUS", lag=1)


def test_the_default_universe_is_six_labelled_inputs_plus_cash():
    universe = markets(gold_export=GOLD_FIXTURE)
    assert {market.series for market in universe} == {
        Series.EQUITY, Series.YIELD, Series.USD, Series.GOLD,
        Series.OIL, Series.COMMOD, Series.CASH,
    }
    # The retired bitcoin feeds stay in the storage vocabulary so an older store
    # still loads, but no market may list one as a primary or a cross-check.
    retired = {Series.BTC, Series.YAHOO_BTC, Series.COINBASE}
    ingested = {market.series for market in universe}
    ingested |= {ref.series for market in universe for ref in market.references}
    assert not ingested & retired
    gold = next(market for market in universe if market.series is Series.GOLD)
    assert BACKFILL_START == date(2000, 1, 1)
    # The exported spot history reaches back to 1970, so gold no longer shortens the window.
    assert gold.start == window_start(universe) == BACKFILL_START
    assert isinstance(gold.primary, GoldSeries)
    assert gold.primary.futures.name == "yahoo"
    assert expected_dates(gold, BACKFILL_START, date(2000, 1, 5))[0] == date(2000, 1, 3)


def test_every_input_starts_at_the_shared_floor():
    universe = markets(gold_export=GOLD_FIXTURE)
    assert {market.series: market.start for market in universe} == {
        Series.EQUITY: BACKFILL_START, Series.YIELD: BACKFILL_START, Series.USD: BACKFILL_START,
        Series.GOLD: BACKFILL_START, Series.OIL: BACKFILL_START, Series.COMMOD: BACKFILL_START,
        Series.CASH: BACKFILL_START,
    }
    # A caller below the shared window still gets the input's own coverage.
    equity = universe[0]
    assert expected_dates(equity, date(2000, 1, 3), date(2000, 1, 5))[0] == date(2000, 1, 3)


def test_window_start_is_the_latest_first_date_in_the_universe():
    late = Market(Series.GOLD, Recorded({}), start=date(2000, 8, 30))
    cash_only = Market(Series.CASH, Recorded({}))
    assert window_start((cash_only, late)) == date(2000, 8, 30)
    assert window_start((late, Market(Series.GOLD, Recorded({}), start=date(2000, 9, 5)))) == date(2000, 9, 5)


def test_start_before_common_window_fails_loudly(tmp_path, capsys):
    args = ["--start", "1999-12-30", "--as-of", END.isoformat(), "--data-dir", str(tmp_path),
            "--gold-export", str(GOLD_FIXTURE)]
    with pytest.raises(SystemExit) as error:
        main(["backfill", *args])
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert "2000-01-01" in captured.err and "every input" in captured.err
    assert not (tmp_path / "observations.csv").exists()


def test_backfill_update_and_idempotent_retry(tmp_path):
    store = CsvStore(tmp_path)
    universe = [equity(), cash()]
    assert ingest(store, universe, START, END - timedelta(days=1)).count == 5
    assert ingest(store, universe, START, END, update=True).count == 2
    saved = store.path.read_bytes()
    assert ingest(store, universe, START, END, update=True).count == 0
    assert store.path.read_bytes() == saved
    rows = store.snapshot(END)
    assert rows[Series.EQUITY][END].value == Decimal("4697.240234375")
    assert END not in rows[Series.CASH]


def test_source_failure_preserves_failed_market_and_writes_healthy_market(tmp_path):
    store = CsvStore(tmp_path)
    ingest(store, [equity(), cash()], START, date(2024, 1, 4))
    prices = store.snapshot(END)[Series.EQUITY]
    incomplete = Market(Series.EQUITY, Recorded({}))
    outcome = ingest(store, [incomplete, cash()], START, END, update=True)
    assert outcome.count == 1
    assert outcome.failures.keys() == {Series.EQUITY}
    assert "stale" in outcome.failures[Series.EQUITY]
    assert store.snapshot(END)[Series.EQUITY] == prices


def test_revision_is_visible_only_after_retrieval(tmp_path):
    store = CsvStore(tmp_path)
    ingest(store, [equity()], START, END)
    first = store.snapshot(END)[Series.EQUITY][END]
    corrected = Market(Series.EQUITY, Yahoo("^GSPC", download=lambda _: fixture("yahoo.json").replace(
        "4697.240234375", "4700"
    )))
    assert ingest(store, [corrected], START, END, update=True).count == 1
    assert not store.snapshot(END, known_at=first.retrieved_at - timedelta(microseconds=1))[Series.EQUITY]
    assert store.snapshot(END, known_at=first.retrieved_at)[Series.EQUITY][END] == first
    assert END not in store.snapshot(END - timedelta(days=1))[Series.EQUITY]
    assert store.snapshot(END)[Series.EQUITY][END].value == Decimal("4700")


def test_adjusted_etf_rounding_noise_does_not_create_revisions(tmp_path):
    store = CsvStore(tmp_path)
    days = sessions("NYSE", START, END)

    def etf(value):
        return Market(Series.IEF, Recorded({day: reading(value, "yahoo:adjusted") for day in days}))

    assert ingest(store, [etf("39.73189926147461")], START, END).count == len(days)
    assert ingest(store, [etf("39.73186492919922")], START, END, update=True).count == 0
    assert ingest(store, [etf("39.737")], START, END, update=True).count == len(days)


def test_unexpected_gap_and_cross_check_mismatch_fail(tmp_path):
    prices = equity().primary.fetch(START, END)
    missing = dict(prices)
    del missing[date(2024, 1, 3)]
    outcome = ingest(CsvStore(tmp_path), [Market(Series.EQUITY, Recorded(missing))], START, END)
    assert "gap" in outcome.failures[Series.EQUITY]
    mismatched = dict(prices)
    mismatched[END] = reading("4800")
    market = Market(Series.EQUITY, Recorded(prices), references=(
        Reference(Series.SP500, Recorded(mismatched), START, "level", Decimal("0.0015")),
    ))
    outcome = ingest(CsvStore(tmp_path), [market], START, END)
    assert "cross-check" in outcome.failures[Series.EQUITY]
    assert "2024-01-05" in outcome.failures[Series.EQUITY]
    assert not (tmp_path / "observations.csv").exists()


def test_oil_accepts_reported_no_print_and_preserves_negative_wti(tmp_path):
    start, end = date(2020, 4, 20), date(2020, 4, 22)
    oil = {start: reading("17.36"), date(2020, 4, 21): None, end: reading("13.77")}
    wti = {start: reading("-36.98"), date(2020, 4, 21): reading("8.91"), end: reading("13.64")}
    futures = {start: reading("-37.63"), end: reading("13.78")}
    primary = Market(Series.OIL, Recorded(oil), sparse=True, references=(
        Reference(Series.WTI, Recorded(wti), start, "oil", Decimal("0.45")),
        Reference(Series.WTI_FUTURES, Recorded(futures), start, "oil", Decimal("0.45"), sparse=True),
    ))
    store = CsvStore(tmp_path)
    result = ingest(store, [primary], start, end)
    assert not result.failures
    assert store.snapshot(end)[Series.WTI][start].value == Decimal("-36.98")
    assert date(2020, 4, 21) not in store.snapshot(end)[Series.OIL]
    assert any("negative WTI" in note for note in result.notes)


def test_previously_stored_print_retracted_by_sparse_feed_fails(tmp_path):
    days = sessions("NYSE", START, END)
    rows = dict.fromkeys(days, reading("50"))
    store = CsvStore(tmp_path)
    original = Market(Series.OIL, Recorded(rows), sparse=True)
    assert ingest(store, [original], START, END).count == len(days)
    rows[END] = None
    refresh = ingest(store, [original], START, END, update=True)
    assert "previously stored observation withdrawn" in refresh.failures[Series.OIL]
    assert refresh.count == 0
    assert store.snapshot(END)[Series.OIL][END].value == 50


def test_earlier_gold_futures_rows_stay_readable_after_the_spot_switch(tmp_path):
    store = CsvStore(tmp_path)
    stamp = datetime(2026, 12, 11, 22, tzinfo=UTC).isoformat()
    store.path.write_text(
        "series,observation_date,value,source,retrieved_at\n"
        f"{Series.GOLD_FUTURES},2026-12-10,3743.7,yahoo,{stamp}\n",
        encoding="utf-8",
    )
    rows = store.snapshot(date(2026, 12, 11))
    assert rows[Series.GOLD_FUTURES][date(2026, 12, 10)].value == Decimal("3743.7")
    # The primary gold series is now a separate key, so the two never collide.
    assert not rows[Series.GOLD]


def test_a_store_written_by_an_earlier_universe_still_loads_and_is_never_deleted(tmp_path):
    """The retired bitcoin rows are vocabulary, not data this universe handles.

    An `observations.csv` from an earlier universe holds `BTC_PriceUSD`,
    `CBBTCUSD` and `BTC-USD` rows. `CsvStore` parses the series column into the
    `Series` enum, so dropping those members would make the whole store
    unreadable; keeping them must not make anything fetch, rewrite or delete
    them either.
    """
    store = CsvStore(tmp_path)
    stamp = datetime(2020, 1, 2, 22, tzinfo=UTC).isoformat()
    store.path.write_text(
        "series,observation_date,value,source,retrieved_at\n"
        f"{Series.BTC},2019-12-31,7193.6,coinmetrics:PriceUSD,{stamp}\n"
        f"{Series.YAHOO_BTC},2019-12-31,7194,yahoo,{stamp}\n"
        f"{Series.COINBASE},2019-12-31,7195,fred,{stamp}\n",
        encoding="utf-8",
    )
    rows = store.snapshot(END)
    assert rows[Series.BTC][date(2019, 12, 31)].value == Decimal("7193.6")
    assert rows[Series.YAHOO_BTC][date(2019, 12, 31)].value == Decimal("7194")
    assert rows[Series.COINBASE][date(2019, 12, 31)].value == Decimal("7195")

    assert ingest(store, [equity(), cash()], START, END, update=True).count == 7
    kept = store.snapshot(END)
    assert kept[Series.BTC][date(2019, 12, 31)].value == Decimal("7193.6")
    assert max(kept[Series.BTC]) == date(2019, 12, 31), "nothing writes a retired series"
    assert sorted(kept[Series.CASH]) == sessions("SIFMAUS", START, END - timedelta(days=1))


def test_utc_calendar_returns_every_date():
    start, end = date(2024, 1, 5), date(2024, 1, 8)
    assert sessions("UTC", start, end) == [start, date(2024, 1, 6), date(2024, 1, 7), end]


def test_bond_calendar_and_cutoff():
    start, end = date(2024, 10, 11), date(2024, 10, 15)
    assert date(2024, 10, 14) in sessions("NYSE", start, end)
    assert expected_dates(cash(), start, end) == [start]
    assert last_completed_session(datetime(2024, 11, 29, 23, 59, tzinfo=UTC)) == date(2024, 11, 27)


def test_treasury_returns_use_previous_yield_and_no_future_data():
    values = {START: reading("5"), START + timedelta(days=1): reading("5"), END: reading("5.1")}
    returns = treasury_returns(values)
    same_yield = START + timedelta(days=1)
    assert returns[same_yield].value == Decimal("0.05") / 252
    assert returns[END].value < 0
    assert treasury_returns({day: value for day, value in values.items() if day < END}) == {
        same_yield: returns[same_yield],
    }


def test_gold_reads_the_export_and_never_stitches_a_rolled_futures_series(tmp_path):
    store = CsvStore(tmp_path)
    export = TradingViewExport(GOLD_FIXTURE, symbol="FX_IDC:XAUUSD")
    futures = Recorded({day: reading("2090") for day in sessions("NYSE", export.last, date(2024, 1, 17))})
    market = Market(Series.GOLD, GoldSeries(export, futures), sparse=True)
    result = ingest(store, [market], export.first, date(2024, 1, 17))
    assert not result.failures
    rows = store.snapshot(date(2024, 1, 17))[Series.GOLD]
    assert rows[export.last].value == Decimal("2066.3")
    assert rows[date(2024, 1, 16)].value == Decimal("2090") * Decimal("2066.3") / Decimal("2090")
    assert Series.GOLD_ADJUSTED not in {row.series for row in store.read()}
    assert any("sha256" in note and "FX_IDC:XAUUSD" in note for note in result.notes)


def test_gold_cli_ingests_the_export_then_continues_on_futures(tmp_path, monkeypatch):
    export = TradingViewExport(GOLD_FIXTURE, symbol="FX_IDC:XAUUSD")
    futures = Recorded({
        day: reading("2090") for day in sessions("NYSE", export.last, date(2024, 1, 17))
    })
    market = Market(Series.GOLD, GoldSeries(export, futures), sparse=True)
    monkeypatch.setattr("market_regime.cli.markets", lambda *_, **__: [market])
    args = ["--start", export.first.isoformat(), "--as-of", date(2024, 1, 17).isoformat(),
            "--data-dir", str(tmp_path)]
    assert main(["backfill", *args]) == 0
    store = CsvStore(tmp_path)
    assert store.snapshot(date(2024, 1, 17))[Series.GOLD][date(2024, 1, 16)].source.startswith("fixture:rebased@")
    assert main(["update", *args]) == 0
    assert main(["update", *args]) == 0


def test_bad_fred_or_yahoo_payload_fails_loudly():
    with pytest.raises(DataError, match="schema"):
        Fred("DTB3", download=lambda _: "bad,payload").fetch(START, END)
    with pytest.raises(DataError, match="schema"):
        Yahoo("^GSPC", download=lambda _: '{"chart":{"result":[{"timestamp":[]}],"error":null}}').fetch(START, END)


@pytest.mark.skipif(os.getenv("MARKET_REGIME_LIVE") != "1", reason="live provider smoke test")
@pytest.mark.skipif(not GOLD_EXPORT.exists(), reason="gold export has not been downloaded")
def test_live_ingestion(tmp_path, capsys):
    end = last_completed_session(datetime.now(UTC))
    args = [
        "--start", (end - timedelta(days=28)).isoformat(),
        "--as-of", end.isoformat(),
        "--data-dir", str(tmp_path),
    ]
    # This smoke test verifies the raw input feeds independently of roll evidence.
    assert main(["backfill", *args]) == 0
    assert main(["update", *args]) == 0
    captured = capsys.readouterr()
    assert f"gold export {GOLD_EXPORT}" in captured.out
    assert "0 new or revised observations" in captured.out
