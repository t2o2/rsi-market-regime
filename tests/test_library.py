import json
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from market_regime.calendars import business_days_between, next_business_day
from market_regime.library import (
    FRED_RELEASE, MAX_HOLE_BDAYS, MOVE_PRINTS, NEW_YORK, REPLAY_WINDOW, STALENESS_DAYS,
    LibraryFeed, as_of_snapshot, coverage_checks, cross_checks, held_versions, interior_hole,
    library_feeds, released_at, render_report, staleness_days, summarise,
)
from market_regime.markets import Market
from market_regime.sources import DataError, Reading, Series, Yahoo
from market_regime.storage import CsvStore, Observation

FRIDAY = date(2020, 12, 11)
MONDAY = date(2020, 12, 14)
HONG_KONG = ZoneInfo("Asia/Hong_Kong")
# Retrieved at 15:00 New York on the Friday, before the 19:00 run cutoff.
FRIDAY_EARLY = datetime(2020, 12, 11, 20, tzinfo=UTC)
# A live run for Friday resolves its session only after 19:00 New York and stamps its
# rows with that instant, so every row a run for t stores is later than the cutoff.
FRIDAY_RUN = datetime(2020, 12, 12, 0, 5, tzinfo=UTC)


class Recorded:
    name = "fixture"

    def __init__(self, data):
        self.data = data

    def fetch(self, start, end):
        return {day: value for day, value in self.data.items() if start <= day <= end}


def reading(value):
    return Reading(Decimal(value), "fixture")


def feed(
    series,
    *,
    timezone=NEW_YORK,
    close=time(16),
    start=date(2000, 1, 1),
    staleness_days=STALENESS_DAYS,
    release_lag_days=0,
    lag=0,
    values=None,
    role="library",
    group="test",
    hole_exceptions=(),
    coarse_until=None,
    coarse_hole_bdays=MAX_HOLE_BDAYS,
):
    market = Market(
        series, Recorded(values or {}), calendar="BDAYS", start=start, lag=lag, sparse=True,
        max_no_prints=staleness_days, tolerate_no_prints=True,
    )
    return LibraryFeed(
        group, market, "fixture", timezone, None if release_lag_days else close,
        release_lag_days=release_lag_days, staleness_days=staleness_days, role=role,
        hole_exceptions=hole_exceptions, coarse_until=coarse_until,
        coarse_hole_bdays=coarse_hole_bdays,
    )


def observation(series, day, value, retrieved=FRIDAY_EARLY):
    return Observation(series, day, Decimal(value), "fixture", retrieved)


def rows(**series_values):
    """The store-snapshot shape the cross-checks read: series -> date -> Observation."""
    built = {}
    for name, values in series_values.items():
        series = getattr(Series, name)
        built[series] = {}
        for day, value in values.items():
            moment = date.fromisoformat(day) if isinstance(day, str) else day
            built[series][moment] = observation(series, moment, value)
    return built


def observations(**series_values):
    """The same values as the flat row list the store holds."""
    return [row for series in rows(**series_values).values() for row in series.values()]


def summaries_of(results):
    return {result.label: result for result in results}


# --- Registry -----------------------------------------------------------------------


def test_registry_covers_the_catalogue_and_nothing_removed():
    feeds = library_feeds()
    symbols = {feed.series.value for feed in feeds}
    catalogue = {
        "^990100-USD-STRD", "ACWI", "EEM", "^HSI", "000001.SS", "^KS11", "^TWII", "^BSESN",
        "^NSEI", "^AXJO", "^GSPTSE", "^BVSP", "^MXX", "^NDX", "^RUT",
        "^IRX", "^FVX", "^TNX", "^TYX", "DGS2", "DFF", "T10Y2Y", "T10Y3M", "DFII10",
        "T10YIE", "T5YIFR", "BAA10Y", "^VIX", "^VIX3M", "^MOVE", "OVXCLS", "GVZCLS",
        "EURUSD=X", "JPY=X", "GBPUSD=X", "CHF=X", "AUDUSD=X", "CAD=X", "CNY=X", "INR=X",
        "MXN=X", "BRL=X", "SI=F", "PL=F", "HG=F", "BZ=F", "NG=F", "ZW=F", "ZC=F", "ZS=F",
    }
    # The registry also carries the one cross-check source (FRED VIXCLS) beside ^VIX.
    assert symbols - {"VIXCLS"} == catalogue
    # Section F is cut and the European and Japanese feeds left the catalogue in v0.2.
    retired = {"BTC-USD", "BTC_PriceUSD", "CBBTCUSD", "ETH-USD", "^STOXX50E", "^GDAXI",
               "^FCHI", "^FTSE", "^N225", "^TOPX", "1306.T", "EWJ", "^GSPC", "DGS10"}
    assert not symbols & retired
    # Feeds MARK-2 already stores are reused, never ingested twice under a second key.
    assert Series.CREDIT.value == "BAA10Y"
    assert Series.CREDIT in {feed.series for feed in feeds}
    assert not {"CL=F", "GC=F"} & symbols


def test_every_feed_declares_its_calendar_and_freshness_rule():
    for entry in library_feeds():
        assert entry.market.tolerate_no_prints, entry.series
        assert entry.market.start <= FRIDAY, entry.series
        # Every calendar date is stored, so a valid weekend print is kept and Yahoo's null
        # weekend stubs fall out on their own; freshness is the business-day age instead.
        assert entry.market.calendar == "ALL", entry.series
        assert entry.market.staleness_bdays == entry.staleness_days == STALENESS_DAYS
        if entry.source.startswith("FRED"):
            assert entry.release_lag_days == 1 and entry.market.lag == 1, entry.series
            assert entry.calendar is None, entry.series
        else:
            assert entry.release_lag_days == 0 and entry.close is not None, entry.series
            # FX has no single exchange, so its coverage counts business days.
            assert entry.calendar is not None or entry.group.startswith("D. FX"), entry.series


def test_feeds_start_at_their_verified_first_print():
    feeds = {entry.series: entry for entry in library_feeds()}
    assert feeds[Series.VIX3M].start == date(2006, 7, 17)
    assert feeds[Series.MOVE].start == date(2002, 11, 12)
    assert feeds[Series.ACWI].start == date(2008, 3, 28)
    assert feeds[Series.NIFTY].start == date(2007, 9, 17)
    assert feeds[Series.BRENT_FUTURES].start == date(2007, 7, 30)
    assert feeds[Series.DFII10].start == date(2003, 1, 2)


def test_bill_and_yield_indices_accept_a_negative_print():
    # ^IRX closed at -0.028 on 2020-03-19; a bill yield below zero is a real print, so
    # the four yield indices must not reject the whole feed over it.
    feeds = {entry.series: entry for entry in library_feeds()}
    for series in (Series.IRX, Series.FVX, Series.TNX, Series.TYX):
        assert feeds[series].market.primary.positive is False, series


def test_only_the_vix_cross_check_source_is_not_a_library_input():
    roles = {entry.series: entry.role for entry in library_feeds()}
    assert roles.pop(Series.VIXCLS) == "cross-check"
    assert set(roles.values()) == {"library"}


def test_asia_pacific_feeds_close_before_the_new_york_cutoff():
    cutoff = datetime(2020, 12, 11, 19, tzinfo=NEW_YORK)
    for entry in library_feeds():
        if entry.group.endswith("Asia-Pacific") or entry.series is Series.ASX_200:
            assert released_at(entry, FRIDAY) < cutoff, entry.series


# --- As-of alignment ----------------------------------------------------------------


def test_asia_pacific_close_on_t_is_used_for_the_same_nyse_run():
    entry = feed(Series.HANG_SENG, timezone=HONG_KONG, close=time(16, 10))
    # Thursday's run stored Thursday at 19:05 New York; Friday's run stored Friday at
    # 19:05 New York, which is how `ingest` stamps a live run's own rows.
    storage = [
        observation(Series.HANG_SENG, date(2020, 12, 10), "19000", datetime(2020, 12, 11, 0, 5, tzinfo=UTC)),
        observation(Series.HANG_SENG, FRIDAY, "19500", FRIDAY_RUN),
    ]
    # The live run reads with its own retrieval instant, and sees Friday's Asia close.
    live = as_of_snapshot(storage, FRIDAY, feeds=[entry], known_at=FRIDAY_RUN)
    assert live.values[Series.HANG_SENG].date == FRIDAY
    assert live.values[Series.HANG_SENG].value == Decimal("19500")
    assert live.withheld == {}
    # A replay without the run instant takes the first version the store saw: same value,
    # but it cannot prove the run captured it, so it says so.
    replay = as_of_snapshot(storage, FRIDAY, feeds=[entry])
    assert replay.values[Series.HANG_SENG].date == FRIDAY
    assert replay.reconstructed == frozenset({Series.HANG_SENG})


def test_a_correction_retrieved_after_the_run_does_not_leak_into_the_replay():
    entry = feed(Series.HANG_SENG, timezone=HONG_KONG, close=time(16, 10))
    correction = datetime(2020, 12, 14, 12, tzinfo=UTC)
    stored = [
        observation(Series.HANG_SENG, FRIDAY, "19500", FRIDAY_RUN),
        # Yahoo revises the same close later; neither reader may use it for Friday.
        observation(Series.HANG_SENG, FRIDAY, "19600", correction),
    ]
    assert held_versions(stored, FRIDAY)[Series.HANG_SENG][FRIDAY].value == Decimal("19500")
    live = as_of_snapshot(stored, FRIDAY, feeds=[entry], known_at=FRIDAY_RUN)
    assert live.values[Series.HANG_SENG].value == Decimal("19500")
    replay = as_of_snapshot(stored, FRIDAY, feeds=[entry])
    assert replay.values[Series.HANG_SENG].value == Decimal("19500")


def test_a_backfilled_print_is_returned_but_labelled_as_a_reconstruction():
    entry = feed(Series.HANG_SENG, timezone=HONG_KONG, close=time(16, 10))
    later = datetime(2020, 12, 20, 12, tzinfo=UTC)
    stored = [observation(Series.HANG_SENG, FRIDAY, "19500", later)]
    # A live run's own instant cannot have stored it, so a store holding only this row
    # was backfilled: the value is useful but not proof of what was on screen.
    assert Series.HANG_SENG not in as_of_snapshot(
        stored, FRIDAY, feeds=[entry], known_at=FRIDAY_RUN).values
    snapshot = as_of_snapshot(stored, FRIDAY, feeds=[entry])
    assert snapshot.values[Series.HANG_SENG].value == Decimal("19500")
    assert snapshot.reconstructed == frozenset({Series.HANG_SENG})
    assert snapshot.withheld == {}


def test_a_session_after_the_run_date_is_ignored():
    entry = feed(Series.HANG_SENG, timezone=HONG_KONG, close=time(16, 10))
    stored = observations(
        HANG_SENG={date(2020, 12, 10): "19000", FRIDAY: "19500", MONDAY: "20000"},
    )
    snapshot = as_of_snapshot(stored, FRIDAY, feeds=[entry])
    assert snapshot.values[Series.HANG_SENG].date == FRIDAY


def test_a_feed_closing_after_the_cutoff_does_not_use_the_same_day():
    late = feed(Series.MOVE, close=time(20))
    stored = observations(MOVE={date(2020, 12, 10): "90", FRIDAY: "95"})
    # verify=False: this test isolates the release rule from the cross-check gate.
    snapshot = as_of_snapshot(stored, FRIDAY, feeds=[late], verify=False)
    # 20:00 New York is after the 19:00 run, so the run sees the previous print and
    # its one-business-day age.
    assert snapshot.values[Series.MOVE].date == date(2020, 12, 10)
    # One business day old at the run, though the retrospective report shows the newer row.
    assert staleness_days(late, date(2020, 12, 10), FRIDAY) == 1


def test_us_close_and_fred_release_lag_are_both_respected():
    us = feed(Series.TNX, close=time(15, 15))
    fred = feed(Series.FED_FUNDS, release_lag_days=1)
    stored = observations(
        TNX={FRIDAY: "4.10"},
        FED_FUNDS={date(2020, 12, 10): "3.89", FRIDAY: "3.90"},
    )
    snapshot = as_of_snapshot(stored, FRIDAY, feeds=[us, fred])
    assert snapshot.values[Series.TNX].date == FRIDAY
    # FRED's Friday value is released on Monday, so Friday's run must not see it.
    assert snapshot.values[Series.FED_FUNDS].date == date(2020, 12, 10)
    monday = as_of_snapshot(stored, MONDAY, feeds=[us, fred])
    assert monday.values[Series.FED_FUNDS].date == FRIDAY
    assert monday.values[Series.FED_FUNDS].value == Decimal("3.90")
    assert staleness_days(fred, FRIDAY, MONDAY) == 0


def test_release_day_skips_the_weekend():
    assert next_business_day(date(2020, 12, 12)) == MONDAY
    assert released_at(feed(Series.FED_FUNDS, release_lag_days=1), FRIDAY) == datetime(
        2020, 12, 14, FRED_RELEASE.hour, FRED_RELEASE.minute, tzinfo=NEW_YORK
    )


# --- Staleness ----------------------------------------------------------------------


def test_staleness_limit_is_three_business_days_and_fails_loudly():
    entry = feed(Series.KOSPI)
    three = date(2020, 12, 15)
    four = date(2020, 12, 14)
    run = date(2020, 12, 18)
    fresh = as_of_snapshot(observations(KOSPI={three: "1"}), run, feeds=[entry])
    assert fresh.withheld == {}
    stale = as_of_snapshot(observations(KOSPI={four: "1"}), run, feeds=[entry])
    assert Series.KOSPI in stale.withheld
    assert "stale" in stale.withheld[Series.KOSPI]
    assert "4 business days" in stale.withheld[Series.KOSPI]
    assert Series.KOSPI not in stale.values


def test_feed_not_yet_started_is_reported_separately():
    entry = feed(Series.ACWI, start=date(2020, 12, 21))
    snapshot = as_of_snapshot([], FRIDAY, feeds=[entry])
    assert "starts after the run date" in snapshot.withheld[Series.ACWI]


def test_business_day_age_counts_only_weekdays():
    assert business_days_between(date(2020, 12, 11), MONDAY) == 1
    assert business_days_between(date(2020, 12, 11), date(2020, 12, 18)) == 5
    assert business_days_between(MONDAY, MONDAY) == 0


# --- Reader gate --------------------------------------------------------------------


def _curve_rows(day, spread, retrieved=FRIDAY_EARLY):
    return [
        observation(Series.YIELD, day, "4.20", retrieved),
        observation(Series.DGS2, day, "3.80", retrieved),
        observation(Series.T10Y2Y, day, spread, retrieved),
    ]


def test_a_recent_cross_check_failure_withholds_the_feed_for_the_run():
    feeds = [feed(Series.DGS2), feed(Series.T10Y2Y)]
    stored = _curve_rows(FRIDAY, "0.45")
    snapshot = as_of_snapshot(
        stored, FRIDAY, feeds=feeds, expected={feed.series for feed in feeds} | {Series.YIELD},
    )
    assert Series.T10Y2Y not in snapshot.values
    assert "failed" in snapshot.withheld[Series.T10Y2Y]
    listed = {row.series: row for row in summarise(stored, FRIDAY, feeds=feeds)}
    assert listed[Series.T10Y2Y].status.startswith("failed")
    assert listed[Series.DGS2].status == "ok"


def test_the_report_is_retrospective_while_the_snapshot_is_replay_gated():
    entry = feed(Series.KOSPI)
    later = datetime(2020, 12, 12, 12, tzinfo=UTC)
    backfilled = [
        observation(Series.KOSPI, date(2020, 12, 4), "90", later),
        observation(Series.KOSPI, FRIDAY, "100", later),
    ]
    # The report covers what is stored, and says so in its header.
    listed = summarise(backfilled, FRIDAY, feeds=[entry], verify=False)
    assert listed[0].rows == 2 and listed[0].value == Decimal("100")
    text = render_report(listed, [], as_of=FRIDAY, store_path="x", command="y")
    assert "retrospective coverage view" in text
    # A live run for Friday could not have stored it, so the reader labels it instead of
    # presenting the backfilled value as a replay.
    assert not as_of_snapshot(
        backfilled, FRIDAY, feeds=[entry], known_at=FRIDAY_RUN).values
    assert as_of_snapshot(backfilled, FRIDAY, feeds=[entry]).reconstructed == frozenset({
        Series.KOSPI})


def test_an_old_cross_check_failure_is_a_report_finding_not_a_withholding():
    feeds = [feed(Series.DGS2), feed(Series.T10Y2Y)]
    old = FRIDAY - REPLAY_WINDOW - timedelta(days=30)
    stored = _curve_rows(old, "0.45")
    # Nothing recent to expose, so the gate has nothing to withhold.
    snapshot = as_of_snapshot(stored, FRIDAY, feeds=feeds)
    assert Series.T10Y2Y in snapshot.withheld
    assert "stale" in snapshot.withheld[Series.T10Y2Y]
    full_history = summaries_of(cross_checks(rows(
        YIELD={old: "4.20"}, DGS2={old: "3.80"}, T10Y2Y={old: "0.45"},
    ), FRIDAY, feeds=feeds))
    assert full_history["T10Y2Y = DGS10 - DGS2"].failures


# --- Cross-checks -------------------------------------------------------------------


def test_curve_identity_passes_and_fails_on_the_feed_it_checks():
    good = rows(YIELD={"2020-12-10": "4.20"}, DGS2={"2020-12-10": "3.80"},
                T10Y2Y={"2020-12-10": "0.40"})
    results = summaries_of(cross_checks(good, FRIDAY))
    assert results["T10Y2Y = DGS10 - DGS2"].passed
    bad = rows(YIELD={"2020-12-10": "4.20"}, DGS2={"2020-12-10": "3.80"},
               T10Y2Y={"2020-12-10": "0.45"})
    failed = summaries_of(cross_checks(bad, FRIDAY))["T10Y2Y = DGS10 - DGS2"]
    assert failed.series is Series.T10Y2Y
    assert not failed.passed
    assert "2020-12-10" in failed.failures[0]


def test_ten_year_and_bill_checks_name_their_own_feed():
    stored = rows(
        YIELD={"2020-12-10": "4.20"}, CASH={"2020-12-10": "4.00"},
        TNX={"2020-12-10": "5.50"}, IRX={"2020-12-10": "4.02"},
    )
    results = summaries_of(cross_checks(stored, FRIDAY))
    assert results["^TNX vs DGS10"].series is Series.TNX
    assert not results["^TNX vs DGS10"].passed
    assert results["^IRX vs DTB3"].passed


def test_a_library_only_store_skips_rather_than_fails_its_missing_counterparts():
    stored = rows(DGS2={"2020-12-10": "3.80"}, T10Y2Y={"2020-12-10": "0.40"})
    skipped = summaries_of(cross_checks(
        stored, FRIDAY, expected=frozenset()))["T10Y2Y = DGS10 - DGS2"]
    assert skipped.skipped
    assert not skipped.passed
    assert "skipped" in skipped.notes[0]
    assert "DGS10" in skipped.notes[0]


def test_an_expected_counterpart_that_is_missing_fails_the_check():
    stored = rows(DGS2={"2020-12-10": "3.80"}, T10Y2Y={"2020-12-10": "0.40"})
    failed = summaries_of(cross_checks(
        stored, FRIDAY, expected={Series.T10Y2Y, Series.DGS2, Series.YIELD}
    ))["T10Y2Y = DGS10 - DGS2"]
    assert not failed.passed and not failed.skipped
    assert "cannot check" in failed.failures[0]
    assert "DGS10" in failed.failures[0]


def test_move_values_match_every_published_print():
    stored = rows(MOVE={published.day: str(published.value) for published in MOVE_PRINTS})
    result = summaries_of(cross_checks(stored, FRIDAY))["^MOVE vs published prints"]
    assert result.passed
    assert f"{len(MOVE_PRINTS)} of {len(MOVE_PRINTS)} published print(s) matched" in result.notes[0]


def test_a_wrong_move_scale_fails_the_check_with_the_date():
    stored = rows(MOVE={published.day: str(published.value) for published in MOVE_PRINTS})
    stored[Series.MOVE][date(2020, 3, 9)] = observation(Series.MOVE, date(2020, 3, 9), "1637")
    result = summaries_of(cross_checks(stored, FRIDAY))["^MOVE vs published prints"]
    assert not result.passed
    assert "2020-03-09" in result.failures[0]


def test_move_tolerance_absorbs_a_vendor_rounding_difference():
    stored = rows(MOVE={date(2008, 10, 10): "264.62"})
    result = summaries_of(cross_checks(stored, date(2008, 10, 10)))["^MOVE vs published prints"]
    assert result.passed


def test_a_missing_published_print_inside_the_window_fails():
    stored = rows(MOVE={date(2020, 9, 29): "36.62"})
    result = summaries_of(cross_checks(
        stored, FRIDAY, window_start=date(2020, 3, 9)))["^MOVE vs published prints"]
    assert not result.passed
    assert "2020-03-09" in result.failures[0]


def test_prints_before_the_requested_window_are_not_required():
    stored = rows(MOVE={date(2020, 9, 29): "36.62"})
    result = summaries_of(cross_checks(
        stored, FRIDAY, window_start=date(2020, 6, 1)))["^MOVE vs published prints"]
    assert result.passed


def test_move_check_skips_a_historical_as_of_before_the_published_prints():
    stored = rows(MOVE={date(2008, 1, 2): "100"})
    result = summaries_of(cross_checks(stored, date(2008, 1, 2)))["^MOVE vs published prints"]
    assert result.skipped and not result.passed
    assert "skipped" in result.notes[0]


# --- Coverage -----------------------------------------------------------------------


def test_coverage_allows_a_documented_provider_gap_but_not_a_new_one():
    entry = feed(Series.USDBRL, hole_exceptions=((date(2004, 8, 26), date(2006, 3, 24)),))
    documented = rows(USDBRL={date(2004, 8, 26): "1", date(2006, 3, 24): "2"})
    assert not [r for r in cross_checks(documented, FRIDAY, feeds=[entry])
                if r.label.startswith("coverage")]
    new = rows(USDBRL={date(2010, 1, 4): "1", date(2010, 3, 1): "2"})
    coverage = [r for r in cross_checks(new, FRIDAY, feeds=[entry])
                if r.label.startswith("coverage")]
    assert coverage and not coverage[0].passed


def test_coverage_allows_a_bounded_coarse_period_only():
    entry = feed(Series.PLATINUM, coarse_until=date(2010, 12, 31), coarse_hole_bdays=60)
    documented = rows(PLATINUM={date(2004, 4, 27): "1", date(2004, 7, 14): "2"})
    assert not [r for r in coverage_checks(documented, FRIDAY, feeds=[entry])]
    late = rows(PLATINUM={date(2015, 1, 5): "1", date(2015, 4, 30): "2"})
    failures = coverage_checks(late, FRIDAY, feeds=[entry])
    assert failures and "limit 10" in failures[0].failures[0]


def test_coverage_fails_a_truncated_history_but_allows_a_normal_holiday_run():
    entry = feed(Series.EURUSD)
    normal = rows(EURUSD={date(2015, 1, 5): "1.1", date(2015, 1, 13): "1.2"})
    assert interior_hole(normal[Series.EURUSD]) == (5, (date(2015, 1, 5), date(2015, 1, 13)))
    assert not coverage_checks(normal, FRIDAY, feeds=[entry])
    truncated = rows(EURUSD={date(2015, 1, 5): "1.1", date(2015, 4, 1): "1.2"})
    failures = coverage_checks(truncated, FRIDAY, feeds=[entry])
    assert failures and f"limit {MAX_HOLE_BDAYS}" in failures[0].failures[0]


# --- Adapter strictness -------------------------------------------------------------


def payload(symbol, days, closes, timezone="America/New_York"):
    stamps = [
        int(datetime.combine(day, time(16), ZoneInfo(timezone)).timestamp()) for day in days
    ]
    return json.dumps({
        "chart": {
            "error": None,
            "result": [{
                "meta": {
                    "symbol": symbol,
                    "exchangeTimezoneName": timezone,
                    "dataGranularity": "1d",
                },
                "timestamp": stamps,
                "indicators": {"quote": [{"close": closes}]},
            }],
        }
    })


def test_identical_duplicate_bars_collapse_and_conflicting_ones_fail():
    day = FRIDAY
    source = Yahoo("^AXJO", timezone=ZoneInfo("Australia/Sydney"),
                   download=lambda _: payload("^AXJO", [day, day], [8874.8, 8874.8],
                                              "Australia/Sydney"))
    assert {d: r.value for d, r in source.fetch(day, day).items()} == {day: Decimal("8874.8")}
    conflicting = Yahoo("^AXJO", timezone=ZoneInfo("Australia/Sydney"),
                        download=lambda _: payload("^AXJO", [day, day], [8874.8, 8875.0],
                                                   "Australia/Sydney"))
    with pytest.raises(DataError, match="duplicate"):
        conflicting.fetch(day, day)


def test_yahoo_accepts_the_canonical_symbol_for_an_fx_pair():
    day = FRIDAY
    for meta in ("JPY=X", "USDJPY=X"):
        source = Yahoo("JPY=X", timezone=ZoneInfo("Europe/London"), meta_symbol="USDJPY=X",
                       download=lambda _, meta=meta: payload("JPY=X", [day], [150.0],
                                                             "Europe/London").replace(
                           '"symbol": "JPY=X"', f'"symbol": "{meta}"'))
        assert source.fetch(day, day)[day].value == Decimal("150.0")
    wrong = Yahoo("JPY=X", timezone=ZoneInfo("Europe/London"), meta_symbol="USDJPY=X",
                  download=lambda _: payload("EURJPY=X", [day], [150.0], "Europe/London"))
    with pytest.raises(DataError, match="schema drift"):
        wrong.fetch(day, day)


def test_a_truncated_download_fails_the_feed_not_the_run(monkeypatch):
    from market_regime import sources

    def broken(*_, **__):
        raise sources.HTTPException("incomplete read")

    monkeypatch.setattr(sources, "urlopen", broken)
    with pytest.raises(DataError, match="download failed"):
        sources.download_bytes("https://example.test/feed")


# --- Report -------------------------------------------------------------------------


def test_report_lists_row_counts_first_and_last_dates_per_feed():
    entry = feed(Series.HANG_SENG, timezone=HONG_KONG, close=time(16, 10))
    stored = observations(HANG_SENG={date(2020, 12, 10): "19000", FRIDAY: "19500"})
    listed = summarise(stored, FRIDAY, feeds=[entry])
    assert [(row.series, row.rows, row.first, row.last) for row in listed] == [
        (Series.HANG_SENG, 2, date(2020, 12, 10), FRIDAY)
    ]
    text = render_report(listed, cross_checks(rows(HANG_SENG={FRIDAY: "19500"}), FRIDAY,
                                              feeds=[entry]),
                         as_of=FRIDAY, store_path="data/raw/v04/observations.csv",
                         command="market-regime-ingest backfill")
    assert "| Group | Series | Source | Rows | First | Last |" in text
    assert "`^HSI`" in text and "| 2 | 2020-12-10 | 2020-12-11 |" in text
    assert "**skip**" in text


# --- CLI ----------------------------------------------------------------------------


def test_cli_ingests_the_library_and_writes_the_report(tmp_path, monkeypatch):
    from market_regime import cli

    days = [date(2020, 12, 9), date(2020, 12, 10), FRIDAY]
    good = feed(Series.KOSPI, values={day: reading("100") for day in days})
    monkeypatch.setattr(cli, "library_feeds", lambda: (good,))
    report = tmp_path / "report.md"
    args = ["backfill", "--scope", "library", "--start", "2020-12-09",
            "--as-of", "2020-12-11", "--data-dir", str(tmp_path), "--report", str(report)]
    assert cli.main(args) == 0
    text = report.read_text(encoding="utf-8")
    assert "`^KS11`" in text
    assert "| 3 | 2020-12-09 | 2020-12-11 |" in text
    assert "Cross-checks" in text


def test_cli_names_a_failing_feed_and_still_stores_the_healthy_one(tmp_path, monkeypatch, capsys):
    from market_regime import cli

    days = [date(2020, 12, 10), FRIDAY]
    good = feed(Series.KOSPI, values={day: reading("100") for day in days})
    broken = feed(Series.TAIEX)
    monkeypatch.setattr(cli, "library_feeds", lambda: (good, broken))
    args = ["backfill", "--scope", "library", "--start", "2020-12-09",
            "--as-of", "2020-12-11", "--data-dir", str(tmp_path)]
    assert cli.main(args) == 1
    error = capsys.readouterr().err
    assert "ingestion failed [^TWII]" in error
    assert "stale" in error
    stored = CsvStore(tmp_path).snapshot(FRIDAY)
    assert len(stored[Series.KOSPI]) == 2
    assert not stored[Series.TAIEX]


def test_cli_exits_nonzero_on_a_cross_check_failure(tmp_path, monkeypatch, capsys):
    from market_regime import cli

    # Every FRED series lags a day, so a Friday run stores Thursday.
    day = date(2020, 12, 10)
    labelled = Market(Series.YIELD, Recorded({day: reading("4.20")}),
                      calendar="SIFMAUS", lag=1)
    dgs2 = feed(Series.DGS2, values={day: reading("3.80")})
    # The identity says 0.40; storing 0.45 has to fail and name T10Y2Y.
    spread = feed(Series.T10Y2Y, values={day: reading("0.45")})
    monkeypatch.setattr(cli, "markets", lambda *_, **__: (labelled,))
    monkeypatch.setattr(cli, "library_feeds", lambda: (dgs2, spread))
    report = tmp_path / "report.md"
    args = ["backfill", "--scope", "all", "--start", "2020-12-10",
            "--as-of", "2020-12-11", "--data-dir", str(tmp_path), "--report", str(report)]
    assert cli.main(args) == 1
    error = capsys.readouterr().err
    assert "ingestion failed [T10Y2Y]" in error
    assert "T10Y2Y = DGS10 - DGS2" in error
    stored = CsvStore(tmp_path).snapshot(FRIDAY)
    # The mismatched feed's row is not published; the labelled input still advances.
    assert not stored[Series.T10Y2Y]
    assert stored[Series.YIELD][day].value == Decimal("4.20")
    text = report.read_text(encoding="utf-8")
    assert "## Ingestion failures" in text and "`T10Y2Y`" in text
    # The rejected feed's status names the failure instead of looking healthy.
    assert "failed this run" in text


def test_cli_exits_nonzero_when_a_feed_is_withheld_as_stale(tmp_path, monkeypatch, capsys):
    from market_regime import cli

    # The window tolerates ten sessions without a print, while the read-time rule allows
    # only three business days, so ingestion passes and the as-of reader withholds.
    market = Market(Series.KOSPI, Recorded({date(2020, 12, 4): reading("100")}),
                    calendar="ALL", start=date(2000, 1, 1), sparse=True,
                    staleness_bdays=10, tolerate_no_prints=True)
    stale = LibraryFeed("test", market, "fixture", NEW_YORK, time(16), staleness_days=3)
    monkeypatch.setattr(cli, "library_feeds", lambda: (stale,))
    # A print captured before the cutoff, so this is a replay rather than a backfill.
    CsvStore(tmp_path).replace([observation(Series.KOSPI, date(2020, 12, 4), "100",
                                           datetime(2020, 12, 4, 21, tzinfo=UTC))])
    args = ["backfill", "--scope", "library", "--start", "2020-12-04",
            "--as-of", "2020-12-11", "--data-dir", str(tmp_path)]
    assert cli.main(args) == 1
    error = capsys.readouterr().err
    assert "feed withheld [^KS11]" in error
    assert "stale" in error


def test_a_bad_update_publishes_no_row_for_the_failed_feed(tmp_path):
    from market_regime.ingestion import ingest

    day1, day2 = date(2020, 12, 9), date(2020, 12, 10)
    labelled = Market(Series.YIELD, Recorded({day1: reading("4.20"), day2: reading("4.20")}),
                      calendar="SIFMAUS", lag=1)
    dgs2 = feed(Series.DGS2, lag=1, values={day1: reading("3.80"), day2: reading("3.80")})
    spread = feed(Series.T10Y2Y, lag=1, values={day1: reading("0.40"), day2: reading("0.45")})
    store = CsvStore(tmp_path)
    universe = [labelled, dgs2.market, spread.market]
    # Thursday's spread is consistent, so the first run publishes it.
    assert ingest(store, universe, day1, day2).failures == {}
    assert store.snapshot(day2)[Series.T10Y2Y][day1].value == Decimal("0.40")
    # Friday's spread disagrees with DGS10 - DGS2, which the staged check rejects: the
    # failed feed gains no row, while the labelled input still advances.
    outcome = ingest(store, universe, day1, FRIDAY, update=True)
    assert set(outcome.failures) == {Series.T10Y2Y}
    assert "T10Y2Y = DGS10 - DGS2" in outcome.failures[Series.T10Y2Y]
    stored = store.snapshot(FRIDAY)
    assert day2 not in stored[Series.T10Y2Y]
    assert stored[Series.YIELD][day2].value == Decimal("4.20")
    assert stored[Series.DGS2][day2].value == Decimal("3.80")
    # The run's own failure is what the reader reports for that feed, not "ok".
    snapshot = as_of_snapshot(store.read(), FRIDAY, expected=set(outcome.failures),
                              failures=outcome.failures)
    assert snapshot.withheld[Series.T10Y2Y].startswith("failed this run")


def test_a_failed_counterpart_cannot_validate_a_feed_through_old_rows(tmp_path):
    from market_regime.ingestion import ingest

    day1, day2 = date(2020, 12, 9), date(2020, 12, 10)
    vix = feed(Series.VIX_INDEX, values={day1: reading("20"), day2: reading("21")})
    # The cross-check source stops printing and fails its own freshness rule this run.
    vixcls = feed(Series.VIXCLS, staleness_days=0, values={day1: reading("20")})
    store = CsvStore(tmp_path)
    assert ingest(store, [vix.market, vixcls.market], day1, day1).failures == {}
    outcome = ingest(store, [vix.market, vixcls.market], day1, day2, update=True)
    assert set(outcome.failures) == {Series.VIXCLS, Series.VIX_INDEX}
    assert "cannot check" in outcome.failures[Series.VIX_INDEX]
    assert "VIXCLS" in outcome.failures[Series.VIX_INDEX]
    stored = store.snapshot(day2)
    # The healthy feed's earlier row survives, but the unvalidated new one is not published.
    assert stored[Series.VIX_INDEX][day1].value == Decimal("20")
    assert day2 not in stored[Series.VIX_INDEX]
