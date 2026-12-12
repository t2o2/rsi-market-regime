"""The harness's numeric core: Gaussian CRPS, RFS, bootstraps and risk stats.

Every function here is pure and point-in-time neutral: it receives arrays the
caller has already cut to the scored sample, and it never looks at dates. The
date rules (maturity, purging, month-end sampling) live in ``samples``.

The distribution helpers are deliberately dependency-free: ``math.erf`` gives
the Gaussian CDF to machine precision, and ``norm_ppf`` is Acklam's rational
approximation refined by one Halley step. The tests check all three against
``statistics.NormalDist`` so the closed forms cannot drift.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ..sources import DataError

SQRT_TWO = math.sqrt(2.0)
SQRT_PI = math.sqrt(math.pi)
INV_SQRT_PI = 1.0 / SQRT_PI
TWO_PI = 2.0 * math.pi

# Acklam's coefficients for the inverse normal CDF, refined by one Halley step.
_PPF_A = (
    -3.969683028665376e01, 2.209460984245205e02, -2.759285104469687e02,
    1.383577518672690e02, -3.066479806614716e01, 2.506628277459239e00,
)
_PPF_B = (
    -5.447609879822406e01, 1.615858368580409e02, -1.556989798598866e02,
    6.680131188771972e01, -1.328068155288572e01,
)
_PPF_C = (
    -7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e00,
    -2.549732539343734e00, 4.374664141464968e00, 2.938163982698783e00,
)
_PPF_D = (
    7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e00,
    3.754408661907416e00,
)
_PPF_LOW = 0.02425


def _cdf(values: np.ndarray) -> np.ndarray:
    flat = np.fromiter(
        (0.5 * (1.0 + math.erf(value / SQRT_TWO)) for value in np.ravel(values)),
        dtype=float,
        count=int(np.size(values)),
    )
    return flat.reshape(np.shape(values))


def _pdf(values: np.ndarray) -> np.ndarray:
    return np.exp(-0.5 * values * values) / math.sqrt(TWO_PI)


def _scalar_or_array(result: np.ndarray):
    return float(result) if np.ndim(result) == 0 else result


def norm_cdf(value):
    """Standard normal CDF, ``Phi``."""
    return _scalar_or_array(_cdf(np.asarray(value, dtype=float)))


def norm_pdf(value):
    """Standard normal density, ``phi``."""
    return _scalar_or_array(_pdf(np.asarray(value, dtype=float)))


def norm_ppf(probability: float) -> float:
    """Standard normal quantile, ``Phi^-1`` (Acklam plus one Halley step)."""
    if not 0.0 < probability < 1.0:
        raise ValueError("probability must lie strictly between 0 and 1")
    if probability < _PPF_LOW:
        q = math.sqrt(-2.0 * math.log(probability))
        x = (((((_PPF_C[0] * q + _PPF_C[1]) * q + _PPF_C[2]) * q + _PPF_C[3]) * q + _PPF_C[4]) * q + _PPF_C[5])
        x /= (((_PPF_D[0] * q + _PPF_D[1]) * q + _PPF_D[2]) * q + _PPF_D[3]) * q + 1.0
    elif probability <= 1.0 - _PPF_LOW:
        q = probability - 0.5
        r = q * q
        x = (((((_PPF_A[0] * r + _PPF_A[1]) * r + _PPF_A[2]) * r + _PPF_A[3]) * r + _PPF_A[4]) * r + _PPF_A[5]) * q
        x /= ((((_PPF_B[0] * r + _PPF_B[1]) * r + _PPF_B[2]) * r + _PPF_B[3]) * r + _PPF_B[4]) * r + 1.0
    else:
        q = math.sqrt(-2.0 * math.log(1.0 - probability))
        x = -(((((_PPF_C[0] * q + _PPF_C[1]) * q + _PPF_C[2]) * q + _PPF_C[3]) * q + _PPF_C[4]) * q + _PPF_C[5])
        x /= (((_PPF_D[0] * q + _PPF_D[1]) * q + _PPF_D[2]) * q + _PPF_D[3]) * q + 1.0
    # One Halley step: the rational approximation is good to ~1e-9, this to ~1e-15.
    error = _cdf(np.asarray(x)) - probability
    slope = math.exp(-0.5 * x * x) / math.sqrt(TWO_PI)
    if slope > 0:
        u = error / slope
        x = x - u / (1.0 + 0.5 * x * u)
    return float(x)


def gaussian_crps(mu, sigma, outcome):
    """CRPS of ``N(mu, sigma^2)`` at ``outcome`` (Gneiting & Raftery 2007).

    ``CRPS = sigma * (z * (2 Phi(z) - 1) + 2 phi(z) - 1/sqrt(pi))`` with
    ``z = (y - mu) / sigma``.
    """
    sigma_array = np.asarray(sigma, dtype=float)
    if np.any(~np.isfinite(sigma_array)) or np.any(sigma_array <= 0):
        raise DataError("CRPS needs a positive finite standard deviation")
    difference = np.asarray(outcome, dtype=float) - np.asarray(mu, dtype=float)
    z = difference / sigma_array
    score = z * (2.0 * _cdf(z) - 1.0) + 2.0 * _pdf(z) - INV_SQRT_PI
    return _scalar_or_array(sigma_array * score)


def rfs_score(candidate: np.ndarray, benchmark: np.ndarray) -> float:
    """Regime Forecast Skill: ``1 - sum(CRPS_candidate) / sum(CRPS_benchmark)``."""
    candidate = np.asarray(candidate, dtype=float)
    benchmark = np.asarray(benchmark, dtype=float)
    if candidate.size == 0 or benchmark.size == 0:
        raise DataError("RFS needs at least one scored day")
    if candidate.shape != benchmark.shape:
        raise DataError("RFS needs one benchmark score per candidate score")
    if np.any(~np.isfinite(candidate)) or np.any(~np.isfinite(benchmark)):
        raise DataError("RFS received a non-finite CRPS")
    total = float(benchmark.sum())
    if total <= 0.0:
        raise DataError("RFS benchmark CRPS sums to zero")
    return 1.0 - float(candidate.sum()) / total


def expanding_moments(
    values: np.ndarray, *, horizon: int, minimum: int, lag: int = 0
) -> tuple[np.ndarray, np.ndarray]:
    """The no-regime benchmark: mean and sd of windows that had elapsed by each date.

    At index ``i`` only origins ``s <= i - horizon - lag`` count, because the
    window starting at ``s`` ends at ``s + horizon + lag`` and is knowable at
    ``i``. Both outputs are NaN until ``minimum`` windows have elapsed.
    """
    values = np.asarray(values, dtype=float)
    if horizon < 1 or minimum < 2 or lag < 0:
        raise ValueError("horizon must be >= 1, minimum >= 2 and lag >= 0")
    length = len(values)
    mean = np.full(length, np.nan)
    deviation = np.full(length, np.nan)
    cumulative = np.concatenate([[0.0], np.cumsum(values)])
    squares = np.concatenate([[0.0], np.cumsum(values * values)])
    for index in range(length):
        count = index - horizon - lag + 1
        if count < minimum or count < 2:
            continue
        total = cumulative[count]
        total_squares = squares[count]
        mean[index] = total / count
        variance = (total_squares - total * total / count) / (count - 1)
        if variance > 0.0:
            deviation[index] = math.sqrt(variance)
    return mean, deviation


def stationary_bootstrap_indices(
    length: int, *, mean_block: int, paths: int, seed: int
) -> np.ndarray:
    """Politis-Romano stationary bootstrap indices, ``(paths, length)``.

    A block starts with probability ``1 / mean_block`` at every position, so a
    resampled series keeps local dependence while staying stationary. The same
    indices drive every market in a paired comparison.
    """
    if length < 2:
        raise ValueError("length must be at least 2")
    if mean_block < 1:
        raise ValueError("mean_block must be at least 1")
    rng = np.random.default_rng(seed)
    probability = 1.0 / float(mean_block)
    fresh = rng.random((paths, length)) < probability
    fresh[:, 0] = True
    starts = rng.integers(0, length, size=(paths, length))
    indices = np.empty((paths, length), dtype=np.int64)
    current = starts[:, 0]
    indices[:, 0] = current
    for position in range(1, length):
        current = np.where(fresh[:, position], starts[:, position], current + 1)
        current = np.mod(current, length)
        indices[:, position] = current
    return indices


def _bootstrap_means(values: np.ndarray, indices: np.ndarray) -> np.ndarray:
    sampled = values[indices]
    return np.nanmean(sampled, axis=1)


def bootstrap_mean_interval(
    values: np.ndarray, *, mean_block: int, paths: int, seed: int, level: float = 0.95
) -> tuple[float, float, float, float]:
    """Sample mean, two-sided ``level`` interval, and the bootstrap standard error."""
    values = np.asarray(values, dtype=float)
    indices = stationary_bootstrap_indices(len(values), mean_block=mean_block, paths=paths, seed=seed)
    means = _bootstrap_means(values, indices)
    tail = (1.0 - level) / 2.0
    lower, upper = np.quantile(means, [tail, 1.0 - tail])
    return (
        float(np.mean(values)),
        float(lower),
        float(upper),
        float(np.std(means, ddof=1)),
    )


def bootstrap_mean_lower(
    values: np.ndarray, *, mean_block: int, paths: int, seed: int, level: float = 0.95
) -> float:
    """One-sided lower confidence bound on the mean."""
    values = np.asarray(values, dtype=float)
    indices = stationary_bootstrap_indices(len(values), mean_block=mean_block, paths=paths, seed=seed)
    means = _bootstrap_means(values, indices)
    return float(np.quantile(means, 1.0 - level))


def newey_west_t(values: np.ndarray, *, lag: int) -> float | None:
    """t-statistic of the mean with a Bartlett-kernel HAC standard error."""
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < 2:
        return None
    centred = values - values.mean()
    count = len(values)
    long_run = float(centred @ centred) / count
    for offset in range(1, min(lag, count - 1) + 1):
        weight = 1.0 - offset / (lag + 1.0)
        gamma = float(centred[offset:] @ centred[:-offset]) / count
        long_run += 2.0 * weight * gamma
    if long_run <= 0.0:
        return None
    standard_error = math.sqrt(long_run / count)
    return float(values.mean() / standard_error)


def sharpe_ratio(returns: np.ndarray, *, periods: int) -> float | None:
    """Annualised Sharpe ratio of a daily return series."""
    values = np.asarray(returns, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < 2:
        return None
    deviation = float(values.std(ddof=1))
    if deviation <= 0.0:
        return None
    return float(values.mean() / deviation * math.sqrt(periods))


def max_drawdown(returns: np.ndarray) -> float:
    """Largest peak-to-trough loss of the compounded wealth curve, as a share."""
    values = np.asarray(returns, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) == 0:
        return 0.0
    if np.any(values <= -1.0):
        raise DataError("a daily return at or below -100% has no defined wealth curve")
    wealth = np.cumprod(1.0 + values)
    peak = np.maximum.accumulate(wealth)
    return float(np.max(1.0 - wealth / peak))


def deflated_hurdle(trials: int, *, sigma_z: float) -> float:
    """The multiple-testing hurdle ``z* = sigma_z * E_N + 1.645`` (spec §2.4)."""
    if trials < 1:
        raise ValueError("trials must be at least 1")
    gamma = 0.5772156649015329
    if trials == 1:
        expected = 0.0
    else:
        expected = (1.0 - gamma) * norm_ppf(1.0 - 1.0 / trials) + gamma * norm_ppf(
            1.0 - 1.0 / (trials * math.e)
        )
    return sigma_z * expected + 1.645


@dataclass(frozen=True)
class PairedDelta:
    """A paired ΔRFS with its joint stationary-block bootstrap."""

    delta: float
    se: float
    lower95: float
    upper95: float
    lower95_one_sided: float
    paths: int
    seed: int
    mean_block: int
    per_market: dict[str, dict] = field(default_factory=dict)


def paired_delta_rfs(
    series: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]],
    *,
    mean_block: int,
    paths: int,
    seed: int,
    level: float = 0.95,
) -> PairedDelta:
    """Average paired improvement ``d = (CRPS_ref - CRPS_cand) / mean(CRPS_0)``.

    ``series`` maps a market to its candidate, reference and no-regime CRPS on a
    shared date axis, with NaN where the market has no score for that date (its
    calendar differs, or the window has not matured). One set of resampled
    indices is shared across markets, so the markets move together.
    """
    prepared: dict[str, np.ndarray] = {}
    per_market: dict[str, dict] = {}
    for market, (candidate, reference, benchmark) in series.items():
        candidate = np.asarray(candidate, dtype=float)
        reference = np.asarray(reference, dtype=float)
        benchmark = np.asarray(benchmark, dtype=float)
        valid = np.isfinite(candidate) & np.isfinite(reference) & np.isfinite(benchmark)
        if valid.sum() == 0:
            per_market[market] = {"delta": None, "n": 0}
            continue
        scale = float(np.mean(benchmark[valid]))
        if scale <= 0.0:
            raise DataError(f"{market}: the no-regime CRPS has no positive mean")
        difference = np.full(len(valid), np.nan)
        difference[valid] = (reference[valid] - candidate[valid]) / scale
        prepared[market] = difference
        per_market[market] = {"delta": float(np.mean(difference[valid])), "n": int(valid.sum())}
    if not prepared:
        raise DataError("no market has a paired score on the common date axis")

    delta = float(np.mean([per_market[market]["delta"] for market in prepared]))
    length = min(len(values) for values in prepared.values())
    indices = stationary_bootstrap_indices(length, mean_block=mean_block, paths=paths, seed=seed)
    boots = np.zeros(paths)
    for market in prepared:
        values = prepared[market][:length]
        boots += np.nanmean(values[indices], axis=1)
    boots /= len(prepared)
    tail = (1.0 - level) / 2.0
    lower, upper = np.quantile(boots, [tail, 1.0 - tail])
    return PairedDelta(
        delta=delta,
        se=float(np.std(boots, ddof=1)),
        lower95=float(lower),
        upper95=float(upper),
        lower95_one_sided=float(np.quantile(boots, 1.0 - level)),
        paths=paths,
        seed=seed,
        mean_block=mean_block,
        per_market=per_market,
    )
