"""Date rules for scoring: maturity, purging, month-end sampling, alignment.

The harness scores five kinds of sample set (episode windows, stability over the
whole published history, month-end return tests, daily RFS diagnostics and the
episode spot checks). All of them ask the same three questions about a date, so
they share these helpers:

- has the forward window matured inside the permitted data?
- does the window lie wholly inside the segment being scored, so a target that
  crosses a segment cut is purged rather than scored on both sides?
- is this date the last observation of its month, the non-overlapping sample
  the scope spec's 1-month return tests require?

Nothing here reads data; every function takes dates and returns masks or arrays.
"""

from __future__ import annotations

from datetime import date
from typing import Mapping, Sequence

import numpy as np

from ..sources import DataError


def forward_returns(returns: np.ndarray, horizon: int) -> np.ndarray:
    """Cumulative log return over the ``horizon`` sessions after each date.

    ``result[i]`` sums ``returns[i+1 .. i+horizon]``, so the origin's own return
    is excluded and the final ``horizon`` dates stay NaN (their window has not
    matured). Identical arithmetic to the classifier's own forward windows, so a
    scored target is the return the published estimate was defined against.
    """
    values = np.asarray(returns, dtype=float)
    if horizon < 1:
        raise ValueError("horizon must be at least one session")
    cumulative = np.concatenate([[0.0], np.cumsum(values)])
    result = np.full(len(values), np.nan)
    for start in range(len(values) - horizon):
        result[start] = cumulative[start + horizon + 1] - cumulative[start + 1]
    return result


def matured_mask(length: int, *, horizon: int) -> np.ndarray:
    """True where the forward window starting at that index has fully matured."""
    if horizon < 1:
        raise ValueError("horizon must be at least one session")
    return np.arange(length) + horizon < length


def month_end_mask(dates: Sequence[date]) -> np.ndarray:
    """True on the last observation of each calendar month present in ``dates``.

    A sparse feed may have no print on the calendar month-end; the last print of
    the month is then the origin. Consecutive origins are a month apart, which
    is what makes the scope spec's return tests non-overlapping.
    """
    dates = tuple(dates)
    mask = np.zeros(len(dates), dtype=bool)
    for index, day in enumerate(dates):
        last = index + 1 == len(dates) or (dates[index + 1].year, dates[index + 1].month) != (
            day.year,
            day.month,
        )
        mask[index] = last
    return mask


def within(dates: Sequence[date], start: date, end: date) -> np.ndarray:
    """Inclusive segment membership."""
    if start > end:
        raise DataError(f"segment start {start} is after its end {end}")
    return np.array([start <= day <= end for day in dates], dtype=bool)


def purged_origins(
    dates: Sequence[date], *, horizon: int, start: date, end: date
) -> np.ndarray:
    """Origins whose whole forward window lies inside ``[start, end]``.

    Applied to both cuts of every segment: an origin near the start has no prior
    window to compare against, and an origin whose target would mature past the
    end is dropped so one outcome is never scored in two segments.
    """
    dates = tuple(dates)
    if start > end:
        raise DataError(f"segment start {start} is after its end {end}")
    mask = np.zeros(len(dates), dtype=bool)
    if not any(start <= day for day in dates):
        # The segment lies wholly outside this market's history. An empty sample
        # is a coverage exclusion for the caller to report, not an error: a
        # market that starts late simply has nothing to contribute here.
        return mask
    for index, day in enumerate(dates):
        if not start <= day <= end:
            continue
        target = index + horizon
        if target >= len(dates):
            continue
        if dates[target] > end:
            continue
        mask[index] = True
    return mask


def common_axis(
    dates: Mapping[str, Sequence[date]], values: Mapping[str, np.ndarray]
) -> tuple[tuple[date, ...], dict[str, np.ndarray]]:
    """One sorted date axis, with each market's values re-aligned onto it.

    The aggregate ΔRFS resamples blocks of dates jointly across markets, which
    only makes sense on a shared axis. A market that does not trade a date (the
    Treasury calendar skips a few NYSE sessions) gets NaN there and drops out of
    that market's average, so no observation is invented.
    """
    merged: set[date] = set()
    for days in dates.values():
        merged.update(days)
    axis = tuple(sorted(merged))
    index = {day: position for position, day in enumerate(axis)}
    for market, days in dates.items():
        if len(set(days)) != len(tuple(days)):
            raise DataError(f"{market}: duplicate dates cannot be aligned")
    aligned: dict[str, np.ndarray] = {}
    for market, days in dates.items():
        series = np.full(len(axis), np.nan)
        positions = np.array([index[day] for day in days], dtype=int)
        series[positions] = np.asarray(values[market], dtype=float)
        aligned[market] = series
    return axis, aligned
