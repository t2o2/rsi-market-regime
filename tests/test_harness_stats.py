"""Unit tests for the harness's numeric core.

Every distributional function is checked against an independent implementation
(``statistics.NormalDist`` for the Gaussian, Gauss-Legendre quadrature for the
CRPS integral, the spec's own reference table for the deflated hurdle), so a
bug in the closed forms cannot pass by agreeing with itself.
"""

from statistics import NormalDist

import numpy as np
import pytest

from market_regime.harness import stats
from market_regime.sources import DataError

NORMAL = NormalDist()


def test_normal_cdf_matches_stdlib():
    grid = np.linspace(-8.0, 8.0, 161)
    for value in grid:
        assert stats.norm_cdf(value) == pytest.approx(NORMAL.cdf(value), abs=1e-15)


def test_normal_pdf_matches_stdlib():
    for value in np.linspace(-6.0, 6.0, 61):
        assert stats.norm_pdf(value) == pytest.approx(NORMAL.pdf(value), abs=1e-15)


def test_normal_ppf_matches_stdlib():
    for probability in (1e-6, 0.001, 0.025, 0.1, 0.5, 0.8161, 0.9, 0.975, 0.999, 1 - 1e-6):
        assert stats.norm_ppf(probability) == pytest.approx(
            NORMAL.inv_cdf(probability), abs=1e-10
        )


def test_normal_ppf_is_the_inverse_of_the_cdf():
    for value in np.linspace(-5.0, 5.0, 41):
        assert stats.norm_ppf(stats.norm_cdf(value)) == pytest.approx(value, abs=1e-9)


def test_normal_ppf_rejects_probabilities_outside_the_open_unit_interval():
    with pytest.raises(ValueError):
        stats.norm_ppf(0.0)
    with pytest.raises(ValueError):
        stats.norm_ppf(1.0)


def _crps_by_quadrature(mu: float, sigma: float, outcome: float) -> float:
    """The CRPS integral, ``∫ (F(x) - 1{y <= x})^2 dx``, by Gauss-Legendre.

    Independent of the closed form under test: it only uses the standard
    library's Gaussian CDF and numpy's nodes.
    """
    # The integrand has a kink at x = outcome, so integrate the two smooth
    # pieces separately; one interval across the kink converges only as 1/n^2.
    nodes, weights = np.polynomial.legendre.leggauss(200)
    total = 0.0
    for low, high in ((mu - 20.0 * sigma, outcome), (outcome, mu + 20.0 * sigma)):
        points = 0.5 * (high - low) * nodes + 0.5 * (high + low)
        cdf = np.array([NORMAL.cdf((point - mu) / sigma) for point in points])
        indicator = (outcome <= points).astype(float)
        total += 0.5 * (high - low) * np.sum(weights * (cdf - indicator) ** 2)
    return float(total)


@pytest.mark.parametrize(
    "mu,sigma,outcome",
    [(0.0, 1.0, 0.0), (0.0, 1.0, 1.0), (0.02, 0.05, -0.01), (-0.3, 0.2, 0.4), (1.0, 0.01, 1.0)],
)
def test_gaussian_crps_matches_the_numerical_integral(mu, sigma, outcome):
    assert stats.gaussian_crps(mu, sigma, outcome) == pytest.approx(
        _crps_by_quadrature(mu, sigma, outcome), abs=1e-10
    )


def test_gaussian_crps_known_values():
    scale = 2.0 * NORMAL.pdf(0.0) - 1.0 / np.sqrt(np.pi)
    assert stats.gaussian_crps(0.0, 1.0, 0.0) == pytest.approx(scale, abs=1e-12)
    at_one = 1.0 * (2.0 * NORMAL.cdf(1.0) - 1.0) + 2.0 * NORMAL.pdf(1.0) - 1.0 / np.sqrt(np.pi)
    assert stats.gaussian_crps(0.0, 1.0, 1.0) == pytest.approx(at_one, abs=1e-12)


def test_gaussian_crps_scales_with_sigma():
    assert stats.gaussian_crps(0.0, 2.0, 0.5) == pytest.approx(
        2.0 * stats.gaussian_crps(0.0, 1.0, 0.25), rel=1e-12
    )


def test_gaussian_crps_rejects_a_non_positive_spread():
    with pytest.raises(DataError):
        stats.gaussian_crps(0.0, 0.0, 1.0)


def test_rfs_compares_against_the_benchmark():
    benchmark = np.array([1.0, 1.0, 1.0, 1.0])
    assert stats.rfs_score(np.array([1.0, 1.0, 1.0, 1.0]), benchmark) == pytest.approx(0.0)
    assert stats.rfs_score(np.array([0.5, 0.5, 0.5, 0.5]), benchmark) == pytest.approx(0.5)
    assert stats.rfs_score(np.array([1.5, 1.5, 1.5, 1.5]), benchmark) == pytest.approx(-0.5)


def test_rfs_rejects_an_empty_or_degenerate_score_set():
    with pytest.raises(DataError):
        stats.rfs_score(np.array([]), np.array([]))
    with pytest.raises(DataError):
        stats.rfs_score(np.array([1.0]), np.array([0.0]))


def test_expanding_moments_use_only_matured_windows():
    values = np.array([0.01, 0.02, 0.03, 0.04, 0.05, 0.06])
    mean, deviation = stats.expanding_moments(values, horizon=2, minimum=2)
    # At index i the windows with origin <= i - horizon have matured.
    assert np.isnan(mean[0]) and np.isnan(mean[1]) and np.isnan(mean[2])
    assert mean[3] == pytest.approx(values[:2].mean())
    assert mean[4] == pytest.approx(values[:3].mean())
    assert mean[5] == pytest.approx(values[:4].mean())
    assert deviation[3] == pytest.approx(values[:2].std(ddof=1))
    assert deviation[5] == pytest.approx(values[:4].std(ddof=1))


def test_expanding_moments_respect_the_target_lag():
    values = np.array([0.01, 0.02, 0.03, 0.04, 0.05, 0.06])
    mean, _ = stats.expanding_moments(values, horizon=2, lag=1, minimum=2)
    assert np.isnan(mean[3])
    assert mean[4] == pytest.approx(values[:2].mean())
    assert mean[5] == pytest.approx(values[:3].mean())


def test_expanding_moments_need_a_minimum_sample_size():
    values = np.array([0.01, -0.02, 0.03, 0.04, 0.05, 0.06, 0.07])
    mean, deviation = stats.expanding_moments(values, horizon=1, minimum=5)
    # Index 4 has four elapsed windows, index 5 has five.
    assert np.isnan(mean[4]) and np.isnan(deviation[4])
    assert not np.isnan(mean[5])
    assert not np.isnan(deviation[5])


def test_stationary_bootstrap_is_seeded_and_shared():
    first = stats.stationary_bootstrap_indices(200, mean_block=63, paths=200, seed=7)
    second = stats.stationary_bootstrap_indices(200, mean_block=63, paths=200, seed=7)
    assert np.array_equal(first, second)
    assert first.shape == (200, 200)
    assert first.min() >= 0 and first.max() < 200
    other = stats.stationary_bootstrap_indices(200, mean_block=63, paths=200, seed=8)
    assert not np.array_equal(first, other)


def test_stationary_bootstrap_uses_contiguous_blocks():
    indices = stats.stationary_bootstrap_indices(120, mean_block=4, paths=1, seed=3)
    steps = np.diff(indices[0])
    contiguous = np.isin(steps, (1, 1 - 120))
    assert contiguous.mean() > 0.5


def test_bootstrap_interval_brackets_the_sample_mean():
    values = np.linspace(-0.2, 0.3, 240)
    mean, lower, upper, error = stats.bootstrap_mean_interval(
        values, mean_block=12, paths=2000, seed=11
    )
    assert mean == pytest.approx(values.mean())
    assert lower < mean < upper
    assert error > 0.0


def test_one_sided_bootstrap_lower_bound_sits_above_the_two_sided_one():
    values = np.linspace(-0.2, 0.3, 240)
    two_sided = stats.bootstrap_mean_interval(values, mean_block=12, paths=2000, seed=11)
    one_sided = stats.bootstrap_mean_lower(values, mean_block=12, paths=2000, seed=11, level=0.95)
    assert one_sided > two_sided[1]


def test_newey_west_with_lag_zero_is_the_iid_t_statistic():
    values = np.array([0.01, -0.02, 0.03, 0.015, -0.005, 0.02])
    # The HAC convention divides the long-run variance by n, so it uses the
    # population standard deviation rather than the sample one.
    expected = values.mean() / (values.std(ddof=0) / np.sqrt(len(values)))
    assert stats.newey_west_t(values, lag=0) == pytest.approx(expected, rel=1e-12)


def test_newey_west_widens_the_error_for_positive_autocorrelation():
    rng = np.random.default_rng(4)
    values = np.zeros(400)
    for index in range(1, len(values)):
        values[index] = 0.9 * values[index - 1] + rng.standard_normal() * 0.01
    assert abs(stats.newey_west_t(values, lag=21)) < abs(stats.newey_west_t(values, lag=0))


def test_newey_west_reports_unavailable_for_a_degenerate_series():
    assert stats.newey_west_t(np.zeros(30), lag=3) is None
    assert stats.newey_west_t(np.array([0.01]), lag=0) is None


def test_sharpe_ratio_annualises_daily_excess_returns():
    rng = np.random.default_rng(2)
    values = 0.0004 + 0.01 * rng.standard_normal(2000)
    expected = values.mean() / values.std(ddof=1) * np.sqrt(252)
    assert stats.sharpe_ratio(values, periods=252) == pytest.approx(expected, rel=1e-12)
    assert stats.sharpe_ratio(np.zeros(10), periods=252) is None


def test_max_drawdown_measures_the_peak_to_trough_loss():
    returns = np.array([0.1, -0.5, 0.2, 0.05])
    # 1.1 -> 0.55 -> 0.66 -> 0.693: the worst fall is 1.1 -> 0.55, a 50% loss.
    assert stats.max_drawdown(returns) == pytest.approx(0.5, rel=1e-12)
    assert stats.max_drawdown(np.array([0.01, 0.02, 0.03])) == pytest.approx(0.0)


def test_deflated_hurdle_matches_the_spec_table():
    # spec §2.4, sigma_z = 1: 1.65, 2.84, 3.22, 3.72, 4.18, 4.41
    for trials, expected in ((1, 1.65), (5, 2.84), (10, 3.22), (30, 3.72), (100, 4.18), (200, 4.41)):
        assert stats.deflated_hurdle(trials, sigma_z=1.0) == pytest.approx(expected, abs=0.01)


def test_deflated_hurdle_rejects_a_trial_count_below_one():
    with pytest.raises(ValueError):
        stats.deflated_hurdle(0, sigma_z=1.0)


def test_paired_delta_rfs_uses_one_resampling_across_markets():
    rng = np.random.default_rng(5)
    data = {}
    for market, edge in (("A", 0.2), ("B", 0.05)):
        benchmark = 1.0 + 0.1 * rng.random(120)
        reference = 1.0 + 0.1 * rng.random(120)
        candidate = 1.0 - edge + 0.1 * rng.random(120)
        data[market] = (candidate, reference, benchmark)
    result = stats.paired_delta_rfs(
        data, mean_block=8, paths=2000, seed=13, level=0.95
    )
    expected = np.mean(
        [
            np.mean((data[market][1] - data[market][0]) / np.mean(data[market][2]))
            for market in data
        ]
    )
    assert result.delta == pytest.approx(expected, rel=1e-12)
    assert result.lower95 < result.delta < result.upper95
    assert result.lower95_one_sided > result.lower95
    assert result.se > 0.0
    assert result.paths == 2000
    assert result.seed == 13


def test_paired_delta_rfs_keeps_markets_that_share_fewer_dates():
    data = {
        "A": (np.full(100, 0.9), np.full(100, 1.0), np.full(100, 1.0)),
        "B": (
            np.concatenate([np.full(50, 0.9), np.full(50, np.nan)]),
            np.concatenate([np.full(50, 1.0), np.full(50, np.nan)]),
            np.concatenate([np.full(50, 1.0), np.full(50, np.nan)]),
        ),
    }
    result = stats.paired_delta_rfs(data, mean_block=5, paths=500, seed=3, level=0.95)
    assert result.delta == pytest.approx(0.1, rel=1e-12)
    assert result.per_market["B"]["n"] == 50


def test_paired_delta_rfs_rejects_a_market_with_no_overlap():
    data = {"A": (np.full(20, np.nan), np.full(20, np.nan), np.full(20, np.nan))}
    with pytest.raises(DataError):
        stats.paired_delta_rfs(data, mean_block=2, paths=10, seed=1, level=0.95)
