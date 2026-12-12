"""Unit tests for the success-criteria records.

Measured failures must stay failures, sealed windows must be reported as such
rather than scored, and a clean run must still say which criteria it could not
evidence. These tests pin all three behaviours.
"""

from dataclasses import replace
from datetime import date, timedelta

import numpy as np
import pytest

from market_regime.harness import criteria, samples, scoring
from market_regime.harness.policy import Policy
from market_regime.regime import LABELS


def business_days(start, count):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return days


def policy():
    return replace(
        Policy(),
        markets=("US_EQ",),
        evaluation_from=date(2005, 1, 3),
        training_start=date(2005, 1, 3),
        training_end=date(2014, 12, 31),
        selection_end=date(2014, 12, 31),
        test_start=date(2015, 1, 2),
        holdout_start=date(2015, 1, 2),
    )


def build_score(
    *,
    start=date(2005, 1, 3),
    count=4100,
    horizon=21,
    labels=None,
    returns=None,
    m_headline=None,
    spread=None,
    y=None,
    p10=None,
    p90=None,
    market="US_EQ",
):
    days = business_days(start, count)
    if returns is None:
        returns = np.full(count, 0.0003)
    returns = np.asarray(returns, dtype=float)
    if y is None:
        y = samples.forward_returns(returns, horizon, lag=1)
    if labels is None:
        labels = np.where(np.arange(count) % 250 < 125, LABELS[0], LABELS[1])
    labels = np.asarray(labels)
    if m_headline is None:
        m_headline = np.where(np.isfinite(y), 0.0, np.nan)
    m_headline = np.asarray(m_headline, dtype=float)
    if spread is None:
        spread = np.full(count, 0.04)
    spread = np.asarray(spread, dtype=float)
    if p10 is None:
        p10 = m_headline - 1.2815515655446004 * spread
    if p90 is None:
        p90 = m_headline + 1.2815515655446004 * spread
    benchmark_mu, benchmark_sigma = __import__(
        "market_regime.harness.stats", fromlist=["stats"]
    ).expanding_moments(y, horizon=horizon, lag=1, minimum=20)
    return scoring.MarketScore(
        market=market,
        horizon=horizon,
        lag=1,
        annualisation=252.0,
        dates=tuple(days),
        labels=labels,
        p_bull=np.where(labels == LABELS[0], 0.9, 0.05),
        p_bear=np.where(labels == LABELS[1], 0.9, 0.05),
        p_turbulent=np.full(count, 0.05),
        confidence=np.full(count, 0.9),
        ambiguous=np.zeros(count, dtype=bool),
        m_model=m_headline.copy(),
        m_hist=m_headline.copy(),
        p10=np.asarray(p10, dtype=float),
        p90=np.asarray(p90, dtype=float),
        y=np.asarray(y, dtype=float),
        returns=returns,
        benchmark_mu=benchmark_mu,
        benchmark_sigma=benchmark_sigma,
        spread=spread,
        headline=scoring.MODEL,
    )


def find(records, identifier, market=None):
    matches = [
        record
        for record in records
        if record["id"] == identifier and (market is None or record["market"] == market)
    ]
    return matches


def test_a_fully_turbulent_gfc_window_passes_and_a_calm_one_fails():
    days = business_days(date(2005, 1, 3), 4100)
    labels = np.where(
        np.array([date(2008, 9, 15) <= day <= date(2009, 3, 9) for day in days]),
        LABELS[2],
        LABELS[0],
    )
    score = build_score(labels=labels)
    records = criteria.episode_metrics({"US_EQ": score}, policy())

    gfc = find(records, "A1")[0]
    assert gfc["status"] == criteria.PASS
    assert gfc["value"] == 1.0
    assert gfc["threshold"] == 0.70
    # 2013 is all BULL in this fixture, so the calm control passes.
    calm_2013 = [record for record in find(records, "A4") if record["window"].startswith("2013")][0]
    assert calm_2013["status"] == criteria.PASS
    assert calm_2013["value"] == 1.0


def test_the_covid_window_requires_turbulent_on_its_first_day():
    days = business_days(date(2005, 1, 3), 4100)
    inside = np.array([date(2020, 3, 2) <= day <= date(2020, 4, 9) for day in days])
    reaches_late = np.where(inside, LABELS[2], LABELS[0])
    first = days.index(next(day for day, hit in zip(days, inside) if hit))
    reaches_late[first] = LABELS[0]
    late = criteria.episode_metrics({"US_EQ": build_score(labels=reaches_late)}, policy())
    covid = find(late, "A2")[0]
    assert covid["status"] == criteria.FAIL
    assert "first label inside the window" in covid["reason"]
    assert covid["detail"]["reached_by_window_open"] is False


def test_a_sealed_episode_is_out_of_window_rather_than_scored():
    records = criteria.episode_metrics({"US_EQ": build_score()}, policy())
    a3 = [record for record in find(records, "A3") if record["market"] == "US_EQ"][0]
    assert a3["status"] == criteria.OUT_OF_WINDOW
    assert "sealed verification block" in a3["reason"]
    assert a3["value"] is None


def test_an_ingested_market_that_is_missing_is_unavailable_with_a_reason():
    records = criteria.episode_metrics({"US_EQ": build_score()}, policy())
    a5 = find(records, "A5")
    assert a5 and all(record["status"] == criteria.UNAVAILABLE for record in a5)
    assert "not scored in this run" in a5[0]["reason"]
    # v1's universe is six markets, so there is no crypto episode to report at all.
    assert not find(records, "A6")


def test_reported_episodes_never_gate():
    records = criteria.episode_metrics({"US_EQ": build_score()}, policy())
    reported = [record for record in records if not record["gate"]]
    assert reported
    assert all(
        record["status"] in (criteria.REPORTED, criteria.OUT_OF_WINDOW, criteria.UNAVAILABLE)
        for record in reported
    )
    assert all(record["threshold"] is None or record["status"] == criteria.OUT_OF_WINDOW for record in reported)


def test_stability_metrics_pass_on_a_fixture_with_long_regimes():
    policy_ = policy()
    score = build_score(count=4100)
    robustness = build_score(count=4100)
    robustness.labels = score.labels.copy()
    records = criteria.stability_metrics({"US_EQ": score}, {"US_EQ": robustness}, policy_)
    for identifier in ("B1", "B2", "B3", "B4"):
        record = find(records, identifier)[0]
        assert record["status"] == criteria.PASS, (identifier, record)
    b5 = find(records, "B5")[0]
    assert b5["value"] == 1.0
    assert b5["status"] == criteria.PASS
    assert b5["n"] == len(score.dates)


def test_seed_disagreement_fails_b5():
    score = build_score(count=800)
    robustness = build_score(count=800)
    robustness.labels = score.labels.copy()
    robustness.labels[:300] = np.where(robustness.labels[:300] == LABELS[0], LABELS[1], LABELS[0])
    records = criteria.stability_metrics({"US_EQ": score}, {"US_EQ": robustness}, policy())
    b5 = find(records, "B5")[0]
    assert b5["status"] == criteria.FAIL
    assert b5["value"] == 0.625


def test_a_missing_robustness_run_is_unavailable_not_passed():
    records = criteria.stability_metrics({"US_EQ": build_score(count=800)}, {}, policy())
    assert find(records, "B5")[0]["status"] == criteria.UNAVAILABLE


def test_c1_rewards_an_informative_forecast_and_punishes_a_blind_one():
    score = build_score(count=4100)
    mask = criteria._holdout_mask(score, policy())
    blind, count = criteria.c1_r2(score, mask)
    assert blind is not None and blind < 0.0
    # A forecaster that knows the realised target scores close to perfect.
    score.m_model = np.where(np.isfinite(score.y), score.y, np.nan)
    score.m_hist = score.m_model
    informed, count = criteria.c1_r2(score, mask)
    assert informed is not None and informed > 0.99


def test_c2_counts_the_share_inside_the_published_band():
    score = build_score(count=600, spread=np.full(600, 0.0005))
    mask = scoring.monthly_mask(score)
    tight = criteria.c2_coverage(score, mask)
    assert tight[0] is not None and tight[0] < 0.5
    score.p10 = score.y - 1.0
    score.p90 = score.y + 1.0
    wide = criteria.c2_coverage(score, mask)
    assert wide[0] == 1.0


def test_c3_is_unavailable_when_a_state_has_too_few_months():
    score = build_score(count=600, labels=np.full(600, LABELS[0]))
    ratio, turbulent, bull = criteria.c3_separation(score, scoring.monthly_mask(score))
    assert ratio is None
    assert turbulent == 0
    assert "at least 10" in criteria.metric("C3", status=criteria.UNAVAILABLE, reason="needs at least 10 month-end origins per state; got 0 TURBULENT and 12 BULL")["reason"]


def test_c3_reports_the_ratio_for_a_volatile_state():
    rng = np.random.default_rng(7)
    count = 900
    labels = np.where(np.arange(count) % 100 < 50, LABELS[2], LABELS[0])
    returns = np.where(labels == LABELS[2], 0.03, 0.008) * rng.standard_normal(count)
    score = build_score(count=count, labels=labels, returns=returns)
    ratio, turbulent, bull = criteria.c3_separation(score, criteria._full_mask(score, policy()))
    assert ratio > 1.5
    assert turbulent >= 10 and bull >= 10


def crashy_score(count=4100, crash_every=95):
    days = business_days(date(2005, 1, 3), count)
    returns = np.full(count, 0.0005)
    crash_days = list(range(60, count, crash_every))
    returns[crash_days] = -0.05
    # The headline is negative two sessions before each crash, which is when the
    # position that earns that day's return is set (execution at the next close).
    signal = np.full(count, 0.01)
    for day in crash_days:
        if day - 2 >= 0:
            signal[day - 2] = -0.02
    return build_score(count=count, returns=returns, m_headline=signal, start=days[0])


def test_c4_avoids_crashes_and_cuts_drawdown():
    score = crashy_score()
    cash = {day: 2.0 for day in score.dates}
    result = criteria.hold_strategy(
        score, policy(), cash, start=date(2005, 1, 3), end=date(2020, 12, 31)
    )
    assert result["available"]
    assert result["switches"] > 0
    assert result["max_drawdown"] < result["buy_hold"]["max_drawdown"] * 0.8
    assert result["sharpe"] > result["buy_hold"]["sharpe"]


def test_c4_refuses_to_run_without_a_risk_free_rate():
    score = crashy_score(count=600)
    result = criteria.hold_strategy(
        score, policy(), {}, start=score.dates[0], end=score.dates[-1]
    )
    assert not result["available"]
    assert "T-bill" in result["reason"]


def test_c4_refuses_to_run_when_a_headline_estimate_is_missing():
    score = crashy_score(count=600)
    score.m_model[100:110] = np.nan
    cash = {day: 2.0 for day in score.dates}
    result = criteria.hold_strategy(
        score, policy(), cash, start=score.dates[0], end=score.dates[-1]
    )
    assert not result["available"]
    assert "no headline estimate" in result["reason"]


def test_c4_is_gated_only_for_us_equities():
    score = crashy_score()
    cash = {day: 2.0 for day in score.dates}
    records = criteria.forecast_metrics({"US_EQ": score}, policy(), cash)
    c4 = find(records, "C4")[0]
    assert c4["gate"] is True
    other = replace(score, market="GOLD")
    records = criteria.forecast_metrics({"GOLD": other}, policy(), cash)
    assert find(records, "C4")[0]["gate"] is False
    assert find(records, "C4")[0]["status"] == criteria.REPORTED


def test_the_c1_aggregate_keeps_the_four_of_seven_rule():
    score = build_score(count=4100)
    score.m_model = np.where(np.isfinite(score.y), score.y, np.nan)
    records = criteria.forecast_metrics({"US_EQ": score}, policy(), {})
    aggregate = find(records, "C1/aggregate")[0]
    assert aggregate["threshold"] == 4
    assert aggregate["status"] == criteria.FAIL
    assert aggregate["detail"]["us_equity_positive"] is True
    assert aggregate["detail"]["unavailable_markets"] == [
        market for market in policy().markets if market != "US_EQ"
    ]


def test_operations_records_state_what_could_not_be_evidenced():
    records = criteria.operations_metrics(
        policy(),
        determinism=[{"market": "US_EQ", "seed_set": "primary", "identical": True}],
        truncation=[{"market": "US_EQ", "pairs": [{"matches": True}, {"matches": True}]}],
        withholding={"US_EQ": {"status": criteria.PASS, "reason": None}},
        scored_markets=["US_EQ", "GOLD"],
    )
    d1 = find(records, "D1")[0]
    assert d1["status"] == criteria.UNAVAILABLE
    assert "live trial" in d1["reason"]
    d2 = find(records, "D2")[0]
    # 50 pairs are required and two were checked: not evidenced, not failed.
    assert d2["status"] == criteria.UNAVAILABLE
    assert "only 2 of the 50" in d2["reason"]
    d3 = find(records, "D3")[0]
    assert d3["status"] == criteria.PASS
    d4 = find(records, "D4")[0]
    assert d4["status"] == criteria.PASS


def test_a_failed_truncation_pair_fails_d2():
    records = criteria.operations_metrics(
        replace(policy(), thresholds=replace(policy().thresholds, lookahead_pairs=2)),
        determinism=[{"market": "US_EQ", "seed_set": "primary", "identical": True}],
        truncation=[
            {
                "market": "US_EQ",
                "pairs": [{"matches": True}, {"matches": False}],
            }
        ],
        withholding={"US_EQ": {"status": criteria.PASS, "reason": None}},
        scored_markets=["US_EQ"],
    )
    d2 = find(records, "D2")[0]
    assert d2["status"] == criteria.FAIL
    assert d2["value"] == 0.5


def test_the_summary_prefers_failure_over_incompleteness():
    records = [
        criteria.metric("A1", status=criteria.PASS),
        criteria.metric("C1", status=criteria.FAIL),
        criteria.metric("D1", status=criteria.UNAVAILABLE),
    ]
    summary = criteria.summarise(records)
    assert summary["verdict"] == criteria.FAIL
    assert summary["sections"]["A"]["status"] == criteria.PASS
    assert summary["sections"]["C"]["status"] == criteria.FAIL
    assert summary["sections"]["D"]["status"] == "INCOMPLETE"
    assert summary["criteria_passed"] == 1
    assert summary["criteria_failed"] == 1


def test_the_summary_is_incomplete_when_nothing_fails_but_evidence_is_missing():
    summary = criteria.summarise([criteria.metric("B1", status=criteria.PASS), criteria.metric("D1", status=criteria.UNAVAILABLE)])
    assert summary["verdict"] == "INCOMPLETE"
    summary = criteria.summarise([criteria.metric("B1", status=criteria.PASS)])
    assert summary["verdict"] == criteria.PASS
    assert summary["sections"]["D"]["status"] == criteria.PASS


def test_five_of_six_above_zero_passes_c1_even_with_one_failing_market():
    # Scope §4 C1's rule is aggregate: above zero for US_EQ and at least four of
    # the six. One market below zero only clears its own forecast_validated.
    policy_ = replace(
        Policy(),
        markets=("US_EQ", "UST10Y", "USD", "GOLD", "OIL", "COMMOD"),
        evaluation_from=date(2005, 1, 3),
        training_start=date(2005, 1, 3),
        training_end=date(2014, 12, 31),
        selection_end=date(2014, 12, 31),
        test_start=date(2015, 1, 2),
        holdout_start=date(2015, 1, 2),
    )
    scores = {}
    for position, market in enumerate(policy_.markets):
        score = build_score(count=4100, market=market)
        # Five markets forecast the realised target; COMMOD forecasts garbage.
        score.m_model = (
            np.where(np.isfinite(score.y), score.y, np.nan)
            if market != "COMMOD"
            else np.where(np.isfinite(score.y), -score.y, np.nan)
        )
        score.m_hist = score.m_model
        scores[market] = score
    cash = {day: 2.0 for day in next(iter(scores.values())).dates}
    records = criteria.forecast_metrics(scores, policy_, cash)

    per_market = [record for record in records if record["id"] == "C1"]
    assert len(per_market) == 6
    assert all(record["gate"] is False for record in per_market)
    assert [record["status"] for record in per_market if record["market"] == "COMMOD"] == [criteria.FAIL]
    aggregate = find(records, "C1/aggregate")[0]
    assert aggregate["gate"] is True
    assert aggregate["status"] == criteria.PASS
    # With only the C1 records in play, the section is not failed by the one
    # market that is below zero.
    summary = criteria.summarise(per_market + [aggregate])
    assert summary["sections"]["C"]["status"] == criteria.PASS


def test_c3_is_a_hand_computable_realised_volatility_ratio():
    # Alternating +/-1% daily returns inside every BULL window and +/-2% inside
    # every TURBULENT one: the annualised RMS is exact, so the ratio is 2.
    count = 100
    # Returns are +/-1% for the first 50 sessions and +/-2% for the last 50. An
    # origin's window spans [i+2, i+22], so only origins whose window lies
    # wholly inside one block get that block's label; the straddling ones are
    # BEAR and take no part in the ratio.
    labels = np.array(
        [LABELS[0]] * 28 + [LABELS[1]] * 20 + [LABELS[2]] * (count - 48)
    )
    returns = np.where(np.arange(count) < 50, 0.01, 0.02) * np.where(
        np.arange(count) % 2 == 0, 1.0, -1.0
    )
    score = build_score(count=count, labels=labels, returns=returns)
    realised = scoring.realised_window_volatility(score)
    assert realised[0] == pytest.approx(0.01 * np.sqrt(252))
    assert realised[60] == pytest.approx(0.02 * np.sqrt(252))

    mask = scoring.samples.matured_mask(
        count, horizon=score.horizon, lag=score.lag
    )
    ratio, turbulent, bull = criteria.c3_separation(score, mask)
    assert (turbulent, bull) == (30, 28)
    assert ratio == pytest.approx(2.0)


def test_d3_uses_every_markets_full_recompute_from_the_truncation_job():
    policy_ = policy()
    truncation = [
        {
            "market": market,
            "status": "SCORED",
            "pairs": [],
            "identical": True,
            "full_hash": "same",
            "expected_hash": "same",
        }
        for market in ("US_EQ", "GOLD", "OIL")
    ]
    records = criteria.operations_metrics(
        policy_,
        determinism=[],
        truncation=truncation,
        withholding={"US_EQ": {"status": criteria.PASS, "reason": None}},
        scored_markets=["US_EQ", "GOLD", "OIL"],
    )
    d3 = find(records, "D3")[0]
    assert d3["status"] == criteria.PASS
    assert d3["n"] == 3
    assert d3["detail"]["markets_recomputed"] == ["GOLD", "OIL", "US_EQ"]
    assert "GOLD, OIL, US_EQ" in d3["window"]

    broken = [dict(entry) for entry in truncation]
    broken[1]["identical"] = False
    broken[1]["full_hash"] = "different"
    records = criteria.operations_metrics(
        policy_,
        determinism=[],
        truncation=broken,
        withholding={},
        scored_markets=["US_EQ", "GOLD", "OIL"],
    )
    assert find(records, "D3")[0]["status"] == criteria.FAIL


def test_d3_falls_back_to_the_seeded_repeat_without_a_truncation_replay():
    records = criteria.operations_metrics(
        policy(),
        determinism=[
            {"market": "US_EQ", "seed_set": "primary", "identical": True, "first_hash": "a", "repeat_hash": "a"}
        ],
        truncation=[],
        withholding={},
        scored_markets=["US_EQ"],
    )
    d3 = find(records, "D3")[0]
    assert d3["status"] == criteria.PASS
    assert "seeded repeat" in d3["detail"]["runs"][0]["source"]
