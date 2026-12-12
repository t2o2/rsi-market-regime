"""Walk-forward regime labels and the 1-month return expectation (spec §2-§3).

One 3-state Gaussian HMM per market, refitted on the first session of every
month on an expanding window that stops at that session. Every published number
for date ``t`` is computed from data up to ``t``:

- the parameters come from the last refit, which used data up to its own month
  start;
- probabilities are *filtered*, never smoothed;
- the model-implied expectation reads the filtered distribution at ``t`` and the
  fitted transition matrix;
- the historical-by-regime expectation counts only forward windows that had
  fully elapsed by ``t``.

The taxonomy's persistence rule, confidence and ``ambiguous`` flag are applied
here too. Thresholds are configuration, fixed in advance; nothing in this module
tunes them against the data.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import date, datetime

import numpy as np

from . import hmm
from .features import Metric, Observations, observations
from .markets import SESSION_RULES, SessionRule, expected_sessions
from .sources import DataError, Series
from .storage import CsvStore

# Canonical state order everywhere outside the HMM core: 0 BULL, 1 BEAR, 2 TURBULENT.
LABELS = ("BULL", "BEAR", "TURBULENT")
BULL, BEAR, TURBULENT = 0, 1, 2

# Bumped when the taxonomy or the code that applies it changes.
MODEL_RELEASE = "mr-v0.1.0"

# A market's stored sessions are checked against the sessions ingestion promised.
# A gap wider than this many expected sessions, or a last print this many
# sessions behind the newest expected one, fails the market loudly (§2).
#
# The gap allowance exists for sparse feeds, which ingest no row for a session
# with no print: Brent has no UK-holiday print, and its first years carry
# sporadic publication holes, the longest being eight NYSE sessions. A broken
# feed leaves a hole of hundreds of sessions, so ten still separates the two.
MAX_GAP_SESSIONS = 10
STALE_SESSIONS = 3

# Seed arithmetic for the band, so a (market, date) pair always draws the same
# paths and a later refit cannot silently change a published band.
BAND_SEED = 20260101
_BAND_MULTIPLIER = 1_000_003
_BAND_MARKET_STRIDE = 7919


@dataclass(frozen=True)
class MarketSpec:
    """One labelled market and the HMM it needs."""

    market: str
    series: Series
    # The ingestion entry that owns the trading calendar and publication lag.
    calendar_series: Series
    metric: Metric
    window: int
    annualisation: float
    horizon: int
    minimum_history_years: int

    @property
    def sparse(self) -> bool:
        return self.series in (Series.GOLD, Series.OIL)


# The seven-market universe of spec §1. MARK-2 does not ingest Bitcoin: its
# series are retired in `sources.Series` and no market entry fetches them, so
# `BTC` is defined here and excluded from the runnable default until ingestion
# returns. See the README's method section and the issue's note on the gap.
BTC = MarketSpec(
    market="BTC",
    series=Series.BTC,
    calendar_series=Series.BTC,
    metric=Metric.PRICE,
    window=30,
    annualisation=365.0,
    horizon=30,
    minimum_history_years=3,
)

MARKETS: tuple[MarketSpec, ...] = (
    MarketSpec("US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 5),
    MarketSpec("UST10Y", Series.BOND_RETURN, Series.YIELD, Metric.RETURN, 21, 252.0, 21, 5),
    MarketSpec("USD", Series.USD, Series.USD, Metric.PRICE, 21, 252.0, 21, 5),
    MarketSpec("GOLD", Series.GOLD, Series.GOLD, Metric.PRICE, 21, 252.0, 21, 5),
    MarketSpec("OIL", Series.OIL, Series.OIL, Metric.PRICE, 21, 252.0, 21, 5),
    MarketSpec("COMMOD", Series.COMMOD, Series.COMMOD, Metric.PRICE, 21, 252.0, 21, 5),
)

MARKET_BY_NAME = {spec.market: spec for spec in MARKETS}

# Markets MARK-2 actually ingests, and therefore the default universe.
INGESTED = tuple(spec.market for spec in MARKETS)


@dataclass(frozen=True)
class Config:
    """Frozen thresholds. The digest of this object identifies the model version."""

    states: int = 3
    seeds: tuple[int, ...] = hmm.DEFAULT_SEEDS
    max_iter: int = hmm.DEFAULT_MAX_ITER
    tol: float = hmm.DEFAULT_TOL
    entry_probability: float = 0.6
    confirm_closes: int = 3
    ambiguous_below: float = 0.5
    band_paths: int = hmm.BAND_PATHS

    def as_dict(self) -> dict:
        return {
            "states": self.states,
            "seeds": list(self.seeds),
            "max_iter": self.max_iter,
            "tol": self.tol,
            "entry_probability": self.entry_probability,
            "confirm_closes": self.confirm_closes,
            "ambiguous_below": self.ambiguous_below,
            "band_paths": self.band_paths,
        }

    @property
    def model_version(self) -> str:
        payload = json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]
        return f"{MODEL_RELEASE}+{digest}"


DEFAULT_CONFIG = Config()


@dataclass(frozen=True)
class Record:
    """One market's row for one date (spec §3)."""

    as_of_date: date
    market: str
    label: str
    confidence: float
    ambiguous: bool
    p_bull: float
    p_bear: float
    p_turbulent: float
    days_in_regime: int
    previous_label: str | None
    exp_ret_1m: float
    ret_1m_p10: float
    ret_1m_p90: float
    hist_ret_1m_label: float | None
    hist_n_label: int
    horizon_days: int
    close: float | None
    model_version: str
    fit_date: date

    # MARK-5 owns these three: they describe the publication, not the model, so
    # `label_market` leaves them unset and `signal.stamp` fills them in.
    # `headline_estimator` and `forecast_validated` come from the latest MARK-4
    # report, which does not exist yet; they are never guessed here.
    headline_estimator: str | None = None
    forecast_validated: bool | None = None
    published_at: datetime | None = None


# Spec §3's field order, which is what the published files use. It is written out
# rather than read off the dataclass because a dataclass has to put defaults last,
# and §3 orders the three publication fields differently.
FIELDS = (
    "as_of_date", "market", "label", "confidence", "ambiguous",
    "p_bull", "p_bear", "p_turbulent", "days_in_regime", "previous_label",
    "exp_ret_1m", "ret_1m_p10", "ret_1m_p90", "hist_ret_1m_label", "hist_n_label",
    "headline_estimator", "forecast_validated", "horizon_days", "close",
    "model_version", "fit_date", "published_at",
)
assert set(FIELDS) == set(Record.__dataclass_fields__), "FIELDS must cover the record"


@dataclass
class MarketLabels:
    """A completed run for one market."""

    market: str
    records: list[Record] = field(default_factory=list)
    refits: int = 0
    notes: list[str] = field(default_factory=list)

    def __len__(self) -> int:
        return len(self.records)


def add_years(day: date, years: int) -> date:
    """``day`` shifted by whole years, folding 29 February onto the 28th."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def refit_plan(dates: tuple[date, ...], minimum_history_years: int) -> list[int]:
    """Indices of the first session of each month once enough history exists.

    The first fit needs ``minimum_history_years`` of data, which is what sets the
    spec's "Evaluation from" date. One refit happens per calendar month after
    that, so the plan depends only on the dates themselves.
    """
    if not dates:
        return []
    ready_at = add_years(dates[0], minimum_history_years)
    plan: list[int] = []
    seen: set[tuple[int, int]] = set()
    for index, day in enumerate(dates):
        if day < ready_at:
            continue
        month = (day.year, day.month)
        if month in seen:
            continue
        seen.add(month)
        plan.append(index)
    return plan


def published_labels(
    probabilities: np.ndarray, *, entry_probability: float, confirm_closes: int
) -> list[int]:
    """Apply the spec's persistence rule to filtered state probabilities.

    Entering ``TURBULENT`` is immediate once its filtered probability reaches
    ``entry_probability``. Every other switch, including leaving ``TURBULENT``,
    needs the new state at or above ``entry_probability`` on ``confirm_closes``
    consecutive closes. A switch into ``TURBULENT`` is only ever made by the fast
    rule, so a sub-threshold ``TURBULENT`` does not accumulate a streak.
    """
    if len(probabilities) == 0:
        return []
    labels = [int(np.argmax(probabilities[0]))]
    pending: int | None = None
    streak = 0
    for row in probabilities[1:]:
        current = labels[-1]
        if current != TURBULENT and row[TURBULENT] >= entry_probability:
            current = TURBULENT
            pending, streak = None, 0
        else:
            candidate = int(np.argmax(row))
            if (
                candidate != current
                and candidate != TURBULENT
                and row[candidate] >= entry_probability
            ):
                streak = streak + 1 if pending == candidate else 1
                pending = candidate
                if streak >= confirm_closes:
                    current = candidate
                    pending, streak = None, 0
            else:
                pending, streak = None, 0
        labels.append(current)
    return labels


def load_observations(
    store: CsvStore,
    spec: MarketSpec,
    as_of: date,
    *,
    known_at=None,
    rule: SessionRule | None = None,
) -> tuple[Observations, dict[date, float] | None, list[str]]:
    """Read one market, validate its coverage, and build its observation vector."""
    snapshot = store.snapshot(as_of, known_at=known_at)
    rows = snapshot[spec.series]
    if not rows:
        raise DataError(f"{spec.market}: no observations through {as_of}")
    dates = tuple(sorted(rows))
    values = np.array([float(rows[day].value) for day in dates])
    notes = _check_coverage(spec, dates, as_of, rule)
    built = observations(
        dates,
        values,
        metric=spec.metric,
        window=spec.window,
        annualisation=spec.annualisation,
    )
    # Keyed by date, not by position: `observations` drops the warm-up rows, so a
    # positional slice would silently publish another day's close.
    closes = (
        {day: float(values[index]) for index, day in enumerate(dates)}
        if spec.metric is Metric.PRICE
        else None
    )
    return built, closes, notes


def _check_coverage(
    spec: MarketSpec, dates: tuple[date, ...], as_of: date, rule: SessionRule | None
) -> list[str]:
    """Fail loudly on a hole or a stale tail, rather than label across it."""
    rule = rule or SESSION_RULES[spec.calendar_series]
    expected = expected_sessions(rule, dates[0], as_of)
    if not expected:
        raise DataError(f"{spec.market}: ingestion calendar has no sessions through {as_of}")
    observed = set(dates)
    position = {day: index for index, day in enumerate(expected)}
    missing = [day for day in expected if day not in observed]
    trailing = sum(day > dates[-1] for day in expected)
    if trailing > STALE_SESSIONS:
        raise DataError(
            f"{spec.market}: stale, {trailing} sessions without a print through {as_of} "
            f"(newest observation {dates[-1]})"
        )
    notes: list[str] = []
    if spec.sparse:
        indices = [position[day] for day in dates if day in position]
        gaps = [later - earlier for earlier, later in zip(indices, indices[1:])]
        if gaps and max(gaps) > MAX_GAP_SESSIONS:
            raise DataError(
                f"{spec.market}: gap of {max(gaps)} sessions, more than the {MAX_GAP_SESSIONS} allowed"
            )
        if missing:
            notes.append(
                f"{spec.market}: {len(missing)} of {len(expected)} sessions have no print and are omitted"
            )
    elif missing:
        raise DataError(
            f"{spec.market}: {len(missing)} missing session(s), first {missing[0]}, last {missing[-1]}"
        )
    return notes


def label_market(
    spec: MarketSpec,
    built: Observations,
    closes: dict[date, float] | None,
    *,
    config: Config = DEFAULT_CONFIG,
    notes: list[str] | None = None,
) -> MarketLabels:
    """Fit walk-forward and publish one record per labelled date."""
    plan = refit_plan(built.dates, spec.minimum_history_years)
    if not plan:
        raise DataError(
            f"{spec.market}: {len(built.dates)} observations are not enough for a "
            f"{spec.minimum_history_years}-year first fit"
        )
    models = [
        hmm.canonical(
            hmm.fit(
                built.values[: index + 1],
                states=config.states,
                seeds=config.seeds,
                max_iter=config.max_iter,
                tol=config.tol,
            )
        )
        for index in plan
    ]

    # Parameters are fixed within a month, and the filter is causal, so one pass
    # over each month's prefix reproduces the daily filtered probabilities.
    first = plan[0]
    probabilities = np.empty((len(built.dates) - first, config.states))
    active: list[int] = []
    for position, start in enumerate(plan):
        stop = plan[position + 1] if position + 1 < len(plan) else len(built.dates)
        rows = models[position].filter(built.values[:stop])
        offset = start - first
        probabilities[offset : offset + (stop - start)] = rows[start:stop]
        active.extend([position] * (stop - start))

    labels = published_labels(
        probabilities,
        entry_probability=config.entry_probability,
        confirm_closes=config.confirm_closes,
    )
    days, previous = _label_history(labels)
    dates = built.dates[first:]
    forward = _forward_returns(built.values[first:, 0], spec.horizon)
    historical = _historical_by_regime(labels, forward, spec.horizon)
    version = config.model_version
    records: list[Record] = []
    for offset, day in enumerate(dates):
        row = probabilities[offset]
        label = labels[offset]
        position = active[offset]
        model = models[position]
        low, high = model.band(
            row,
            spec.horizon,
            paths=config.band_paths,
            seed=_band_seed(spec.market, day),
        )
        confidence = float(row[label])
        records.append(
            Record(
                as_of_date=day,
                market=spec.market,
                label=LABELS[label],
                confidence=confidence,
                ambiguous=confidence < config.ambiguous_below,
                p_bull=float(row[BULL]),
                p_bear=float(row[BEAR]),
                p_turbulent=float(row[TURBULENT]),
                days_in_regime=days[offset],
                previous_label=previous[offset],
                exp_ret_1m=model.expected_return(row, spec.horizon),
                ret_1m_p10=low,
                ret_1m_p90=high,
                hist_ret_1m_label=historical.mean[offset],
                hist_n_label=historical.count[offset],
                horizon_days=spec.horizon,
                close=None if closes is None else closes[day],
                model_version=version,
                fit_date=built.dates[plan[position]],
            )
        )
    return MarketLabels(market=spec.market, records=records, refits=len(models), notes=list(notes or []))


def _band_seed(market: str, day: date) -> int:
    """A stable seed per market and date, so a published band never moves."""
    stride = INGESTED.index(market) if market in INGESTED else len(INGESTED)
    return (BAND_SEED * _BAND_MULTIPLIER + day.toordinal() + stride * _BAND_MARKET_STRIDE) % (2**63)


def _forward_returns(returns: np.ndarray, horizon: int) -> np.ndarray:
    """Cumulative log return over the ``horizon`` sessions after each date."""
    cumulative = np.concatenate([[0.0], np.cumsum(returns)])
    result = np.full(len(returns), np.nan)
    for start in range(len(returns) - horizon):
        result[start] = cumulative[start + horizon + 1] - cumulative[start + 1]
    return result


def _historical_by_regime(labels: list[int], forward: np.ndarray, horizon: int) -> "_Historical":
    """Mean realised forward return per label, over windows elapsed by each date.

    The window starting at ``t - horizon`` ends at ``t``, so it becomes countable
    at ``t`` and the sweep adds exactly one window per day.
    """
    totals = [0.0, 0.0, 0.0]
    counts = [0, 0, 0]
    mean: list[float | None] = []
    sizes: list[int] = []
    for index, label in enumerate(labels):
        source = index - horizon
        if source >= 0 and np.isfinite(forward[source]):
            earlier = labels[source]
            totals[earlier] += float(forward[source])
            counts[earlier] += 1
        mean.append(totals[label] / counts[label] if counts[label] else None)
        sizes.append(counts[label])
    return _Historical(mean=mean, count=sizes)


@dataclass(frozen=True)
class _Historical:
    mean: list[float | None]
    count: list[int]


def _label_history(labels: list[int]) -> tuple[list[int], list[str | None]]:
    """Days in the current regime, and the label before it, in one pass."""
    days: list[int] = []
    previous: list[str | None] = []
    length = 0
    before: str | None = None
    for index, label in enumerate(labels):
        if index and label != labels[index - 1]:
            length = 1
            before = LABELS[labels[index - 1]]
        else:
            length += 1
        days.append(length)
        previous.append(before)
    return days, previous


@dataclass(frozen=True)
class Summary:
    """Label behaviour over a market's published history (spec §4 B1-B4)."""

    market: str
    first: date
    last: date
    counts: dict[str, int]
    changes: int
    changes_per_year: float
    worst_year: int
    worst_year_changes: int
    regimes: int
    median_regime_days: float
    short_regime_share: float


def summary(labels: MarketLabels) -> Summary:
    """Counts, turnover and regime lengths for one market's published history."""
    records = labels.records
    if not records:
        raise DataError(f"{labels.market}: no records to summarise")
    counts = {LABELS[state]: 0 for state in range(3)}
    for record in records:
        counts[record.label] += 1
    per_year: dict[int, int] = {}
    regimes: list[int] = []
    length = 1
    for index, record in enumerate(records):
        if index == 0:
            continue
        if record.label == records[index - 1].label:
            length += 1
            continue
        regimes.append(length)
        length = 1
        per_year[record.as_of_date.year] = per_year.get(record.as_of_date.year, 0) + 1
    regimes.append(length)
    changes = sum(per_year.values())
    span = (records[-1].as_of_date - records[0].as_of_date).days / 365.25
    worst_year = max(per_year.values(), default=0)
    return Summary(
        market=labels.market,
        first=records[0].as_of_date,
        last=records[-1].as_of_date,
        counts=counts,
        changes=changes,
        changes_per_year=changes / span if span > 0 else 0.0,
        worst_year=max(per_year, key=per_year.get, default=records[0].as_of_date.year),
        worst_year_changes=worst_year,
        regimes=len(regimes),
        median_regime_days=float(np.median(regimes)),
        short_regime_share=sum(1 for days in regimes if days < 5) / len(regimes),
    )
