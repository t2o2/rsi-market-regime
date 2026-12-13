"""Unit tests for the cutoff-aware snapshot and the provisioning command.

The seal is enforced by refusing a store that still holds sealed rows, so these
tests are about the guard, not about filtering: a filter that silently drops
rows is exactly the failure mode the guard exists to prevent.
"""

import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from market_regime import regime
from market_regime.harness import data as harness_data
from market_regime.harness.policy import Policy
from market_regime.sources import DataError, Series
from market_regime.storage import CsvStore, Observation

RETRIEVED = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
CUTOFF = date(2020, 12, 31)


def business_days(start, count):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


def write_store(directory: Path, rows: list[Observation]) -> CsvStore:
    directory.mkdir(parents=True, exist_ok=True)
    store = CsvStore(directory)
    store.replace(rows)
    return store


def price_rows(series: Series, days, start=100.0, step=0.4, source="test"):
    return [
        Observation(series, day, Decimal(str(round(start + step * index, 4))), source, RETRIEVED)
        for index, day in enumerate(days)
    ]


def test_a_store_holding_sealed_rows_is_refused(tmp_path):
    days = business_days(date(2020, 12, 1), 30)
    write_store(tmp_path, price_rows(Series.EQUITY, days))
    with pytest.raises(DataError) as error:
        harness_data.load_snapshot(tmp_path, cutoff=CUTOFF)
    assert "sealed verification block" in str(error.value)


def test_a_provisioned_snapshot_loads_and_records_its_manifest(tmp_path):
    days = business_days(date(2020, 10, 1), 60)
    write_store(tmp_path, price_rows(Series.EQUITY, days))
    snapshot = harness_data.load_snapshot(tmp_path, cutoff=CUTOFF)
    assert snapshot.cutoff == CUTOFF
    assert snapshot.last_dates[Series.EQUITY] == days[-1]
    assert snapshot.row_counts[Series.EQUITY] == 60
    assert len(snapshot.manifest_hash) == 64
    assert len(snapshot.source_hash) == 64
    assert date(2020, 12, 31) >= snapshot.last_dates[Series.EQUITY]


def test_the_manifest_hash_is_stable_and_content_addressed(tmp_path):
    days = business_days(date(2020, 10, 1), 40)
    write_store(tmp_path, price_rows(Series.EQUITY, days))
    first = harness_data.load_snapshot(tmp_path, cutoff=CUTOFF).manifest_hash
    second = harness_data.load_snapshot(tmp_path, cutoff=CUTOFF).manifest_hash
    assert first == second

    changed = price_rows(Series.EQUITY, days)
    changed[-1] = Observation(Series.EQUITY, days[-1], Decimal("999"), "test", RETRIEVED)
    write_store(tmp_path, changed)
    assert harness_data.load_snapshot(tmp_path, cutoff=CUTOFF).manifest_hash != first


def test_provision_drops_sealed_rows_and_writes_provenance(tmp_path):
    days = business_days(date(2020, 11, 2), 80)
    source = tmp_path / "source"
    write_store(source, price_rows(Series.EQUITY, days) + price_rows(Series.CASH, days))
    destination = tmp_path / "snapshot"

    report = harness_data.provision(source, cutoff=CUTOFF, destination=destination)

    kept = [row for row in CsvStore(destination).read()]
    assert kept and all(row.date <= CUTOFF for row in kept)
    assert report["rows_kept"] < report["rows_read"]
    assert report["rows_dropped"] == report["rows_read"] - report["rows_kept"]
    provenance = json.loads((destination / harness_data.PROVENANCE_NAME).read_text())
    assert provenance["cutoff"] == "2020-12-31"
    assert provenance["rows_dropped"] == report["rows_dropped"]
    # The provisioned snapshot then passes the seal.
    assert harness_data.load_snapshot(destination, cutoff=CUTOFF).cutoff == CUTOFF


def test_provision_refuses_to_overwrite_an_existing_snapshot(tmp_path):
    days = business_days(date(2020, 11, 2), 30)
    source = tmp_path / "source"
    write_store(source, price_rows(Series.EQUITY, days))
    destination = tmp_path / "snapshot"
    harness_data.provision(source, cutoff=CUTOFF, destination=destination)
    with pytest.raises(DataError):
        harness_data.provision(source, cutoff=CUTOFF, destination=destination)


def test_provision_is_byte_identical_when_repeated(tmp_path):
    days = business_days(date(2020, 11, 2), 30)
    source = tmp_path / "source"
    write_store(source, price_rows(Series.EQUITY, days))
    first = tmp_path / "first"
    second = tmp_path / "second"
    harness_data.provision(source, cutoff=CUTOFF, destination=first)
    harness_data.provision(source, cutoff=CUTOFF, destination=second)
    assert (first / "observations.csv").read_bytes() == (second / "observations.csv").read_bytes()


def test_market_panel_matches_the_classifier_loader(tmp_path):
    days = business_days(date(2020, 1, 2), 120)
    write_store(tmp_path, price_rows(Series.EQUITY, days))
    policy = Policy()
    snapshot = harness_data.load_snapshot(tmp_path, cutoff=CUTOFF)
    as_of = days[-1]
    panel = harness_data.market_panel(
        snapshot, policy.market_spec("US_EQ"), policy, as_of=as_of
    )
    direct = regime.load_observations(CsvStore(tmp_path), policy.market_spec("US_EQ"), as_of)
    assert panel.built.dates == direct[0].dates
    assert np.allclose(panel.built.values, direct[0].values)
    assert panel.notes == direct[2]
    assert panel.closes is not None and panel.closes[days[-1]] == pytest.approx(
        float(price_rows(Series.EQUITY, days)[-1].value)
    )


def test_market_panel_refuses_to_label_a_sealed_date(tmp_path):
    days = business_days(date(2020, 1, 2), 120)
    write_store(tmp_path, price_rows(Series.EQUITY, days))
    policy = Policy()
    snapshot = harness_data.load_snapshot(tmp_path, cutoff=CUTOFF)
    with pytest.raises(DataError):
        harness_data.market_panel(
            snapshot, policy.market_spec("US_EQ"), policy, as_of=date(2021, 1, 5)
        )


def test_cash_rates_are_publication_lagged_and_fail_loudly(tmp_path):
    days = business_days(date(2020, 1, 2), 10)
    rows = [
        Observation(Series.CASH, day, Decimal("0.25"), "fred:DTB3", RETRIEVED) for day in days
    ]
    write_store(tmp_path, rows)
    snapshot = harness_data.load_snapshot(tmp_path, cutoff=CUTOFF)
    rates = harness_data.cash_rates(snapshot)
    assert rates[days[0]] == pytest.approx(0.25)
    assert harness_data.rate_on_or_before(rates, days[-1]) == pytest.approx(0.25)
    assert harness_data.rate_on_or_before(rates, days[0] - timedelta(days=1)) is None

    # A malformed value in the file fails the load; it is never coerced.
    broken_dir = tmp_path / "broken"
    broken_dir.mkdir()
    (broken_dir / "observations.csv").write_text(
        "series,observation_date,value,source,retrieved_at\n"
        f"DTB3,{days[0]},not-a-number,fred:DTB3,2026-12-12T12:00:00+00:00\n"
    )
    with pytest.raises(DataError):
        harness_data.load_snapshot(broken_dir, cutoff=CUTOFF)


def test_missing_cash_is_reported_rather_than_defaulted(tmp_path):
    days = business_days(date(2020, 1, 2), 30)
    write_store(tmp_path, price_rows(Series.EQUITY, days))
    snapshot = harness_data.load_snapshot(tmp_path, cutoff=CUTOFF)
    with pytest.raises(DataError) as error:
        harness_data.cash_rates(snapshot)
    assert "DTB3" in str(error.value)
