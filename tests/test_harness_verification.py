"""Tests for the one-time sealed verification: reserve, verify, mark, stay quiet.

The check is the one code path allowed to score the sealed block, so these tests
pin every guard around it: the reservation is written before a row is read, a
spent block refuses a rerun, a tampered reservation refuses to run, the report
stays outside every git tree, and neither the marker nor the terminal output
carries a result.

All fixture data is synthetic and made up; no row from 2021-2026 real history is
in this file, in a fixture or in an assertion.
"""

import hashlib
import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import numpy as np
import pytest

from market_regime.features import Metric
from market_regime.harness import cli, data as harness_data, samples, scoring, stats, verification
from market_regime.harness.policy import ModelSettings, Policy
from market_regime.regime import MarketSpec
from market_regime.sources import DataError, Series
from market_regime.storage import CsvStore, Observation

RETRIEVED = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
HORIZON = 21
LAG = 1


# --- the pinned block, scored from synthetic series --------------------------


def business_days(start, end):
    days, current = [], start
    while current <= end:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


def next_business_days(start, count):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


PINNED_DAYS = business_days(date(2005, 1, 3), date(2026, 12, 11))


def synthetic_score(
    *,
    market="US_EQ",
    seed=5,
    forecast="oracle",
    label_window=(date(2022, 2, 1), date(2022, 10, 31)),
    label_inside="BEAR",
    days=PINNED_DAYS,
):
    """A MarketScore over the pinned block, with a known forecast quality.

    ``forecast="oracle"`` sets the headline to the realised window (a forecast
    that cannot be beaten), ``"flat"`` to a constant, and ``"inverse"`` to the
    negated outcome. The spread is a constant, so the band is honest about
    nothing in particular; only the gate math is under test here.
    """
    rng = np.random.default_rng(seed)
    returns = 0.0003 + 0.01 * rng.standard_normal(len(days))
    y = samples.forward_returns(returns, HORIZON, lag=LAG)
    spreads = np.full(len(days), 0.01)
    estimate = {
        "oracle": y,
        "flat": np.zeros(len(days)),
        "inverse": -y,
    }[forecast]
    inside = np.array([label_window[0] <= day <= label_window[1] for day in days])
    labels = np.where(inside, label_inside, "BULL")
    benchmark_mu, benchmark_sigma = stats.expanding_moments(
        y, horizon=HORIZON, lag=LAG, minimum=20
    )
    return scoring.MarketScore(
        market=market,
        horizon=HORIZON,
        lag=LAG,
        annualisation=252.0,
        dates=tuple(days),
        labels=labels,
        p_bull=np.where(labels == "BULL", 0.9, 0.05),
        p_bear=np.where(labels == "BEAR", 0.9, 0.05),
        p_turbulent=np.full(len(days), 0.05),
        confidence=np.full(len(days), 0.9),
        ambiguous=np.zeros(len(days), dtype=bool),
        m_model=np.asarray(estimate, dtype=float),
        m_hist=np.asarray(estimate, dtype=float),
        p10=estimate - 1.2815515655446004 * spreads,
        p90=estimate + 1.2815515655446004 * spreads,
        y=y,
        returns=returns,
        benchmark_mu=benchmark_mu,
        benchmark_sigma=benchmark_sigma,
        spread=spreads,
        headline=scoring.MODEL,
    )


def pinned_block(**overrides):
    return verification.Block.from_dates(
        overrides.get("start", date(2021, 1, 4)),
        overrides.get("end", date(2026, 12, 11)),
    )


def default_policy():
    return Policy()


# --- the reservation ---------------------------------------------------------


def test_reserve_freezes_the_block_the_policy_the_artifact_and_the_benchmark(tmp_path):
    commit = "a" * 40
    reservation = verification.reserve(
        tmp_path / "state",
        policy=default_policy(),
        commit=commit,
        marker_dir=tmp_path / "markers",
    )

    stored = json.loads((tmp_path / "state" / f"{reservation.identifier}.json").read_text())
    assert stored["schema"] == verification.RESERVATION_SCHEMA
    assert stored["reservation_id"] == reservation.identifier
    assert stored["block"] == {
        "id": "block-20210104-20261211",
        "start": "2021-01-04",
        "end": "2026-12-11",
    }
    assert stored["policy_hash"] == Policy().digest()
    assert stored["artifact"]["commit"] == commit
    assert stored["artifact"]["config"]["classifier"] == Policy().model.as_dict()
    assert stored["artifact"]["hash"] == verification.artifact_hash(
        commit, verification.artifact_config(Policy())
    )
    assert stored["benchmark"]["comparator"] == "no-regime forecast"
    assert stored["benchmark"]["minimum_windows"] == 20
    assert stored["gate"]["coverage_floor_origins"] == 252
    assert stored["gate"]["bootstrap"]["mean_block"] == 63
    assert stored["markets"] == list(Policy().markets)
    # A reservation is a promise, not a result: no score and no decision.
    assert not {"rfs", "decision", "pass", "fail", "score"} & set(stored)


def test_a_reservation_is_deterministic_and_so_is_a_retry(tmp_path):
    state = tmp_path / "state"
    markers = tmp_path / "markers"
    commit = "b" * 40
    first = verification.reserve(state, policy=default_policy(), commit=commit, marker_dir=markers)
    before = (state / f"{first.identifier}.json").read_bytes()
    second = verification.reserve(state, policy=default_policy(), commit=commit, marker_dir=markers)
    assert second.identifier == first.identifier
    assert (state / f"{first.identifier}.json").read_bytes() == before


def test_a_different_reservation_for_the_same_block_is_refused(tmp_path):
    state = tmp_path / "state"
    markers = tmp_path / "markers"
    verification.reserve(state, policy=default_policy(), commit="c" * 40, marker_dir=markers)
    with pytest.raises(verification.VerificationError) as error:
        verification.reserve(state, policy=default_policy(), commit="d" * 40, marker_dir=markers)
    assert "already claims" in str(error.value)
    assert len(list(state.glob("*.json"))) == 1, "the first reservation must stand"


def test_a_block_that_already_has_a_marker_cannot_be_reserved(tmp_path):
    markers = tmp_path / "verification"
    markers.mkdir()
    (markers / "block-20210104-20261211.json").write_text("{}")
    with pytest.raises(verification.VerificationError) as error:
        verification.reserve(
            tmp_path / "state", policy=default_policy(), commit="e" * 40, marker_dir=markers
        )
    assert "spent" in str(error.value)


def test_the_commit_must_be_a_full_sha(tmp_path):
    with pytest.raises(verification.VerificationError) as error:
        verification.reserve(tmp_path / "state", policy=default_policy(), commit="HEAD")
    assert "40-character" in str(error.value)


def test_a_block_before_the_sealed_range_is_refused(tmp_path):
    block = verification.Block.from_dates(date(2020, 1, 2), date(2020, 12, 31))
    with pytest.raises(verification.VerificationError):
        verification.reserve(
            tmp_path / "state", policy=default_policy(), commit="f" * 40, block=block
        )


# --- the gate, over synthetic scored markets --------------------------------


def test_a_forecast_that_beats_the_benchmark_passes_the_block_gate():
    metrics = verification.block_metrics(
        {"US_EQ": synthetic_score(), "UST10Y": synthetic_score(market="UST10Y", seed=9)},
        policy=default_policy(),
        block=pinned_block(),
        markets=("US_EQ", "UST10Y"),
    )

    assert metrics["decision"] == "PASS"
    assert metrics["reason_codes"] == []
    assert metrics["coverage"]["excluded"] == []
    primary = metrics["primary"]
    assert primary["rfs"] > 0.0
    assert primary["lower95_one_sided"] > 0.0
    assert primary["se_boot"] is not None
    assert primary["origins"] >= 252
    assert set(primary["per_market"]) == {"US_EQ", "UST10Y"}
    for entry in primary["per_market"].values():
        assert entry["scored"] >= 252
        assert entry["rfs"] > 0.0
        assert entry["headline"] == scoring.MODEL
        assert entry["per_year"]
    # A3 is inside this block and the synthetic labels carry it.
    a3 = {record["market"]: record for record in metrics["absolute"]["A3"]}
    assert a3["US_EQ"]["status"] == "PASS"
    assert a3["UST10Y"]["status"] == "PASS"


def test_a_forecast_that_loses_to_the_benchmark_fails_the_gate():
    metrics = verification.block_metrics(
        {"US_EQ": synthetic_score(forecast="inverse")},
        policy=default_policy(),
        block=pinned_block(),
        markets=("US_EQ",),
    )
    assert metrics["decision"] == "FAIL"
    assert "RFS_NON_POSITIVE" in metrics["reason_codes"]
    assert metrics["primary"]["rfs"] < 0.0


def test_an_a3_episode_that_the_labels_miss_fails_the_gate():
    metrics = verification.block_metrics(
        {"US_EQ": synthetic_score(label_inside="BULL")},
        policy=default_policy(),
        block=pinned_block(),
        markets=("US_EQ",),
    )
    assert metrics["decision"] == "FAIL"
    assert "A3_FAILED:US_EQ" in metrics["reason_codes"]


def test_an_a3_episode_outside_the_block_is_not_gated():
    # The 2022 episode is public, but this sub-block ends before it does, so it
    # is out of window for this block and cannot fail the check.
    block = verification.Block.from_dates(date(2021, 1, 4), date(2022, 3, 31))
    metrics = verification.block_metrics(
        {"US_EQ": synthetic_score(label_inside="BULL")},
        policy=default_policy(),
        block=block,
        markets=("US_EQ",),
    )
    records = metrics["absolute"]["A3"]
    assert records and all(record["status"] == "OUT_OF_WINDOW" for record in records)
    assert all(record["gate"] is False for record in records)
    assert metrics["decision"] == "PASS"
    assert metrics["primary"]["origins"] >= 252


def test_a_block_short_of_the_coverage_floor_is_invalid():
    block = verification.Block.from_dates(date(2026, 1, 2), date(2026, 12, 11))
    metrics = verification.block_metrics(
        {"US_EQ": synthetic_score()},
        policy=default_policy(),
        block=block,
        markets=("US_EQ",),
    )
    assert metrics["decision"] == "INVALID"
    assert "COVERAGE_FLOOR:US_EQ" in metrics["reason_codes"]
    assert metrics["coverage"]["scored"] == []


def test_a_market_that_could_not_be_scored_is_invalid_not_dropped():
    metrics = verification.block_metrics(
        {},
        policy=default_policy(),
        block=pinned_block(),
        markets=("US_EQ", "UST10Y"),
        unavailable={"US_EQ": "no US_EQ observations", "UST10Y": "no UST10Y observations"},
    )
    assert metrics["decision"] == "INVALID"
    assert "MARKET_UNAVAILABLE:US_EQ" in metrics["reason_codes"]
    assert "MARKET_UNAVAILABLE:UST10Y" in metrics["reason_codes"]
    assert metrics["primary"]["rfs"] is None


def test_the_block_metrics_are_deterministic():
    scores = {"US_EQ": synthetic_score()}
    first = verification.block_metrics(
        scores, policy=default_policy(), block=pinned_block(), markets=("US_EQ",)
    )
    second = verification.block_metrics(
        scores, policy=default_policy(), block=pinned_block(), markets=("US_EQ",)
    )
    assert json.dumps(first, sort_keys=True) == json.dumps(second, sort_keys=True)


# --- end to end on a synthetic store ----------------------------------------

FIXTURE_DAYS = next_business_days(date(2000, 1, 3), 700)
FIXTURE_CUTOFF = FIXTURE_DAYS[379]
FIXTURE_SEALED = FIXTURE_DAYS[380]
FIXTURE_BLOCK = verification.Block.from_dates(FIXTURE_SEALED, FIXTURE_DAYS[-1])
FIXTURE_SPEC = MarketSpec(
    market="US_EQ",
    series=Series.EQUITY,
    calendar_series=Series.EQUITY,
    metric=Metric.PRICE,
    window=21,
    annualisation=252.0,
    horizon=21,
    minimum_history_years=1,
)


def fixture_policy():
    return replace(
        Policy(),
        markets=("US_EQ",),
        model=ModelSettings(seeds=(1,), max_iter=4, band_paths=20),
        robustness_seeds=(3, 4),
        cutoff=FIXTURE_CUTOFF,
        sealed_start=FIXTURE_SEALED,
        verification_end=FIXTURE_DAYS[-1],
        evaluation_from=FIXTURE_DAYS[0],
        training_start=FIXTURE_DAYS[0],
        training_end=FIXTURE_DAYS[300],
        test_start=FIXTURE_DAYS[301],
        selection_end=FIXTURE_DAYS[300],
        holdout_start=FIXTURE_DAYS[301],
        bootstrap_paths=200,
        bootstrap_mean_block=3,
        thresholds=replace(Policy().thresholds, lookahead_pairs=0),
    )


def write_fixture(directory: Path):
    """A synthetic store whose last sessions fall inside the fake sealed block."""
    rng = np.random.default_rng(11)
    returns = 0.0004 + 0.011 * rng.standard_normal(len(FIXTURE_DAYS))
    prices = 100.0 * np.exp(np.cumsum(returns))
    rows = [
        Observation(Series.EQUITY, day, Decimal(str(round(float(price), 6))), "test", RETRIEVED)
        for day, price in zip(FIXTURE_DAYS, prices)
    ]
    rows += [
        Observation(Series.CASH, day, Decimal("2.10"), "fred:DTB3", RETRIEVED)
        for day in FIXTURE_DAYS
    ]
    directory.mkdir(parents=True, exist_ok=True)
    CsvStore(directory).replace(rows)


def reserve_only(tmp_path, *, commit="1" * 40):
    """Freeze the fake block and write the synthetic store, without scoring it."""
    policy = fixture_policy()
    write_fixture(tmp_path / "snapshot")
    reservation = verification.reserve(
        tmp_path / "state",
        policy=policy,
        commit=commit,
        block=FIXTURE_BLOCK,
        marker_dir=tmp_path / "verification",
    )
    return policy, reservation


def run_verification(tmp_path, policy, reservation_id, *, commit="1" * 40):
    return verification.verify(
        tmp_path / "state",
        reservation_id,
        policy=policy,
        data_dir=tmp_path / "snapshot",
        report_dir=tmp_path / "private",
        marker_dir=tmp_path / "verification",
        commit=commit,
        workers=1,
        specs={"US_EQ": FIXTURE_SPEC},
    )


def reserve_and_verify(tmp_path):
    policy, reservation = reserve_only(tmp_path)
    return reservation, run_verification(tmp_path, policy, reservation.identifier)


def test_verify_scores_the_sealed_block_and_writes_a_marker_without_a_result(tmp_path):
    reservation, outcome = reserve_and_verify(tmp_path)

    assert outcome.report_path.is_file()
    assert (tmp_path / "private" / verification.REPORT_MARKDOWN_NAME).is_file()
    document = json.loads(outcome.report_path.read_text())
    assert document["schema"] == verification.REPORT_SCHEMA
    assert document["reservation_id"] == reservation.identifier
    assert document["block"]["start"] == FIXTURE_SEALED.isoformat()
    assert document["decision"] in ("PASS", "FAIL")
    assert document["coverage"]["excluded"] == []
    assert document["primary"]["origins"] >= 252
    assert document["primary"]["rfs"] is not None
    assert document["primary"]["lower95_one_sided"] is not None

    marker = json.loads(outcome.marker_path.read_text())
    assert outcome.marker_path.name == f"{FIXTURE_BLOCK.identifier}.json"
    assert outcome.marker_path.parent == tmp_path / "verification"
    assert set(marker) == {
        "block_id",
        "block_start",
        "block_end",
        "reservation_id",
        "policy_hash",
        "artifact_hash",
        "completed_at",
        "report_sha256",
        "status",
    }
    assert marker["block_id"] == FIXTURE_BLOCK.identifier
    assert marker["block_start"] == FIXTURE_SEALED.isoformat()
    assert marker["block_end"] == FIXTURE_DAYS[-1].isoformat()
    assert marker["reservation_id"] == reservation.identifier
    assert marker["status"] == "complete"
    assert marker["report_sha256"] == hashlib.sha256(
        outcome.report_path.read_bytes()
    ).hexdigest()
    # The marker is a completion record, not a result: no score and no verdict.
    assert not {"rfs", "decision", "pass", "fail", "score", "lower95"} & set(marker)


def test_the_check_prints_only_the_report_the_marker_and_the_bounds(tmp_path, capsys):
    policy = fixture_policy()
    state = tmp_path / "state"
    markers = tmp_path / "verification"
    snapshot = tmp_path / "snapshot"
    write_fixture(snapshot)
    reservation = verification.reserve(
        state, policy=policy, commit="2" * 40, block=FIXTURE_BLOCK, marker_dir=markers
    )
    code = cli.main(
        [
            "verify",
            "--reservation", reservation.identifier,
            "--state-dir", str(state),
            "--data-dir", str(snapshot),
            "--report-dir", str(tmp_path / "private"),
            "--marker-dir", str(markers),
            "--commit", "2" * 40,
        ],
        policy=policy,
        specs={"US_EQ": FIXTURE_SPEC},
    )
    captured = capsys.readouterr()
    assert code == 0
    assert captured.err == ""

    report = json.loads((tmp_path / "private" / verification.REPORT_NAME).read_text())
    expected = (
        f"report: {tmp_path / 'private' / verification.REPORT_NAME}\n"
        f"marker: {markers / (FIXTURE_BLOCK.identifier + '.json')}\n"
        f"block: {FIXTURE_SEALED} to {FIXTURE_DAYS[-1]}\n"
    )
    assert captured.out == expected
    # Nothing else in the report reaches the stream: no verdict, no score.
    assert report["decision"] not in captured.out
    for entry in report["primary"]["per_market"].values():
        if entry["rfs"] is not None:
            assert f"{entry['rfs']:.10g}" not in captured.out
    for record in report["absolute"]["A3"]:
        if record["share"] is not None:
            assert f"{record['share']:.10g}" not in captured.out
    # The only in-block dates printed are the block's two bounds.
    for day in business_days(FIXTURE_SEALED, FIXTURE_DAYS[-1]):
        if day not in (FIXTURE_SEALED, FIXTURE_DAYS[-1]):
            assert day.isoformat() not in captured.out


def test_a_same_reservation_retry_reproduces_the_report_byte_for_byte(tmp_path):
    policy, reservation = reserve_only(tmp_path)
    first = run_verification(tmp_path, policy, reservation.identifier)
    report_bytes = first.report_path.read_bytes()
    first_marker = json.loads(first.marker_path.read_bytes())
    first.marker_path.unlink()

    second = run_verification(tmp_path, policy, reservation.identifier)
    assert second.report_path.read_bytes() == report_bytes
    retry_marker = json.loads(second.marker_path.read_text())
    # Only the completion timestamp may differ; everything else reproduces.
    assert retry_marker.pop("completed_at")
    assert first_marker.pop("completed_at")
    assert retry_marker == first_marker


def test_a_spent_block_refuses_a_second_run(tmp_path):
    reservation, outcome = reserve_and_verify(tmp_path)
    with pytest.raises(verification.VerificationError) as error:
        verification.verify(
            tmp_path / "state",
            reservation.identifier,
            policy=fixture_policy(),
            data_dir=tmp_path / "snapshot",
            report_dir=tmp_path / "second",
            marker_dir=tmp_path / "verification",
            specs={"US_EQ": FIXTURE_SPEC},
        )
    assert "spent" in str(error.value)
    assert outcome.marker_path.exists()
    assert not (tmp_path / "second").exists(), "a spent block may not even open the store"


def test_a_report_directory_inside_a_git_tree_is_refused(tmp_path):
    policy, reservation = reserve_only(tmp_path)
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    with pytest.raises(verification.VerificationError) as error:
        verification.verify(
            tmp_path / "state",
            reservation.identifier,
            policy=policy,
            data_dir=tmp_path / "snapshot",
            report_dir=repo / "nested" / "private",
            marker_dir=tmp_path / "verification",
            specs={"US_EQ": FIXTURE_SPEC},
        )
    assert "git working tree" in str(error.value)
    assert not (repo / "nested").exists(), "nothing may be written inside the tree"


def test_the_cli_refuses_a_git_tree_report_directory_before_reading(tmp_path, capsys):
    policy = fixture_policy()
    state = tmp_path / "state"
    reservation = verification.reserve(
        state, policy=policy, commit="3" * 40, block=FIXTURE_BLOCK, marker_dir=tmp_path / "markers"
    )
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    code = cli.main(
        [
            "verify",
            "--reservation", reservation.identifier,
            "--state-dir", str(state),
            "--data-dir", str(tmp_path / "missing-store"),
            "--report-dir", str(repo / "private"),
            "--marker-dir", str(tmp_path / "markers"),
        ],
        policy=policy,
        specs={"US_EQ": FIXTURE_SPEC},
    )
    assert code == 2
    assert "git working tree" in capsys.readouterr().err


def test_a_missing_reservation_is_refused(tmp_path, capsys):
    policy = fixture_policy()
    code = cli.main(
        [
            "verify",
            "--reservation", "res-0000000000000000",
            "--state-dir", str(tmp_path / "state"),
            "--data-dir", str(tmp_path / "store"),
            "--report-dir", str(tmp_path / "private"),
        ],
        policy=policy,
    )
    assert code == 2
    assert "no reservation" in capsys.readouterr().err


def test_a_tampered_policy_hash_is_refused(tmp_path):
    policy, reservation = reserve_only(tmp_path)
    path = tmp_path / "state" / f"{reservation.identifier}.json"
    document = json.loads(path.read_text())
    document["policy_hash"] = "0" * 64
    path.write_text(json.dumps(document))
    with pytest.raises(verification.VerificationError) as error:
        run_verification(tmp_path, policy, reservation.identifier)
    assert "policy digest" in str(error.value)


def test_a_tampered_artifact_hash_is_refused(tmp_path):
    policy, reservation = reserve_only(tmp_path)
    path = tmp_path / "state" / f"{reservation.identifier}.json"
    document = json.loads(path.read_text())
    document["artifact"]["hash"] = "0" * 64
    path.write_text(json.dumps(document))
    with pytest.raises(verification.VerificationError) as error:
        run_verification(tmp_path, policy, reservation.identifier)
    assert "artifact hash" in str(error.value)


def test_a_different_checkout_commit_is_refused_before_reading(tmp_path):
    policy, reservation = reserve_only(tmp_path)
    with pytest.raises(verification.VerificationError) as error:
        run_verification(tmp_path, policy, reservation.identifier, commit="9" * 40)
    assert "pins" in str(error.value)


def test_a_run_that_cannot_complete_writes_no_marker_and_keeps_the_detail_private(tmp_path, capsys):
    policy, reservation = reserve_only(tmp_path)
    code = cli.main(
        [
            "verify",
            "--reservation", reservation.identifier,
            "--state-dir", str(tmp_path / "state"),
            "--data-dir", str(tmp_path / "no-such-store"),
            "--report-dir", str(tmp_path / "private"),
            "--marker-dir", str(tmp_path / "verification"),
        ],
        policy=policy,
        specs={"US_EQ": FIXTURE_SPEC},
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == "", "a failed run prints no report path and no metric"
    assert "did not complete" in captured.err
    assert not (tmp_path / "verification" / f"{FIXTURE_BLOCK.identifier}.json").exists(), (
        "a block that could not be scored must stay available for a retry"
    )
    assert (tmp_path / "private" / verification.FAILURE_NAME).is_file()


def test_the_research_harness_still_refuses_a_store_holding_sealed_rows(tmp_path, capsys):
    snapshot = tmp_path / "snapshot"
    write_fixture(snapshot)
    with pytest.raises(DataError) as error:
        harness_data.load_snapshot(snapshot, cutoff=FIXTURE_CUTOFF)
    assert "sealed verification block" in str(error.value)

    code = cli.main(
        [
            "run",
            "--data-dir", str(snapshot),
            "--out-dir", str(tmp_path / "reports"),
            "--lookahead-pairs", "0",
            "--workers", "1",
        ],
        policy=fixture_policy(),
        specs={"US_EQ": FIXTURE_SPEC},
    )
    assert code == 1
    assert "sealed verification block" in capsys.readouterr().err
    assert not (tmp_path / "reports" / "scorecard.json").exists()


def test_a_hand_placed_second_reservation_for_the_block_is_refused(tmp_path):
    policy, reservation = reserve_only(tmp_path)
    path = tmp_path / "state" / f"{reservation.identifier}.json"
    document = json.loads(path.read_text())
    document["reservation_id"] = "res-0000000000000000"
    (tmp_path / "state" / "res-0000000000000000.json").write_text(json.dumps(document))
    with pytest.raises(verification.VerificationError) as error:
        run_verification(tmp_path, policy, reservation.identifier)
    assert "a block is reserved once" in str(error.value)


def test_the_default_marker_directory_is_the_committed_verification_folder():
    assert verification.DEFAULT_MARKER_DIR == Path("verification")


def test_the_cli_reserve_defaults_to_the_policy_block(tmp_path, capsys):
    # An explicit marker directory: the repository's own verification/ folder
    # holds the committed marker, and reserve must not depend on that.
    code = cli.main(
        [
            "reserve",
            "--state-dir", str(tmp_path / "state"),
            "--commit", "4" * 40,
            "--marker-dir", str(tmp_path / "markers"),
        ],
    )
    assert code == 0
    output = capsys.readouterr().out
    assert "block: 2021-01-04 to 2026-12-11" in output
    assert "reservation:" in output
    (path,) = list((tmp_path / "state").glob("*.json"))
    reservation = verification.Reservation.load(path)
    assert reservation.block.identifier == "block-20210104-20261211"
    assert reservation.policy_hash == Policy().digest()
