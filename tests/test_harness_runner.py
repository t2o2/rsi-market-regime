"""End-to-end tests: one run produces a schema-valid scorecard and the report.

The fixture is a small synthetic store with two markets and a cash series. The
policy is shrunk to the fixture's dates so the walk-forward machinery runs for
real, in seconds, instead of being stubbed.
"""

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from market_regime.features import Metric
from market_regime.calendars import sessions as nyse_sessions
from market_regime.harness import cli, runner, scorecard
from market_regime.harness.policy import ModelSettings, Policy
from market_regime.sleeve_forecast import SleevePolicy
from market_regime.sleeves import sleeve_registry, sleeve_universe
from market_regime.regime import MarketSpec
from market_regime.sources import DataError, Series
from market_regime.storage import CsvStore, Observation

RETRIEVED = datetime(2026, 12, 12, 12, 0, tzinfo=UTC)
COUNT = 520


def business_days(start, count):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


DAYS = business_days(date(2000, 1, 3), COUNT)


def spec_for(market, series):
    return MarketSpec(
        market=market,
        series=series,
        calendar_series=series,
        metric=Metric.PRICE,
        window=21,
        annualisation=252.0,
        horizon=21,
        minimum_history_years=1,
    )


SPECS = {"US_EQ": spec_for("US_EQ", Series.EQUITY), "GOLD": spec_for("GOLD", Series.GOLD)}


def prices(count=COUNT, seed=5, start=100.0, drift=0.0004, volatility=0.01):
    rng = np.random.default_rng(seed)
    returns = drift + volatility * rng.standard_normal(count)
    return start * np.exp(np.cumsum(returns))


def write_fixture(directory: Path, extra_rows=()):
    directory.mkdir(parents=True, exist_ok=True)
    rows = [
        Observation(Series.EQUITY, day, Decimal(str(round(float(price), 6))), "test", RETRIEVED)
        for day, price in zip(DAYS, prices(seed=5))
    ]
    rows += [
        Observation(Series.GOLD, day, Decimal(str(round(float(price), 6))), "test", RETRIEVED)
        for day, price in zip(DAYS, prices(seed=7, start=300.0, volatility=0.008))
    ]
    rows += [Observation(Series.CASH, day, Decimal("2.10"), "fred:DTB3", RETRIEVED) for day in DAYS]
    rows.extend(extra_rows)
    CsvStore(directory).replace(rows)


def fixture_policy(**overrides):
    cutoff = DAYS[-1]
    base = dict(
        markets=("US_EQ", "GOLD"),
        model=ModelSettings(seeds=(1,), max_iter=6, band_paths=60),
        robustness_seeds=(3, 4),
        cutoff=cutoff,
        sealed_start=cutoff + timedelta(days=1),
        evaluation_from=date(2001, 1, 3),
        training_start=date(2001, 1, 3),
        training_end=date(2001, 4, 30),
        test_start=date(2001, 5, 1),
        selection_end=date(2001, 7, 31),
        holdout_start=date(2001, 8, 1),
        bootstrap_paths=200,
        bootstrap_mean_block=2,
        thresholds=replace(Policy().thresholds, lookahead_pairs=2),
    )
    base.update(overrides)
    return replace(Policy(), **base)


def run_fixture(tmp_path, *, out_dir=None, policy=None, **kwargs):
    write_fixture(tmp_path / "snapshot")
    return runner.run(
        tmp_path / "snapshot",
        out_dir or tmp_path / "reports",
        policy=policy or fixture_policy(),
        workers=1,
        specs=SPECS,
        **kwargs,
    )


def test_one_run_writes_a_valid_scorecard_the_daily_artifact_and_the_report(tmp_path):
    output = run_fixture(tmp_path)

    document = output.scorecard
    scorecard.validate(document)
    assert output.scorecard_path.exists()
    assert output.daily_path.exists()
    assert output.report_path.exists()
    assert output.withheld == []

    assert document["schema_version"] == "1.2"
    assert document["split"] == "test"
    assert document["summary"]["verdict"] in ("PASS", "FAIL", "INCOMPLETE")
    identifiers = {record["id"] for record in document["criteria"]}
    for expected in ("A1", "A5", "B1", "B4", "B5", "C1", "C2", "C3", "C4", "D1", "D2", "D3", "D4"):
        assert expected in identifiers, expected
    # v1 labels six markets and no crypto, so no BTC criterion is emitted.
    assert not [record for record in document["criteria"] if record["market"] == "BTC"]
    # D2 and D3 run in-process and must pass on a clean fixture.
    d2 = [record for record in document["criteria"] if record["id"] == "D2"][0]
    assert d2["status"] == "PASS"
    assert d2["n"] == 2
    d3 = [record for record in document["criteria"] if record["id"] == "D3"][0]
    assert d3["status"] == "PASS"
    d4 = [record for record in document["criteria"] if record["id"] == "D4"][0]
    assert d4["status"] == "PASS"

    daily = output.daily_path.read_text().splitlines()
    assert len(daily) == 1 + sum(
        entry["records"] for entry in document["data"]["market_windows"]
    )
    assert output.daily_path.name in ("daily.csv",)


def test_the_primary_test_and_decision_are_recorded(tmp_path):
    document = run_fixture(tmp_path).scorecard
    primary = document["primary"]
    # Eval loop §3 epoch 0 counts both registered estimators as trials, so
    # N = 2 and the deflated hurdle is 2.16.
    assert primary["n_trials"] == 2
    assert primary["z_star"] == pytest.approx(2.1646, abs=0.01)
    assert primary["sample"].startswith("month-end")
    assert primary["origins"] > 0
    assert set(primary["per_market"]) == {"US_EQ", "GOLD"}
    for entry in primary["per_market"].values():
        assert entry["origins"] > 0
    # The primary is scored on the test segment only. The fixture shrinks the
    # policy to its synthetic history, so the assertion is against that policy;
    # the production dates are pinned in the policy and scoring tests.
    for window in document["data"]["market_windows"]:
        assert window["origin_start"] >= fixture_policy().test.start.isoformat(), window
    assert document["pbo"]["status"] == "NOT_ESTIMABLE"
    assert document["decision"] in {
        "ACCEPT",
        "REJECT_EFFECT",
        "REJECT_SIGNIFICANCE",
        "REJECT_CONSISTENCY",
        "INVALID",
    }
    assert document["reason_codes"]


def test_two_runs_over_the_same_data_are_byte_identical(tmp_path):
    policy = fixture_policy()
    first = run_fixture(tmp_path, policy=policy, out_dir=tmp_path / "first")
    second = run_fixture(tmp_path, policy=policy, out_dir=tmp_path / "second")
    assert first.scorecard["payload_hash"] == second.scorecard["payload_hash"]
    assert first.scorecard["artifacts"]["daily_hash"] == second.scorecard["artifacts"]["daily_hash"]
    assert first.scorecard["artifacts"]["labels_hash"] == second.scorecard["artifacts"]["labels_hash"]
    assert first.daily_path.read_bytes() == second.daily_path.read_bytes()


def test_the_report_renders_from_the_stored_json_alone(tmp_path):
    output = run_fixture(tmp_path)
    stored = tmp_path / "reports" / "scorecard.json"
    document = json.loads(stored.read_text())
    regenerated = tmp_path / "regenerated.md"
    target = runner.write_report(stored, regenerated)
    assert target.read_text() == output.report_text
    assert "MARK-4 backtest and evaluation report" in output.report_text
    assert "Verdict:" in output.report_text
    for identifier in ("A1", "B5", "C1", "C4", "D2"):
        assert identifier in output.report_text
    assert "judgment window" in output.report_text
    assert "sealed" in output.report_text


def test_a_store_holding_sealed_rows_aborts_the_run(tmp_path):
    sealed = [
        Observation(Series.EQUITY, DAYS[-1] + timedelta(days=1), Decimal("123.4"), "test", RETRIEVED)
    ]
    write_fixture(tmp_path / "snapshot", extra_rows=sealed)
    with pytest.raises(DataError) as error:
        runner.run(
            tmp_path / "snapshot",
            tmp_path / "reports",
            policy=fixture_policy(),
            workers=1,
            specs=SPECS,
        )
    assert "sealed verification block" in str(error.value)


def test_a_market_that_cannot_be_labelled_is_withheld_rather_than_scored(tmp_path):
    snapshot = tmp_path / "snapshot"
    write_fixture(snapshot)
    # Remove a stretch of US_EQ so its coverage check fails while GOLD scores.
    # (GOLD is a sparse feed, so a short hole there is allowed on purpose.)
    store = CsvStore(snapshot)
    rows = [
        row
        for row in store.read()
        if not (row.series is Series.EQUITY and DAYS[300] <= row.date <= DAYS[315])
    ]
    store.replace(rows)
    output = runner.run(
        snapshot, tmp_path / "reports", policy=fixture_policy(), workers=1, specs=SPECS
    )
    assert output.withheld == ["US_EQ"]
    assert "US_EQ" not in output.scorecard["primary"]["per_market"]
    assert output.scorecard["coverage"]["unavailable_markets"] == ["US_EQ"]
    assert "GOLD" in output.scorecard["primary"]["per_market"]


def test_the_shipped_schema_and_example_agree():
    document = scorecard.schema()
    assert document["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    assert "primary" in document["required"]
    example = scorecard.example()
    scorecard.validate(example)


def test_validate_reports_the_field_that_broke(tmp_path):
    document = run_fixture(tmp_path, lookahead_pairs=0).scorecard
    broken = json.loads(json.dumps(document))
    del broken["decision"]
    with pytest.raises(DataError) as error:
        scorecard.validate(broken)
    assert "decision" in str(error.value)


def test_the_cli_provisions_a_snapshot_and_refuses_to_overwrite_it(tmp_path):
    source = tmp_path / "source"
    write_fixture(source)
    destination = tmp_path / "pre-cutoff"
    assert cli.main(["provision", "--source", str(source), "--out", str(destination), "--cutoff", "2001-01-31"]) == 0
    assert (destination / "provenance.json").exists()
    assert cli.main(["provision", "--source", str(source), "--out", str(destination), "--cutoff", "2001-01-31"]) == 1


def test_the_cli_refuses_a_sealed_store_with_a_non_zero_exit(tmp_path, capsys):
    sealed = [Observation(Series.EQUITY, date(2021, 6, 1), Decimal("123.4"), "test", RETRIEVED)]
    write_fixture(tmp_path / "snapshot", extra_rows=sealed)
    code = cli.main(
        ["run", "--data-dir", str(tmp_path / "snapshot"), "--out-dir", str(tmp_path / "out"), "--lookahead-pairs", "0"]
    )
    assert code == 1
    assert "sealed verification block" in capsys.readouterr().err


def test_the_cli_validates_a_written_scorecard(tmp_path):
    output = run_fixture(tmp_path)
    assert cli.main(["validate", "--scorecard", str(output.scorecard_path)]) == 0


def test_the_cli_exit_code_follows_the_withheld_markets():
    # D4: a withheld market must exit non-zero even though the scorecard was
    # written and the other markets published.
    assert cli.run_exit_code([]) == 0
    assert cli.run_exit_code(["GOLD"]) == 1


# --- MARK-13: the sleeve block through the real runner -------------------------------

SLEEVE_START = date(2013, 1, 2)
SLEEVE_END = date(2016, 12, 30)
SLEEVE_DAYS = tuple(
    nyse_sessions("NYSE", SLEEVE_START, SLEEVE_END)
)


def sleeve_fixture_rows():
    rng = np.random.default_rng(11)
    equity = prices(count=len(SLEEVE_DAYS), seed=13, start=100.0)
    rows = [
        Observation(Series.EQUITY, day, Decimal(str(round(float(price), 6))), "test", RETRIEVED)
        for day, price in zip(SLEEVE_DAYS, equity)
    ]
    rows += [
        Observation(Series.CASH, day, Decimal("2.10"), "fred:DTB3", RETRIEVED)
        for day in SLEEVE_DAYS
    ]
    for offset, entry in enumerate(sleeve_registry()):
        path = prices(
            count=len(SLEEVE_DAYS), seed=50 + offset, start=80.0 + offset,
            drift=0.0002 * (offset - 7), volatility=0.008,
        )
        rows += [
            Observation(
                entry.adjusted, day, Decimal(str(round(float(price), 6))), "test", RETRIEVED
            )
            for day, price in zip(SLEEVE_DAYS, path)
        ]
    return rows


def sleeve_fixture_policy():
    cutoff = SLEEVE_DAYS[-1]
    return replace(
        Policy(),
        markets=("US_EQ",),
        model=ModelSettings(seeds=(1,), max_iter=5, band_paths=40),
        robustness_seeds=(3, 4),
        cutoff=cutoff,
        sealed_start=cutoff + timedelta(days=1),
        evaluation_from=date(2014, 1, 2),
        training_start=date(2014, 1, 2),
        training_end=date(2014, 12, 31),
        test_start=date(2015, 1, 2),
        selection_end=date(2014, 12, 31),
        holdout_start=date(2015, 1, 2),
        bootstrap_paths=50,
        bootstrap_mean_block=2,
        thresholds=replace(Policy().thresholds, lookahead_pairs=0),
    )


def test_a_run_with_sleeve_prices_scores_c5_to_c7_and_records_the_lineage(tmp_path):
    (tmp_path / "snapshot").mkdir(parents=True)
    CsvStore(tmp_path / "snapshot").replace(sleeve_fixture_rows())
    output = runner.run(
        tmp_path / "snapshot",
        tmp_path / "reports",
        policy=sleeve_fixture_policy(),
        workers=1,
        specs={"US_EQ": spec_for("US_EQ", Series.EQUITY)},
        lookahead_pairs=0,
        withholding=False,
        sleeve_policy=replace(
            SleevePolicy(), judgment_start=date(2015, 1, 2), judgment_end=SLEEVE_DAYS[-1]
        ),
    )
    document = output.scorecard
    scorecard.validate(document)
    block = document["sleeves"]
    assert block["status"] == "SCORED"
    assert block["policy_hash"] != SleevePolicy().digest()
    assert block["policy"]["judgment"]["end"] == SLEEVE_DAYS[-1].isoformat()
    assert block["manifest_id"]
    assert block["calendar"]["origins"], "the synthetic axis has 2015-2016 month ends"
    assert set(block["forecast_validated"]) == {
        entry.ticker for entry in sleeve_universe()
    }
    ids = [record["id"] for record in document["criteria"]]
    assert ids.count("C5") == 15
    assert "C6" in ids and "C7" in ids
    assert "Sleeve forecasts (C5-C7)" in output.report_text
    assert set(block["coverage"]) == {entry.ticker for entry in sleeve_universe()}
    assert block["coverage"]["XLB"]["paired_scores"] > 0


def test_a_snapshot_without_sleeve_prices_says_not_scored(tmp_path):
    output = run_fixture(tmp_path)
    assert output.scorecard["sleeves"]["status"] == "NOT_SCORED"
    assert "sleeve" in output.scorecard["sleeves"]["reason"]
