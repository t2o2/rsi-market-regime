"""The HMM's observation vector, ``x_t = [r_t, ln RV21_t]`` (spec §2).

Two details the spec leaves to the implementation, both fixed here and reported
in the README rather than tuned:

- ``RV21_t`` is the annualised root-mean-square of the trailing window's log
  returns, ``sqrt(annualisation * mean(r^2))``. Realised volatility is defined
  without de-meaning, so a drift in the window does not shrink the estimate.
- ``annualisation`` is 252 for the daily equity-style calendars and 365 for the
  seven-day ``BTC`` calendar, whose ``window`` is 30 calendar days.

Everything here is a function of the trailing window only. The first output
date requires a full window of returns, so nothing is back-filled.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum

import numpy as np

from .sources import DataError


class Metric(StrEnum):
    """How a stored series turns into a daily return."""

    PRICE = "price"
    # A stored daily simple return in decimal units, as ingested for the 10y bond.
    RETURN = "return"


@dataclass(frozen=True)
class Observations:
    """Observation dates and their ``[r_t, ln RV_t]`` vectors, oldest first."""

    dates: tuple[date, ...]
    values: np.ndarray

    def __len__(self) -> int:
        return len(self.dates)


def log_returns(dates: tuple[date, ...], values: np.ndarray, metric: Metric) -> tuple[tuple[date, ...], np.ndarray]:
    """Daily log returns, each aligned to the date it belongs to.

    A price series yields one return per pair, aligned to the later date. A
    stored simple return already describes its own date, so it keeps every row.
    """
    checked = _checked(dates, values, metric)
    if metric is Metric.PRICE:
        return dates[1:], np.log(checked[1:] / checked[:-1])
    return dates, np.log1p(checked)


def realised_volatility(returns: np.ndarray, window: int, annualisation: float) -> np.ndarray:
    """Annualised trailing-window realised volatility, first value at ``window - 1``."""
    if window < 2:
        raise ValueError("window must be at least 2")
    if len(returns) < window:
        return np.empty(0)
    squares = np.convolve(returns**2, np.ones(window), mode="valid") / window
    return np.sqrt(annualisation * squares)


def observations(
    dates: tuple[date, ...],
    values: np.ndarray,
    *,
    metric: Metric,
    window: int,
    annualisation: float,
) -> Observations:
    """Build ``[r_t, ln RV_t]`` for every date with a full trailing window."""
    return_dates, returns = log_returns(dates, values, metric)
    volatility = realised_volatility(returns, window, annualisation)
    if len(volatility) == 0:
        needed = window + 1 if metric is Metric.PRICE else window
        raise DataError(
            f"need {needed} observations for a {window}-day volatility window; got {len(dates)}"
        )
    if not np.all(np.isfinite(volatility)):
        raise DataError("realised volatility is not finite")
    if np.any(volatility <= 0):
        first = return_dates[int(np.argmax(volatility <= 0)) + window - 1]
        raise DataError(f"realised volatility is zero on {first}; ln RV is undefined")
    first = window - 1
    return Observations(
        dates=return_dates[first:],
        values=np.column_stack([returns[first:], np.log(volatility)]),
    )


def _checked(dates: tuple[date, ...], values: np.ndarray, metric: Metric) -> np.ndarray:
    if len(dates) != len(values):
        raise DataError("dates and values have different lengths")
    if len(dates) < 2:
        raise DataError("need at least two observations to form a return")
    if any(later <= earlier for earlier, later in zip(dates, dates[1:])):
        raise DataError("observation dates are not strictly increasing")
    array = np.asarray(values, dtype=float)
    if not np.all(np.isfinite(array)):
        raise DataError("a stored value is not finite")
    if metric is Metric.PRICE:
        if np.any(array <= 0):
            first = dates[int(np.argmax(array <= 0))]
            raise DataError(f"price is not positive on {first}")
    elif np.any(array <= -1):
        first = dates[int(np.argmax(array <= -1))]
        raise DataError(f"return is at or below -100% on {first}")
    return array
