"""Unit tests for the Gaussian HMM core.

The series here are synthetic and exist only to exercise the estimator in tests.
They never fit a shipped model and never touch the hold-out (see AGENTS.md).

The properties that matter for the taxonomy are causality (the filter must not
read the future), determinism (a refit on the same data must give the same
model) and the consistency of the two return expectations the classifier
publishes.
"""

import numpy as np
import pytest

from market_regime import hmm
from market_regime.sources import DataError


def sample(model, length, seed, start=0):
    """Draw ``length`` observations from ``model``."""
    rng = np.random.default_rng(seed)
    cumulative = np.cumsum(model.transition, axis=1)
    documents = np.empty((length, model.dimensions))
    state = start
    for step in range(length):
        if step:
            state = int((rng.random() > cumulative[state]).sum())
        documents[step] = rng.multivariate_normal(model.means[state], model.covariances[state])
    return documents


TRUE = hmm.GaussianHMM(
    weights=np.array([1 / 3, 1 / 3, 1 / 3]),
    transition=np.array([[0.97, 0.02, 0.01], [0.02, 0.96, 0.02], [0.03, 0.04, 0.93]]),
    means=np.array([[-0.03, -3.0], [-0.005, -2.2], [0.03, -1.4]]),
    covariances=np.array(
        [[[4e-4, 0.0], [0.0, 0.05]], [[1e-4, 0.0], [0.0, 0.03]], [[3e-4, 0.0], [0.0, 0.05]]]
    ),
)
OBSERVATIONS = sample(TRUE, 2500, seed=7)


@pytest.fixture(scope="module")
def fitted():
    return hmm.canonical(hmm.fit(OBSERVATIONS))


def test_fit_recovers_separated_states(fitted):
    """The three states are recovered close to the generating means."""
    order = list(hmm.name_states(TRUE))
    # The generating means sit 0.8 to 1.6 apart on the ln RV21 axis, so this
    # tolerance proves recovery without being brittle about sample noise.
    assert np.allclose(fitted.means, TRUE.means[order], atol=0.03)
    assert np.allclose(fitted.covariances, TRUE.covariances[order], atol=0.01)


def test_fit_is_deterministic():
    first = hmm.fit(OBSERVATIONS, seeds=(1, 2, 3))
    second = hmm.fit(OBSERVATIONS, seeds=(1, 2, 3))
    assert np.array_equal(first.means, second.means)
    assert np.array_equal(first.covariances, second.covariances)
    assert np.array_equal(first.transition, second.transition)
    assert first.log_likelihood == second.log_likelihood


def test_log_likelihood_improves_with_more_iterations():
    """Each EM iteration is a likelihood ascent, so a longer run cannot be worse."""
    short = hmm.fit(OBSERVATIONS, max_iter=4)
    long = hmm.fit(OBSERVATIONS, max_iter=25)
    assert long.log_likelihood >= short.log_likelihood - 1e-6 * abs(long.log_likelihood)


def test_more_seeds_never_pick_a_worse_model():
    fewer = hmm.fit(OBSERVATIONS, seeds=(1, 2))
    more = hmm.fit(OBSERVATIONS, seeds=(1, 2, 3, 4, 5))
    assert more.log_likelihood >= fewer.log_likelihood - 1e-9


def test_filter_is_causal(fitted):
    """Every row depends only on observations up to it, so truncation is a prefix."""
    full = fitted.filter(OBSERVATIONS)
    for length in (1, 2, 37, 500, len(OBSERVATIONS) - 1):
        truncated = fitted.filter(OBSERVATIONS[:length])
        assert np.allclose(truncated, full[:length], atol=1e-12), length


def test_filter_rows_are_probabilities(fitted):
    probabilities = fitted.filter(OBSERVATIONS)
    assert probabilities.shape == (len(OBSERVATIONS), 3)
    assert np.allclose(probabilities.sum(axis=1), 1.0)
    assert np.all(probabilities >= 0.0)


def test_naming_uses_volatility_then_direction():
    """Highest mean ln RV21 is TURBULENT; the higher-return remainder is BULL."""
    model = hmm.GaussianHMM(
        weights=np.full(3, 1 / 3),
        transition=np.full((3, 3), 1 / 3),
        means=np.array([[0.02, -2.0], [-0.01, -3.5], [0.001, -2.6]]),
        covariances=np.array([np.eye(2)] * 3),
    )
    # Volatility ranks the states 0 > 2 > 1; of the two calm states, 2 has the
    # higher mean return, so 2 is BULL and 1 is BEAR.
    bull, bear, turbulent = hmm.name_states(model)
    assert (bull, bear, turbulent) == (2, 1, 0)


def test_canonical_puts_bull_bear_turbulent_in_order():
    model = hmm.GaussianHMM(
        weights=np.array([0.2, 0.5, 0.3]),
        transition=np.array([[0.5, 0.25, 0.25], [0.1, 0.8, 0.1], [0.3, 0.3, 0.4]]),
        means=np.array([[0.02, -2.0], [-0.01, -3.5], [0.001, -2.6]]),
        covariances=np.array([np.eye(2)] * 3),
    )
    ordered = hmm.canonical(model)
    # TURBULENT carries the highest mean ln RV21, BULL the higher of the other two.
    assert ordered.means[2, 1] == pytest.approx(-2.0)
    assert ordered.means[0, 1] == pytest.approx(-2.6)
    assert ordered.means[1, 1] == pytest.approx(-3.5)
    assert ordered.means[0, 0] > ordered.means[1, 0]
    # Weight, transition row and transition column all move with their state.
    assert ordered.weights.tolist() == [0.3, 0.5, 0.2]
    assert ordered.transition[2, 2] == pytest.approx(0.5)
    assert ordered.transition[2, 0] == pytest.approx(0.25)


def test_reordered_rejects_a_bad_permutation(fitted):
    with pytest.raises(ValueError):
        fitted.reordered((0, 1, 1))


def test_expected_return_uses_the_transition_first():
    """Day one already carries one transition, matching sum_{k=1..h} p A^k mu."""
    model = hmm.GaussianHMM(
        weights=np.array([1.0, 0.0]),
        transition=np.array([[0.9, 0.1], [0.2, 0.8]]),
        means=np.array([[0.10, 0.0], [-0.05, 0.0]]),
        covariances=np.array([np.eye(2), np.eye(2)]),
    )
    start = np.array([1.0, 0.0])
    expected = 0.0
    distribution = start
    for _ in range(3):
        distribution = distribution @ model.transition
        expected += distribution @ model.means[:, 0]
    assert model.expected_return(start, 3) == pytest.approx(expected)
    # A one-day horizon already carries one transition: 0.9*0.10 + 0.1*(-0.05).
    assert model.expected_return(start, 1) == pytest.approx(0.085)
    # It must not be the undiscounted start-state mean of 0.10.
    assert model.expected_return(start, 1) != pytest.approx(start @ model.means[:, 0])


def test_simulated_paths_average_to_the_model_expectation(fitted):
    start = fitted.filter(OBSERVATIONS)[-1]
    closed_form = fitted.expected_return(start, 21)
    simulated = fitted.simulate_total_return(start, 21, paths=40_000, seed=11).mean()
    assert simulated == pytest.approx(closed_form, abs=5e-3)


def test_band_is_reproducible_and_ordered(fitted):
    start = fitted.filter(OBSERVATIONS)[-1]
    first = fitted.band(start, 21, paths=2_000, seed=3)
    second = fitted.band(start, 21, paths=2_000, seed=3)
    assert first == second
    low, high = first
    assert low < high
    # A longer horizon widens the band.
    wider = fitted.band(start, 63, paths=2_000, seed=3)
    assert wider[1] - wider[0] > high - low


def test_non_finite_observations_fail_loudly():
    broken = OBSERVATIONS.copy()
    broken[100, 0] = np.nan
    with pytest.raises(DataError):
        hmm.fit(broken)


def test_constant_observations_fail_loudly():
    constant = np.ones((200, 2))
    with pytest.raises(DataError):
        hmm.fit(constant)


def test_too_short_series_fails_loudly():
    with pytest.raises(DataError):
        hmm.fit(OBSERVATIONS[:10])


def test_filter_rejects_a_bad_parameter_shape():
    with pytest.raises(DataError):
        hmm.GaussianHMM(
            weights=np.array([1.0, 0.0]),
            transition=np.eye(2),
            means=np.zeros((2, 1)),
            covariances=np.eye(2),
        )


def test_simulation_clamps_a_short_cumulative_row():
    """A cumulative row that does not reach 1 must not index past the last state.

    A row can sum to a hair under 1 through rounding, and a backup path would
    otherwise raise IndexError instead of the classifier withholding a market.
    """
    model = hmm.GaussianHMM(
        weights=np.array([0.5, 0.4]),
        transition=np.array([[0.5, 0.4], [0.5, 0.4]]),
        means=np.array([[0.01, 0.0], [-0.01, 0.0]]),
        covariances=np.array([np.eye(2), np.eye(2)]),
    )
    start = np.array([0.5, 0.4])
    totals = model.simulate_total_return(start, 4, paths=2_000, seed=9)
    assert totals.shape == (2_000,)
    assert np.all(np.isfinite(totals))
