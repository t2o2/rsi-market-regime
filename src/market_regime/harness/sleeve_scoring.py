"""C5-C7: sleeve forecast skill, cross-sectional rank IC and the net tilt.

Scope spec v0.6 §4 scores the sleeve estimator on an identical set of origins:

- **C5**, per sleeve: ``R2_OS = 1 - SSE_conditional / SSE_expanding`` on excess
  returns, with absolute returns on the same dates as a diagnostic. A finite
  score at or above the floor with enough paired scores and coverage is ``PASS``
  and sets ``forecast_validated``; below the floor with enough evidence is
  ``FAIL``; a thin sample or a zero baseline denominator is
  ``INSUFFICIENT_EVIDENCE``.
- **C6**, per origin: Spearman rank IC of predicted versus realised excess
  returns across at least six sleeves, using average ranks for ties. A constant
  vector has no rank correlation and therefore no defined IC.
- **C7**: a long-only top-two/bottom-two tilt against equal weight, traded at the
  next close, marked daily with simple total returns, with 10 bp charged per
  dollar bought or sold and the portfolio liquidated at the last target's exit.

Two rules are enforced rather than described:

- the score calendar is the non-overlapping month-end set from
  :func:`market_regime.sleeve_forecast.score_calendar`, so no outcome is counted
  twice and no target crosses the 2020-12-31 cut;
- C7's investable set is formed only from what the origin knew — eligibility and
  a published point estimate. Realised targets are never read backwards into a
  past weight, and a chosen sleeve that cannot be marked is a data error that
  withholds the strategy score instead of skipping a day.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import date
from typing import Iterable, Mapping, Sequence

import numpy as np

from ..calendars import sessions as calendar_sessions
from ..sleeve_forecast import (
    DEFAULT_POLICY,
    REGIMES,
    Calendar,
    Estimates,
    Panel,
    SleeveAxis,
    SleevePolicy,
    build_panel,
    cell_estimate,
    excess_targets,
    forward_targets,
    score_calendar,
    walk_forward,
)
from ..sleeves import (
    Sleeve,
    benchmark_sleeve,
    manifest_id,
    sleeve_universe,
)
from ..sources import DataError
from ..storage import Observation, latest_observations
from . import criteria
from .labels import MarketLabels
from .policy import Policy

PASS = "PASS"
FAIL = "FAIL"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
NOT_SCORED = "NOT_SCORED"

BENCHMARK = "SPY"
JUDGMENT = "sleeve judgment {start} to {end}"


@dataclass(frozen=True)
class SleeveScore:
    """The scorecard's sleeve block and the criteria records it contributes."""

    block: dict
    criteria: tuple[dict, ...]


# --- inputs -------------------------------------------------------------------------


def has_sleeve_inputs(
    rows: Iterable[Observation], entries: Sequence[Sleeve] | None = None
) -> bool:
    """Whether the snapshot holds any sleeve price, so the caller can say NOT_SCORED."""
    wanted = {entry.adjusted for entry in (entries or sleeve_universe())}
    return any(row.series in wanted for row in rows)


def load_panel(
    rows: Iterable[Observation],
    labels: MarketLabels,
    *,
    cutoff: date,
    entries: Sequence[Sleeve] | None = None,
    benchmark: str = BENCHMARK,
) -> Panel:
    """Build the estimator's panel from a validated snapshot and archived labels.

    The label axis decides the sessions, and it must be the true NYSE calendar:
    a missing session would silently move a month-end. Every sleeve and the
    benchmark must have adjusted closes, and a print outside the label axis is a
    calendar disagreement, not something to drop.

    Prices are the latest stored version of each close, so both endpoints of a
    return share one adjustment basis; a later ex-date factor scales both and
    cancels (Catalogue §A.1). The store keeps one latest version per (series,
    date), so this is a coverage replay, not a replay of what Yahoo published on
    each old date: ``input_snapshot_id`` says which snapshot it came from.
    """
    if labels.market != "US_EQ":
        raise DataError(
            f"the sleeve estimator conditions on US_EQ labels, not {labels.market}"
        )
    if labels.status != "SCORED" or not labels.records:
        raise DataError(
            f"US_EQ: cannot estimate sleeve cells from a {labels.status} label run"
        )
    axis = tuple(record.as_of_date for record in labels.records)
    if any(later <= earlier for earlier, later in zip(axis, axis[1:])):
        raise DataError("the US_EQ label run is not strictly ordered by session")
    if axis[-1] > cutoff:
        raise DataError(
            f"the US_EQ label run reaches {axis[-1]}, after the {cutoff} cutoff"
        )
    expected = tuple(calendar_sessions("NYSE", axis[0], axis[-1]))
    if expected != axis:
        missing = sorted(set(expected) - set(axis))
        extra = sorted(set(axis) - set(expected))
        raise DataError(
            "the US_EQ label axis is not the NYSE calendar between "
            f"{axis[0]} and {axis[-1]}: "
            + (f"missing {missing[0]}" if missing else "")
            + ("; " if missing and extra else "")
            + (f"not a session {extra[0]}" if extra else "")
        )
    held = latest_observations(list(rows), cutoff)
    registry = tuple(entries) if entries is not None else sleeve_universe()
    wanted = list(registry) + [benchmark_sleeve()]
    prices: dict[str, dict[date, float]] = {}
    absent = []
    for entry in wanted:
        stored = held.get(entry.adjusted, {})
        if not stored:
            absent.append(entry.ticker)
            continue
        prices[entry.ticker] = {day: float(observation.value) for day, observation in stored.items()}
    if absent:
        raise DataError(
            "the snapshot holds no adjusted closes for "
            + ", ".join(sorted(absent))
            + "; a partial sleeve universe is a data error, not a silent exclusion"
        )
    return build_panel(
        sessions=axis,
        labels=tuple(record.label for record in labels.records),
        prices=prices,
        entries=registry,
        benchmark=benchmark,
    )


# --- ranks and cross-sections -------------------------------------------------------


def average_ranks(values: Sequence[float]) -> np.ndarray:
    """1-based ranks with tied values sharing their average rank."""
    numbers = np.asarray(values, dtype=float)
    if numbers.ndim != 1 or numbers.size == 0:
        raise DataError("average ranks need a non-empty vector")
    if not np.all(np.isfinite(numbers)):
        raise DataError("average ranks cannot rank a non-finite value")
    order = np.argsort(numbers, kind="mergesort")
    sorted_values = numbers[order]
    ranks = np.empty(numbers.size, dtype=float)
    start = 0
    while start < numbers.size:
        stop = start + 1
        while stop < numbers.size and sorted_values[stop] == sorted_values[start]:
            stop += 1
        # Positions start+1 .. stop are tied; their mean is (start + stop + 1) / 2.
        ranks[order[start:stop]] = 0.5 * (start + stop + 1)
        start = stop
    return ranks


def spearman_ic(predicted: Sequence[float], realised: Sequence[float]) -> float | None:
    """Spearman rank correlation, or ``None`` when either side is constant."""
    left = np.asarray(predicted, dtype=float)
    right = np.asarray(realised, dtype=float)
    if left.shape != right.shape or left.ndim != 1 or left.size < 2:
        return None
    if not (np.all(np.isfinite(left)) and np.all(np.isfinite(right))):
        return None
    ranks_left = average_ranks(left)
    ranks_right = average_ranks(right)
    if np.ptp(ranks_left) == 0.0 or np.ptp(ranks_right) == 0.0:
        return None
    return float(np.corrcoef(ranks_left, ranks_right)[0, 1])


def rank_ic_by_origin(
    panel: Panel,
    estimates: Mapping[str, Estimates],
    calendar: Calendar,
    policy: SleevePolicy,
    *,
    horizon: int,
) -> dict:
    """C6: one rank IC per origin that carries at least the cross-section floor."""
    rows: list[dict] = []
    thin = 0
    undefined = 0
    excluded: list[str] = []
    for origin in calendar.origins:
        selected: list[tuple[str, float, float]] = []
        for axis in panel.sleeves:
            if not _eligible(panel, axis, origin):
                continue
            estimate = estimates[axis.ticker]
            if not np.isfinite(estimate.excess[origin]):
                continue
            realised = _realised(panel, axis, origin, horizon)
            if realised is None:
                continue
            selected.append((axis.ticker, float(estimate.excess[origin]), realised))
        if len(selected) < policy.minimum_cross_section:
            thin += 1
            continue
        selected.sort()
        ic = spearman_ic(
            [entry[1] for entry in selected], [entry[2] for entry in selected]
        )
        if ic is None:
            undefined += 1
            excluded.append(
                f"{panel.sessions[origin]}: constant forecasts or outcomes, so rank IC is "
                "undefined"
            )
        rows.append(
            {
                "as_of_date": panel.sessions[origin].isoformat(),
                "sleeves": len(selected),
                "ic": None if ic is None else round(ic, 10),
            }
        )
    defined = [row["ic"] for row in rows if row["ic"] is not None]
    mean = float(np.mean(defined)) if defined else None
    if len(defined) < policy.minimum_ic_origins or mean is None:
        status = INSUFFICIENT_EVIDENCE
        reason = (
            f"{len(defined)} defined origins, floor {policy.minimum_ic_origins}"
            + ("" if mean is not None else "; no cross-section had a defined rank IC")
        )
    elif mean >= policy.minimum_ic:
        status = PASS
        reason = None
    else:
        status = FAIL
        reason = f"mean rank IC {mean:.4f} is below the {policy.minimum_ic} floor"
    return {
        "status": status,
        "reason": reason,
        "mean_ic": mean,
        "threshold": policy.minimum_ic,
        "minimum_origins": policy.minimum_ic_origins,
        "defined_origins": len(defined),
        "undefined_origins": undefined,
        "thin_origins": thin,
        "scheduled_origins": len(calendar.origins),
        "origins": rows,
        "exclusions": excluded,
    }


def _eligible(panel: Panel, axis: SleeveAxis, origin: int) -> bool:
    """Spec §3: the origin is on or after eligibility and the fund still trades."""
    return origin >= panel.first_eligible(axis) and panel.active_on(axis, origin)


def _realised(panel: Panel, axis: SleeveAxis, origin: int, horizon: int) -> float | None:
    entry = axis.adjusted[origin + 1] if origin + 1 < len(axis.adjusted) else np.nan
    exit_index = origin + 1 + horizon
    if exit_index >= len(axis.adjusted):
        return None
    exit_close = axis.adjusted[exit_index]
    if not (np.isfinite(entry) and np.isfinite(exit_close)):
        return None
    return float(exit_close / entry - 1.0)


# --- C5 -----------------------------------------------------------------------------


def c5_by_sleeve(
    panel: Panel,
    estimates: Mapping[str, Estimates],
    calendar: Calendar,
    policy: SleevePolicy,
) -> dict[str, dict]:
    """C5 per sleeve: coverage, excess and absolute R2, and the validation status."""
    results: dict[str, dict] = {}
    for axis in panel.sleeves:
        estimate = estimates[axis.ticker]
        eligible_from = panel.first_eligible(axis)
        eligible = [
            origin
            for origin in calendar.origins
            if origin >= eligible_from and panel.active_on(axis, origin)
        ]
        conditional = set(
            origin for origin in eligible if np.isfinite(estimate.excess[origin])
        )
        baseline = set(
            origin for origin in eligible if np.isfinite(estimate.pooled_excess[origin])
        )
        realised = set(
            origin
            for origin in eligible
            if _paired_target(panel, axis, origin, policy.horizon)
        )
        paired = sorted(conditional & baseline & realised)
        coverage = len(paired) / len(eligible) if eligible else 0.0
        paired_excess = _paired_targets(panel, axis, paired, policy.horizon)
        paired_absolute = _absolute_target(panel, axis, paired, policy.horizon)
        conditional_sse = _sse(estimate.excess[paired], paired_excess)
        baseline_sse = _sse(estimate.pooled_excess[paired], paired_excess)
        absolute_conditional = _sse(estimate.absolute[paired], paired_absolute)
        absolute_baseline = _sse(estimate.pooled_absolute[paired], paired_absolute)
        r2 = _r2(conditional_sse, baseline_sse)
        r2_absolute = _r2(absolute_conditional, absolute_baseline)
        status, reason = _c5_status(
            policy, r2, len(paired), coverage, len(eligible)
        )
        forward = forward_targets(
            axis.adjusted, lag=policy.lag, horizon=policy.horizon
        )
        benchmark_forward = forward_targets(
            panel.benchmark, lag=policy.lag, horizon=policy.horizon
        )
        band_excess = _band_coverage(
            excess_targets(forward, benchmark_forward), panel, axis, paired, policy
        )
        band_absolute = _band_coverage(forward, panel, axis, paired, policy)
        results[axis.ticker] = {
            "status": status,
            "reason": reason,
            "excess_r2": r2,
            "absolute_r2": r2_absolute,
            "paired_scores": len(paired),
            "eligible_origins": len(eligible),
            "coverage": coverage,
            "exclusions": {
                "no_conditional_estimate": len(eligible) - len(conditional),
                "no_baseline_estimate": len(eligible) - len(baseline),
                "no_realised_target": len(eligible) - len(realised),
            },
            "first_paired_origin": None
            if not paired
            else panel.sessions[paired[0]].isoformat(),
            "last_paired_origin": None
            if not paired
            else panel.sessions[paired[-1]].isoformat(),
            "sse_excess_conditional": _finite(conditional_sse),
            "sse_excess_baseline": _finite(baseline_sse),
            "sse_absolute_conditional": _finite(absolute_conditional),
            "sse_absolute_baseline": _finite(absolute_baseline),
            "band_coverage_excess": band_excess,
            "band_coverage_absolute": band_absolute,
            "validated": status == PASS,
        }
    return results


def _paired_target(
    panel: Panel, axis: SleeveAxis, origin: int, horizon: int
) -> float | None:
    """The realised excess return of one origin, or ``None`` when unpairable."""
    sleeve = _realised(panel, axis, origin, horizon)
    benchmark = _benchmark_realised(panel, origin, horizon)
    if sleeve is None or benchmark is None:
        return None
    return sleeve - benchmark


def _benchmark_realised(panel: Panel, origin: int, horizon: int) -> float | None:
    entry = origin + 1
    exit_index = entry + horizon
    if exit_index >= len(panel.benchmark):
        return None
    if not (
        np.isfinite(panel.benchmark[entry]) and np.isfinite(panel.benchmark[exit_index])
    ):
        return None
    return float(panel.benchmark[exit_index] / panel.benchmark[entry] - 1.0)


def _paired_targets(
    panel: Panel, axis: SleeveAxis, origins: Sequence[int], horizon: int
) -> np.ndarray:
    return np.asarray(
        [_paired_target(panel, axis, origin, horizon) for origin in origins], dtype=float
    )


def _absolute_target(
    panel: Panel, axis: SleeveAxis, origins: Sequence[int], horizon: int
) -> np.ndarray:
    return np.asarray(
        [_realised(panel, axis, origin, horizon) for origin in origins], dtype=float
    )


def _sse(prediction: np.ndarray, realised: np.ndarray) -> float:
    """Squared error over the paired origins where both sides are finite."""
    left = np.asarray(prediction, dtype=float)
    right = np.asarray(realised, dtype=float)
    if left.shape != right.shape or left.size == 0:
        return float("nan")
    chosen = np.isfinite(left) & np.isfinite(right)
    if not chosen.any():
        return float("nan")
    return float(np.sum((right[chosen] - left[chosen]) ** 2))


def _r2(conditional: float, baseline: float) -> float | None:
    if not np.isfinite(conditional) or not np.isfinite(baseline) or baseline <= 0.0:
        return None
    return 1.0 - conditional / baseline


def _c5_status(
    policy: SleevePolicy,
    r2: float | None,
    paired: int,
    coverage: float,
    eligible: int,
) -> tuple[str, str | None]:
    if eligible == 0:
        return INSUFFICIENT_EVIDENCE, "no scheduled origin at which the sleeve was eligible"
    if r2 is None:
        return (
            INSUFFICIENT_EVIDENCE,
            "the pooled baseline has no squared error on the paired origins, so R2_OS is "
            "undefined",
        )
    if paired < policy.minimum_scores or coverage < policy.minimum_coverage:
        return (
            INSUFFICIENT_EVIDENCE,
            f"{paired} paired scores over {eligible} eligible origins ({coverage:.1%} "
            f"coverage); the floors are {policy.minimum_scores} scores and "
            f"{policy.minimum_coverage:.0%} coverage",
        )
    if r2 >= policy.excess_r2_floor:
        return PASS, None
    return (
        FAIL,
        f"excess R2_OS {r2:.4f} is below the {policy.excess_r2_floor} floor on {paired} "
        "paired scores",
    )


def _band_coverage(
    targets: np.ndarray,
    panel: Panel,
    axis: SleeveAxis,
    origins: Sequence[int],
    policy: SleevePolicy,
) -> float | None:
    """Share of realised outcomes inside the published 10-90 cell band."""
    if not origins:
        return None
    inside = 0
    counted = 0
    for origin in origins:
        regime = panel.labels[origin]
        if regime not in REGIMES:
            continue
        cell = cell_estimate(
            targets,
            panel.labels,
            origin,
            regime,
            policy,
            eligible_from=panel.first_eligible(axis),
        )
        if not cell.published:
            continue
        counted += 1
        if np.isfinite(targets[origin]) and cell.p10 <= targets[origin] <= cell.p90:
            inside += 1
    return inside / counted if counted else None


# --- C7 -----------------------------------------------------------------------------


def daily_returns(adjusted: np.ndarray) -> np.ndarray:
    """Simple close-to-close returns; NaN where an endpoint is missing."""
    values = np.asarray(adjusted, dtype=float)
    result = np.full(len(values), np.nan)
    for index in range(1, len(values)):
        if np.isfinite(values[index]) and np.isfinite(values[index - 1]):
            result[index] = values[index] / values[index - 1] - 1.0
    return result


def tilt_weights(
    forecasts: Mapping[str, float], policy: SleevePolicy = DEFAULT_POLICY
) -> dict[str, float] | None:
    """The top-two/bottom-two tilt, or ``None`` when the rules say equal weight."""
    if len(forecasts) < policy.minimum_cross_section:
        return None
    if len(set(forecasts.values())) < 2:
        return None
    ordered = sorted(forecasts, key=lambda ticker: (-forecasts[ticker], ticker))
    count = len(ordered)
    weights = {ticker: 1.0 / count for ticker in ordered}
    shift = 1.0 / (2.0 * count)
    for ticker in ordered[:2]:
        weights[ticker] += shift
    for ticker in ordered[-2:]:
        weights[ticker] -= shift
    return weights


def _rebalance(
    holdings: dict[str, float],
    cash: float,
    weights: Mapping[str, float],
    cost: float,
) -> tuple[dict[str, float], float, float]:
    """Trade to target weights at the current close, self-financing and costly.

    ``T = sum |w_i * W' - H_i|`` is the dollars bought or sold, cash is never
    "traded", and ``W' = W_pre - cost * T`` is solved as a fixed point.
    """
    total = sum(weights.values())
    if total and abs(total - 1.0) > 1e-9:
        raise DataError(f"target weights sum to {total}, not one")
    pre = sum(holdings.values()) + cash
    universe = set(holdings) | set(weights)
    after = pre
    for _ in range(200):
        traded = sum(
            abs(weights.get(ticker, 0.0) * after - holdings.get(ticker, 0.0))
            for ticker in universe
        )
        candidate = pre - cost * traded
        if abs(candidate - after) <= 1e-15:
            after = candidate
            break
        after = candidate
    traded = sum(
        abs(weights.get(ticker, 0.0) * after - holdings.get(ticker, 0.0))
        for ticker in universe
    )
    if abs((pre - cost * traded) - after) > 1e-9:
        raise DataError("the self-financing trade did not converge")
    bought = {ticker: weight * after for ticker, weight in weights.items() if weight}
    cash_after = pre - sum(bought.values()) - cost * traded
    return bought, cash_after, cost * traded


def simulate_portfolio(
    sessions: Sequence[date],
    returns: Mapping[str, np.ndarray],
    trades: Mapping[int, Mapping[str, float]],
    *,
    liquidation: int,
    cost: float,
) -> dict:
    """Mark a long-only portfolio daily and liquidate it at ``liquidation``."""
    if not trades:
        raise DataError("a portfolio needs at least one trade")
    first = min(trades)
    if liquidation <= first:
        raise DataError("liquidation must follow the first trade")
    if liquidation >= len(sessions):
        raise DataError("liquidation falls outside the session axis")
    if max(trades) >= liquidation:
        raise DataError("the last rebalance must precede the liquidation")
    holdings: dict[str, float] = {}
    cash = 1.0
    peak = 1.0
    worst = 0.0
    costs = 0.0
    wealth: list[float] = []
    for index in range(first, liquidation + 1):
        if index > first:
            for ticker in list(holdings):
                rate = returns[ticker][index]
                if not np.isfinite(rate):
                    raise DataError(
                        f"{ticker}: no total return for {sessions[index]} while the sleeve "
                        "is held; the strategy score is withheld rather than marked with a "
                        "filled price"
                    )
                holdings[ticker] *= 1.0 + float(rate)
        if index in trades:
            holdings, cash, paid = _rebalance(holdings, cash, trades[index], cost)
            costs += paid
        if index == liquidation:
            holdings, cash, paid = _rebalance(holdings, cash, {}, cost)
            costs += paid
        total = sum(holdings.values()) + cash
        wealth.append(total)
        peak = max(peak, total)
        worst = max(worst, 1.0 - total / peak)
    elapsed = liquidation - first
    growth = wealth[-1]
    annualised = (
        float(growth ** (252.0 / elapsed) - 1.0)
        if elapsed > 0 and growth > 0.0
        else None
    )
    return {
        "annualised_return": annualised,
        "max_drawdown": worst,
        "final_wealth": float(growth),
        "sessions": elapsed,
        "costs_paid": float(costs),
        "first_trade": sessions[first].isoformat(),
        "liquidation": sessions[liquidation].isoformat(),
        "wealth": [round(value, 10) for value in wealth],
    }


def net_tilt(
    panel: Panel,
    estimates: Mapping[str, Estimates],
    calendar: Calendar,
    policy: SleevePolicy,
) -> dict:
    """C7: the tilt and the equal-weight twin, from the same investable sets."""
    if not calendar.origins:
        return {
            "status": INSUFFICIENT_EVIDENCE,
            "reason": "the judgment calendar has no scheduled origin",
        }
    tilt_trades: dict[int, dict[str, float]] = {}
    equal_trades: dict[int, dict[str, float]] = {}
    active = 0
    positions: list[int] = []
    for origin in calendar.origins:
        forecasts = {
            axis.ticker: float(estimates[axis.ticker].excess[origin])
            for axis in panel.sleeves
            if _eligible(panel, axis, origin)
            and np.isfinite(estimates[axis.ticker].excess[origin])
        }
        count = len(forecasts)
        positions.append(count)
        equal = {ticker: 1.0 / count for ticker in forecasts} if count else {}
        tilted = tilt_weights(forecasts, policy) if count else None
        if tilted is None:
            tilted = dict(equal)
        else:
            active += 1
        trade_index = origin + policy.lag
        if trade_index in tilt_trades:
            raise DataError(
                f"two scheduled origins trade on {panel.sessions[trade_index]}"
            )
        tilt_trades[trade_index] = tilted
        equal_trades[trade_index] = equal
    liquidation = calendar.origins[-1] + policy.target_offset
    returns = {axis.ticker: daily_returns(axis.adjusted) for axis in panel.sleeves}
    cost = policy.cost_bps / 10_000.0
    try:
        tilt = simulate_portfolio(
            panel.sessions, returns, tilt_trades, liquidation=liquidation, cost=cost
        )
        equal = simulate_portfolio(
            panel.sessions, returns, equal_trades, liquidation=liquidation, cost=cost
        )
    except DataError as error:
        return {
            "status": INSUFFICIENT_EVIDENCE,
            "reason": f"strategy score withheld: {error}",
            "rebalances": len(calendar.origins),
            "active_rebalances": active,
            "positions": positions,
        }
    required = policy.minimum_rebalances
    reasons: list[str] = []
    if active < required:
        status = INSUFFICIENT_EVIDENCE
        reasons.append(
            f"{active} rebalances carried an active tilt, floor {required}"
        )
    else:
        status = PASS
        if tilt["annualised_return"] is None or equal["annualised_return"] is None:
            status = INSUFFICIENT_EVIDENCE
            reasons.append("a portfolio has no annualised return")
        else:
            edge = tilt["annualised_return"] - equal["annualised_return"]
            if edge < 0.005:
                status = FAIL
                reasons.append(
                    f"tilt annualised return is {edge:+.4f} against equal weight, floor "
                    "+0.0050"
                )
            drawdown_slack = abs(tilt["max_drawdown"]) - abs(equal["max_drawdown"])
            if drawdown_slack > 0.02:
                status = FAIL
                reasons.append(
                    f"tilt drawdown magnitude exceeds equal weight's by "
                    f"{drawdown_slack:.4f}, limit 0.0200"
                )
    return {
        "status": status,
        "reason": None if status == PASS else "; ".join(reasons) or None,
        "rebalances": len(calendar.origins),
        "active_rebalances": active,
        "minimum_rebalances": required,
        "positions": positions,
        "cost_bps": policy.cost_bps,
        "tilt": tilt,
        "equal_weight": equal,
    }


# --- the scorecard block ------------------------------------------------------------


def score_sleeves(
    panel: Panel,
    *,
    policy: Policy,
    sleeve_policy: SleevePolicy = DEFAULT_POLICY,
    labels_hash: str = "",
    snapshot_id: str | None = None,
    classifier_version: str | None = None,
    seed_set: str = "primary",
) -> SleeveScore:
    """Score C5-C7 and package the block the MARK-4 scorecard carries."""
    if not panel.sleeves:
        raise DataError("the sleeve panel holds no sleeve to score")
    if sleeve_policy.judgment_end > policy.cutoff:
        raise DataError(
            "the sleeve judgment window reaches past the research cutoff; the sealed "
            "verification block is not readable"
        )
    if panel.sessions[-1] > policy.cutoff:
        raise DataError(
            f"the sleeve panel reaches {panel.sessions[-1]}, after the {policy.cutoff} "
            "cutoff"
        )
    estimates = walk_forward(panel, sleeve_policy)
    calendar = score_calendar(panel.sessions, sleeve_policy)
    c5 = c5_by_sleeve(panel, estimates, calendar, sleeve_policy)
    c6 = rank_ic_by_origin(
        panel, estimates, calendar, sleeve_policy, horizon=sleeve_policy.horizon
    )
    c7 = net_tilt(panel, estimates, calendar, sleeve_policy)
    statuses = {ticker: row["status"] for ticker, row in c5.items()}
    validated = sorted(ticker for ticker, row in c5.items() if row["validated"])
    insufficient = sorted(
        ticker for ticker, row in c5.items() if row["status"] == INSUFFICIENT_EVIDENCE
    )
    failed = sorted(ticker for ticker, row in c5.items() if row["status"] == FAIL)
    if failed:
        c5_status = FAIL
    elif insufficient:
        c5_status = INSUFFICIENT_EVIDENCE
    else:
        c5_status = PASS
    coverage = {
        ticker: {
            "eligible_origins": row["eligible_origins"],
            "paired_scores": row["paired_scores"],
            "coverage": row["coverage"],
            "exclusions": row["exclusions"],
            "first_paired_origin": row["first_paired_origin"],
            "last_paired_origin": row["last_paired_origin"],
        }
        for ticker, row in c5.items()
    }
    block = {
        "status": "SCORED",
        "method_version": sleeve_policy.method_version,
        "policy": sleeve_policy.as_dict(),
        "policy_hash": sleeve_policy.digest(),
        "manifest_id": manifest_id(),
        "benchmark": BENCHMARK,
        "horizon_days": sleeve_policy.horizon,
        "estimator": "HISTORICAL_BY_REGIME",
        "label_source": "US_EQ archived walk-forward labels",
        "labels_hash": labels_hash or None,
        "classifier_model_version": classifier_version,
        "label_seed_set": seed_set,
        "input_snapshot_id": snapshot_id,
        "calendar": calendar.as_dict(panel.sessions),
        "coverage": coverage,
        "sleeves": c5,
        "c5": {
            "status": c5_status,
            "validated": validated,
            "failed": failed,
            "insufficient_evidence": insufficient,
            "threshold": sleeve_policy.excess_r2_floor,
            "minimum_scores": sleeve_policy.minimum_scores,
            "minimum_coverage": sleeve_policy.minimum_coverage,
        },
        "c6": c6,
        "c7": c7,
        "forecast_validated": {ticker: statuses[ticker] == PASS for ticker in statuses},
        "validation_status": statuses,
    }
    block["scorecard_id"] = _scorecard_id(block)
    return SleeveScore(block=block, criteria=tuple(_criteria(block, panel, sleeve_policy)))


def _scorecard_id(block: Mapping) -> str:
    payload = {
        key: block[key]
        for key in (
            "policy_hash",
            "manifest_id",
            "labels_hash",
            "classifier_model_version",
            "calendar",
            "sleeves",
            "c6",
            "c7",
        )
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode(
            "utf-8"
        )
    ).hexdigest()
    return f"mark4-sleeves/{digest[:16]}"


def _finite(value: float | None) -> float | None:
    """A JSON-clean float: every non-finite value becomes null, never NaN."""
    return None if value is None or not np.isfinite(value) else float(value)


def _round(value: float | None) -> float | None:
    clean = _finite(value)
    return None if clean is None else round(clean, 10)


def _criteria(
    block: Mapping, panel: Panel, policy: SleevePolicy
) -> list[dict]:
    """C5-C7 as criteria records; the per-sleeve status is the §4 verdict."""
    window = JUDGMENT.format(
        start=policy.judgment_start.isoformat(), end=policy.judgment_end.isoformat()
    )
    records: list[dict] = []
    for ticker, row in block["sleeves"].items():
        records.append(
            criteria.metric(
                "C5",
                market=ticker,
                window=window,
                value=_round(row["excess_r2"]),
                threshold=policy.excess_r2_floor,
                unit="r2_os",
                n=row["paired_scores"],
                status=row["status"],
                gate=False,
                reason=row["reason"],
                detail={
                    "validation_status": row["status"],
                    "forecast_validated": row["validated"],
                    "coverage": round(row["coverage"], 6),
                    "eligible_origins": row["eligible_origins"],
                    "absolute_r2": _round(row["absolute_r2"]),
                    "sse_excess": _round(row["sse_excess_conditional"]),
                    "sse_baseline": _round(row["sse_excess_baseline"]),
                    "band_coverage_excess": _round(row["band_coverage_excess"]),
                    "band_coverage_absolute": _round(row["band_coverage_absolute"]),
                },
            )
        )
    c6 = block["c6"]
    records.append(
        criteria.metric(
            "C6",
            window=window,
            value=_round(c6["mean_ic"]),
            threshold=policy.minimum_ic,
            unit="mean_spearman_ic",
            n=c6["defined_origins"],
            status=c6["status"],
            gate=False,
            reason=c6["reason"],
            detail={
                "defined_origins": c6["defined_origins"],
                "undefined_origins": c6["undefined_origins"],
                "thin_origins": c6["thin_origins"],
                "minimum_origins": policy.minimum_ic_origins,
                "minimum_cross_section": policy.minimum_cross_section,
                "by_origin": c6["origins"],
            },
        )
    )
    c7 = block["c7"]
    tilt = c7.get("tilt") or {}
    equal = c7.get("equal_weight") or {}
    records.append(
        criteria.metric(
            "C7",
            window=window,
            value=_round(tilt.get("annualised_return")),
            comparator_value=_round(equal.get("annualised_return")),
            threshold="tilt >= equal weight + 0.005 and |DD_tilt| <= |DD_EW| + 0.02",
            unit="annualised_net_return",
            n=c7.get("rebalances", 0),
            status=c7["status"],
            gate=False,
            reason=c7.get("reason"),
            detail={
                "active_rebalances": c7.get("active_rebalances", 0),
                "minimum_rebalances": policy.minimum_rebalances,
                "tilt_max_drawdown": _round(tilt.get("max_drawdown")),
                "equal_weight_max_drawdown": _round(equal.get("max_drawdown")),
                "tilt_final_wealth": _round(tilt.get("final_wealth")),
                "equal_weight_final_wealth": _round(equal.get("final_wealth")),
                "sessions": tilt.get("sessions"),
                "cost_bps": policy.cost_bps,
                "positions": c7.get("positions"),
            },
        )
    )
    return records


def not_scored(reason: str, policy: SleevePolicy = DEFAULT_POLICY) -> dict:
    """The explicit block a scorecard carries when sleeve inputs are absent."""
    return {
        "status": NOT_SCORED,
        "reason": reason,
        "method_version": policy.method_version,
        "policy_hash": policy.digest(),
    }
