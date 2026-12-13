"""The shared walk-forward estimator for the US equity sleeves.

Scope spec v0.6 §3 ("Sleeve return expectation") defines the v0.5 estimator as the
historical mean of a sleeve's forward 1-month excess return within each published
``US_EQ`` regime. This module is that estimator and the arithmetic around it: the
target panel, the point-in-time maturity rule, the two publication floors, the
disjoint-window count, and the regime cell with its band.

**Convention, and it differs from the market-level estimator.** The sleeve target
is the *simple USD total return* from the close on ``s + 1`` through the close on
``s + 22``: ``A[s+22] / A[s+1] - 1`` with ``A`` the adjusted close. The market-level
``hist_ret_1m_label`` in :mod:`market_regime.regime` averages *log* returns from
close ``s`` through close ``s + 21``. The two are deliberately not interchangeable;
the README says which estimator uses which.

**Maturity.** At the 19:00 New York run for ``t``, a window that started at ``s``
is countable only when ``s + 1 + horizon <= t`` — its exit close has been released
by the time of the run. Nothing dated after the origin close enters an estimate,
so no realised outcome from the future can move a past forecast.

**Floors.** A cell publishes only with at least ``minimum_windows`` matured
windows *and* at least ``minimum_disjoint`` disjoint ones. The two floors gate
independently. The disjoint count takes the earliest origin first and then the
next whose entry close is at or after the last selected exit close, so a cluster
of overlapping windows cannot make a cell look well supported.

Nothing here writes a scorecard; C5-C7 are in
:mod:`market_regime.harness.sleeve_scoring`.
"""

from __future__ import annotations

import hashlib
import json
from bisect import bisect_left
from dataclasses import dataclass
from datetime import date
from typing import Iterable, Mapping, Sequence

import numpy as np

from .sleeves import Sleeve
from .sources import DataError

# The three §2 regimes, in publication order. A blank label is not a regime.
REGIMES = ("BULL", "BEAR", "TURBULENT")
NO_LABEL = ""


@dataclass(frozen=True)
class SleevePolicy:
    """Every sleeve choice in one frozen object (scope spec §3 and §4 C5-C7).

    The thresholds are the spec's **ASSUMPTION** values, fixed for the judgment
    run. They are literals on purpose: nothing in this module fits, tunes or
    re-derives one from the window it is scoring. ``freeze_end`` records that the
    method and thresholds were selected on data available before 2015-01-01.
    """

    identifier: str = "v1-sleeve-historical"
    version: str = "1.0"

    # Target convention: next close through 21 intervals later.
    horizon: int = 21
    lag: int = 1

    # §3 publication floors, gating independently.
    minimum_windows: int = 30
    minimum_disjoint: int = 5

    # §4 C5: excess R2 floor and its sample/coverage floors.
    excess_r2_floor: float = 0.01
    minimum_scores: int = 24
    minimum_coverage: float = 0.50

    # §4 C6: rank IC floor, its origin floor and the cross-section minimum.
    minimum_ic: float = 0.05
    minimum_ic_origins: int = 24
    minimum_cross_section: int = 6

    # §4 C7 execution and its gate.
    cost_bps: float = 10.0
    minimum_rebalances: int = 24
    annualisation: int = 252

    judgment_start: date = date(2015, 1, 1)
    judgment_end: date = date(2020, 12, 31)
    freeze_end: date = date(2014, 12, 31)

    notes: tuple[str, ...] = (
        "The 21-session target starts at the origin's next close and ends at the "
        "close s+22, the same next-close convention as the market-level target.",
        "The v0.5 estimator is the historical mean within each published US_EQ "
        "state. The baseline pools the same matured paired windows across all "
        "three states.",
        "Thresholds and execution rules were frozen on data available before "
        "2015-01-01 and are judged on 2015-01-01 through 2020-12-31 only.",
        "A cell publishes with at least 30 matured windows and at least 5 "
        "disjoint windows; the floors gate independently.",
    )

    def __post_init__(self) -> None:
        if self.horizon < 1:
            raise DataError("the sleeve horizon must be at least one session")
        if self.lag < 0:
            raise DataError("the sleeve target lag cannot be negative")
        if self.minimum_windows < 1 or self.minimum_disjoint < 1:
            raise DataError("the sleeve publication floors must be positive")
        if not 0.0 < self.minimum_coverage <= 1.0:
            raise DataError("the coverage floor must be a share in (0, 1]")
        if self.minimum_cross_section < 2:
            raise DataError("a cross-section needs at least two sleeves")
        if self.minimum_ic_origins < 1 or self.minimum_rebalances < 1:
            raise DataError("the C6 and C7 sample floors must be positive")
        if self.cost_bps < 0:
            raise DataError("the C7 cost cannot be negative")
        if not self.freeze_end < self.judgment_start:
            raise DataError(
                "the thresholds must be frozen before the judgment window starts"
            )
        if self.judgment_end < self.judgment_start:
            raise DataError("the judgment window ends before it starts")

    @property
    def target_offset(self) -> int:
        """Sessions from an origin's close to its target's exit close."""
        return self.lag + self.horizon

    @property
    def method_version(self) -> str:
        return f"{self.identifier}+{self.digest()[:12]}"

    def as_dict(self) -> dict:
        return {
            "identifier": self.identifier,
            "version": self.version,
            "horizon_days": self.horizon,
            "target_lag_sessions": self.lag,
            "target": "simple total return A[s+lag]/A[s]-1, entry at s+1, exit at s+22",
            "estimator": "HISTORICAL_BY_REGIME",
            "minimum_windows": self.minimum_windows,
            "minimum_disjoint_windows": self.minimum_disjoint,
            "excess_r2_floor": self.excess_r2_floor,
            "minimum_scores": self.minimum_scores,
            "minimum_coverage": self.minimum_coverage,
            "minimum_ic": self.minimum_ic,
            "minimum_ic_origins": self.minimum_ic_origins,
            "minimum_cross_section": self.minimum_cross_section,
            "cost_bps": self.cost_bps,
            "minimum_rebalances": self.minimum_rebalances,
            "annualisation_sessions": self.annualisation,
            "judgment": {
                "start": self.judgment_start.isoformat(),
                "end": self.judgment_end.isoformat(),
            },
            "frozen_through": self.freeze_end.isoformat(),
            "notes": list(self.notes),
        }

    def canonical_json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


DEFAULT_POLICY = SleevePolicy()


@dataclass(frozen=True)
class SleeveAxis:
    """One sleeve's adjusted closes, aligned to the panel's session axis."""

    sleeve: Sleeve
    adjusted: np.ndarray

    @property
    def ticker(self) -> str:
        return self.sleeve.ticker


@dataclass(frozen=True)
class Panel:
    """The sessions, the archived ``US_EQ`` labels and the total-return paths."""

    sessions: tuple[date, ...]
    labels: tuple[str, ...]
    benchmark: np.ndarray
    sleeves: tuple[SleeveAxis, ...]

    def __post_init__(self) -> None:
        length = len(self.sessions)
        if length < 2:
            raise DataError("a sleeve panel needs at least two sessions")
        if any(later <= earlier for earlier, later in zip(self.sessions, self.sessions[1:])):
            raise DataError("the sleeve panel's sessions must be strictly increasing")
        if len(self.labels) != length:
            raise DataError("the sleeve panel's labels do not cover its sessions")
        unknown = sorted({label for label in self.labels if label not in REGIMES + (NO_LABEL,)})
        if unknown:
            raise DataError(f"unknown US_EQ label(s) in the sleeve panel: {', '.join(unknown)}")
        object.__setattr__(self, "benchmark", _path(self.benchmark, length, "SPY"))
        tickers = [axis.ticker for axis in self.sleeves]
        if len(set(tickers)) != len(tickers):
            raise DataError("the sleeve panel holds a ticker twice")
        aligned = tuple(
            SleeveAxis(axis.sleeve, _path(axis.adjusted, length, axis.ticker))
            for axis in self.sleeves
        )
        object.__setattr__(self, "sleeves", aligned)

    def position(self, day: date) -> int | None:
        """Index of a session on the axis, or ``None`` when it is not one."""
        index = bisect_left(self.sessions, day)
        if index < len(self.sessions) and self.sessions[index] == day:
            return index
        return None

    def first_eligible(self, axis: SleeveAxis) -> int:
        return bisect_left(self.sessions, axis.sleeve.eligibility)

    def active_on(self, axis: SleeveAxis, index: int) -> bool:
        return axis.sleeve.active_on(self.sessions[index])


def _path(values, length: int, name: str) -> np.ndarray:
    array = np.asarray(values, dtype=float)
    if array.shape != (length,):
        raise DataError(f"{name}: adjusted closes do not cover the panel's sessions")
    finite = np.isfinite(array)
    if not np.all(array[finite] > 0.0):
        raise DataError(f"{name}: an adjusted close is not positive")
    return array


def build_panel(
    *,
    sessions: Sequence[date],
    labels: Sequence[str],
    prices: Mapping[str, Mapping[date, float]],
    entries: Iterable[Sleeve],
    benchmark: str = "SPY",
    absent: Iterable[str] = (),
) -> Panel:
    """Align adjusted-close histories onto a session axis, refusing any surprise.

    A print inside the axis range that is not one of its sessions, a missing
    sleeve, or a non-positive price is a data error: the estimator never forwards
    a previous close and never invents a session. Prints outside the axis range
    are dropped — the label run starts after its own warm-up, so a sleeve's older
    history predates the axis by construction. A print missing *on* the axis stays
    NaN so the spec's "exclude windows with a missing expected price" rule can
    count it.

    ``absent`` names the tickers the caller already knows the store cannot supply;
    those get an all-NaN path instead of an error, so one broken feed costs its own
    sleeve and not the whole table (scope spec §3). A ticker that is named absent
    and yet has prints is a caller bug, and fails loudly.
    """
    axis = tuple(sessions)
    index = {day: position for position, day in enumerate(axis)}
    if len(index) != len(axis):
        raise DataError("the sleeve session axis holds a date twice")
    missing = frozenset(absent)

    def align(ticker: str) -> np.ndarray:
        series = prices.get(ticker)
        if not series:
            if ticker in missing:
                return np.full(len(axis), np.nan)
            raise DataError(f"{ticker}: the snapshot holds no adjusted closes")
        if ticker in missing:
            raise DataError(
                f"{ticker}: reported absent from the snapshot but it holds adjusted closes"
            )
        values = np.full(len(axis), np.nan)
        for day, value in series.items():
            position = index.get(day)
            if position is None:
                if day < axis[0] or day > axis[-1]:
                    continue
                raise DataError(
                    f"{ticker}: {day} is not a session on the label axis, so the store "
                    "and the archived labels disagree about the calendar"
                )
            number = float(value)
            if not np.isfinite(number) or number <= 0.0:
                raise DataError(f"{ticker}: the adjusted close on {day} is not positive")
            values[position] = number
        return values

    return Panel(
        axis,
        tuple(labels),
        align(benchmark),
        tuple(SleeveAxis(entry, align(entry.ticker)) for entry in entries),
    )


def forward_targets(
    adjusted: np.ndarray, *, lag: int = 1, horizon: int = 21
) -> np.ndarray:
    """Simple total return from the close ``s+lag`` to the close ``s+lag+horizon``.

    NaN where either endpoint is missing, which is the spec's excluded window.
    """
    values = np.asarray(adjusted, dtype=float)
    result = np.full(len(values), np.nan)
    stop = len(values) - lag - horizon
    for origin in range(max(0, stop)):
        entry = values[origin + lag]
        exit_close = values[origin + lag + horizon]
        if np.isfinite(entry) and np.isfinite(exit_close):
            result[origin] = exit_close / entry - 1.0
    return result


def excess_targets(sleeve: np.ndarray, benchmark: np.ndarray) -> np.ndarray:
    """Sleeve simple return minus SPY's on the identical endpoints."""
    return np.asarray(sleeve, dtype=float) - np.asarray(benchmark, dtype=float)


def month_end_indices(sessions: Sequence[date]) -> list[int]:
    """The last session of every calendar month present on the axis."""
    axis = tuple(sessions)
    return [
        index
        for index, day in enumerate(axis)
        if index + 1 == len(axis)
        or (axis[index + 1].year, axis[index + 1].month) != (day.year, day.month)
    ]


@dataclass(frozen=True)
class Calendar:
    """The common sleeve origin calendar and every exclusion it made."""

    origins: tuple[int, ...]
    skipped: tuple[tuple[date, str], ...]
    start: date
    end: date

    def dates(self, sessions: Sequence[date]) -> tuple[date, ...]:
        return tuple(sessions[index] for index in self.origins)

    def as_dict(self, sessions: Sequence[date] | None = None) -> dict:
        record = {
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
            "origins": [sessions[index].isoformat() for index in self.origins]
            if sessions is not None
            else list(self.origins),
            "skipped": [
                {"as_of_date": day.isoformat(), "reason": reason}
                for day, reason in self.skipped
            ],
        }
        return record


def score_calendar(
    sessions: Sequence[date], policy: SleevePolicy = DEFAULT_POLICY
) -> Calendar:
    """The judgment segment's scheduled origins (scope spec §4 C5-C7).

    Take the earliest true NYSE month-end in the segment with a complete target
    from the next close, then the earliest later month-end whose entry close is
    at or after the previous accepted target's exit. A shared entry/exit price is
    allowed. Every window therefore counts once, and every target lies wholly
    inside the segment: one that would cross the 2020-12-31 cut is purged, not
    scored on the next year's data.
    """
    axis = tuple(sessions)
    last = len(axis) - 1
    accepted: list[int] = []
    skipped: list[tuple[date, str]] = []
    previous_exit: int | None = None
    for index in month_end_indices(axis):
        day = axis[index]
        if day < policy.judgment_start:
            continue
        if day > policy.judgment_end:
            break
        exit_index = index + policy.target_offset
        if exit_index > last or axis[exit_index] > policy.judgment_end:
            skipped.append((day, "no complete target inside the judgment segment"))
            continue
        if previous_exit is not None and index + policy.lag < previous_exit:
            skipped.append(
                (day, "entry close is before the previous accepted target's exit")
            )
            continue
        accepted.append(index)
        previous_exit = exit_index
    return Calendar(
        tuple(accepted),
        tuple(skipped),
        policy.judgment_start,
        policy.judgment_end,
    )


def disjoint_origins(origins: Iterable[int], *, lag: int, horizon: int) -> int:
    """Greedy disjoint count: earliest origin, then the next non-overlapping one."""
    count = 0
    last_exit: int | None = None
    for origin in sorted(origins):
        entry = origin + lag
        if last_exit is None or entry >= last_exit:
            count += 1
            last_exit = origin + lag + horizon
    return count


@dataclass(frozen=True)
class Cell:
    """One regime cell at one origin: the published mean, band and support."""

    regime: str
    mean: float | None
    p10: float | None
    p90: float | None
    windows: int
    disjoint: int
    published: bool

    def as_dict(self) -> dict:
        return {
            "regime": self.regime,
            "mean": self.mean,
            "p10": self.p10,
            "p90": self.p90,
            "windows": self.windows,
            "disjoint_windows": self.disjoint,
            "published": self.published,
        }


def matured_origins(
    targets: np.ndarray,
    labels: Sequence[str],
    origin: int,
    regime: str,
    policy: SleevePolicy = DEFAULT_POLICY,
    *,
    eligible_from: int = 0,
) -> list[int]:
    """Matured, labelled, observed origins in one regime cell at ``origin``."""
    if regime not in REGIMES:
        raise DataError(f"{regime}: not a published regime")
    if not 0 <= origin < len(targets):
        raise DataError(f"origin {origin} is outside the panel")
    matured = origin - policy.target_offset + 1
    return [
        source
        for source in range(max(0, matured))
        if source >= eligible_from
        and labels[source] == regime
        and np.isfinite(targets[source])
    ]


def cell_estimate(
    targets: np.ndarray,
    labels: Sequence[str],
    origin: int,
    regime: str,
    policy: SleevePolicy = DEFAULT_POLICY,
    *,
    eligible_from: int = 0,
) -> Cell:
    """The historical-mean cell at ``origin``, computed from matured windows only.

    This is the reference implementation: it walks the whole matured sample, so
    it is what the fast sweep in :func:`walk_forward` is tested against. The band
    uses linear interpolation at zero-indexed sorted position ``(n-1)q``.
    """
    chosen = matured_origins(
        targets, labels, origin, regime, policy, eligible_from=eligible_from
    )
    disjoint = disjoint_origins(chosen, lag=policy.lag, horizon=policy.horizon)
    published = (
        len(chosen) >= policy.minimum_windows and disjoint >= policy.minimum_disjoint
    )
    if not published:
        return Cell(regime, None, None, None, len(chosen), disjoint, False)
    values = np.sort(np.asarray([targets[source] for source in chosen], dtype=float))
    return Cell(
        regime,
        float(values.mean()),
        float(np.quantile(values, 0.10, method="linear")),
        float(np.quantile(values, 0.90, method="linear")),
        len(chosen),
        disjoint,
        True,
    )


@dataclass(frozen=True)
class Estimates:
    """Per-origin walk-forward estimates for one sleeve, on the panel's axis."""

    ticker: str
    excess: np.ndarray
    absolute: np.ndarray
    pooled_excess: np.ndarray
    pooled_absolute: np.ndarray
    windows: np.ndarray
    disjoint: np.ndarray
    pooled_windows: np.ndarray
    pooled_disjoint: np.ndarray
    matured: np.ndarray
    states: tuple[str, ...]

    def at(self, origin: int) -> dict:
        return {
            "regime": self.states[origin] or None,
            "excess": _number(self.excess[origin]),
            "absolute": _number(self.absolute[origin]),
            "pooled_excess": _number(self.pooled_excess[origin]),
            "pooled_absolute": _number(self.pooled_absolute[origin]),
            "windows": int(self.windows[origin]),
            "disjoint_windows": int(self.disjoint[origin]),
            "pooled_windows": int(self.pooled_windows[origin]),
            "pooled_disjoint_windows": int(self.pooled_disjoint[origin]),
            "matured_windows": int(self.matured[origin]),
        }


def _number(value: float) -> float | None:
    return float(value) if np.isfinite(value) else None


def walk_forward(
    panel: Panel, policy: SleevePolicy = DEFAULT_POLICY
) -> dict[str, Estimates]:
    """The expanding conditional and pooled means at every origin on the axis.

    The sweep is O(n) per sleeve. At session ``i`` it first adds the window
    ``i - lag - horizon``, which is the one whose exit close is ``i`` — the only
    window that becomes countable at this run — and then reads the cell for
    ``labels[i]``. A window is counted once, at its maturity. Windows whose
    sleeve or SPY endpoint is missing are excluded and are visible through the
    ``matured`` count, so a thin sample never looks like a full one.
    """
    length = len(panel.sessions)
    benchmark = forward_targets(panel.benchmark, lag=policy.lag, horizon=policy.horizon)
    result: dict[str, Estimates] = {}
    for axis in panel.sleeves:
        absolute_targets = forward_targets(
            axis.adjusted, lag=policy.lag, horizon=policy.horizon
        )
        excess = excess_targets(absolute_targets, benchmark)
        eligible_from = panel.first_eligible(axis)
        excess_sums = {regime: [0.0, 0] for regime in REGIMES}
        absolute_sums = {regime: [0.0, 0] for regime in REGIMES}
        disjoint = {regime: [0, None] for regime in REGIMES}
        pooled_excess = [0.0, 0]
        pooled_absolute = [0.0, 0]
        pooled_disjoint = [0, None]
        arrays = {
            name: np.full(length, np.nan)
            for name in ("excess", "absolute", "pooled_excess", "pooled_absolute")
        }
        counts = {
            name: np.zeros(length, dtype=int)
            for name in (
                "windows",
                "disjoint",
                "pooled_windows",
                "pooled_disjoint",
                "matured",
            )
        }
        states: list[str] = []
        for index in range(length):
            source = index - policy.target_offset
            if (
                source >= eligible_from
                and labels_at(panel.labels, source) in REGIMES
                and np.isfinite(excess[source])
                and np.isfinite(absolute_targets[source])
            ):
                regime = panel.labels[source]
                excess_sums[regime][0] += float(excess[source])
                excess_sums[regime][1] += 1
                absolute_sums[regime][0] += float(absolute_targets[source])
                absolute_sums[regime][1] += 1
                entry = source + policy.lag
                if disjoint[regime][1] is None or entry >= disjoint[regime][1]:
                    disjoint[regime][0] += 1
                    disjoint[regime][1] = source + policy.target_offset
                pooled_excess[0] += float(excess[source])
                pooled_excess[1] += 1
                pooled_absolute[0] += float(absolute_targets[source])
                pooled_absolute[1] += 1
                if pooled_disjoint[1] is None or entry >= pooled_disjoint[1]:
                    pooled_disjoint[0] += 1
                    pooled_disjoint[1] = source + policy.target_offset

            state = panel.labels[index]
            states.append(state)
            counts["matured"][index] = pooled_excess[1]
            counts["windows"][index] = (
                excess_sums[state][1] if state in REGIMES else 0
            )
            counts["disjoint"][index] = disjoint[state][0] if state in REGIMES else 0
            counts["pooled_windows"][index] = pooled_excess[1]
            counts["pooled_disjoint"][index] = pooled_disjoint[0]
            if (
                state in REGIMES
                and excess_sums[state][1] >= policy.minimum_windows
                and disjoint[state][0] >= policy.minimum_disjoint
            ):
                arrays["excess"][index] = excess_sums[state][0] / excess_sums[state][1]
                arrays["absolute"][index] = (
                    absolute_sums[state][0] / absolute_sums[state][1]
                )
            if (
                pooled_excess[1] >= policy.minimum_windows
                and pooled_disjoint[0] >= policy.minimum_disjoint
            ):
                arrays["pooled_excess"][index] = pooled_excess[0] / pooled_excess[1]
                arrays["pooled_absolute"][index] = (
                    pooled_absolute[0] / pooled_absolute[1]
                )
        result[axis.ticker] = Estimates(
            ticker=axis.ticker,
            excess=arrays["excess"],
            absolute=arrays["absolute"],
            pooled_excess=arrays["pooled_excess"],
            pooled_absolute=arrays["pooled_absolute"],
            windows=counts["windows"],
            disjoint=counts["disjoint"],
            pooled_windows=counts["pooled_windows"],
            pooled_disjoint=counts["pooled_disjoint"],
            matured=counts["matured"],
            states=tuple(states),
        )
    return result


def labels_at(labels: Sequence[str], index: int) -> str:
    return labels[index] if 0 <= index < len(labels) else NO_LABEL
