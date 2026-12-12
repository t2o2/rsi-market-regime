"""Unit tests for the observation vector.

The prices here are synthetic; they only exercise the window arithmetic.
"""

from datetime import date, timedelta

import numpy as np
import pytest

from market_regime.features import Metric, log_returns, observations, realised_volatility
from market_regime.sources import DataError


def weekdays(count, start=date(2000, 1, 3)):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


def test_price_metric_uses_log_price_ratios():
    dates = weekdays(3)
    prices = np.array([100.0, 110.0, 99.0])
    return_dates, returns = log_returns(dates, prices, Metric.PRICE)
    assert return_dates == dates[1:]
    assert returns == pytest.approx([np.log(110 / 100), np.log(99 / 110)])


def test_return_metric_reads_a_stored_simple_return():
    dates = weekdays(3)
    stored = np.array([0.01, -0.02, 0.0])
    return_dates, returns = log_returns(dates, stored, Metric.RETURN)
    # A stored return already describes its own date, so no row is dropped.
    assert return_dates == dates
    assert returns == pytest.approx(np.log1p(stored))


def test_realised_volatility_matches_the_manual_root_mean_square():
    returns = np.array([0.01, -0.02, 0.015, -0.005, 0.02])
    volatility = realised_volatility(returns, window=3, annualisation=252)
    expected = [
        np.sqrt(252 * np.mean(returns[:3] ** 2)),
        np.sqrt(252 * np.mean(returns[1:4] ** 2)),
        np.sqrt(252 * np.mean(returns[2:] ** 2)),
    ]
    assert volatility == pytest.approx(expected)


def test_observation_vector_is_return_and_log_volatility():
    dates = weekdays(26)
    prices = 100 * np.exp(np.cumsum(np.linspace(0.004, -0.003, 26)))
    built = observations(dates, prices, metric=Metric.PRICE, window=21, annualisation=252)
    returns = np.log(prices[1:] / prices[:-1])
    # 21 returns are needed, so the first observation sits on the 22nd close.
    assert len(built) == 26 - 21
    assert built.dates[0] == dates[21]
    assert built.values[0, 0] == pytest.approx(returns[20])
    assert built.values[0, 1] == pytest.approx(np.log(np.sqrt(252 * np.mean(returns[:21] ** 2))))


def test_a_window_is_never_filled_from_the_future():
    """Appending later prices leaves every existing row untouched."""
    dates = weekdays(60)
    prices = 100 * np.exp(np.cumsum(np.linspace(0.004, -0.003, 60)))
    short = observations(dates[:40], prices[:40], metric=Metric.PRICE, window=21, annualisation=252)
    long = observations(dates, prices, metric=Metric.PRICE, window=21, annualisation=252)
    assert np.array_equal(short.values, long.values[: len(short)])


def test_short_history_fails_loudly():
    with pytest.raises(DataError, match="need 22 observations"):
        observations(
            weekdays(10), np.linspace(100, 110, 10), metric=Metric.PRICE, window=21, annualisation=252
        )


def test_non_positive_price_fails_loudly():
    prices = np.linspace(100, 90, 30)
    prices[5] = 0.0
    with pytest.raises(DataError, match="not positive"):
        observations(weekdays(30), prices, metric=Metric.PRICE, window=21, annualisation=252)


def test_a_total_loss_return_fails_loudly():
    stored = np.zeros(30)
    stored[4] = -1.0
    with pytest.raises(DataError, match="at or below -100%"):
        observations(weekdays(30), stored, metric=Metric.RETURN, window=21, annualisation=252)


def test_flat_prices_fail_loudly_because_log_volatility_is_undefined():
    with pytest.raises(DataError, match="volatility is zero"):
        observations(
            weekdays(30), np.full(30, 100.0), metric=Metric.PRICE, window=21, annualisation=252
        )


def test_non_finite_value_fails_loudly():
    prices = np.linspace(100, 110, 30)
    prices[3] = np.nan
    with pytest.raises(DataError, match="not finite"):
        observations(weekdays(30), prices, metric=Metric.PRICE, window=21, annualisation=252)


def test_unsorted_dates_fail_loudly():
    dates = list(weekdays(30))
    dates[4], dates[5] = dates[5], dates[4]
    with pytest.raises(DataError, match="strictly increasing"):
        observations(tuple(dates), np.linspace(100, 110, 30), metric=Metric.PRICE, window=21, annualisation=252)


def test_a_window_shorter_than_two_is_rejected():
    with pytest.raises(ValueError):
        realised_volatility(np.array([0.01, 0.02]), window=1, annualisation=252)
