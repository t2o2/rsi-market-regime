"""Per-market scoring: the forward target, the no-regime benchmark, CRPS and RFS.

Three definitions are load-bearing and stated once here:

**Target.** Scope spec v0.6 §4 fixes ``y_t`` at the log return from the origin's
next close through the close ``h + 1`` sessions after it, so a scored window is
``horizon + target_lag`` sessions long and the last 22 sessions of a segment are
purged before each cut. That is the next-close execution convention: the record
published after ``t`` is actionable at the ``t+1`` close, and the return it
claims is measured from there.

**Realised volatility.** ``realised_window_volatility`` is the annualised RMS of
the daily returns *inside* each origin's target window, the same definition the
classifier uses for RV21 (no de-meaning). C3 compares its mean across states;
the standard deviation of the monthly returns themselves would mix mean changes
into a volatility test.

**Spread.** The only published band is the HMM simulation's 10-90 percentile, so
the candidate's Gaussian spread is ``(p90 - p10) / 2.5631`` even when the
headline estimate is the historical one (eval loop §1.1).

**Benchmark.** ``N(mu_0(t), sigma_0(t)^2)`` from the forward windows that had
elapsed by ``t``, with a floor on the sample size so an early, nearly empty
benchmark cannot produce a wildly narrow band and a fake RFS.

The headline estimator is chosen per market on the training segment only, from
outcomes whose windows matured by 2014-12-31, and then frozen (eval loop §3
epoch 0, scope v0.6 Q9). The judgment-window RFS of both estimators is computed
and reported as a diagnostic but never sets the headline: choosing there would
select on the data the verdict is measured against.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date

import numpy as np

from ..sources import DataError
from . import samples, stats
from .labels import MarketLabels
from .policy import Policy

# (p90 - p10) of a Gaussian is 2 * 1.2815515655446004.
BAND_TO_SIGMA = 2.5631031310892008

MODEL = "exp_ret_1m"
HISTORICAL = "hist_ret_1m_label"
ESTIMATORS = (MODEL, HISTORICAL)


@dataclass
class MarketScore:
    """One market's scored daily series and its headline choice."""

    market: str
    horizon: int
    lag: int
    annualisation: float
    dates: tuple[date, ...]
    labels: np.ndarray
    p_bull: np.ndarray
    p_bear: np.ndarray
    p_turbulent: np.ndarray
    confidence: np.ndarray
    ambiguous: np.ndarray
    m_model: np.ndarray
    m_hist: np.ndarray
    p10: np.ndarray
    p90: np.ndarray
    y: np.ndarray
    returns: np.ndarray
    benchmark_mu: np.ndarray
    benchmark_sigma: np.ndarray
    spread: np.ndarray
    headline: str = MODEL
    selection: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    @property
    def m_headline(self) -> np.ndarray:
        return self.m_model if self.headline == MODEL else self.m_hist

    def estimator(self, name: str) -> np.ndarray:
        return self.m_model if name == MODEL else self.m_hist

    def eligible(self, estimator: str | None = None) -> np.ndarray:
        """Where a CRPS can be computed for that estimator against the benchmark."""
        candidate = self.m_headline if estimator is None else self.estimator(estimator)
        return (
            np.isfinite(candidate)
            & np.isfinite(self.spread)
            & (self.spread > 0.0)
            & np.isfinite(self.y)
            & np.isfinite(self.benchmark_mu)
            & np.isfinite(self.benchmark_sigma)
        )

    def crps(self, estimator: str | None = None) -> np.ndarray:
        """CRPS of one estimator, NaN where it cannot be scored."""
        candidate = self.m_headline if estimator is None else self.estimator(estimator)
        out = np.full(len(self.dates), np.nan)
        valid = self.eligible(estimator)
        if valid.any():
            out[valid] = stats.gaussian_crps(
                candidate[valid], self.spread[valid], self.y[valid]
            )
        return out

    def benchmark_crps(self) -> np.ndarray:
        """CRPS of the no-regime benchmark, NaN where it cannot be scored."""
        out = np.full(len(self.dates), np.nan)
        valid = self.eligible()
        if valid.any():
            out[valid] = stats.gaussian_crps(
                self.benchmark_mu[valid], self.benchmark_sigma[valid], self.y[valid]
            )
        return out

    def rfs(self, mask: np.ndarray, estimator: str | None = None) -> float | None:
        """RFS over a sample mask, or ``None`` when the sample is empty."""
        candidate = self.crps(estimator)
        benchmark = self.benchmark_crps()
        chosen = mask & np.isfinite(candidate) & np.isfinite(benchmark)
        if chosen.sum() == 0:
            return None
        return stats.rfs_score(candidate[chosen], benchmark[chosen])


def _column(records, name: str, dtype=float) -> np.ndarray:
    values = [getattr(record, name) for record in records]
    if dtype is bool:
        return np.array(values, dtype=bool)
    if dtype is str:
        return np.array(["" if value is None else str(value) for value in values])
    return np.array(
        [np.nan if value is None else float(value) for value in values], dtype=float
    )


def score_market(labels: MarketLabels, policy: Policy) -> MarketScore:
    """Build the scored daily series for one market's finished label run."""
    if labels.status != "SCORED" or not labels.records:
        raise DataError(f"{labels.market}: cannot score a run with no published records")
    records = labels.records
    horizon = records[0].horizon_days
    if horizon != policy.horizon(labels.market):
        raise DataError(
            f"{labels.market}: records carry a {horizon}-session horizon, the policy "
            f"says {policy.horizon(labels.market)}"
        )
    dates = tuple(record.as_of_date for record in records)
    if len(labels.returns) != len(dates):
        raise DataError(f"{labels.market}: returns and published dates disagree in length")
    score = MarketScore(
        market=labels.market,
        horizon=horizon,
        lag=policy.target_lag,
        annualisation=policy.market_spec(labels.market).annualisation,
        dates=dates,
        labels=_column(records, "label", str),
        p_bull=_column(records, "p_bull"),
        p_bear=_column(records, "p_bear"),
        p_turbulent=_column(records, "p_turbulent"),
        confidence=_column(records, "confidence"),
        ambiguous=_column(records, "ambiguous", bool),
        m_model=_column(records, "exp_ret_1m"),
        m_hist=_column(records, "hist_ret_1m_label"),
        p10=_column(records, "ret_1m_p10"),
        p90=_column(records, "ret_1m_p90"),
        y=samples.forward_returns(labels.returns, horizon, lag=policy.target_lag),
        returns=np.asarray(labels.returns, dtype=float),
        benchmark_mu=np.empty(0),
        benchmark_sigma=np.empty(0),
        spread=(_column(records, "ret_1m_p90") - _column(records, "ret_1m_p10")) / BAND_TO_SIGMA,
        notes=list(labels.notes),
    )
    score.benchmark_mu, score.benchmark_sigma = stats.expanding_moments(
        score.y,
        horizon=horizon,
        lag=policy.target_lag,
        minimum=policy.thresholds.minimum_benchmark_windows,
    )
    score.headline, score.selection = choose_headline(score, policy)
    return score


def choose_headline(score: MarketScore, policy: Policy) -> tuple[str, dict]:
    """Pick the headline estimator on the selection segment; never on the hold-out."""
    selection_mask = samples.purged_origins(
        score.dates,
        horizon=score.horizon,
        lag=score.lag,
        start=policy.evaluation_from,
        end=policy.selection_end,
    )
    test_mask = samples.purged_origins(
        score.dates,
        horizon=score.horizon,
        lag=score.lag,
        start=policy.test.start,
        end=policy.test.end,
    )
    rfs = {
        estimator: score.rfs(selection_mask, estimator)
        for estimator in policy.headline_candidates
    }
    test_rfs = {
        estimator: score.rfs(test_mask, estimator)
        for estimator in policy.headline_candidates
    }
    available = {name: value for name, value in rfs.items() if value is not None}
    detail = {
        "rule": policy.headline_selection,
        "segment": policy.selection.name,
        "segment_start": policy.evaluation_from.isoformat(),
        "segment_end": policy.selection_end.isoformat(),
        "origins": int(selection_mask.sum()),
        "rfs": {name: _round(value) for name, value in rfs.items()},
        "test_rfs": {name: _round(value) for name, value in test_rfs.items()},
        "test_origins": int(test_mask.sum()),
        "fallback": None,
    }
    if not available:
        detail["fallback"] = "no estimator had a scored selection sample; kept the model estimate"
        chosen = MODEL
    else:
        chosen = max(available, key=available.get)
    detail["chosen"] = chosen
    other = [name for name in policy.headline_candidates if name != chosen]
    detail["alternative"] = other[0] if other else None
    detail["alternative_would_differ"] = bool(
        other
        and detail["test_rfs"].get(other[0]) is not None
        and detail["test_rfs"].get(chosen) is not None
        and detail["test_rfs"][other[0]] > detail["test_rfs"][chosen]
    )
    return chosen, detail


def _round(value: float | None) -> float | None:
    return None if value is None else float(round(value, 10))


DAILY_COLUMNS = (
    "as_of_date",
    "market",
    "label",
    "p_bull",
    "p_bear",
    "p_turbulent",
    "confidence",
    "ambiguous",
    "horizon_days",
    "headline_estimator",
    "m_headline",
    "spread",
    "benchmark_mu",
    "benchmark_sigma",
    "y_1m",
    "crps_headline",
    "crps_model",
    "crps_historical",
    "crps_benchmark",
    "scored",
)


def daily_rows(score: MarketScore) -> list[dict]:
    """The immutable daily artifact (eval loop §2.3), one row per (date, market)."""
    headline = score.crps()
    model = score.crps(MODEL)
    historical = score.crps(HISTORICAL)
    benchmark = score.benchmark_crps()
    m_headline = score.m_headline
    rows = []
    for index, day in enumerate(score.dates):
        rows.append(
            {
                "as_of_date": day.isoformat(),
                "market": score.market,
                "label": score.labels[index],
                "p_bull": _float(score.p_bull[index]),
                "p_bear": _float(score.p_bear[index]),
                "p_turbulent": _float(score.p_turbulent[index]),
                "confidence": _float(score.confidence[index]),
                "ambiguous": "true" if score.ambiguous[index] else "false",
                "horizon_days": str(score.horizon),
                "headline_estimator": score.headline,
                "m_headline": _float(m_headline[index]),
                "spread": _float(score.spread[index]),
                "benchmark_mu": _float(score.benchmark_mu[index]),
                "benchmark_sigma": _float(score.benchmark_sigma[index]),
                "y_1m": _float(score.y[index]),
                "crps_headline": _float(headline[index]),
                "crps_model": _float(model[index]),
                "crps_historical": _float(historical[index]),
                "crps_benchmark": _float(benchmark[index]),
                "scored": "true" if score.eligible().any() and np.isfinite(headline[index]) else "false",
            }
        )
    return rows


def _float(value: float) -> str:
    return "" if value is None or not np.isfinite(value) else format(float(value), ".17g")


def daily_text(rows: list[dict]) -> str:
    lines = [",".join(DAILY_COLUMNS)]
    for row in rows:
        lines.append(",".join(str(row[column]) for column in DAILY_COLUMNS))
    return "\n".join(lines) + "\n"


def daily_hash(rows: list[dict]) -> str:
    return hashlib.sha256(daily_text(rows).encode("utf-8")).hexdigest()


def monthly_mask(score: MarketScore) -> np.ndarray:
    """Non-overlapping month-end origins with a matured window (scope §4 rules)."""
    eligible = (
        samples.month_end_mask(score.dates)
        & samples.matured_mask(len(score.dates), horizon=score.horizon, lag=score.lag)
        & np.isfinite(score.y)
    )
    kept = samples.non_overlapping(np.flatnonzero(eligible), spacing=score.horizon)
    mask = np.zeros(len(score.dates), dtype=bool)
    mask[kept] = True
    return mask


def realised_window_volatility(score: MarketScore) -> np.ndarray:
    """Annualised RMS of the daily returns inside each origin's target window.

    ``y_t`` sums ``returns[t+lag+1 .. t+lag+horizon]``, so that is the window
    whose volatility is realised. NaN where the window has not matured.
    """
    returns = np.asarray(score.returns, dtype=float)
    length = len(score.dates)
    result = np.full(length, np.nan)
    first = score.lag + 1
    stop = score.lag + score.horizon + 1
    for index in range(length):
        if index + stop > length:
            continue
        window = returns[index + first : index + stop]
        if len(window) != score.horizon or not np.all(np.isfinite(window)):
            continue
        result[index] = float(np.sqrt(score.annualisation * np.mean(window**2)))
    return result
