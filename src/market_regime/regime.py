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
import zipfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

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


# The six-market universe of spec §1: US equities, US Treasury bonds, the US
# dollar, gold, oil and commodities. MARK-16 settled the scope with no crypto, so
# every market shares one daily parameter set (21-session window and horizon,
# 252 annualisation, 5-year warm-up) and no entry needs a per-market calendar.
MARKETS: tuple[MarketSpec, ...] = (
    MarketSpec("US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 5),
    MarketSpec("UST10Y", Series.BOND_RETURN, Series.YIELD, Metric.RETURN, 21, 252.0, 21, 5),
    MarketSpec("USD", Series.USD, Series.USD, Metric.PRICE, 21, 252.0, 21, 5),
    MarketSpec("GOLD", Series.GOLD, Series.GOLD, Metric.PRICE, 21, 252.0, 21, 5),
    MarketSpec("OIL", Series.OIL, Series.OIL, Metric.PRICE, 21, 252.0, 21, 5),
    MarketSpec("COMMOD", Series.COMMOD, Series.COMMOD, Metric.PRICE, 21, 252.0, 21, 5),
)

MARKET_BY_NAME = {spec.market: spec for spec in MARKETS}

# The universe's canonical order, which the band seed strides by.
MARKET_NAMES = tuple(spec.market for spec in MARKETS)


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


def prefix_digest(values: np.ndarray) -> str:
    """A hash of a training prefix, so a cached model can prove it is the right one."""
    return hashlib.sha256(np.ascontiguousarray(values, dtype=np.float64).tobytes()).hexdigest()


@dataclass
class ModelCache:
    """Fitted monthly models, kept beside the publication they produced.

    Refitting every month of every market is what made a nightly run take over an
    hour; a cached model costs a hash comparison instead. A hit needs the fit date
    *and* a byte-identical training prefix, so a cached model is the model a fresh
    fit would produce — a revised input misses the cache and refits, which is how
    a correction still reaches the labels.
    """

    directory: Path

    def _path(self, market: str) -> Path:
        return self.directory / f"{market}.npz"

    def load(self, market: str) -> dict[date, tuple[str, hmm.GaussianHMM]]:
        """Every cached month for ``market``; an unreadable file is simply a miss.

        A cache is disposable: the fits are reproducible, so refitting is always
        correct and always possible. A truncated or corrupt ``.npz`` — a kill
        during ``save``, a full disk — must therefore not take the publication
        down with it. ``save`` replaces the file atomically, so the next run
        writes a sound one.
        """
        path = self._path(market)
        if not path.exists():
            return {}
        cached: dict[date, tuple[str, hmm.GaussianHMM]] = {}
        try:
            with np.load(path, allow_pickle=False) as data:
                for position, ordinal in enumerate(data["fit_dates"]):
                    cached[date.fromordinal(int(ordinal))] = (
                        str(data["digests"][position]),
                        hmm.GaussianHMM(
                            weights=data["weights"][position],
                            transition=data["transition"][position],
                            means=data["means"][position],
                            covariances=data["covariances"][position],
                            log_likelihood=float(data["log_likelihood"][position]),
                        ),
                    )
        except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
            return {}
        return cached

    def save(self, market: str, models: dict[date, tuple[str, hmm.GaussianHMM]]) -> None:
        """Add these months to the market's cache, keeping the ones already there.

        Upsert, not replace: a run adds the months that are new and must not throw
        away the ones it reused.
        """
        if not models:
            return
        merged = self.load(market) | models
        days = sorted(merged)
        self.directory.mkdir(parents=True, exist_ok=True)
        destination = self._path(market)
        # numpy appends .npz to a name that lacks it, so the suffix is part of the name.
        temporary = destination.with_name(f".{destination.name}.tmp.npz")
        np.savez(
            temporary,
            fit_dates=np.array([day.toordinal() for day in days], dtype=np.int64),
            digests=np.array([merged[day][0] for day in days]),
            weights=np.stack([merged[day][1].weights for day in days]),
            transition=np.stack([merged[day][1].transition for day in days]),
            means=np.stack([merged[day][1].means for day in days]),
            covariances=np.stack([merged[day][1].covariances for day in days]),
            log_likelihood=np.array([merged[day][1].log_likelihood for day in days]),
        )
        temporary.replace(destination)


def _fit_market(payload) -> tuple[str, dict[int, hmm.GaussianHMM]]:
    """Fit one market's missing months and cache them.

    Runs in a worker process, so it must be a module-level function and take
    everything it needs as arguments.
    """
    spec, values, missing, config, cache_directory = payload
    fitted: dict[int, hmm.GaussianHMM] = {}
    for index, digest, _ in missing:
        fitted[index] = hmm.canonical(
            hmm.fit(
                values[: index + 1],
                states=config.states,
                seeds=config.seeds,
                max_iter=config.max_iter,
                tol=config.tol,
            )
        )
    if cache_directory is not None and fitted:
        # Each worker owns one market's file, so this needs no lock; save() merges
        # with the months that were already cached.
        ModelCache(Path(cache_directory)).save(
            spec.market, {day: (digest, fitted[index]) for index, digest, day in missing}
        )
    return spec.market, fitted


def fit_markets(
    jobs: list[tuple[MarketSpec, Observations]],
    *,
    config: Config = DEFAULT_CONFIG,
    cache: ModelCache | None = None,
    workers: int = 1,
) -> dict[str, list[hmm.GaussianHMM]]:
    """One model per refit month per market, cached where the prefix is unchanged.

    The fits are independent across markets and are by far the expensive part of a
    publication, so with ``workers > 1`` each market is fitted in its own process.
    Every fit is the same call it would be on its own, so the result does not
    depend on ``workers``.
    """
    prepared = []
    for spec, built in jobs:
        plan = refit_plan(built.dates, spec.minimum_history_years)
        if not plan:
            raise DataError(
                f"{spec.market}: {len(built.dates)} observations are not enough for a "
                f"{spec.minimum_history_years}-year first fit"
            )
        cached = cache.load(spec.market) if cache is not None else {}
        ready: dict[int, hmm.GaussianHMM] = {}
        missing: list[tuple[int, str, date]] = []
        for index in plan:
            digest = prefix_digest(built.values[: index + 1])
            hit = cached.get(built.dates[index])
            if hit is not None and hit[0] == digest:
                ready[index] = hit[1]
            else:
                missing.append((index, digest, built.dates[index]))
        prepared.append((spec, built.values, plan, ready, missing))

    payloads = [
        (spec, values, missing, config, str(cache.directory) if cache is not None else None)
        for spec, values, _, _, missing in prepared
        if missing
    ]
    done: dict[str, dict[int, hmm.GaussianHMM]] = {}
    if payloads:
        if len(payloads) > 1 and workers > 1:
            with ProcessPoolExecutor(max_workers=min(workers, len(payloads))) as pool:
                done = dict(pool.map(_fit_market, payloads))
        else:
            done = dict(_fit_market(payload) for payload in payloads)

    fitted: dict[str, list[hmm.GaussianHMM]] = {}
    for spec, _, plan, ready, _ in prepared:
        models = {**ready, **done.get(spec.market, {})}
        fitted[spec.market] = [models[index] for index in plan]
    return fitted


def label_market(
    spec: MarketSpec,
    built: Observations,
    closes: dict[date, float] | None,
    *,
    config: Config = DEFAULT_CONFIG,
    notes: list[str] | None = None,
    models: list[hmm.GaussianHMM] | None = None,
    published: dict[date, Record] | None = None,
) -> MarketLabels:
    """Publish one record per labelled date.

    ``models`` lets a caller supply the fitted months, so they can come from the
    cache or a worker process; left out, they are fitted here.

    ``published`` holds rows that are already out. Their band is reused instead of
    simulated again: a band is fixed when the row is published (the history is
    immutable), ten thousand simulated paths per row are the largest cost in a
    recompute, and the band is a deterministic function of the probabilities and
    the model, both of which this run recomputes and compares anyway.
    """
    plan = refit_plan(built.dates, spec.minimum_history_years)
    if not plan:
        raise DataError(
            f"{spec.market}: {len(built.dates)} observations are not enough for a "
            f"{spec.minimum_history_years}-year first fit"
        )
    if models is None:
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
    elif len(models) != len(plan):
        raise ValueError(f"{spec.market}: {len(models)} models for {len(plan)} refit months")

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
        earlier = published.get(day) if published else None
        if earlier is not None and earlier.model_version == version:
            low, high = earlier.ret_1m_p10, earlier.ret_1m_p90
        else:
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
    stride = MARKET_NAMES.index(market) if market in MARKET_NAMES else len(MARKET_NAMES)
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
