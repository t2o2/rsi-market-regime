"""Unit tests for the per-market scorer, including the synthetic-oracle check.

The oracle panel is generated from a two-regime process whose true conditional
mean and volatility are known, and the classifier's estimates are set to those
true values. A forecaster that knows the truth must beat the expanding-mean
benchmark, so this checks the scoring path end to end without touching real data
(eval loop test T3).
"""

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from market_regime.harness import samples, scorecard, scoring
from market_regime.harness.labels import MarketLabels
from market_regime.harness.policy import Policy
from market_regime.regime import Record
from market_regime.sources import DataError

HORIZON = 21
LAG = 1  # scope spec v0.6 §4: the target starts at the origin's next close


def business_days(start, count):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


def oracle_panel(count=4180, seed=3, switch=0.02, corrupt_after=None):
    """A two-regime return path with a classifier that knows the true parameters."""
    rng = np.random.default_rng(seed)
    days = business_days(date(2005, 1, 3), count)
    state, states = 0, []
    for _ in range(count):
        if rng.random() < switch:
            state = 1 - state
        states.append(state)
    means = np.array([0.0008, -0.0025])
    deviations = np.array([0.008, 0.030])
    states = np.array(states)
    returns = means[states] + deviations[states] * rng.standard_normal(count)

    forward = samples.forward_returns(returns, HORIZON, lag=LAG)
    labels = np.where(states == 0, "BULL", "TURBULENT")

    # The classifier's own historical-by-regime estimator: matured windows only.
    totals = {"BULL": 0.0, "TURBULENT": 0.0}
    counts = {"BULL": 0, "TURBULENT": 0}
    historical = []
    for index in range(count):
        source = index - HORIZON - LAG
        if source >= 0 and np.isfinite(forward[source]):
            totals[labels[source]] += float(forward[source])
            counts[labels[source]] += 1
        label = labels[index]
        historical.append(totals[label] / counts[label] if counts[label] else None)

    burst = 1.2815515655446004 * deviations[states] * np.sqrt(HORIZON)
    model = means[states] * HORIZON
    if corrupt_after is not None:
        model = np.where(
            np.array([day >= corrupt_after for day in days]), model + 0.5, model
        )

    records = [
        Record(
            as_of_date=days[index],
            market="US_EQ",
            label=labels[index],
            confidence=0.9,
            ambiguous=False,
            p_bull=0.9 if states[index] == 0 else 0.05,
            p_bear=0.05,
            p_turbulent=0.05 if states[index] == 0 else 0.9,
            days_in_regime=1,
            previous_label=None,
            exp_ret_1m=float(model[index]),
            ret_1m_p10=float(model[index] - burst[index]),
            ret_1m_p90=float(model[index] + burst[index]),
            hist_ret_1m_label=historical[index],
            hist_n_label=counts[labels[index]],
            horizon_days=HORIZON,
            close=None,
            model_version="test",
            fit_date=days[index].replace(day=1),
        )
        for index in range(count)
    ]
    return MarketLabels(
        market="US_EQ",
        seed_set="primary",
        records=records,
        returns=returns,
        status="SCORED",
    ), days, forward


def oracle_policy(**overrides):
    base = dict(
        markets=("US_EQ",),
        evaluation_from=date(2005, 1, 3),
        training_start=date(2005, 1, 3),
        training_end=date(2014, 12, 31),
        selection_end=date(2014, 12, 31),
        test_start=date(2015, 1, 2),
        holdout_start=date(2015, 1, 2),
        cutoff=date(2020, 12, 31),
        sealed_start=date(2021, 1, 4),
    )
    base.update(overrides)
    return replace(Policy(), **base)


def test_the_target_runs_from_the_next_close_through_the_horizon():
    labels, _, _ = oracle_panel(count=400)
    policy = oracle_policy()
    score = scoring.score_market(labels, policy)
    expected = samples.forward_returns(labels.returns, HORIZON, lag=policy.target_lag)
    assert policy.target_lag == 1
    assert np.allclose(score.y, expected, equal_nan=True)
    assert np.isnan(score.y[-(HORIZON + policy.target_lag) :]).all()


def test_the_spread_is_the_published_band_over_2_5631():
    labels, _, _ = oracle_panel(count=400)
    score = scoring.score_market(labels, oracle_policy())
    expected = (score.p90 - score.p10) / 2.5631031310892008
    assert np.allclose(score.spread, expected)


def test_the_benchmark_uses_only_matured_windows():
    labels, days, forward = oracle_panel(count=400)
    policy = oracle_policy(thresholds=replace(Policy().thresholds, minimum_benchmark_windows=20))
    score = scoring.score_market(labels, policy)
    index = days.index(date(2006, 6, 1))
    matured = forward[: index - HORIZON - LAG + 1]
    assert score.benchmark_mu[index] == pytest.approx(matured.mean())
    assert score.benchmark_sigma[index] == pytest.approx(matured.std(ddof=1))
    assert np.isnan(score.benchmark_mu[:20]).all()
    assert score.lag == LAG


def test_a_forecaster_that_knows_the_truth_beats_the_benchmark():
    labels, _, _ = oracle_panel()
    score = scoring.score_market(labels, oracle_policy())
    mask = scoring.monthly_mask(score)
    assert mask.sum() > 50
    assert score.headline == scoring.MODEL
    model_rfs = score.rfs(mask, scoring.MODEL)
    historical_rfs = score.rfs(mask, scoring.HISTORICAL)
    assert model_rfs > 0.0
    assert model_rfs > historical_rfs
    assert np.nanmean(score.crps(scoring.MODEL)) < np.nanmean(score.benchmark_crps())


def test_headline_selection_ignores_outcomes_in_the_judgment_window():
    # The estimator is destroyed from the first test session onward. Selection
    # must not see it: the headline stays on the training-segment winner, and
    # the judgment-window diagnostic is the only place the damage shows.
    labels, _, _ = oracle_panel(corrupt_after=date(2015, 1, 2))
    score = scoring.score_market(labels, oracle_policy())
    assert score.headline == scoring.MODEL
    assert score.selection["alternative_would_differ"] is True
    assert score.selection["segment_end"] == "2014-12-31"
    assert score.selection["test_rfs"][scoring.HISTORICAL] > score.selection["test_rfs"][scoring.MODEL]


def test_selection_records_the_rule_and_both_rfs_values():
    labels, _, _ = oracle_panel()
    score = scoring.score_market(labels, oracle_policy())
    detail = score.selection
    assert detail["rule"] == "pre_2015"
    assert set(detail["rfs"]) == {scoring.MODEL, scoring.HISTORICAL}
    assert detail["rfs"][scoring.MODEL] > detail["rfs"][scoring.HISTORICAL]
    assert set(detail["test_rfs"]) == {scoring.MODEL, scoring.HISTORICAL}
    assert detail["chosen"] == detail["chosen"]
    assert detail["origins"] > 0


def test_an_estimator_with_no_history_is_excluded_rather_than_defaulted():
    labels, _, _ = oracle_panel(count=600)
    score = scoring.score_market(labels, oracle_policy())
    eligible_history = score.eligible(scoring.HISTORICAL)
    first_history = int(np.argmax(np.isfinite(score.m_hist)))
    assert not eligible_history[:HORIZON].any()
    assert score.eligible(scoring.MODEL)[first_history]
    assert np.isnan(score.crps(scoring.HISTORICAL)[0])


def test_scoring_refuses_a_run_whose_returns_do_not_match_its_records():
    labels, _, _ = oracle_panel(count=200)
    labels.returns = labels.returns[:-3]
    with pytest.raises(DataError):
        scoring.score_market(labels, oracle_policy())


def test_scoring_refuses_a_horizon_that_contradicts_the_policy():
    labels, _, _ = oracle_panel(count=200)
    labels.records = [replace(record, horizon_days=10) for record in labels.records]
    with pytest.raises(DataError):
        scoring.score_market(labels, oracle_policy())


def test_daily_artifact_is_complete_and_deterministic():
    labels, _, _ = oracle_panel(count=400)
    first = scoring.daily_rows(scoring.score_market(labels, oracle_policy()))
    second = scoring.daily_rows(scoring.score_market(labels, oracle_policy()))
    assert len(first) == len(labels.records)
    assert set(scoring.DAILY_COLUMNS) == set(first[0])
    assert scoring.daily_hash(first) == scoring.daily_hash(second)
    last = first[-1]
    assert last["y_1m"] == "" and last["crps_headline"] == ""
    scored = [row for row in first if row["scored"] == "true"]
    assert 0 < len(scored) < len(first)


def test_monthly_mask_is_non_overlapping_and_matured():
    labels, days, _ = oracle_panel(count=900)
    score = scoring.score_market(labels, oracle_policy())
    mask = scoring.monthly_mask(score)
    chosen = [day for day, keep in zip(score.dates, mask) if keep]
    assert chosen == sorted(chosen)
    months = {(day.year, day.month) for day in chosen}
    assert len(months) == len(chosen)
    assert score.dates[-1] not in chosen


def test_the_test_segment_begins_on_the_first_2015_session():
    # Eval loop §2.1: test is 2015-01-02 through the cutoff, so no scored origin
    # may sit inside 2006-2014, the years the estimator was chosen on.
    labels, _, _ = oracle_panel(count=4200)
    policy = Policy()
    score = scoring.score_market(labels, policy)
    mask = scorecard.segment_mask(score, policy, "test")
    chosen = [day for day, keep in zip(score.dates, mask) if keep]
    assert chosen
    assert min(chosen) >= date(2015, 1, 2)
    assert max(chosen) <= policy.cutoff
    selection = scorecard.segment_mask(score, policy, "selection")
    assert max(day for day, keep in zip(score.dates, selection) if keep) <= date(2014, 12, 31)
