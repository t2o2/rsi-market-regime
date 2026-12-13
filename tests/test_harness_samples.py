"""Unit tests for the harness's date rules: maturity, month-ends and purging."""

from datetime import date

import numpy as np
import pytest

from market_regime.harness import samples
from market_regime.sources import DataError


def business_days(start, count):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current = date.fromordinal(current.toordinal() + 1)
    return tuple(days)


def test_forward_returns_sum_the_next_sessions_and_leave_the_tail_empty():
    returns = np.array([0.01, 0.02, 0.03, 0.04, 0.05])
    forward = samples.forward_returns(returns, horizon=2)
    assert forward[0] == pytest.approx(0.02 + 0.03)
    assert forward[1] == pytest.approx(0.03 + 0.04)
    assert forward[2] == pytest.approx(0.04 + 0.05)
    assert np.isnan(forward[3]) and np.isnan(forward[4])


def test_forward_returns_use_only_later_sessions():
    # A shock on the origin must not enter its own forward window.
    returns = np.array([0.5, 0.01, 0.01, 0.01])
    forward = samples.forward_returns(returns, horizon=2)
    assert forward[0] == pytest.approx(0.02)


def test_the_lagged_target_runs_from_the_next_close():
    # Scope spec v0.6 §4: from the origin's next close through +horizon.
    returns = np.array([0.10, 0.20, 0.30, 0.40, 0.50, 0.60])
    forward = samples.forward_returns(returns, horizon=2, lag=1)
    assert forward[0] == pytest.approx(0.30 + 0.40)
    assert forward[1] == pytest.approx(0.40 + 0.50)
    assert np.isnan(forward[3:]).all()


def test_matured_mask_matches_the_forward_returns():
    mask = samples.matured_mask(6, horizon=2)
    assert list(mask) == [True, True, True, True, False, False]
    lagged = samples.matured_mask(6, horizon=2, lag=1)
    assert list(lagged) == [True, True, True, False, False, False]


def test_month_end_mask_takes_the_last_observation_of_each_month():
    days = (
        date(2020, 1, 30), date(2020, 1, 31),
        date(2020, 2, 27), date(2020, 2, 28),
        date(2020, 3, 31),
    )
    assert list(samples.month_end_mask(days)) == [False, True, False, True, True]


def test_month_end_mask_tolerates_a_missing_last_session():
    # A sparse market may have no print on the calendar month-end.
    days = (date(2008, 10, 29), date(2008, 10, 31), date(2008, 11, 3), date(2008, 11, 28))
    assert list(samples.month_end_mask(days)) == [False, True, False, True]


def test_within_segment_is_inclusive():
    days = (date(2020, 1, 1), date(2020, 6, 30), date(2020, 7, 1))
    mask = samples.within(days, date(2020, 6, 30), date(2020, 7, 1))
    assert list(mask) == [False, True, True]


def test_purged_origins_drop_windows_that_cross_either_cut():
    days = business_days(date(2020, 12, 1), 40)
    horizon = 5
    start, end = days[2], days[30]
    mask = samples.purged_origins(days, horizon=horizon, start=start, end=end)
    selected = [day for day, keep in zip(days, mask) if keep]
    assert selected[0] == start
    assert selected[-1] <= end
    # The last selectable origin still has its whole window inside the segment.
    assert days.index(selected[-1]) + horizon <= days.index(end)
    assert all(start <= day for day in selected)


def test_purged_origins_return_nothing_for_a_segment_outside_the_history():
    days = business_days(date(2020, 1, 1), 10)
    mask = samples.purged_origins(days, horizon=3, start=date(2021, 1, 1), end=date(2021, 6, 1))
    assert not mask.any()
    with pytest.raises(DataError):
        samples.purged_origins(days, horizon=3, start=date(2020, 1, 1), end=date(2019, 1, 1))


def test_common_axis_aligns_markets_with_nan_padding():
    first = (date(2020, 1, 2), date(2020, 1, 3), date(2020, 1, 6))
    second = (date(2020, 1, 3), date(2020, 1, 6), date(2020, 1, 7))
    axis, aligned = samples.common_axis(
        {"A": first, "B": second},
        {"A": np.array([1.0, 2.0, 3.0]), "B": np.array([20.0, 30.0, 40.0])},
    )
    assert list(axis) == [date(2020, 1, 2), date(2020, 1, 3), date(2020, 1, 6), date(2020, 1, 7)]
    assert np.isnan(aligned["A"][3]) and aligned["A"][0] == 1.0
    assert np.isnan(aligned["B"][0]) and aligned["B"][3] == 40.0
    assert aligned["A"][1] == 2.0 and aligned["B"][1] == 20.0


def test_common_axis_rejects_duplicate_dates():
    days = (date(2020, 1, 2), date(2020, 1, 2))
    with pytest.raises(DataError):
        samples.common_axis({"A": days}, {"A": np.array([1.0, 2.0])})


def test_non_overlapping_drops_an_origin_that_would_overlap():
    # 21-session spacing: index 20 overlaps 0, index 21 does not.
    assert list(samples.non_overlapping([0, 20, 21, 42, 60], spacing=21)) == [0, 21, 42]
    assert list(samples.non_overlapping([], spacing=21)) == []
