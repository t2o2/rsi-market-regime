"""Unit tests for the harness's label runs, hashing and truncation checks.

Synthetic prices only: these tests exercise the orchestration, the seal and the
hash, not the classifier (MARK-3 owns that and its own tests). The fixture
policy cuts off at the synthetic series' last date, so the classifier's own
staleness check is satisfied without generating twenty years of data.
"""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from market_regime.features import Metric
from market_regime.harness import data as harness_data
from market_regime.harness import labels as harness_labels
from market_regime.harness.policy import ModelSettings, Policy
from market_regime.regime import MarketSpec
from market_regime.sources import DataError, Series
from market_regime.storage import CsvStore, Observation

RETRIEVED = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
FAST_MODEL = ModelSettings(seeds=(1, 2), max_iter=12, band_paths=200)


def fixture_spec():
    return MarketSpec(
        market="US_EQ",
        series=Series.EQUITY,
        calendar_series=Series.EQUITY,
        metric=Metric.PRICE,
        window=21,
        annualisation=252.0,
        horizon=21,
        minimum_history_years=1,
    )


def fast_policy(cutoff, **overrides):
    base = dict(
        model=FAST_MODEL,
        robustness_seeds=(3, 4),
        markets=("US_EQ",),
        determinism_repeats=1,
        cutoff=cutoff,
        sealed_start=cutoff + timedelta(days=1),
        evaluation_from=date(2000, 1, 3),
        selection_end=date(2000, 12, 29),
        holdout_start=date(2001, 1, 2),
    )
    base.update(overrides)
    return replace(Policy(), **base)


def business_days(start, count):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


def regime_prices(count, seed=5):
    rng = np.random.default_rng(seed)
    drift, volatility = [], []
    for index in range(count):
        share = index / count
        if share < 0.4:
            drift.append(0.0006), volatility.append(0.008)
        elif share < 0.7:
            drift.append(-0.0004), volatility.append(0.010)
        else:
            drift.append(-0.0025), volatility.append(0.030)
    returns = np.array(drift) + np.array(volatility) * rng.standard_normal(count)
    return 100 * np.exp(np.cumsum(returns))


def write_prices(directory: Path, days, prices, series=Series.EQUITY):
    directory.mkdir(parents=True, exist_ok=True)
    store = CsvStore(directory)
    rows = [row for row in store.read() if row.series is not series]
    rows.extend(
        Observation(series, day, Decimal(str(round(float(price), 6))), "test", RETRIEVED)
        for day, price in zip(days, prices)
    )
    store.replace(rows)


def fixture(tmp_path, count=420):
    days = business_days(date(2000, 1, 3), count)
    write_prices(tmp_path, days, regime_prices(count))
    policy = fast_policy(days[-1])
    snapshot = harness_data.load_snapshot(tmp_path, cutoff=policy.cutoff)
    return days, policy, snapshot


def test_a_market_is_labelled_and_hashed(tmp_path):
    days, policy, snapshot = fixture(tmp_path)

    result = harness_labels.label_from_snapshot(snapshot, policy, "US_EQ", spec=fixture_spec())

    assert result.status == "SCORED"
    assert len(result.records) > 20
    assert result.records[0].as_of_date > days[0]
    assert len(result.returns) == len(result.records)
    assert len(result.artifact_hash) == 64
    assert result.refits > 0
    assert result.reason is None


def test_the_same_run_hashes_the_same_and_a_different_seed_set_does_not(tmp_path):
    _, policy, snapshot = fixture(tmp_path)

    first = harness_labels.label_from_snapshot(snapshot, policy, "US_EQ", spec=fixture_spec())
    again = harness_labels.label_from_snapshot(snapshot, policy, "US_EQ", spec=fixture_spec())
    robust = harness_labels.label_from_snapshot(
        snapshot, policy, "US_EQ", seed_set=harness_labels.ROBUSTNESS, spec=fixture_spec()
    )
    assert first.artifact_hash == again.artifact_hash
    assert robust.artifact_hash != first.artifact_hash
    assert first.records[0].model_version != robust.records[0].model_version


def test_a_holed_series_is_recorded_as_unavailable_with_the_classifier_reason(tmp_path):
    days = business_days(date(2000, 1, 3), 420)
    prices = regime_prices(420)
    keep = [index for index, day in enumerate(days) if not (100 <= index < 106)]
    write_prices(tmp_path, [days[index] for index in keep], prices[keep])
    policy = fast_policy(days[-1])
    snapshot = harness_data.load_snapshot(tmp_path, cutoff=policy.cutoff)

    result = harness_labels.label_from_snapshot(snapshot, policy, "US_EQ", spec=fixture_spec())

    assert result.status == "UNAVAILABLE"
    assert "missing session" in result.reason
    assert result.records == []
    assert result.artifact_hash == ""


def test_a_sealed_store_is_refused_before_any_labelling(tmp_path):
    days = business_days(date(2020, 12, 1), 40)
    write_prices(tmp_path, days, regime_prices(40))
    with pytest.raises(DataError):
        harness_data.load_snapshot(tmp_path, cutoff=date(2020, 12, 31))


def test_run_labels_labels_every_market_under_both_seed_sets(tmp_path):
    days, policy, snapshot = fixture(tmp_path)
    write_prices(tmp_path, days, regime_prices(420) * 1.5, series=Series.GOLD)
    policy = replace(policy, markets=("US_EQ", "GOLD"))
    snapshot = harness_data.load_snapshot(tmp_path, cutoff=policy.cutoff)
    gold_spec = replace(
        fixture_spec(), market="GOLD", series=Series.GOLD, calendar_series=Series.GOLD
    )
    specs = {"US_EQ": fixture_spec(), "GOLD": gold_spec}

    results, determinism = harness_labels.run_labels(
        snapshot, policy, workers=1, specs=specs
    )

    assert set(results) == {"US_EQ", "GOLD"}
    for market in results:
        assert set(results[market]) == {harness_labels.PRIMARY, harness_labels.ROBUSTNESS}
        assert results[market][harness_labels.PRIMARY].status == "SCORED"
    # Only the policy's determinism market is repeated, under both seed sets.
    assert len(determinism) == 2
    assert {entry["market"] for entry in determinism} == {"US_EQ"}
    assert all(entry["identical"] for entry in determinism)
    assert determinism[0]["first_hash"] == determinism[0]["repeat_hash"]


def test_the_worker_pool_returns_the_same_artifacts_as_a_serial_run(tmp_path):
    _, policy, snapshot = fixture(tmp_path)
    specs = {"US_EQ": fixture_spec()}

    serial, _ = harness_labels.run_labels(
        snapshot, policy, workers=1, determinism=False, specs=specs
    )
    parallel, _ = harness_labels.run_labels(
        snapshot, policy, workers=2, determinism=False, specs=specs
    )
    assert (
        serial["US_EQ"][harness_labels.PRIMARY].artifact_hash
        == parallel["US_EQ"][harness_labels.PRIMARY].artifact_hash
    )


def test_truncation_check_reproduces_every_sampled_record(tmp_path):
    _, policy, snapshot = fixture(tmp_path)
    specs = {"US_EQ": fixture_spec()}
    results, _ = harness_labels.run_labels(
        snapshot, policy, workers=1, determinism=False, specs=specs
    )

    report = harness_labels.run_truncation_checks(
        snapshot, policy, results, workers=1, pairs=3, specs=specs
    )

    pairs = [pair for market_report in report for pair in market_report["pairs"]]
    assert len(pairs) == 3
    assert all(pair["matches"] for pair in pairs), pairs
    assert all(pair["expected_label"] == pair["actual_label"] for pair in pairs)


def test_sampled_truncation_dates_are_deterministic_and_inside_the_window(tmp_path):
    _, policy, snapshot = fixture(tmp_path)
    result = harness_labels.label_from_snapshot(snapshot, policy, "US_EQ", spec=fixture_spec())

    first = harness_labels.sample_truncation_dates(result, policy, count=4, seed=11)
    second = harness_labels.sample_truncation_dates(result, policy, count=4, seed=11)
    assert first == second
    assert len(first) == 4
    assert first == sorted(first)
    assert all(policy.evaluation_from <= day <= policy.cutoff for day in first)
