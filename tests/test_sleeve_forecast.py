"""MARK-13: the shared walk-forward sleeve estimator.

Every fixture is synthetic and every date is on or before 2020-12-31. The tests
pin the parts of scope spec v0.6 §3 that a later edit could quietly break: the
next-close target, the maturity rule, the two publication floors, the disjoint
score calendar, the band interpolation and the no-look-ahead property of the
expanding mean.
"""

from datetime import date, timedelta

import numpy as np
import pytest

from market_regime.calendars import sessions
from market_regime.sleeve_forecast import (
    DEFAULT_POLICY,
    NO_LABEL,
    REGIMES,
    Calendar,
    Panel,
    SleevePolicy,
    build_panel,
    cell_estimate,
    disjoint_origins,
    forward_targets,
    month_end_indices,
    score_calendar,
    walk_forward,
)
from market_regime.sleeves import Sleeve, SleeveGroup
from market_regime.sources import DataError, Series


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


def panel(
    *,
    count: int = 120,
    tickers: tuple[str, ...] = ("XLB", "XLE", "XLF"),
    labels=None,
    price=None,
    start: date = date(2015, 1, 2),
    entries=None,
) -> Panel:
    axis = weekday_axis(start, count)
    generated = {
        ticker: {
            day: 100.0 * (1.0 + 0.0002 * (index + 1)) + 0.01 * offset
            for index, day in enumerate(axis)
        }
        for offset, ticker in enumerate(tickers)
    }
    generated["SPY"] = {day: 200.0 * (1.0 + 0.0001 * index) for index, day in enumerate(axis)}
    if price is not None:
        price(generated, axis)
    if labels is None:
        labels = [REGIMES[index % 3] for index in range(count)]
    return build_panel(
        sessions=axis,
        labels=list(labels),
        prices=generated,
        entries=entries or [sleeve(ticker) for ticker in tickers],
    )


def estimates(panel_, policy):
    return walk_forward(panel_, policy)


# --- the target and maturity --------------------------------------------------------


def test_the_target_is_simple_total_return_from_s_plus_one_to_s_plus_22():
    days = weekday_axis(date(2015, 1, 2), 40)
    prices = {"XLB": {day: 100.0 * (1.01**index) for index, day in enumerate(days)}}
    prices["SPY"] = dict(prices["XLB"])
    built = build_panel(
        sessions=days,
        labels=["BULL"] * len(days),
        prices=prices,
        entries=[sleeve("XLB")],
    )
    targets = forward_targets(built.sleeves[0].adjusted)
    expected = prices["XLB"][days[22]] / prices["XLB"][days[1]] - 1.0
    assert targets[0] == pytest.approx(expected)
    # An origin whose exit close is outside the axis has no target yet.
    assert np.isnan(targets[len(days) - 22])
    assert np.isnan(targets[len(days) - 1])


def test_the_log_return_estimator_is_not_reused():
    """The sleeve target is simple and starts at s+1, not the market's log s..s+21."""
    prices = {"XLB": {}}
    days = weekday_axis(date(2015, 1, 2), 30)
    for index, day in enumerate(days):
        prices["XLB"][day] = 100.0 + index
    prices["SPY"] = dict(prices["XLB"])
    built = build_panel(
        sessions=days, labels=["BEAR"] * len(days), prices=prices, entries=[sleeve("XLB")]
    )
    simple = prices["XLB"][days[22]] / prices["XLB"][days[1]] - 1.0
    log_market = float(np.log(prices["XLB"][days[21]] / prices["XLB"][days[0]]))
    assert forward_targets(built.sleeves[0].adjusted)[0] == pytest.approx(simple)
    assert simple != pytest.approx(log_market)


def test_a_window_counts_only_when_its_exit_close_has_matured():
    policy = SleevePolicy(minimum_windows=1, minimum_disjoint=1)
    built = panel(count=60, tickers=("XLB",), labels=["BULL"] * 60)
    result = estimates(built, policy)["XLB"]
    offset = policy.target_offset
    assert result.windows[offset - 1] == 0
    assert np.isnan(result.excess[offset - 1])
    assert np.isnan(result.pooled_excess[offset - 1])
    # At s+22 exactly one window - the one from origin 0 - is countable.
    assert result.windows[offset] == 1
    assert np.isfinite(result.excess[offset])
    # The un-matured window from origin 1 is not in it: the mean is origin 0's.
    reference = cell_estimate(
        forward_targets(built.sleeves[0].adjusted)
        - forward_targets(built.benchmark),
        built.labels,
        offset,
        built.labels[offset],
        policy,
    )
    assert result.excess[offset] == pytest.approx(reference.mean)


def test_the_expanding_mean_never_uses_a_later_window():
    """Changing an outcome after the origin must not move the earlier estimate."""
    policy = SleevePolicy(minimum_windows=1, minimum_disjoint=1)
    built = panel(count=80, tickers=("XLB",))
    result = estimates(built, policy)["XLB"]
    perturbed = built.sleeves[0].adjusted.copy()
    # Change the *exit* close of every window that ends after origin 60.
    perturbed[61:] *= 1.5
    changed = Panel(
        built.sessions,
        built.labels,
        built.benchmark,
        (built.sleeves[0].__class__(built.sleeves[0].sleeve, perturbed),),
    )
    other = estimates(changed, policy)["XLB"]
    assert result.excess[60] == pytest.approx(other.excess[60])


def test_a_missing_price_excludes_its_window_and_is_counted():
    policy = SleevePolicy(minimum_windows=1, minimum_disjoint=1)
    days = weekday_axis(date(2015, 1, 2), 60)

    def hole(generated, axis):
        # Remove the entry close of the window starting at origin 3.
        del generated["XLB"][axis[4]]

    built = panel(
        count=60, tickers=("XLB",), labels=["BULL"] * 60, price=hole
    )
    result = estimates(built, policy)["XLB"]
    assert result.windows[policy.target_offset] == 1  # origin 0 only
    # At origin 3's maturity four windows should count; the holed one does not.
    assert result.windows[3 + policy.target_offset] == 3
    assert result.windows[4 + policy.target_offset] == 4
    assert np.isnan(forward_targets(built.sleeves[0].adjusted)[3])


# --- floors -------------------------------------------------------------------------


def test_the_window_floor_is_29_versus_30():
    labels = ["BULL"] * 60
    targets = np.ones(60)
    strict = SleevePolicy(minimum_windows=30, minimum_disjoint=1)
    assert cell_estimate(targets, labels, 50, "BULL", strict).windows == 29
    assert cell_estimate(targets, labels, 50, "BULL", strict).published is False
    assert cell_estimate(targets, labels, 50, "BULL", strict).mean is None
    assert cell_estimate(targets, labels, 51, "BULL", strict).windows == 30
    assert cell_estimate(targets, labels, 51, "BULL", strict).published is True
    assert cell_estimate(targets, labels, 51, "BULL", strict).mean == pytest.approx(1.0)


def test_the_disjoint_floor_is_4_versus_5():
    labels = ["BULL"] * 115
    targets = np.full(115, np.nan)
    for origin in (0, 21, 42, 63):
        targets[origin] = 1.0
    strict = SleevePolicy(minimum_windows=1, minimum_disjoint=5)
    four = cell_estimate(targets, labels, 106, "BULL", strict)
    assert four.windows == 4
    assert four.disjoint == 4
    assert four.published is False
    targets[84] = 1.0
    five = cell_estimate(targets, labels, 106, "BULL", strict)
    assert five.windows == 5
    assert five.disjoint == 5
    assert five.published is True


def test_overlapping_windows_count_once_for_the_disjoint_floor():
    assert disjoint_origins(range(0, 21), lag=1, horizon=21) == 1
    assert disjoint_origins((0, 1, 2, 21), lag=1, horizon=21) == 2
    # A shared entry/exit price is allowed: entry 22 is exit 22.
    assert disjoint_origins((0, 21), lag=1, horizon=21) == 2
    assert disjoint_origins((0, 20, 21), lag=1, horizon=21) == 2


def test_the_two_floors_gate_the_walk_forward_sweep_as_well():
    policy = SleevePolicy(minimum_windows=30, minimum_disjoint=5)
    built = panel(count=130, tickers=("XLB",), labels=["BULL"] * 130)
    result = estimates(built, policy)["XLB"]
    last = len(built.sessions) - 1
    reference = cell_estimate(
        forward_targets(built.sleeves[0].adjusted) - forward_targets(built.benchmark),
        built.labels,
        last,
        "BULL",
        policy,
    )
    assert result.windows[last] == reference.windows
    assert result.disjoint[last] == reference.disjoint
    assert result.excess[last] == pytest.approx(reference.mean)


# --- the score calendar -------------------------------------------------------------


def test_the_score_calendar_takes_true_month_ends_and_purges_cross_boundary_targets():
    days = tuple(sessions("NYSE", date(2015, 1, 2), date(2015, 6, 30)))
    policy = SleevePolicy(judgment_start=date(2015, 1, 1), judgment_end=date(2015, 5, 29))
    calendar = score_calendar(days, policy)
    accepted = [days[index] for index in calendar.origins]
    assert accepted[0] == date(2015, 1, 30), "the earliest month-end with a complete target"
    assert date(2015, 4, 30) not in accepted, "its target would cross the boundary"
    assert date(2015, 4, 30) in {day for day, _ in calendar.skipped}
    reason = dict(calendar.skipped)[date(2015, 4, 30)]
    assert "no complete target" in reason
    for index in calendar.origins:
        exit_index = index + policy.target_offset
        assert days[exit_index] <= policy.judgment_end
        assert days[exit_index] <= policy.judgment_end


def test_a_month_end_that_overlaps_the_previous_target_is_skipped():
    # Four short synthetic months: three sessions each. With a four-session
    # window, February's month-end enters before January's target exits.
    days = (
        date(2015, 1, 5), date(2015, 1, 6), date(2015, 1, 7),
        date(2015, 2, 2), date(2015, 2, 3), date(2015, 2, 4),
        date(2015, 3, 2), date(2015, 3, 3), date(2015, 3, 4),
        date(2015, 4, 1), date(2015, 4, 2), date(2015, 4, 3),
        date(2015, 5, 1), date(2015, 5, 4), date(2015, 5, 5),
    )
    policy = SleevePolicy(horizon=4, lag=1, judgment_start=date(2015, 1, 1),
                          judgment_end=date(2015, 5, 5), minimum_windows=1,
                          minimum_disjoint=1)
    calendar = score_calendar(days, policy)
    accepted = [days[index] for index in calendar.origins]
    assert accepted[0] == date(2015, 1, 7)
    assert date(2015, 2, 4) not in accepted
    assert "entry close is before" in dict(calendar.skipped)[date(2015, 2, 4)]
    assert date(2015, 3, 4) in accepted
    for origin, following in zip(calendar.origins, calendar.origins[1:]):
        assert following + policy.lag >= origin + policy.target_offset


def test_month_ends_are_the_last_session_of_each_month():
    days = tuple(sessions("NYSE", date(2015, 1, 2), date(2015, 4, 2)))
    ends = [days[index] for index in month_end_indices(days)]
    assert ends == [date(2015, 1, 30), date(2015, 2, 27), date(2015, 3, 31), date(2015, 4, 2)]


# --- the reference implementation and the band ---------------------------------------


def test_the_reference_cell_matches_the_walk_forward_sweep_everywhere():
    built = panel(count=150)
    result = estimates(built, DEFAULT_POLICY)
    benchmark = forward_targets(built.benchmark)
    for axis in built.sleeves:
        targets = forward_targets(axis.adjusted) - benchmark
        fast = result[axis.ticker]
        for origin in range(len(built.sessions)):
            regime = built.labels[origin]
            reference = cell_estimate(targets, built.labels, origin, regime)
            assert fast.windows[origin] == reference.windows
            assert fast.disjoint[origin] == reference.disjoint
            assert (fast.excess[origin] == pytest.approx(reference.mean)) if reference.mean is not None else np.isnan(fast.excess[origin])


def test_the_band_interpolates_at_zero_indexed_n_minus_one_q():
    labels = ["BULL"] * 60
    targets = np.full(60, np.nan)
    # Ten values spread 0..9 make q=0.10 land at 0.9 and q=0.90 at 8.1.
    for index, origin in enumerate((0, 2, 4, 6, 8, 10, 12, 14, 16, 18)):
        targets[origin] = float(index)
    policy = SleevePolicy(minimum_windows=10, minimum_disjoint=1)
    cell = cell_estimate(targets, labels, 50, "BULL", policy)
    assert cell.windows == 10
    assert cell.p10 == pytest.approx(0.9)
    assert cell.p90 == pytest.approx(8.1)
    assert cell.mean == pytest.approx(4.5)


def test_a_cell_below_a_floor_publishes_no_numbers_but_reports_support():
    labels = ["BEAR"] * 60
    targets = np.ones(60)
    policy = SleevePolicy(minimum_windows=30, minimum_disjoint=5)
    cell = cell_estimate(targets, labels, 50, "BEAR", policy)
    assert cell.published is False
    assert cell.mean is None and cell.p10 is None and cell.p90 is None
    assert cell.windows == 29
    assert cell.disjoint == 2


def test_an_origin_before_eligibility_is_not_sampled():
    policy = SleevePolicy(minimum_windows=1, minimum_disjoint=1)
    days = weekday_axis(date(2015, 1, 2), 100)
    entries = [sleeve("XLB", date(2015, 3, 2))]
    built = panel(
        count=100, tickers=("XLB",), labels=["BULL"] * 100, entries=entries
    )
    eligible_from = next(
        index for index, day in enumerate(days) if day >= date(2015, 3, 2)
    )
    targets = forward_targets(built.sleeves[0].adjusted) - forward_targets(built.benchmark)
    origin = eligible_from + policy.target_offset + 2
    reference = cell_estimate(
        targets, built.labels, origin, built.labels[origin], policy,
        eligible_from=eligible_from,
    )
    fast = estimates(built, policy)["XLB"]
    assert fast.windows[origin] == reference.windows
    assert reference.windows == 3
    assert reference.windows < origin - policy.target_offset


# --- the panel and the frozen policy --------------------------------------------------


def test_a_print_inside_the_axis_off_calendar_is_a_calendar_disagreement():
    days = weekday_axis(date(2015, 1, 5), 10)
    prices = {"XLB": {day: 100.0 for day in days}}
    prices["XLB"][date(2015, 1, 10)] = 100.0  # a Saturday inside the range
    prices["SPY"] = {day: 100.0 for day in days}
    with pytest.raises(DataError, match="not a session on the label axis"):
        build_panel(
            sessions=days,
            labels=["BULL"] * len(days),
            prices=prices,
            entries=[sleeve("XLB")],
        )


def test_prints_before_the_label_axis_are_dropped_not_an_error():
    days = weekday_axis(date(2015, 1, 2), 10)
    prices = {"XLB": {day: 100.0 for day in days}}
    prices["XLB"][date(2014, 12, 31)] = 90.0  # warm-up before the first label
    prices["SPY"] = {day: 100.0 for day in days}
    built = build_panel(
        sessions=days,
        labels=["BULL"] * len(days),
        prices=prices,
        entries=[sleeve("XLB")],
    )
    assert built.sessions == days
    assert built.sleeves[0].adjusted[0] == 100.0


def test_a_missing_sleeve_or_non_positive_close_fails_loudly():
    days = weekday_axis(date(2015, 1, 2), 10)
    prices = {"XLB": {day: 100.0 for day in days}}
    with pytest.raises(DataError, match="no adjusted closes"):
        build_panel(
            sessions=days, labels=["BULL"] * 10, prices=prices, entries=[sleeve("XLB")]
        )
    prices["SPY"] = {day: 100.0 for day in days}
    prices["XLB"][days[0]] = 0.0
    with pytest.raises(DataError, match="not positive"):
        build_panel(
            sessions=days, labels=["BULL"] * 10, prices=prices, entries=[sleeve("XLB")]
        )


def test_a_blank_label_is_not_a_regime():
    days = weekday_axis(date(2015, 1, 2), 30)
    prices = {"XLB": {day: 100.0 + index for index, day in enumerate(days)}}
    prices["SPY"] = dict(prices["XLB"])
    built = build_panel(
        sessions=days,
        labels=[NO_LABEL] * len(days),
        prices=prices,
        entries=[sleeve("XLB")],
    )
    result = walk_forward(built, SleevePolicy(minimum_windows=1, minimum_disjoint=1))["XLB"]
    assert np.isnan(result.excess[-1])
    assert result.windows[-1] == 0


def test_the_thresholds_are_frozen_before_the_judgment_window():
    assert DEFAULT_POLICY.freeze_end < DEFAULT_POLICY.judgment_start
    with pytest.raises(DataError, match="frozen before"):
        SleevePolicy(freeze_end=date(2015, 6, 30))
    with pytest.raises(DataError, match="horizon"):
        SleevePolicy(horizon=0)


def test_the_frozen_policy_digest_is_pinned():
    """A threshold edit must be a reviewable change, not a silent one."""
    assert DEFAULT_POLICY.digest() == (
        "f6defbd864483af4e2cd01eef8f67467ea6e52461585ddc717171e00ed611c34"
    )


def test_the_calendar_reports_every_exclusion_with_a_reason():
    days = tuple(sessions("NYSE", date(2015, 1, 2), date(2015, 4, 30)))
    policy = SleevePolicy(judgment_start=date(2015, 1, 1), judgment_end=date(2015, 3, 31))
    calendar = score_calendar(days, policy)
    assert isinstance(calendar, Calendar)
    for day, reason in calendar.skipped:
        assert day <= policy.judgment_end
        assert reason
