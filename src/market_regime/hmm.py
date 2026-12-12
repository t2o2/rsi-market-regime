"""A small, deterministic Gaussian hidden Markov model.

The v1 taxonomy fits a three-state HMM to each market's daily vector
``x_t = [r_t, ln RV21_t]`` with full-covariance Gaussian emissions (spec §2).
This module holds only the numeric core:

- a multi-start EM fit from a fixed set of seeds, so refits are reproducible;
- the causal forward filter, which is the only posterior the taxonomy may use;
- the model-implied 1-month return and its simulated band.

No smoothed posterior is exposed. Smoothed probabilities look ahead (spec §2),
so keeping them out of the public surface is a look-ahead guard, not an
omission.

Emissions are fitted in standardised units for conditioning and converted back
to the observation units before they are returned. EM for a Gaussian HMM is
equivariant under an invertible affine map of the observations, so this changes
the arithmetic, not the fitted model.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .sources import DataError

# Ten fixed seeds, so a refit with the same data yields the same model (§2).
DEFAULT_SEEDS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
# EM stops when every seed's relative log-likelihood gain falls below
# DEFAULT_TOL, or at DEFAULT_MAX_ITER. The cap matters: a state can slide
# towards a near-degenerate fit and keep the likelihood creeping by a few
# hundredths per iteration forever, and a bounded, deterministic number of
# iterations is worth more than the last 1e-3 of likelihood.
DEFAULT_MAX_ITER = 100
DEFAULT_TOL = 1e-5
# Added to every fitted covariance diagonal, in standardised units. Keeps a
# state from collapsing onto a single point on a quiet stretch of history.
DEFAULT_REGULARISATION = 1e-6
# Fixed base for the band's simulated paths, so the band for a date is stable
# across runs and across refits (§3).
BAND_SEED = 20260101
BAND_PATHS = 10_000


@dataclass(frozen=True)
class GaussianHMM:
    """A Gaussian hidden Markov model with full-covariance emissions."""

    weights: np.ndarray
    transition: np.ndarray
    means: np.ndarray
    covariances: np.ndarray
    log_likelihood: float = float("nan")

    def __post_init__(self) -> None:
        states = self.weights.shape[0]
        dimensions = self.means.shape[1] if self.means.ndim == 2 else -1
        valid = (
            self.weights.shape == (states,)
            and self.transition.shape == (states, states)
            and self.means.shape == (states, dimensions)
            and self.covariances.shape == (states, dimensions, dimensions)
        )
        if not valid:
            raise DataError("HMM parameter shapes are inconsistent")
        for array in (self.weights, self.transition, self.means, self.covariances):
            if not np.all(np.isfinite(array)):
                raise DataError("HMM parameters must be finite")

    @property
    def states(self) -> int:
        return int(self.weights.shape[0])

    @property
    def dimensions(self) -> int:
        return int(self.means.shape[1])

    def log_emissions(self, observations: np.ndarray) -> np.ndarray:
        """Log Gaussian density of each observation under each state, ``(T, K)``."""
        return _log_emissions(
            _observations(observations),
            self.means[None, ...],
            self.covariances[None, ...],
        )[0]

    def filter(self, observations: np.ndarray) -> np.ndarray:
        """Filtered state probabilities ``p(s_t | x_{1:t})``, one row per day.

        Only ever reads observations up to the row it returns, so a truncated
        input reproduces the leading rows exactly.
        """
        observations = _observations(observations)
        log_density = self.log_emissions(observations)
        shift = log_density.max(axis=1)
        density = np.exp(log_density - shift[:, None])
        alpha, _ = _forward(
            density[None, ...],
            self.weights[None, ...],
            self.transition[None, ...],
        )
        return alpha[0]

    def occupancy(self, start: np.ndarray, horizon: int) -> np.ndarray:
        """Expected state distribution on each of the next ``horizon`` days.

        Row ``k - 1`` is ``start @ A**k``, matching the spec's
        ``sum_{k=1..h} (p_t · A^k) · mu_r``.
        """
        if horizon < 1:
            raise ValueError("horizon must be positive")
        distribution = np.asarray(start, dtype=float)
        rows = np.empty((horizon, distribution.shape[0]))
        for step in range(horizon):
            distribution = distribution @ self.transition
            rows[step] = distribution
        return rows

    def expected_return(self, start: np.ndarray, horizon: int) -> float:
        """Model-implied expected cumulative log return over ``horizon`` days."""
        occupancy = self.occupancy(start, horizon)
        return float((occupancy @ self.means[:, 0]).sum())

    def simulate_total_return(
        self, start: np.ndarray, horizon: int, *, paths: int, seed: int
    ) -> np.ndarray:
        """Cumulative log returns of ``paths`` fixed-seed simulated paths."""
        rng = np.random.default_rng(seed)
        cumulative = _cumulative(self.transition)
        uniform = rng.random((paths, 1))
        states = np.minimum(
            (uniform > _cumulative(np.asarray(start, dtype=float))[None, :]).sum(axis=1),
            self.states - 1,
        )
        total = np.zeros(paths)
        deviations = np.sqrt(np.diagonal(self.covariances, axis1=1, axis2=2)[:, 0])
        for _ in range(horizon):
            uniform = rng.random(paths)
            # The clamp guards the case where a cumulative row sums to a hair
            # under 1 and the draw lands above it; without it the gather indexes
            # state K, which is an IndexError rather than a withheld market.
            states = np.minimum(
                (uniform[:, None] > cumulative[states]).sum(axis=1), self.states - 1
            )
            total += self.means[states, 0] + deviations[states] * rng.standard_normal(paths)
        return total

    def band(
        self, start: np.ndarray, horizon: int, *, paths: int = BAND_PATHS, seed: int = BAND_SEED
    ) -> tuple[float, float]:
        """The 10th and 90th percentile of the simulated 1-month return."""
        total = self.simulate_total_return(start, horizon, paths=paths, seed=seed)
        low, high = np.percentile(total, [10.0, 90.0])
        return float(low), float(high)

    def reordered(self, order: tuple[int, ...]) -> GaussianHMM:
        """The same model with latent states permuted into ``order``."""
        order = tuple(order)
        if sorted(order) != list(range(self.states)):
            raise ValueError("order must be a permutation of the states")
        index = np.asarray(order)
        return GaussianHMM(
            weights=self.weights[index],
            transition=self.transition[np.ix_(index, index)],
            means=self.means[index],
            covariances=self.covariances[index],
            log_likelihood=self.log_likelihood,
        )


def name_states(model: GaussianHMM) -> tuple[int, int, int]:
    """State indices as ``(bull, bear, turbulent)``, per the spec's naming rule.

    The state with the highest mean ``ln RV21`` is ``TURBULENT``; of the other
    two, the state with the higher mean ``r`` is ``BULL``. The rule depends only
    on the fitted parameters, so it holds across refits without carrying state
    identities forward.
    """
    if model.states != 3:
        raise ValueError("the v1 taxonomy names exactly three states")
    turbulent = int(np.argmax(model.means[:, 1]))
    remaining = [state for state in range(3) if state != turbulent]
    bull = max(remaining, key=lambda state: model.means[state, 0])
    bear = remaining[0] if remaining[0] != bull else remaining[1]
    return bull, bear, turbulent


def canonical(model: GaussianHMM) -> GaussianHMM:
    """The model with states ordered ``BULL, BEAR, TURBULENT``."""
    return model.reordered(name_states(model))


def fit(
    observations: np.ndarray,
    *,
    states: int = 3,
    seeds: tuple[int, ...] = DEFAULT_SEEDS,
    max_iter: int = DEFAULT_MAX_ITER,
    tol: float = DEFAULT_TOL,
    regularisation: float = DEFAULT_REGULARISATION,
) -> GaussianHMM:
    """Fit by EM from every seed and keep the highest-likelihood run."""
    observations = _observations(observations)
    if states < 2:
        raise ValueError("states must be at least 2")
    if len(seeds) < 1:
        raise ValueError("at least one seed is required")
    if len(observations) < 5 * states:
        raise DataError(
            f"HMM needs at least {5 * states} observations to estimate {states} states; "
            f"got {len(observations)}"
        )
    centre = observations.mean(axis=0)
    scale = observations.std(axis=0)
    if np.any(scale <= 0) or not np.all(np.isfinite(scale)):
        raise DataError("observations do not vary; the HMM cannot be identified")
    standardised = (observations - centre) / scale
    parameters = _initialise(standardised, states, seeds, regularisation)
    fitted, log_likelihood = _em(standardised, parameters, max_iter, tol, regularisation)
    best = int(np.argmax(log_likelihood))
    means = fitted.means[best] * scale + centre
    covariances = fitted.covariances[best] * scale[:, None] * scale[None, :]
    model = GaussianHMM(
        weights=fitted.weights[best],
        transition=fitted.transition[best],
        means=means,
        covariances=covariances,
        log_likelihood=float(log_likelihood[best]),
    )
    sign, _ = np.linalg.slogdet(model.covariances)
    if np.any(sign <= 0):
        raise DataError("HMM fit produced a covariance that is not positive definite")
    return model


def _observations(observations: np.ndarray) -> np.ndarray:
    array = np.asarray(observations, dtype=float)
    if array.ndim != 2 or array.shape[0] < 1 or array.shape[1] < 1:
        raise DataError("observations must be a non-empty 2-D array")
    if not np.all(np.isfinite(array)):
        raise DataError("observations contain a non-finite value")
    return array


def _log_emissions(observations, means, covariances) -> np.ndarray:
    """``(B, T, K)`` log densities."""
    sign, log_determinant = np.linalg.slogdet(covariances)
    if np.any(sign <= 0):
        raise DataError("HMM covariance is not positive definite")
    inverse = np.linalg.inv(covariances)
    difference = observations[None, :, None, :] - means[:, None, :, :]
    quadratic = np.einsum("btki,bkij,btkj->btk", difference, inverse, difference, optimize=True)
    dimensions = observations.shape[1]
    return -0.5 * (dimensions * np.log(2 * np.pi) + log_determinant[:, None, :] + quadratic)


def _forward(density, weights, transition):
    """Scaled forward recursion. ``density`` is ``(B, T, K)`` in linear units."""
    batch, length, states = density.shape
    alpha = np.empty((batch, length, states))
    scale = np.empty((batch, length))
    current = weights * density[:, 0, :]
    total = current.sum(axis=1)
    if np.any(total <= 0):
        raise DataError("forward filter collapsed: an observation has zero probability")
    alpha[:, 0, :] = current / total[:, None]
    scale[:, 0] = total
    for step in range(1, length):
        current = np.matmul(alpha[:, step - 1, :][:, None, :], transition)[:, 0, :]
        current *= density[:, step, :]
        total = current.sum(axis=1)
        alpha[:, step, :] = current / total[:, None]
        scale[:, step] = total
    # Checked once, after the pass: a zero or non-finite scale means the filter
    # collapsed, and `alpha` is already unusable, so failing here loses nothing.
    if not np.all(scale > 0):
        raise DataError("forward filter collapsed: an observation has zero probability")
    return alpha, scale


def _cumulative(rows: np.ndarray) -> np.ndarray:
    """Row-wise cumulative sums with the last entry pinned to exactly one."""
    cumulative = np.cumsum(rows, axis=-1)
    if cumulative.shape[-1]:
        cumulative[..., -1] = 1.0
    return cumulative


def _backward(density, transition, scale):
    batch, length, states = density.shape
    beta = np.empty((batch, length, states))
    beta[:, length - 1, :] = 1.0
    for step in range(length - 2, -1, -1):
        weighted = (density[:, step + 1, :] * beta[:, step + 1, :])[:, :, None]
        beta[:, step, :] = (transition @ weighted)[:, :, 0] / scale[:, None, step + 1]
    return beta


def _initialise(observations, states, seeds, regularisation):
    """One random responsibility draw per seed, converted by one M-step."""
    length, dimensions = observations.shape
    batch = len(seeds)
    responsibilities = np.empty((batch, length, states))
    for index, seed in enumerate(seeds):
        rng = np.random.default_rng(seed)
        responsibilities[index] = rng.dirichlet(np.ones(states), size=length)
    weights = responsibilities[:, 0, :].copy()
    weights /= weights.sum(axis=1, keepdims=True)
    transition = np.einsum("bti,btj->bij", responsibilities[:, :-1], responsibilities[:, 1:])
    transition /= transition.sum(axis=2, keepdims=True)
    means, covariances = _emission_parameters(observations, responsibilities, regularisation)
    return _Parameters(weights, transition, means, covariances)


@dataclass
class _Parameters:
    weights: np.ndarray
    transition: np.ndarray
    means: np.ndarray
    covariances: np.ndarray


def _emission_parameters(observations, responsibilities, regularisation):
    batch, length, states = responsibilities.shape
    dimensions = observations.shape[1]
    total = responsibilities.sum(axis=1)
    if np.any(total <= 0):
        raise DataError("HMM fit collapsed: a state has no responsibility")
    means = np.einsum("btk,td->bkd", responsibilities, observations) / total[:, :, None]
    difference = observations[None, :, None, :] - means[:, None, :, :]
    covariances = np.einsum(
        "btk,btki,btkj->bkij", responsibilities, difference, difference, optimize=True
    ) / total[:, :, None, None]
    covariances += regularisation * np.eye(dimensions)[None, None, :, :]
    return means, covariances


def _em(observations, parameters, max_iter, tol, regularisation):
    """Batched Baum-Welch. Every seed advances together until all have settled."""
    log_likelihood = np.full(parameters.weights.shape[0], -np.inf)
    for _ in range(max_iter):
        log_density = _log_emissions(observations, parameters.means, parameters.covariances)
        shift = log_density.max(axis=2)
        density = np.exp(log_density - shift[:, :, None])
        alpha, scale = _forward(density, parameters.weights, parameters.transition)
        beta = _backward(density, parameters.transition, scale)
        gamma = alpha * beta
        gamma /= gamma.sum(axis=2, keepdims=True)
        weighted = density[:, 1:, :] * beta[:, 1:, :]
        xi = (
            alpha[:, :-1, :, None]
            * parameters.transition[:, None, :, :]
            * weighted[:, :, None, :]
            / scale[:, 1:, None, None]
        ).sum(axis=1)
        totals = xi.sum(axis=2, keepdims=True)
        if np.any(totals <= 0):
            raise DataError("HMM fit collapsed: no state transition has support")
        means, covariances = _emission_parameters(observations, gamma, regularisation)
        parameters = _Parameters(
            weights=gamma[:, 0, :].copy(),
            transition=xi / totals,
            means=means,
            covariances=covariances,
        )
        parameters.weights /= parameters.weights.sum(axis=1, keepdims=True)
        updated = np.log(scale).sum(axis=1) + shift.sum(axis=1)
        improvement = updated - log_likelihood
        log_likelihood = updated
        if np.all(np.abs(improvement) < tol * np.maximum(1.0, np.abs(log_likelihood))):
            break
    return parameters, log_likelihood
