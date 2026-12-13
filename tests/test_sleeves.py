"""MARK-12: point-in-time total-return inputs for the US equity sleeves.

Every fixture here is synthetic and dated on or before 2020-12-31. The only real facts are
the catalogue's first prints and the issuer's 2016 distribution ratio, both public and
pre-2021.
"""

import json
from datetime import UTC, date, datetime, time
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from market_regime.calendars import sessions
from market_regime.library import render_report
from market_regime.sleeves import (
    ACTION_TOLERANCE, MANIFEST_DATE, Sleeve, SleeveGroup, SleeveStatus,
    benchmark_sleeve, expected_sleeve_dates, held_actions,
    ingest_sleeves, issuer_distributions, manifest_id, reconcile_adjustments, sleeve_registry,
    sleeve_snapshot, sleeve_universe, summarise_sleeves, total_return,
)
from market_regime.sources import (
    DataError, Reading, Series, SleeveDownload, SleeveEvent, YahooSleeve,
)
from market_regime.storage import (
    ActionKind, ActionStore, CsvStore, Observation, SnapshotStore, StoredAction, StoredSnapshot,
)

NEW_YORK = ZoneInfo("America/New_York")
# Retrieved before the 19:00 New York cutoff, so a replay can prove the run knew it.
EARLY = datetime(2020, 12, 11, 20, tzinfo=UTC)
# A live run for Friday stamps its rows after the cutoff, which is how `ingest` writes.
LIVE = datetime(2020, 12, 12, 0, 5, tzinfo=UTC)
AS_OF = date(2020, 12, 31)
WINDOW_DAYS = sessions("NYSE", date(2020, 12, 1), AS_OF)


def entry(
    ticker: str,
    first_print: date = date(2000, 1, 1),
    *,
    group: SleeveGroup = SleeveGroup.SECTOR,
    cessation: date | None = None,
    name: str = "Test sleeve",
) -> Sleeve:
    series = Series(ticker)
    return Sleeve(
        series, Series(f"{ticker}.ADJ"), name, group, first_print, cessation=cessation,
    )


def bars(days, *, start=Decimal("100"), step=Decimal("0.25"), dividend=Decimal(0)):
    """A steady synthetic close and adjusted close on the given sessions."""
    closes, adjusted = {}, {}
    for index, day in enumerate(sorted(days)):
        close = start + step * index
        closes[day] = close
        adjusted[day] = close
    return closes, adjusted


class RecordedSleeve:
    """A sleeve source that serves a fixture, and records what the job asked for."""

    name = "fixture"

    def __init__(self, closes, adjusted=None, *, events=(), snapshot="fixture", error=None):
        self.closes = dict(closes)
        self.adjusted = dict(closes if adjusted is None else adjusted)
        self.events = tuple(events)
        self.snapshot = snapshot
        self.error = error
        self.requests = []

    def fetch(self, start, end):
        self.requests.append((start, end))
        if self.error is not None:
            raise DataError(self.error)
        return SleeveDownload(
            close={day: Reading(value, "yahoo:sleeve")
                   for day, value in self.closes.items() if start <= day <= end},
            adjusted={day: Reading(value, "yahoo:adjusted")
                      for day, value in self.adjusted.items() if start <= day <= end},
            events=tuple(event for event in self.events if start <= event.effective <= end),
            snapshot=self.snapshot,
        )


def synthetic(days, **kwargs):
    closes, adjusted = bars(days, **kwargs)
    return RecordedSleeve(closes, adjusted)


def observation(series, day, value, retrieved=EARLY):
    return Observation(series, day, Decimal(value), "fixture", retrieved)


def stored_split(series, day, numerator, denominator, retrieved=EARLY):
    return StoredAction(
        series, day, ActionKind.SPLIT, None, Decimal(numerator), Decimal(denominator),
        "fixture", "snapshot", retrieved,
    )


# --- Registry and eligibility -------------------------------------------------------


def test_registry_matches_the_catalogue_first_prints():
    expected = {
        "XLB": date(1998, 12, 22), "XLE": date(1998, 12, 22), "XLF": date(1998, 12, 22),
        "XLI": date(1998, 12, 22), "XLK": date(1998, 12, 22), "XLP": date(1998, 12, 22),
        "XLU": date(1998, 12, 22), "XLV": date(1998, 12, 22), "XLY": date(1998, 12, 22),
        "XLRE": date(2015, 10, 8), "XLC": date(2018, 6, 19),
        "IWD": date(2000, 5, 26), "IWF": date(2000, 5, 26), "IWM": date(2000, 5, 26),
        "RSP": date(2003, 5, 1), "SPY": date(1993, 1, 29),
    }
    assert {row.ticker: row.first_print for row in sleeve_registry()} == expected


def test_registry_groups_and_keys_follow_the_spec():
    assert len(sleeve_universe()) == 15
    groups = {row.group for row in sleeve_universe()}
    assert groups == {SleeveGroup.SECTOR, SleeveGroup.STYLE, SleeveGroup.SIZE,
                      SleeveGroup.EQUAL_WEIGHT}
    assert benchmark_sleeve().series is Series.SPY
    assert benchmark_sleeve().group is SleeveGroup.BENCHMARK
    for row in sleeve_registry():
        assert row.adjusted.value == f"{row.ticker}.ADJ"
        assert row.staleness_days == 3
        assert row.calendar == "NYSE"


def test_eligibility_is_the_later_of_2000_and_the_first_print():
    by_ticker = {row.ticker: row for row in sleeve_registry()}
    assert by_ticker["XLB"].eligibility == date(2000, 1, 1)
    assert by_ticker["SPY"].eligibility == date(2000, 1, 1)
    assert by_ticker["IWD"].eligibility == date(2000, 5, 26)
    assert by_ticker["XLRE"].eligibility == date(2015, 10, 8)
    assert by_ticker["XLC"].eligibility == date(2018, 6, 19)


def test_the_documented_distribution_is_the_issuers_and_predates_the_sealed_window():
    (distribution,) = issuer_distributions()
    assert distribution.series is Series.XLF
    assert distribution.reference is Series.XLRE
    assert distribution.shares_per_unit == Decimal("0.139146")
    assert distribution.declared_on <= distribution.ex_date < distribution.pay_date
    assert distribution.record_date == date(2016, 9, 21)
    sealed = date(2021, 1, 4)
    assert distribution.declared_on < sealed and distribution.ex_date < sealed
    assert all(row.first_print < sealed for row in sleeve_registry())


def test_the_manifest_is_dated_and_moves_only_with_the_universe():
    first = manifest_id()
    assert first == manifest_id(sleeve_registry())
    assert MANIFEST_DATE < date(2027, 1, 1)
    assert first != manifest_id(sleeve_universe())
    stopped = entry("RSP", date(2003, 5, 1), group=SleeveGroup.EQUAL_WEIGHT,
                    cessation=date(2020, 6, 30))
    assert manifest_id((stopped,)) != manifest_id((entry("RSP", date(2003, 5, 1),
                                                         group=SleeveGroup.EQUAL_WEIGHT),))


def test_a_late_launch_keeps_its_own_first_session_and_the_core_window():
    by_ticker = {row.ticker: row for row in sleeve_registry()}
    # A 2000 backfill must not ask for XLC before it traded ...
    assert expected_sleeve_dates(by_ticker["XLC"], date(2000, 1, 1), date(2016, 12, 30)) == []
    # ... and the session it does start on is the verified print, not 2000-01-01.
    assert expected_sleeve_dates(by_ticker["XLC"], date(2000, 1, 1), AS_OF)[0] == date(2018, 6, 19)
    # The shared window is still 2000-01-01: every late starter keeps its real dates.
    assert min(row.eligibility for row in sleeve_registry()) == date(2000, 1, 1)
    assert max(row.eligibility for row in sleeve_universe()) == date(2018, 6, 19)


def test_the_backfill_requests_each_ticker_from_its_own_eligibility(tmp_path):
    by_ticker = {row.ticker: row for row in sleeve_registry()}
    xlc = synthetic(sessions("NYSE", date(2018, 6, 19), AS_OF))
    xlk = synthetic(sessions("NYSE", date(2000, 1, 1), AS_OF))
    result = ingest_sleeves(
        CsvStore(tmp_path), ActionStore(tmp_path),
        [by_ticker["XLC"], by_ticker["XLK"]], date(2000, 1, 1), AS_OF,
        sources={Series.XLC: xlc, Series.XLK: xlk},
    )
    assert result.failures == {}
    assert xlc.requests == [(date(2018, 6, 19), AS_OF)]
    assert xlk.requests == [(date(2000, 1, 3), AS_OF)]  # 2000-01-01 is a Saturday


def test_a_cessation_ends_the_expected_sessions_but_keeps_the_history():
    stopped = entry("RSP", date(2003, 5, 1), group=SleeveGroup.EQUAL_WEIGHT,
                    cessation=date(2020, 6, 30))
    days = expected_sleeve_dates(stopped, date(2020, 6, 1), AS_OF)
    assert days[0] == date(2020, 6, 1) and days[-1] == date(2020, 6, 30)
    assert stopped.status_on(date(2020, 6, 15)) is SleeveStatus.AVAILABLE
    assert stopped.status_on(date(2020, 12, 31)) is SleeveStatus.INACTIVE
    assert stopped.eligible_on(date(2020, 6, 15))


# --- Storage and idempotence --------------------------------------------------------


def test_a_backfill_stores_both_closes_and_the_actions_with_their_vintage(tmp_path):
    xlf = entry("XLF")
    days = sessions("NYSE", date(2020, 12, 1), date(2020, 12, 31))
    dividend = SleeveEvent("DIVIDEND", date(2020, 12, 18), amount=Decimal("0.18"))
    # Build an adjusted series consistent with the dividend so the check passes.
    closes, adjusted = bars(days)
    previous = max(day for day in days if day < dividend.effective)
    factor = (closes[previous] - dividend.amount) / closes[previous]
    for day in days:
        if day <= previous:
            adjusted[day] = closes[day] * factor
    source = RecordedSleeve(closes, adjusted, events=(dividend,), snapshot="snapshot-1")
    store, actions = CsvStore(tmp_path), ActionStore(tmp_path)
    snapshots = SnapshotStore(tmp_path)
    result = ingest_sleeves(store, actions, [xlf], days[0], days[-1],
                            sources={Series.XLF: source}, snapshot_store=snapshots)
    assert result.failures == {}
    assert result.count == 2 * len(days)
    rows = store.snapshot(days[-1])
    assert rows[Series.XLF][days[0]].value == closes[days[0]]
    assert rows[Series.XLF_ADJ][days[0]].value == adjusted[days[0]]
    assert rows[Series.XLF][days[0]].source == "yahoo:sleeve"
    assert rows[Series.XLF_ADJ][days[0]].source == "yahoo:adjusted"
    assert rows[Series.XLF][days[0]].retrieved_at == result.retrieved_at
    stored = actions.read()
    assert [(row.effective, row.kind, row.amount, row.snapshot) for row in stored] == [
        (dividend.effective, ActionKind.DIVIDEND, dividend.amount, "snapshot-1"),
    ]
    assert stored[0].retrieved_at == result.retrieved_at
    identities = snapshots.read()
    assert [(row.series, row.snapshot, row.retrieved_at) for row in identities] == [
        (Series.XLF, "snapshot-1", result.retrieved_at),
    ]
    view = sleeve_snapshot(store.read(), actions.read(), days[-1],
                           known_at=result.retrieved_at, entries=[xlf],
                           snapshots=identities)
    assert view.state(Series.XLF).input_snapshot == "snapshot-1"


def test_reingesting_the_same_download_changes_no_byte(tmp_path):
    xlf = entry("XLF")
    days = WINDOW_DAYS
    closes, adjusted = bars(days)
    ex_date = days[10]
    previous = days[9]
    dividend = SleeveEvent("DIVIDEND", ex_date, amount=Decimal("0.5"))
    factor = (closes[previous] - dividend.amount) / closes[previous]
    adjusted = {day: (value * factor if day < ex_date else value)
                for day, value in closes.items()}
    source = RecordedSleeve(closes, adjusted, events=(dividend,))
    store, actions = CsvStore(tmp_path), ActionStore(tmp_path)
    first = ingest_sleeves(store, actions, [xlf], days[0], days[-1],
                           sources={Series.XLF: source})
    before = (store.path.read_bytes(), actions.path.read_bytes(),
              (tmp_path / "snapshots.csv").read_bytes())
    assert first.count == 2 * len(days) and first.actions == 1
    second = ingest_sleeves(store, actions, [xlf], days[0], days[-1], update=True,
                            sources={Series.XLF: source})
    assert (second.count, second.actions) == (0, 0)
    assert (store.path.read_bytes(), actions.path.read_bytes(),
            (tmp_path / "snapshots.csv").read_bytes()) == before


def test_the_download_identity_is_stored_once_per_payload(tmp_path):
    xlf = entry("XLF")
    days = WINDOW_DAYS
    store, actions, snapshots = CsvStore(tmp_path), ActionStore(tmp_path), SnapshotStore(tmp_path)
    first = RecordedSleeve(*bars(days), snapshot="snapshot-1")
    one = ingest_sleeves(store, actions, [xlf], days[0], days[-1],
                         sources={Series.XLF: first}, snapshot_store=snapshots)
    assert [row.snapshot for row in snapshots.read()] == ["snapshot-1"]
    # The same payload on a later run adds no identity row ...
    ingest_sleeves(store, actions, [xlf], days[0], days[-1], update=True,
                   sources={Series.XLF: first}, snapshot_store=snapshots)
    assert len(snapshots.read()) == 1
    # ... a revised payload is a second, immutable identity.
    revised = RecordedSleeve(*bars(days, step=Decimal("0.5")), snapshot="snapshot-2")
    ingest_sleeves(store, actions, [xlf], days[0], days[-1], update=True,
                   sources={Series.XLF: revised}, snapshot_store=snapshots)
    assert [row.snapshot for row in snapshots.read()] == ["snapshot-1", "snapshot-2"]
    live = sleeve_snapshot(store.read(), actions.read(), days[-1], known_at=one.retrieved_at,
                           entries=[xlf], snapshots=snapshots.read())
    assert live.state(Series.XLF).input_snapshot == "snapshot-1"


def test_a_changed_action_is_a_new_version_not_an_edit(tmp_path):
    xlf = entry("XLF")
    days = WINDOW_DAYS
    store, actions = CsvStore(tmp_path), ActionStore(tmp_path)
    day = date(2020, 12, 18)
    first = synthetic(days)
    first.events = (SleeveEvent("DIVIDEND", day, amount=Decimal("0.10")),)
    # The adjusted series has to follow the first amount, then the revised one.
    previous = max(item for item in days if item < day)
    factor = (first.closes[previous] - Decimal("0.10")) / first.closes[previous]
    first.adjusted = {item: (value if item > previous else value * factor)
                      for item, value in first.closes.items()}
    ingest_sleeves(store, actions, [xlf], days[0], days[-1], sources={Series.XLF: first})
    second = synthetic(days)
    second.events = (SleeveEvent("DIVIDEND", day, amount=Decimal("0.12")),)
    factor = (first.closes[previous] - Decimal("0.12")) / first.closes[previous]
    second.adjusted = {item: (value if item > previous else value * factor)
                       for item, value in first.closes.items()}
    ingest_sleeves(store, actions, [xlf], days[0], days[-1], update=True,
                   sources={Series.XLF: second})
    stored = [row for row in actions.read() if row.kind is ActionKind.DIVIDEND]
    assert len(stored) == 2
    assert {row.amount for row in stored} == {Decimal("0.10"), Decimal("0.12")}
    # A live reader takes the version the run knew, not a later revision.
    first_version = min(stored, key=lambda row: row.retrieved_at)
    live, _ = held_actions(stored, days[-1], known_at=first_version.retrieved_at)
    assert live[0].amount == Decimal("0.10")
    latest, _ = held_actions(stored, days[-1], known_at=max(
        row.retrieved_at for row in stored))
    assert latest[0].amount == Decimal("0.12")
    # A replay of this historical date cannot prove either version was on screen, so
    # both are reported pending rather than replayed into a run that predates them.
    visible, pending = held_actions(stored, days[-1])
    assert visible == () and len(pending) == 1


# --- Corporate actions --------------------------------------------------------------


def xlf_distribution_fixture():
    """XLF's 2016 in-kind distribution, built to the issuer's own ratio.

    The stored closes are split-scaled, exactly as Yahoo serves them: the vendor encodes
    the distribution as a `1231:1000` split. The as-traded cum close is 100, so the
    distribution is worth 100 * (1 - 1000/1231) and XLRE's price follows from the
    0.139146 shares per XLF share the trust reported.
    """
    dividend = Decimal("0.09")
    factor = Decimal(1000) / Decimal(1231)
    shares = Decimal("0.139146")
    as_traded = Decimal("100")
    stored_prev = as_traded * factor
    value = as_traded * (1 - factor)
    reference = value / shares
    days = sessions("NYSE", date(2016, 9, 1), date(2016, 9, 30))
    ex_date = date(2016, 9, 19)
    previous = max(day for day in days if day < ex_date)
    closes = {
        day: stored_prev * (Decimal("0.99") + Decimal("0.001") * index)
        for index, day in enumerate(days)
    }
    closes[previous] = stored_prev
    closes[ex_date] = stored_prev * Decimal("1.02")
    for day in (day for day in days if day > ex_date):
        closes[day] = closes[ex_date] * Decimal("0.998")
    # Yahoo's split scales the close and the adjusted close alike; the only extra
    # adjustment is the ordinary cash dividend on the previous session.
    cash_factor = (closes[max(day for day in days if day < previous)] - dividend) / \
        closes[max(day for day in days if day < previous)]
    adjusted = {
        day: (closes[day] * cash_factor if day < previous else closes[day])
        for day in days
    }
    reference_closes = {day: reference for day in days if day < ex_date}
    return {
        "closes": closes, "adjusted": adjusted, "reference": reference_closes,
        "ex_date": ex_date, "factor": factor, "shares": shares, "value": value,
        "as_traded": as_traded, "cash_dividend": dividend,
        "previous": previous,
    }


def xlf_actions(fixture):
    return (
        SleeveEvent("DIVIDEND", fixture["previous"], amount=fixture["cash_dividend"]),
        SleeveEvent("SPLIT", fixture["ex_date"], numerator=Decimal(1231),
                    denominator=Decimal(1000)),
    )


def test_xlf_special_distribution_reconciles_once():
    fixture = xlf_distribution_fixture()
    failures = reconcile_adjustments(
        entry("XLF", date(2000, 1, 1)), fixture["closes"], fixture["adjusted"],
        xlf_actions(fixture), references={Series.XLRE: fixture["reference"]},
    )
    assert failures == ()
    # The split scaling is the distribution: the adjusted return across the ex-date is
    # the economic total return, not one that is missing the XLRE shares.
    adjusted_return = total_return(fixture["adjusted"], fixture["previous"], fixture["ex_date"])
    economic = (fixture["closes"][fixture["ex_date"]] + fixture["value"]) / \
        fixture["as_traded"] - 1
    assert abs(adjusted_return - economic) < Decimal("0.01")


def test_xlf_distribution_applied_twice_fails_loudly():
    fixture = xlf_distribution_fixture()
    doubled = dict(fixture["adjusted"])
    doubled[fixture["ex_date"]] = fixture["closes"][fixture["ex_date"]] * (
        (fixture["as_traded"] - fixture["value"]) / fixture["as_traded"]
    )
    failures = reconcile_adjustments(
        entry("XLF", date(2000, 1, 1)), fixture["closes"], doubled,
        xlf_actions(fixture), references={Series.XLRE: fixture["reference"]},
    )
    assert failures, "a second adjustment of the in-kind distribution must fail"
    assert any("XLF" in line and "scale the close and the adjusted close equally" in line
               for line in failures)


def test_xlf_distribution_missing_its_vendor_action_fails_loudly():
    fixture = xlf_distribution_fixture()
    failures = reconcile_adjustments(
        entry("XLF", date(2000, 1, 1)), fixture["closes"], fixture["adjusted"],
        (SleeveEvent("DIVIDEND", fixture["previous"], amount=fixture["cash_dividend"]),),
        references={Series.XLRE: fixture["reference"]},
    )
    assert failures
    assert any("no vendor action on the ex-date" in line for line in failures)


def test_xlf_distribution_that_disagrees_with_the_issuer_fails_loudly():
    fixture = xlf_distribution_fixture()
    # A reference price 5% away is far outside the trust's own valuation window.
    wrong = {day: value * Decimal("1.05") for day, value in fixture["reference"].items()}
    failures = reconcile_adjustments(
        entry("XLF", date(2000, 1, 1)), fixture["closes"], fixture["adjusted"],
        xlf_actions(fixture), references={Series.XLRE: wrong},
    )
    assert failures
    assert any("does not reconcile with 0.139146" in line for line in failures)


def test_a_cash_dividend_applied_twice_or_not_at_all_fails():
    days = sessions("NYSE", date(2020, 12, 1), date(2020, 12, 31))
    closes, adjusted = bars(days)
    ex_date = days[10]
    previous = days[9]
    amount = Decimal("1.00")
    expected = (closes[previous] - amount) / closes[previous]
    actions = (SleeveEvent("DIVIDEND", ex_date, amount=amount),)
    correct = {day: (value * expected if day < ex_date else value)
               for day, value in closes.items()}
    assert reconcile_adjustments(
        entry("XLP"), closes, correct, actions) == ()
    missing = dict(closes)
    failures = reconcile_adjustments(entry("XLP"), closes, missing, actions)
    assert failures and "applied 0.00 times" in failures[0]
    twice = {day: (value * expected * expected if day < ex_date else value)
             for day, value in closes.items()}
    failures = reconcile_adjustments(entry("XLP"), closes, twice, actions)
    assert failures and "applied 2.00 times" in failures[0]


def test_the_action_cannot_be_shifted_off_the_issuer_date():
    fixture = xlf_distribution_fixture()
    shifted = (
        SleeveEvent("DIVIDEND", fixture["previous"], amount=fixture["cash_dividend"]),
        SleeveEvent("SPLIT", date(2016, 9, 16), numerator=Decimal(1231),
                    denominator=Decimal(1000)),
    )
    failures = reconcile_adjustments(
        entry("XLF", date(2000, 1, 1)), fixture["closes"], fixture["adjusted"], shifted,
        references={Series.XLRE: fixture["reference"]},
    )
    assert any("no vendor action on the ex-date" in line for line in failures)


def test_a_dividend_on_a_non_session_day_fails_loudly(tmp_path):
    closes, adjusted = bars(WINDOW_DAYS)
    weekend = date(2020, 12, 12)  # a Saturday inside the fetched window
    action = SleeveEvent("DIVIDEND", weekend, amount=Decimal("0.5"))
    failures = reconcile_adjustments(entry("XLK"), closes, adjusted, (action,))
    assert failures and "not a stored session" in failures[0]
    assert str(weekend) in failures[0]
    # An action outside the fetched window is not this window's to reconcile.
    outside = SleeveEvent("DIVIDEND", date(2020, 11, 15), amount=Decimal("0.5"))
    assert reconcile_adjustments(entry("XLK"), closes, adjusted, (outside,)) == ()
    # Ingestion turns the same action into a failed, named sleeve with no published row.
    result = ingest_sleeves(
        CsvStore(tmp_path), ActionStore(tmp_path), [entry("XLK")],
        WINDOW_DAYS[0], AS_OF,
        sources={Series.XLK: RecordedSleeve(closes, adjusted, events=(action,))},
    )
    assert set(result.failures) == {Series.XLK}
    assert "not a stored session" in result.failures[Series.XLK]
    assert not CsvStore(tmp_path).snapshot(AS_OF)[Series.XLK]


def test_a_distribution_without_a_usable_vendor_ratio_fails_loudly():
    fixture = xlf_distribution_fixture()
    broken = (
        SleeveEvent("DIVIDEND", fixture["previous"], amount=fixture["cash_dividend"]),
        SleeveEvent("SPLIT", fixture["ex_date"], numerator=None,
                    denominator=Decimal("1000")),
    )
    failures = reconcile_adjustments(
        entry("XLF", date(2000, 1, 1)), fixture["closes"], fixture["adjusted"], broken,
        references={Series.XLRE: fixture["reference"]},
    )
    assert any("no usable split ratio" in line for line in failures)


# --- Failures, isolation and the reader ---------------------------------------------


CORE_MARKETS = (Series.EQUITY, Series.YIELD, Series.USD, Series.GOLD, Series.OIL,
                Series.COMMOD)


def test_a_missing_sleeve_fails_loudly_and_leaves_the_core_markets_alone(tmp_path):
    store, actions = CsvStore(tmp_path), ActionStore(tmp_path)
    core = [observation(series, WINDOW_DAYS[0], "100") for series in CORE_MARKETS]
    store.replace(core)
    xlf = entry("XLF")
    xlk = entry("XLK")
    spy = benchmark_sleeve()
    bad = RecordedSleeve({}, error="stale, no observations through 2020-12-31")
    result = ingest_sleeves(
        store, actions, [xlf, xlk, spy], WINDOW_DAYS[0], AS_OF,
        sources={
            Series.XLF: bad,
            Series.XLK: synthetic(WINDOW_DAYS),
            Series.SPY: synthetic(WINDOW_DAYS),
        },
    )
    assert set(result.failures) == {Series.XLF}
    assert result.failures[Series.XLF].startswith("XLF: ")
    assert "stale" in result.failures[Series.XLF]
    stored = store.snapshot(AS_OF)
    # The healthy sleeves publish their two closes; the failed one gains no row.
    assert len(stored[Series.XLK]) == len(WINDOW_DAYS)
    assert len(stored[Series.XLK_ADJ]) == len(WINDOW_DAYS)
    assert not stored[Series.XLF]
    # All six core market inputs are untouched by the sleeve job.
    for row in core:
        assert stored[row.series][WINDOW_DAYS[0]].value == row.value
    view = sleeve_snapshot(store.read(), actions.read(), AS_OF, entries=[xlf, xlk, spy],
                           failures=result.failures)
    assert view.state(Series.XLF).status is SleeveStatus.INPUT_UNAVAILABLE
    assert "failed this run" in view.state(Series.XLF).reason
    assert view.state(Series.XLK).status is SleeveStatus.AVAILABLE
    assert set(view.withheld) == {Series.XLF}
    assert view.estimates_withheld is False


def test_a_live_run_reads_its_own_prints_but_a_replay_flags_them():
    friday = date(2020, 12, 11)
    rows = [observation(Series.XLK, friday, "131", retrieved=LIVE),
            observation(Series.XLK_ADJ, friday, "120", retrieved=LIVE)]
    live = sleeve_snapshot(rows, [], friday, known_at=LIVE, entries=[entry("XLK")])
    assert live.state(Series.XLK).status is SleeveStatus.AVAILABLE
    assert live.state(Series.XLK).close.date == friday
    assert live.reconstructed == frozenset()
    # The same store replayed for that Friday cannot prove a 19:05 New York print was on
    # screen at the run, so the vintage is flagged rather than presented as a replay.
    replay = sleeve_snapshot(rows, [], friday, entries=[entry("XLK")])
    assert replay.state(Series.XLK).status is SleeveStatus.AVAILABLE
    assert replay.reconstructed == frozenset({Series.XLK, Series.XLK_ADJ})


def test_a_gap_in_either_close_fails_the_sleeve_and_names_the_feed(tmp_path):
    days = WINDOW_DAYS
    closes, _ = bars(days)
    adjusted = {day: value for day, value in closes.items() if day != days[5]}
    result = ingest_sleeves(
        CsvStore(tmp_path), ActionStore(tmp_path), [entry("XLK")], days[0], AS_OF,
        sources={Series.XLK: RecordedSleeve(closes, adjusted)},
    )
    assert set(result.failures) == {Series.XLK}
    assert "XLK.ADJ" in result.failures[Series.XLK]
    assert "gap" in result.failures[Series.XLK]
    assert not CsvStore(tmp_path).snapshot(AS_OF)[Series.XLK]


def test_a_prior_session_close_is_withheld_not_forward_filled():
    # Catalogue §A.1: a missing same-day close fails the dependent output loudly, and an
    # older close is never carried forward as that day's input.
    rows = [observation(Series.XLK, date(2020, 12, 30), "130"),
            observation(Series.XLK_ADJ, date(2020, 12, 30), "119")]
    view = sleeve_snapshot(rows, [], AS_OF, entries=[entry("XLK")])
    state = view.state(Series.XLK)
    assert state.status is SleeveStatus.INPUT_UNAVAILABLE
    assert "no close for 2020-12-31" in state.reason
    assert "never forward filled" in state.reason
    assert state.close is None and state.adjusted is None
    assert view.withheld == {Series.XLK: state.reason}


def test_a_prior_session_spy_close_withholds_the_estimates():
    rows = [
        observation(Series.XLK, AS_OF, "131"),
        observation(Series.XLK_ADJ, AS_OF, "120"),
        observation(Series.SPY, date(2020, 12, 30), "373"),
        observation(Series.SPY_ADJ, date(2020, 12, 30), "360"),
    ]
    view = sleeve_snapshot(rows, [], AS_OF, entries=[entry("XLK"), benchmark_sleeve()])
    assert view.state(Series.XLK).status is SleeveStatus.AVAILABLE
    spy = view.state(Series.SPY)
    assert spy.status is SleeveStatus.INPUT_UNAVAILABLE
    assert "SPY" in spy.reason and "2020-12-31" in spy.reason
    assert view.estimates_withheld is True
    assert set(view.withheld) == {Series.SPY}


def test_a_stale_sleeve_is_withheld_by_the_reader_named_by_feed():
    # A run dated on a non-session has no same-day close to require, so the catalogue's
    # three-business-day limit is what withholds the feed here.
    saturday = date(2020, 12, 12)
    fresh = observation(Series.XLK, date(2020, 12, 11), "131")
    stale = observation(Series.XLK_ADJ, date(2020, 12, 4), "130")
    view = sleeve_snapshot([fresh, stale], [], saturday, entries=[entry("XLK")])
    state = view.state(Series.XLK)
    assert state.status is SleeveStatus.INPUT_UNAVAILABLE
    assert "XLK.ADJ" in state.reason and "stale" in state.reason
    assert view.withheld == {Series.XLK: state.reason}


def test_a_spy_failure_withholds_only_the_sleeve_estimates(tmp_path):
    store, actions = CsvStore(tmp_path), ActionStore(tmp_path)
    core = [observation(series, WINDOW_DAYS[0], "100") for series in CORE_MARKETS]
    store.replace(core)
    xlf = entry("XLF")
    spy = benchmark_sleeve()
    result = ingest_sleeves(
        store, actions, [xlf, spy], WINDOW_DAYS[0], AS_OF,
        sources={
            Series.XLF: synthetic(WINDOW_DAYS),
            Series.SPY: RecordedSleeve({}, error="download failed (HTTP 502)"),
        },
    )
    assert set(result.failures) == {Series.SPY}
    view = sleeve_snapshot(store.read(), actions.read(), AS_OF, entries=[xlf, spy],
                           failures=result.failures)
    assert view.state(Series.XLF).status is SleeveStatus.AVAILABLE
    assert view.estimates_withheld is True
    assert "SPY" in view.benchmark_reason and "HTTP 502" in view.benchmark_reason
    assert set(view.withheld) == {Series.SPY}
    stored = store.snapshot(AS_OF)
    # All six core market feeds survive a sleeve job that failed its benchmark.
    for row in core:
        assert stored[row.series][WINDOW_DAYS[0]].value == row.value
    assert len(stored[Series.XLF]) == len(WINDOW_DAYS)


def test_a_discontinued_fund_keeps_its_history_and_its_eligibility(tmp_path):
    store, actions = CsvStore(tmp_path), ActionStore(tmp_path)
    stopped = entry("RSP", date(2003, 5, 1), group=SleeveGroup.EQUAL_WEIGHT,
                    cessation=date(2020, 6, 30))
    days = sessions("NYSE", date(2020, 6, 1), date(2020, 6, 30))
    result = ingest_sleeves(store, actions, [stopped], days[0], AS_OF,
                            sources={Series.RSP: synthetic(days)})
    assert result.failures == {}
    stored = store.snapshot(AS_OF)[Series.RSP]
    assert stored and max(stored) == date(2020, 6, 30)
    view = sleeve_snapshot(store.read(), actions.read(), AS_OF, entries=[stopped])
    state = view.state(Series.RSP)
    assert state.status is SleeveStatus.INACTIVE
    assert "2020-06-30" in state.reason and view.withheld == {}
    # The realised history is still readable and the historical eligibility is unchanged.
    assert len(store.snapshot(AS_OF)[Series.RSP]) == len(days)
    past = sleeve_snapshot(store.read(), actions.read(), date(2020, 6, 15),
                           entries=[stopped])
    assert past.state(Series.RSP).status is SleeveStatus.AVAILABLE
    assert stopped.eligible_on(date(2020, 6, 15))


def test_before_its_first_session_a_sleeve_is_pre_inception_not_a_failure(tmp_path):
    late = entry("XLC", date(2018, 6, 19))
    view = sleeve_snapshot([], [], date(2016, 9, 30), entries=[late])
    state = view.state(Series.XLC)
    assert state.status is SleeveStatus.PRE_INCEPTION
    assert "2018-06-19" in state.reason
    assert view.withheld == {}


def test_a_corporate_action_published_after_the_run_is_not_visible(tmp_path):
    late = stored_split(Series.XLF, date(2016, 9, 19), 1231, 1000,
                        retrieved=datetime(2016, 9, 26, 12, tzinfo=UTC))
    visible, pending = held_actions([late], date(2016, 9, 23))
    assert visible == ()
    assert pending and "after the run cutoff" in pending[0][1]
    later, _ = held_actions([late], date(2016, 10, 3))
    assert later == (late,)
    # An action effective later is invisible to an earlier run even when it was stored
    # before it took effect.
    early, _ = held_actions(
        [late], date(2016, 9, 16), known_at=datetime(2016, 9, 16, 23, tzinfo=UTC),
    )
    assert early == ()
    view = sleeve_snapshot(
        [observation(Series.XLF, date(2016, 9, 23), "19.5")], [late],
        date(2016, 9, 23), entries=[entry("XLF")],
    )
    assert view.state(Series.XLF).actions == ()
    assert view.pending_actions


# --- Adapter ------------------------------------------------------------------------


def payload(symbol, days, closes, adjusted, *, events=None, timezone="America/New_York",
            ratio="1231:1000"):
    stamps = [
        int(datetime.combine(day, time(9, 30), ZoneInfo(timezone)).timestamp()) for day in days
    ]
    raw = {}
    if events:
        dividends = {
            str(int(datetime.combine(day, time(9, 30), ZoneInfo(timezone)).timestamp())): {
                "amount": float(amount), "date": int(
                    datetime.combine(day, time(9, 30), ZoneInfo(timezone)).timestamp()),
            }
            for day, amount in events.get("dividends", ())
        }
        splits = {
            str(int(datetime.combine(day, time(9, 30), ZoneInfo(timezone)).timestamp())): {
                "date": int(datetime.combine(day, time(9, 30), ZoneInfo(timezone)).timestamp()),
                "numerator": float(numerator), "denominator": float(denominator),
                "splitRatio": ratio,
            }
            for day, numerator, denominator in events.get("splits", ())
        }
        raw = {}
        if dividends:
            raw["dividends"] = dividends
        if splits:
            raw["splits"] = splits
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
                "events": raw,
                "indicators": {
                    "quote": [{"close": [float(value) for value in closes]}],
                    "adjclose": [{"adjclose": [
                None if value is None else float(value) for value in adjusted
            ]}],
                },
            }],
        }
    })


def test_the_adapter_returns_both_closes_and_the_actions():
    days = [date(2020, 12, 30), date(2020, 12, 31)]
    source = YahooSleeve(
        "XLF",
        download=lambda _: payload("XLF", days, [19.5, 19.8], [16.1, 16.3], events={
            "dividends": [(days[0], 0.18)],
            "splits": [(days[1], 1231, 1000)],
        }),
    )
    download = source.fetch(days[0], days[-1])
    assert download.close[days[0]].value == Decimal("19.5")
    assert download.close[days[0]].source == "yahoo:sleeve"
    assert download.adjusted[days[0]].value == Decimal("16.1")
    assert download.adjusted[days[0]].source == "yahoo:adjusted"
    assert [(event.kind, event.effective) for event in download.events] == [
        ("DIVIDEND", days[0]), ("SPLIT", days[1]),
    ]
    assert download.events[1].numerator == Decimal("1231")
    assert download.snapshot and len(download.snapshot) == 64


def test_the_adapter_rejects_a_non_positive_and_keeps_a_missing_adjusted_close():
    days = [date(2020, 12, 31)]
    broken = YahooSleeve("XLF", download=lambda _: payload("XLF", days, [19.5], [0.0]))
    with pytest.raises(DataError, match="invalid value"):
        broken.fetch(days[0], days[0])
    # A null adjusted close is not invented: it stays a no-print, which the coverage
    # check fails loudly rather than filling with the raw close.
    absent = YahooSleeve("XLF", download=lambda _: payload("XLF", days, [19.5], [None]))
    assert absent.fetch(days[0], days[0]).adjusted[days[0]] is None


def test_the_adapter_rejects_a_split_ratio_that_contradicts_its_numbers():
    days = [date(2020, 12, 31)]
    source = YahooSleeve("XLF", download=lambda _: payload(
        "XLF", days, [19.5], [19.5], events={"splits": [(days[0], 2, 1)]}, ratio="3:1",
    ))
    with pytest.raises(DataError, match="split ratio"):
        source.fetch(days[0], days[0])


def test_the_adapter_rejects_a_different_symbol():
    days = [date(2020, 12, 31)]
    source = YahooSleeve("XLF", download=lambda _: payload("SPY", days, [19.5], [19.5]))
    with pytest.raises(DataError, match="schema drift"):
        source.fetch(days[0], days[0])


# --- CLI and report -----------------------------------------------------------------


def test_cli_scope_sleeves_ingests_and_names_a_failed_feed(tmp_path, monkeypatch, capsys):
    from market_regime import cli, sleeves as sleeve_module

    registry = (entry("XLF"), entry("XLK"), benchmark_sleeve())
    monkeypatch.setattr(cli, "sleeve_universe", lambda: registry[:2])
    monkeypatch.setattr(cli, "benchmark_sleeve", lambda: registry[2])
    sources = {
        Series.XLF: RecordedSleeve({}, error="stale, no observations"),
        Series.XLK: synthetic(WINDOW_DAYS),
        Series.SPY: synthetic(WINDOW_DAYS),
    }
    monkeypatch.setattr(sleeve_module, "YahooSleeve", lambda ticker: sources[Series(ticker)])
    store = CsvStore(tmp_path)
    store.replace([observation(Series.EQUITY, WINDOW_DAYS[0], "3700")])
    args = ["backfill", "--scope", "sleeves", "--start", "2020-12-01",
            "--as-of", "2020-12-31", "--data-dir", str(tmp_path),
            "--report", str(tmp_path / "report.md")]
    assert cli.main(args) == 1
    error = capsys.readouterr().err
    assert "ingestion failed [XLF]" in error
    stored = CsvStore(tmp_path).snapshot(AS_OF)
    assert len(stored[Series.XLK]) == len(WINDOW_DAYS)
    assert not stored[Series.XLF]
    assert stored[Series.EQUITY]
    text = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "US equity sleeves and the SPY benchmark (MARK-12)" in text
    assert "`XLK`" in text and "INPUT_UNAVAILABLE" in text


def test_cli_scope_sleeves_exits_zero_when_everything_is_healthy(tmp_path, monkeypatch):
    from market_regime import cli, sleeves as sleeve_module

    monkeypatch.setattr(cli, "sleeve_universe", lambda: (entry("XLF"),))
    monkeypatch.setattr(cli, "benchmark_sleeve", lambda: benchmark_sleeve())
    monkeypatch.setattr(
        sleeve_module, "YahooSleeve",
        lambda ticker: synthetic(WINDOW_DAYS),
    )
    args = ["backfill", "--scope", "sleeves", "--start", "2020-12-01",
            "--as-of", "2020-12-31", "--data-dir", str(tmp_path)]
    assert cli.main(args) == 0


def test_the_report_lists_the_sleeves_and_their_lifecycle_status():
    days = WINDOW_DAYS
    view = sleeve_snapshot(
        [observation(Series.XLK, days[-1], "131"),
         observation(Series.XLK_ADJ, days[-1], "120")],
        [], AS_OF, entries=[entry("XLK"), entry("XLC", date(2018, 6, 19))],
    )
    rows = summarise_sleeves(view, [observation(Series.XLK, days[-1], "131")])
    text = render_report(
        [], [], as_of=AS_OF, store_path="store", command="cmd", sleeves=rows,
    )
    assert "US equity sleeves" in text
    assert "`XLK`" in text and "AVAILABLE" in text
    assert "PRE_INCEPTION" in text


# --- Arithmetic ---------------------------------------------------------------------


def test_total_return_refuses_a_missing_endpoint():
    closes = {date(2020, 12, 30): Decimal("100"), date(2020, 12, 31): Decimal("101")}
    assert total_return(closes, date(2020, 12, 30), date(2020, 12, 31)) == Decimal("0.01")
    # A missing endpoint is a data error, never a skipped window. The missing date is a
    # real NYSE session that the fixture does not quote, so no post-2020 data appears here.
    with pytest.raises(DataError, match="2020-12-24"):
        total_return(closes, date(2020, 12, 30), date(2020, 12, 24))


def test_the_action_tolerance_is_tighter_than_a_missed_dividend():
    # The real 2000-2020 XLF dividends agree to about 1e-6, so the tolerance has room for
    # vendor rounding but not for an action applied zero or twice.
    assert ACTION_TOLERANCE >= Decimal("0.000001")
    assert ACTION_TOLERANCE <= Decimal("0.01")
