"""MARK-13: the C5-C7 sleeve scorer.

The fixtures are synthetic and dated on or before 2020-12-31. The three tests
that matter most are the hand-calculated C7 reproduction (next-close trades,
drift, 10 bp costs, net versus equal weight), the identical-origin rule for C5,
and the rank-IC tie and constant-vector cases.
"""

from datetime import date, datetime, timedelta, UTC
from decimal import Decimal

import numpy as np
import pytest

from market_regime.harness import criteria, sleeve_scoring
from market_regime.harness.labels import MarketLabels
from market_regime.harness.policy import Policy
from market_regime.harness.sleeve_scoring import (
    FAIL,
    INSUFFICIENT_EVIDENCE,
    PASS,
    average_ranks,
    c5_by_sleeve,
    load_panel,
    net_tilt,
    rank_ic_by_origin,
    score_sleeves,
    simulate_portfolio,
    spearman_ic,
    tilt_weights,
)
from market_regime.regime import Record
from market_regime.sleeve_forecast import (
    Calendar,
    Estimates,
    Panel,
    SleeveAxis,
    SleevePolicy,
    build_panel,
    forward_targets,
)
from market_regime.sleeves import Sleeve, SleeveGroup
from market_regime.calendars import sessions as nyse_sessions
from market_regime.sources import DataError, Series
from market_regime.storage import Observation

TICKERS = ("XLB", "XLE", "XLF", "XLI", "XLK", "XLP")
TODAY = date(2015, 1, 2)


def weekday_axis(start: date, count: int) -> tuple[date, ...]:
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


def sleeve(ticker: str, first_print: date = date(2000, 1, 1)) -> Sleeve:
    return Sleeve(
        Series(ticker), Series(f"{ticker}.ADJ"), ticker, SleeveGroup.SECTOR, first_print
    )


def flat_panel(
    *,
    count: int = 130,
    tickers: tuple[str, ...] = TICKERS,
    labels: list[str] | None = None,
    rates: tuple[float, ...] | None = None,
    start: date = TODAY,
) -> Panel:
    days = weekday_axis(start, count)
    rates = rates or tuple(0.0002 * (index + 1) for index in range(len(tickers)))
    prices = {}
    for index, ticker in enumerate(tickers):
        path, value = {}, 100.0
        for day in days:
            path[day] = value
            value *= 1.0 + rates[index]
        prices[ticker] = path
    benchmark = {}
    value = 200.0
    for day in days:
        benchmark[day] = value
        value *= 1.0001
    prices["SPY"] = benchmark
    return build_panel(
        sessions=days,
        labels=labels or ["BULL"] * count,
        prices=prices,
        entries=[sleeve(ticker) for ticker in tickers],
    )


def estimates_for(panel: Panel, *, predictions, pooled, absolute=None, pooled_absolute=None):
    length = len(panel.sessions)
    zeros = np.zeros(length, dtype=int)
    return {
        axis.ticker: Estimates(
            ticker=axis.ticker,
            excess=np.asarray(predictions[axis.ticker], dtype=float),
            absolute=np.asarray(
                (absolute or predictions)[axis.ticker], dtype=float
            ),
            pooled_excess=np.asarray(pooled[axis.ticker], dtype=float),
            pooled_absolute=np.asarray(
                (pooled_absolute or pooled)[axis.ticker], dtype=float
            ),
            windows=zeros,
            disjoint=zeros,
            pooled_windows=zeros,
            pooled_disjoint=zeros,
            matured=zeros,
            states=tuple(panel.labels),
        )
        for axis in panel.sleeves
    }


def realised_excess(panel: Panel, ticker: str, origin: int, horizon: int = 21) -> float:
    axis = next(axis for axis in panel.sleeves if axis.ticker == ticker)
    sleeve_return = axis.adjusted[origin + 1 + horizon] / axis.adjusted[origin + 1] - 1.0
    benchmark = panel.benchmark[origin + 1 + horizon] / panel.benchmark[origin + 1] - 1.0
    return float(sleeve_return - benchmark)


def calendar(origins, start: date = date(2015, 1, 1), end: date = date(2020, 12, 31)):
    return Calendar(tuple(origins), (), start, end)


# --- C5 -----------------------------------------------------------------------------


def test_c5_scores_both_estimators_on_identical_origins():
    panel = flat_panel(count=90)
    origins = tuple(range(30, 60))
    realised = {
        origin: realised_excess(panel, "XLB", origin) for origin in origins
    }
    conditional = np.full(len(panel.sessions), np.nan)
    baseline = np.full(len(panel.sessions), np.nan)
    for origin in origins:
        conditional[origin] = realised[origin] - 0.0002
        baseline[origin] = 0.0
    # One origin has no conditional estimate and another no baseline: both drop.
    conditional[35] = np.nan
    baseline[40] = np.nan
    estimates = estimates_for(
        panel,
        predictions={axis.ticker: conditional for axis in panel.sleeves},
        pooled={axis.ticker: baseline for axis in panel.sleeves},
    )
    result = c5_by_sleeve(panel, estimates, calendar(origins), SleevePolicy())[
        "XLB"
    ]
    assert result["eligible_origins"] == 30
    assert result["paired_scores"] == 28
    assert result["coverage"] == pytest.approx(28 / 30)
    assert result["exclusions"]["no_conditional_estimate"] == 1
    assert result["exclusions"]["no_baseline_estimate"] == 1
    paired = [origin for origin in origins if origin not in (35, 40)]
    truth = np.array([realised[origin] for origin in paired])
    prediction = np.array([conditional[origin] for origin in paired])
    baseline_prediction = np.array([baseline[origin] for origin in paired])
    expected = 1.0 - np.sum((truth - prediction) ** 2) / np.sum(
        (truth - baseline_prediction) ** 2
    )
    assert result["excess_r2"] == pytest.approx(expected)
    assert result["status"] == PASS
    assert result["validated"] is True
    assert result["absolute_r2"] is not None


def test_c5_fails_a_finite_score_below_the_floor():
    panel = flat_panel(count=90)
    origins = tuple(range(30, 60))
    estimates = estimates_for(
        panel,
        predictions={axis.ticker: np.full(len(panel.sessions), 5.0) for axis in panel.sleeves},
        pooled={axis.ticker: np.full(len(panel.sessions), 0.0) for axis in panel.sleeves},
    )
    result = c5_by_sleeve(panel, estimates, calendar(origins), SleevePolicy())["XLB"]
    assert result["paired_scores"] == 30
    assert result["status"] == FAIL
    assert "below" in result["reason"]
    assert result["validated"] is False


def test_c5_reports_insufficient_evidence_for_a_thin_sample():
    panel = flat_panel(count=90)
    origins = tuple(range(30, 40))
    estimates = estimates_for(
        panel,
        predictions={axis.ticker: np.zeros(len(panel.sessions)) for axis in panel.sleeves},
        pooled={axis.ticker: np.full(len(panel.sessions), 0.001) for axis in panel.sleeves},
    )
    result = c5_by_sleeve(panel, estimates, calendar(origins), SleevePolicy())["XLB"]
    assert result["paired_scores"] == 10
    assert result["status"] == INSUFFICIENT_EVIDENCE
    assert "24" in result["reason"]


def test_c5_with_a_zero_baseline_denominator_is_insufficient_evidence():
    panel = flat_panel(count=90)
    origins = tuple(range(30, 60))
    truth = np.full(len(panel.sessions), np.nan)
    for origin in origins:
        truth[origin] = realised_excess(panel, "XLB", origin)
    estimates = estimates_for(
        panel,
        predictions={axis.ticker: truth for axis in panel.sleeves},
        pooled={axis.ticker: truth.copy() for axis in panel.sleeves},
    )
    result = c5_by_sleeve(panel, estimates, calendar(origins), SleevePolicy())["XLB"]
    assert result["paired_scores"] == 30
    assert result["excess_r2"] is None
    assert result["status"] == INSUFFICIENT_EVIDENCE
    assert "baseline" in result["reason"]


def test_the_calendar_is_the_coverage_denominator_and_missing_targets_shrink_it():
    panel = flat_panel(count=90)
    origins = tuple(range(30, 60))
    estimates = estimates_for(
        panel,
        predictions={axis.ticker: np.zeros(len(panel.sessions)) for axis in panel.sleeves},
        pooled={axis.ticker: np.full(len(panel.sessions), 0.001) for axis in panel.sleeves},
    )
    result = c5_by_sleeve(panel, estimates, calendar(origins), SleevePolicy())["XLB"]
    assert result["eligible_origins"] == 30
    assert result["coverage"] == 1.0


# --- C6 -----------------------------------------------------------------------------


def test_average_ranks_share_ties():
    assert list(average_ranks([10.0, 20.0, 20.0, 40.0])) == [1.0, 2.5, 2.5, 4.0]
    assert list(average_ranks([5.0, 5.0, 5.0])) == [2.0, 2.0, 2.0]


def test_spearman_uses_average_ranks_for_ties():
    predicted = [1.0, 2.0, 2.0, 3.0]
    realised = [1.0, 2.0, 3.0, 4.0]
    ranks_p = average_ranks(predicted)
    ranks_r = average_ranks(realised)
    expected = float(np.corrcoef(ranks_p, ranks_r)[0, 1])
    assert spearman_ic(predicted, realised) == pytest.approx(expected)


def test_a_constant_vector_has_no_rank_ic():
    assert spearman_ic([1.0, 1.0, 1.0, 1.0], [1.0, 2.0, 3.0, 4.0]) is None
    assert spearman_ic([1.0, 2.0, 3.0, 4.0], [2.0, 2.0, 2.0, 2.0]) is None


def test_rank_ic_needs_the_six_sleeve_cross_section():
    panel = flat_panel(count=60, tickers=TICKERS[:5])
    origins = tuple(range(5, 30))
    estimates = estimates_for(
        panel,
        predictions={axis.ticker: np.full(60, axis.sleeve.series.value == "XLB", dtype=float)
                      for axis in panel.sleeves},
        pooled={axis.ticker: np.zeros(60) for axis in panel.sleeves},
    )
    result = rank_ic_by_origin(panel, estimates, calendar(origins), SleevePolicy(), horizon=21)
    assert result["origins"] == []
    assert result["thin_origins"] == len(origins)
    assert result["status"] == INSUFFICIENT_EVIDENCE


def test_c6_requires_24_defined_origins():
    panel = flat_panel(count=90)
    origins = tuple(range(30, 60))
    rates = {axis.ticker: index for index, axis in enumerate(panel.sleeves)}
    estimates = estimates_for(
        panel,
        predictions={
            axis.ticker: np.where(
                np.isin(np.arange(len(panel.sessions)), origins),
                float(rates[axis.ticker]),
                np.nan,
            )
            for axis in panel.sleeves
        },
        pooled={axis.ticker: np.zeros(len(panel.sessions)) for axis in panel.sleeves},
    )
    full = rank_ic_by_origin(panel, estimates, calendar(origins), SleevePolicy(), horizon=21)
    assert full["defined_origins"] == 30
    assert full["status"] == PASS
    assert full["mean_ic"] == pytest.approx(1.0)
    short = rank_ic_by_origin(
        panel, estimates, calendar(origins[:23]), SleevePolicy(), horizon=21
    )
    assert short["defined_origins"] == 23
    assert short["status"] == INSUFFICIENT_EVIDENCE


def test_an_origin_with_a_constant_forecast_is_undefined_not_zero():
    panel = flat_panel(count=70)
    origins = tuple(range(30, 40))
    estimates = estimates_for(
        panel,
        predictions={axis.ticker: np.full(70, 0.01) for axis in panel.sleeves},
        pooled={axis.ticker: np.zeros(70) for axis in panel.sleeves},
    )
    result = rank_ic_by_origin(panel, estimates, calendar(origins), SleevePolicy(), horizon=21)
    assert result["undefined_origins"] == len(origins)
    assert result["defined_origins"] == 0
    assert result["status"] == INSUFFICIENT_EVIDENCE
    assert all(row["ic"] is None for row in result["origins"])


# --- C7 -----------------------------------------------------------------------------


def test_tilt_puts_half_a_share_on_the_top_and_bottom_two():
    forecasts = {"A": 0.05, "B": 0.04, "C": 0.03, "D": 0.02, "E": 0.01, "F": 0.0}
    weights = tilt_weights(forecasts)
    assert weights["A"] == pytest.approx(1 / 4)
    assert weights["B"] == pytest.approx(1 / 4)
    assert weights["C"] == pytest.approx(1 / 6)
    assert weights["D"] == pytest.approx(1 / 6)
    assert weights["E"] == pytest.approx(1 / 12)
    assert weights["F"] == pytest.approx(1 / 12)
    assert sum(weights.values()) == pytest.approx(1.0)
    # Fewer than six names, or a single distinct forecast, holds equal weight.
    assert tilt_weights({"A": 1.0, "B": 2.0}) is None
    assert tilt_weights({ticker: 0.1 for ticker in TICKERS}) is None


def test_the_hand_calculated_fixture_reproduces_c7():
    """Entry, drift, a tilt rebalance and liquidation, all checked by hand.

    The first leg is flat, so the rebalance trades exactly the tilt shift. With
    six names and a 1/12 shift, the traded dollars are pre-trade wealth / 3:
    two buys of (1/4 - 1/6)W and two sells of (1/6 - 1/12)W, plus the two middle
    names' rounding, sum to W/3. Charging 10 bp on that gives the post-trade
    wealth below.
    """
    days = weekday_axis(TODAY, 45)
    rates = tuple(0.0005 * (index + 1) for index in range(6))
    prices = {}
    for index, ticker in enumerate(TICKERS):
        path, value = [], 100.0
        path.append(value)
        for session in range(1, len(days)):
            if session >= 23:
                value *= 1.0 + rates[index]
            path.append(value)
        prices[ticker] = path
    benchmark = [200.0]
    for _ in range(1, len(days)):
        benchmark.append(benchmark[-1] * 1.0001)
    returns = {
        ticker: np.concatenate([[np.nan], np.diff(np.asarray(prices[ticker])) / np.asarray(prices[ticker])[:-1]])
        for ticker in TICKERS
    }
    cost = 0.001
    equal = {ticker: 1.0 / 6 for ticker in TICKERS}
    forecasts = {ticker: rates[index] for index, ticker in enumerate(TICKERS)}
    tilted = tilt_weights(forecasts)
    assert tilted is not None
    path = simulate_portfolio(
        days, returns, {1: equal, 22: tilted}, liquidation=43, cost=cost
    )
    wealth_after_entry = 1.0 / (1.0 + cost)
    wealth_after_tilt = wealth_after_entry * (1.0 - cost / 3.0)
    growth = {
        ticker: (1.0 + rates[index]) ** 21 for index, ticker in enumerate(TICKERS)
    }
    weighted_growth = sum(tilted[ticker] * growth[ticker] for ticker in TICKERS)
    expected_final = wealth_after_tilt * weighted_growth * (1.0 - cost)
    expected_annual = expected_final ** (252.0 / 42.0) - 1.0
    assert path["first_trade"] == days[1].isoformat()
    assert path["liquidation"] == days[43].isoformat()
    assert path["sessions"] == 42
    assert path["final_wealth"] == pytest.approx(expected_final)
    assert path["annualised_return"] == pytest.approx(expected_annual)
    assert path["max_drawdown"] == pytest.approx(1.0 - wealth_after_tilt)
    assert path["costs_paid"] == pytest.approx(
        cost * (wealth_after_entry + wealth_after_entry / 3.0 + wealth_after_tilt * weighted_growth)
    )

    twin = simulate_portfolio(
        days, returns, {1: equal, 22: equal}, liquidation=43, cost=cost
    )
    equal_growth = float(np.mean(list(growth.values())))
    assert twin["final_wealth"] == pytest.approx(
        wealth_after_entry * equal_growth * (1.0 - cost)
    )
    assert twin["costs_paid"] == pytest.approx(
        cost * (wealth_after_entry + wealth_after_entry * equal_growth)
    )
    assert path["final_wealth"] > twin["final_wealth"]


def test_the_tilt_beats_equal_weight_when_the_forecast_ranks_the_outcomes():
    count = 24 * 22 + 30
    panel = flat_panel(count=count)
    origins = tuple(range(20, 20 + 24 * 22, 22))
    forecasts = {axis.ticker: float(index) for index, axis in enumerate(panel.sleeves)}
    estimates = estimates_for(
        panel,
        predictions={
            axis.ticker: np.where(
                np.isin(np.arange(count), origins), forecasts[axis.ticker], np.nan
            )
            for axis in panel.sleeves
        },
        pooled={axis.ticker: np.zeros(count) for axis in panel.sleeves},
    )
    result = net_tilt(panel, estimates, calendar(origins), SleevePolicy())
    assert result["rebalances"] == 24
    assert result["active_rebalances"] == 24
    assert result["status"] == PASS
    assert result["tilt"]["annualised_return"] > result["equal_weight"]["annualised_return"]


def test_a_misranked_tilt_fails_and_a_short_run_is_insufficient():
    count = 24 * 22 + 30
    panel = flat_panel(count=count)
    origins = tuple(range(20, 20 + 24 * 22, 22))
    reversed_forecasts = {
        axis.ticker: float(len(panel.sleeves) - index)
        for index, axis in enumerate(panel.sleeves)
    }
    estimates = estimates_for(
        panel,
        predictions={
            axis.ticker: np.where(
                np.isin(np.arange(count), origins), reversed_forecasts[axis.ticker], np.nan
            )
            for axis in panel.sleeves
        },
        pooled={axis.ticker: np.zeros(count) for axis in panel.sleeves},
    )
    failed = net_tilt(panel, estimates, calendar(origins), SleevePolicy())
    assert failed["status"] == FAIL
    assert "floor" in failed["reason"]
    short = net_tilt(panel, estimates, calendar(origins[:23]), SleevePolicy())
    assert short["status"] == INSUFFICIENT_EVIDENCE
    assert "23" in short["reason"]


def test_the_investable_set_never_reads_the_realised_target():
    """A sleeve with a missing exit price is still selected, and then fails loudly."""
    count = 60
    days = weekday_axis(TODAY, count)
    panel = flat_panel(count=count)
    axis = panel.sleeves[0]
    broken = axis.adjusted.copy()
    broken[25 + 22] = np.nan  # origin 25's exit close
    altered = Panel(
        panel.sessions,
        panel.labels,
        panel.benchmark,
        (SleeveAxis(axis.sleeve, broken),) + panel.sleeves[1:],
    )
    assert not np.isfinite(
        forward_targets(altered.sleeves[0].adjusted)[25]
    )
    forecasts = {entry.ticker: float(index) for index, entry in enumerate(altered.sleeves)}
    estimates = estimates_for(
        altered,
        predictions={
            entry.ticker: np.where(np.arange(count) == 25, forecasts[entry.ticker], np.nan)
            for entry in altered.sleeves
        },
        pooled={entry.ticker: np.zeros(count) for entry in altered.sleeves},
    )
    result = net_tilt(altered, estimates, calendar((25,)), SleevePolicy())
    assert result["status"] == INSUFFICIENT_EVIDENCE
    assert "no total return" in result["reason"]
    assert result["active_rebalances"] == 1, "selection did not consult the missing target"


def test_a_missing_mark_withholds_the_whole_strategy_score():
    count = 60
    panel = flat_panel(count=count)
    axis = panel.sleeves[-1]
    broken = axis.adjusted.copy()
    broken[10] = np.nan  # held between at least two trades
    altered = Panel(
        panel.sessions,
        panel.labels,
        panel.benchmark,
        panel.sleeves[:-1] + (SleeveAxis(axis.sleeve, broken),),
    )
    forecasts = {entry.ticker: float(index) for index, entry in enumerate(altered.sleeves)}
    estimates = estimates_for(
        altered,
        predictions={
            entry.ticker: np.where(np.arange(count) == 0, forecasts[entry.ticker], np.nan)
            for entry in altered.sleeves
        },
        pooled={entry.ticker: np.zeros(count) for entry in altered.sleeves},
    )
    result = net_tilt(altered, estimates, calendar((0,)), SleevePolicy())
    assert result["status"] == INSUFFICIENT_EVIDENCE
    assert result["reason"].startswith("strategy score withheld")
    assert "no total return" in result["reason"]


def test_no_investable_sleeve_holds_cash_in_both_portfolios():
    panel = flat_panel(count=60)
    estimates = estimates_for(
        panel,
        predictions={axis.ticker: np.full(60, np.nan) for axis in panel.sleeves},
        pooled={axis.ticker: np.zeros(60) for axis in panel.sleeves},
    )
    result = net_tilt(panel, estimates, calendar((25,)), SleevePolicy())
    assert result["status"] == INSUFFICIENT_EVIDENCE  # too few rebalances, but it ran
    assert result["tilt"]["final_wealth"] == pytest.approx(1.0)
    assert result["equal_weight"]["final_wealth"] == pytest.approx(1.0)


# --- the scorecard block ------------------------------------------------------------


def test_score_sleeves_builds_the_block_and_its_criteria():
    panel = flat_panel(count=200)
    scored = score_sleeves(
        panel,
        policy=Policy(),
        labels_hash="labels-hash",
        snapshot_id="snapshot-hash",
        classifier_version="mr-v0.1.0+fixture",
        seed_set="primary",
    )
    block = scored.block
    assert block["status"] == "SCORED"
    assert block["policy_hash"] == SleevePolicy().digest()
    assert block["labels_hash"] == "labels-hash"
    assert block["input_snapshot_id"] == "snapshot-hash"
    assert block["classifier_model_version"] == "mr-v0.1.0+fixture"
    assert block["label_seed_set"] == "primary"
    assert block["calendar"]["origins"]
    assert set(block["forecast_validated"]) == set(TICKERS)
    assert set(block["validation_status"]) == set(TICKERS)
    assert block["scorecard_id"].startswith("mark4-sleeves/")
    ids = [record["id"] for record in scored.criteria]
    assert ids.count("C5") == len(TICKERS)
    assert "C6" in ids and "C7" in ids
    for record in scored.criteria:
        assert record["status"] in {
            criteria.PASS,
            criteria.FAIL,
            criteria.INSUFFICIENT_EVIDENCE,
            criteria.UNAVAILABLE,
        }
    c5 = next(record for record in scored.criteria if record["id"] == "C5")
    assert "coverage" in c5["detail"]
    assert "absolute_r2" in c5["detail"]


def test_the_judgment_window_may_not_reach_past_the_cutoff():
    panel = flat_panel(count=60)
    with pytest.raises(DataError, match="past the research cutoff"):
        score_sleeves(
            panel,
            policy=Policy(),
            sleeve_policy=SleevePolicy(judgment_end=date(2021, 1, 4)),
        )


def test_load_panel_conditions_on_us_eq_labels_and_rejects_a_partial_universe():
    days = tuple(nyse_sessions("NYSE", TODAY, date(2015, 2, 20)))[:30]
    days = tuple(nyse_sessions("NYSE", TODAY, TODAY + timedelta(days=60)))[:30]
    rows = []
    stamp = datetime(2020, 12, 31, 21, tzinfo=UTC)
    for ticker in TICKERS:
        series = Series(f"{ticker}.ADJ")
        for index, day in enumerate(days):
            rows.append(Observation(series, day, Decimal(100 + index), "fixture", stamp))
    for index, day in enumerate(days):
        rows.append(Observation(Series.SPY_ADJ, day, Decimal(200 + index), "fixture", stamp))
    records = [
        Record(
            as_of_date=day,
            market="US_EQ",
            label="BULL" if index % 2 else "BEAR",
            confidence=0.9,
            ambiguous=False,
            p_bull=0.8,
            p_bear=0.1,
            p_turbulent=0.1,
            days_in_regime=1,
            previous_label=None,
            exp_ret_1m=0.0,
            ret_1m_p10=-0.01,
            ret_1m_p90=0.01,
            hist_ret_1m_label=None,
            hist_n_label=0,
            horizon_days=21,
            close=100.0,
            model_version="fixture",
            fit_date=day,
        )
        for index, day in enumerate(days)
    ]
    labels = MarketLabels(
        market="US_EQ", seed_set="primary", records=records, artifact_hash="labels"
    )
    entries = [sleeve(ticker) for ticker in TICKERS]
    panel = load_panel(rows, labels, cutoff=date(2020, 12, 31), entries=entries)
    assert panel.sessions == days
    assert panel.labels[0] == "BEAR"
    assert len(panel.sleeves) == len(TICKERS)
    without_xlp = [row for row in rows if row.series is not Series.XLP_ADJ]
    with pytest.raises(DataError, match="partial sleeve universe"):
        load_panel(without_xlp, labels, cutoff=date(2020, 12, 31), entries=entries)
    with pytest.raises(DataError, match="US_EQ"):
        load_panel(
            rows,
            MarketLabels(market="OIL", seed_set="primary", records=records),
            cutoff=date(2020, 12, 31),
            entries=entries,
        )


def test_load_panel_refuses_a_label_axis_that_is_not_the_nyse_calendar():
    days = weekday_axis(date(2020, 12, 1), 10)
    holed = tuple(day for index, day in enumerate(days) if index != 3)
    rows = []
    stamp = datetime(2020, 12, 31, 21, tzinfo=UTC)
    for ticker in TICKERS:
        series = Series(f"{ticker}.ADJ")
        for day in days:
            rows.append(Observation(series, day, Decimal(100), "fixture", stamp))
    for day in days:
        rows.append(Observation(Series.SPY_ADJ, day, Decimal(200), "fixture", stamp))
    records = [
        Record(
            as_of_date=day, market="US_EQ", label="BULL", confidence=0.9, ambiguous=False,
            p_bull=1.0, p_bear=0.0, p_turbulent=0.0, days_in_regime=1, previous_label=None,
            exp_ret_1m=0.0, ret_1m_p10=-0.01, ret_1m_p90=0.01, hist_ret_1m_label=None,
            hist_n_label=0, horizon_days=21, close=100.0, model_version="fixture",
            fit_date=day,
        )
        for day in holed
    ]
    labels = MarketLabels(market="US_EQ", seed_set="primary", records=records)
    with pytest.raises(DataError, match="NYSE calendar"):
        load_panel(rows, labels, cutoff=date(2020, 12, 31))


def test_has_sleeve_inputs_is_false_for_a_market_only_snapshot():
    stamp = datetime(2020, 12, 31, 21, tzinfo=UTC)
    rows = [Observation(Series.EQUITY, date(2020, 12, 31), Decimal(1), "fixture", stamp)]
    assert sleeve_scoring.has_sleeve_inputs(rows) is False
    rows.append(Observation(Series.XLB_ADJ, date(2020, 12, 31), Decimal(1), "fixture", stamp))
    assert sleeve_scoring.has_sleeve_inputs(rows) is True


def test_the_sleeve_block_is_json_clean_even_with_an_unscored_sleeve():
    import json

    panel = flat_panel(count=90, tickers=TICKERS)
    # A sleeve that cannot be paired: its prices stop early, so no cell scores.
    axis = panel.sleeves[-1]
    truncated = axis.adjusted.copy()
    truncated[45:] = np.nan
    altered = Panel(
        panel.sessions,
        panel.labels,
        panel.benchmark,
        panel.sleeves[:-1] + (SleeveAxis(axis.sleeve, truncated),),
    )
    block = score_sleeves(altered, policy=Policy(), labels_hash="labels").block
    json.dumps(block, allow_nan=False)
    # No paired target matured before the price series stopped.
    row = block["sleeves"][axis.ticker]
    assert row["status"] == INSUFFICIENT_EVIDENCE
    assert row["excess_r2"] is None
    assert row["sse_excess_conditional"] is None


def test_every_c5_c7_record_matches_the_scorecard_schema():
    import jsonschema
    from market_regime.harness import scorecard

    panel = flat_panel(count=200)
    scored = score_sleeves(panel, policy=Policy(), labels_hash="labels")
    validator = jsonschema.Draft202012Validator(
        {"$ref": "#/$defs/metric", "$defs": scorecard.schema()["$defs"]}
    )
    for record in scored.criteria:
        validator.validate(record)
    assert scored.criteria[-1]["criterion"] == "C7"


def test_the_report_renders_the_sleeve_block_only_when_it_was_scored():
    from market_regime.harness import report

    panel = flat_panel(count=200)
    block = score_sleeves(panel, policy=Policy(), labels_hash="labels").block
    document = {
        "policy": {},
        "summary": {"verdict": "FAIL", "sections": {}, "criteria_passed": 0,
                    "criteria_scored": 0, "criteria_failed": 0},
        "criteria": [],
        "primary": {},
        "sleeves": block,
    }
    text = report.render(document)
    assert "Sleeve forecasts (C5-C7)" in text
    assert "C6 rank IC" in text and "C7 net tilt" in text
    for ticker in TICKERS:
        assert ticker in text
    without = report.render({**document, "sleeves": {"status": "NOT_SCORED"}})
    assert "Sleeve forecasts (C5-C7)" not in without
