"""The v1 success criteria, scored one record at a time.

Every criterion from scope spec §4 becomes a metric record with an explicit
status, so the report can say "pass", "fail", "out of window" or "unavailable"
for each one instead of leaving a blank:

- ``PASS`` / ``FAIL`` - measured on the permitted data;
- ``OUT_OF_WINDOW`` - the episode lies inside the sealed verification block, so
  the research role may not score it (A3, the 2025 tariff shock);
- ``UNAVAILABLE`` - the market was not scored in this run, a live trial has not
  run (D1), or the sample is too thin to compute the statistic;
- ``REPORTED`` - a non-gating diagnostic the spec asks to publish.

Measured failures are kept as failures. Nothing here tunes a threshold, drops a
market or retries a window to turn a fail into a pass.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from types import SimpleNamespace
from typing import Mapping, Sequence

import numpy as np

from .. import regime as regime_module
from ..sources import DataError
from . import samples, scoring, stats
from .data import rate_on_or_before
from .policy import Policy

PASS = "PASS"
FAIL = "FAIL"
OUT_OF_WINDOW = "OUT_OF_WINDOW"
UNAVAILABLE = "UNAVAILABLE"
INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
REPORTED = "REPORTED"

SECTIONS = {
    "A": "Episode alignment (gating)",
    "B": "Stability and turnover",
    "C": "Return-expectation quality",
    "D": "Operations",
}


def metric(
    identifier: str,
    *,
    value=None,
    threshold=None,
    unit: str = "",
    market: str | None = None,
    window: str | None = None,
    n: int = 0,
    status: str = REPORTED,
    reason: str | None = None,
    gate: bool = True,
    comparator_value=None,
    detail: dict | None = None,
) -> dict:
    return {
        "id": identifier,
        "criterion": identifier.split("/")[0],
        "market": market,
        "window": window,
        "value": value,
        "threshold": threshold,
        "comparator_value": comparator_value,
        "unit": unit,
        "n": int(n),
        "status": status,
        "gate": bool(gate),
        "reason": reason,
        "detail": detail or {},
    }


def _share(records: Sequence[dict], labels: Sequence[str]) -> tuple[float | None, int]:
    if not records:
        return None, 0
    hits = sum(1 for record in records if record["label"] in labels)
    return hits / len(records), len(records)


@dataclass(frozen=True)
class Episode:
    identifier: str
    name: str
    market: str
    start: date
    end: date
    labels: tuple[str, ...]
    threshold: str
    gate: bool = True
    reach: bool = False


def gating_episodes() -> tuple[Episode, ...]:
    return (
        Episode("A1", "GFC", "US_EQ", date(2008, 9, 15), date(2009, 3, 9), ("TURBULENT",), "episode_share"),
        Episode("A2", "COVID", "US_EQ", date(2020, 3, 2), date(2020, 4, 9), ("TURBULENT",), "covid_share", reach=True),
        Episode("A3", "2022 rate shock", "US_EQ", date(2022, 2, 1), date(2022, 10, 31), ("BEAR", "TURBULENT"), "episode_share"),
        Episode("A3", "2022 rate shock", "UST10Y", date(2022, 2, 1), date(2022, 10, 31), ("BEAR", "TURBULENT"), "episode_share"),
        Episode("A4", "calm 2013", "US_EQ", date(2013, 1, 1), date(2013, 12, 31), ("BULL",), "calm_share"),
        Episode("A4", "calm 2017", "US_EQ", date(2017, 1, 1), date(2017, 12, 31), ("BULL",), "calm_share"),
        Episode("A5", "2008 collapse", "OIL", date(2008, 7, 14), date(2008, 12, 31), ("BEAR", "TURBULENT"), "episode_share"),
        Episode("A5", "COVID", "OIL", date(2020, 3, 6), date(2020, 4, 30), ("BEAR", "TURBULENT"), "episode_share"),
    )


def reported_episodes() -> tuple[Episode, ...]:
    return (
        Episode("A-R1", "2008-10", "GOLD", date(2008, 10, 1), date(2008, 10, 31), ("TURBULENT",), "episode_share", gate=False),
        Episode("A-R1", "2013-04", "GOLD", date(2013, 4, 1), date(2013, 4, 30), ("TURBULENT",), "episode_share", gate=False),
        Episode("A-R2", "2008 H2", "USD", date(2008, 7, 1), date(2008, 12, 31), ("TURBULENT",), "episode_share", gate=False),
        Episode("A-R2", "2022", "USD", date(2022, 1, 1), date(2022, 12, 31), ("TURBULENT",), "episode_share", gate=False),
        Episode("A-R3", "2008 H2", "COMMOD", date(2008, 7, 1), date(2008, 12, 31), ("BEAR", "TURBULENT"), "episode_share", gate=False),
        Episode("A-R3", "2014-15", "COMMOD", date(2014, 1, 1), date(2015, 12, 31), ("BEAR", "TURBULENT"), "episode_share", gate=False),
        # Every market, and every window is inside the sealed block, so these
        # records exist to say "out of window" rather than to score anything.
        Episode("A-R4", "2025 tariff shock", "*", date(2025, 1, 1), date(2025, 12, 31), ("TURBULENT",), "episode_share", gate=False),
    )


def _episode_record(ep_trend: Episode, score: scoring.MarketScore, policy: Policy) -> dict:
    detail = {"labels": list(ep_trend.labels)}
    window = f"{ep_trend.start} to {ep_trend.end}"
    if policy.is_sealed(ep_trend.start) or ep_trend.start > policy.cutoff:
        return metric(
            ep_trend.identifier,
            market=ep_trend.market,
            window=window,
            status=OUT_OF_WINDOW,
            gate=ep_trend.gate,
            unit="share_of_days",
            reason=(
                f"inside the sealed verification block {policy.sealed_start} to "
                f"{policy.verification_end}; the research harness does not read it"
            ),
            detail=dict(detail, case=ep_trend.name),
        )
    inside = [
        {"label": score.labels[index]}
        for index, day in enumerate(score.dates)
        if ep_trend.start <= day <= ep_trend.end
    ]
    share, count = _share(inside, ep_trend.labels)
    if share is None:
        return metric(
            ep_trend.identifier,
            market=ep_trend.market,
            window=window,
            status=UNAVAILABLE,
            gate=ep_trend.gate,
            unit="share_of_days",
            reason="the market published no record inside the window",
            detail=dict(detail, case=ep_trend.name),
        )
    threshold = getattr(policy.thresholds, ep_trend.threshold)
    status = PASS if share >= threshold else FAIL
    reason = None
    if ep_trend.reach:
        reached = bool(inside and inside[0]["label"] in ep_trend.labels)
        detail["reached_by_window_open"] = reached
        if not reached:
            status = FAIL
            reason = (
                f"the first label inside the window is {inside[0]['label']}, "
                f"not {ep_trend.labels[0]}"
            )
    if status == FAIL and reason is None:
        reason = f"{share:.1%} of {count} days carried {' or '.join(ep_trend.labels)}"
    if not ep_trend.gate:
        # Reported episodes are diagnostics: the share and the label counts are
        # published, but there is no threshold, so neither pass nor fail applies.
        status = REPORTED
        threshold = None
    detail["case"] = ep_trend.name
    detail["label_counts"] = {
        label: sum(1 for record in inside if record["label"] == label) for label in regime_module.LABELS
    }
    return metric(
        ep_trend.identifier,
        market=ep_trend.market,
        window=window,
        value=round(share, 6),
        threshold=threshold,
        unit="share_of_days",
        n=count,
        status=status,
        reason=reason,
        gate=ep_trend.gate,
        detail=detail,
    )


def _expand(episodes: Sequence[Episode], policy: Policy) -> list[Episode]:
    expanded: list[Episode] = []
    for episode in episodes:
        if episode.market == "*":
            expanded.extend(
                replace_episode(episode, market)
                for market in policy.markets
            )
        else:
            expanded.append(episode)
    return expanded


def replace_episode(episode: Episode, market: str) -> Episode:
    from dataclasses import replace

    return replace(episode, market=market)


def episode_metrics(scores: Mapping[str, scoring.MarketScore], policy: Policy) -> list[dict]:
    records: list[dict] = []
    for episode in _expand(gating_episodes() + reported_episodes(), policy):
        score = scores.get(episode.market)
        if score is None:
            sealed = policy.is_sealed(episode.start)
            status = OUT_OF_WINDOW if sealed else UNAVAILABLE
            if sealed:
                reason = (
                    f"{episode.market} was not scored in this run, and the window is inside "
                    f"the sealed verification block"
                )
            else:
                reason = f"{episode.market} was not scored in this run"
            records.append(
                metric(
                    episode.identifier,
                    market=episode.market,
                    window=f"{episode.start} to {episode.end}",
                    status=status,
                    gate=episode.gate,
                    unit="share_of_days",
                    reason=reason,
                    detail={"case": episode.name, "labels": list(episode.labels)},
                )
            )
            continue
        records.append(_episode_record(episode, score, policy))
    return records


def _label_agreement(
    primary: scoring.MarketScore, robustness: scoring.MarketScore
) -> tuple[float | None, int]:
    index = {day: position for position, day in enumerate(robustness.dates)}
    pairs = [
        (primary.labels[position], robustness.labels[index[day]])
        for position, day in enumerate(primary.dates)
        if day in index
    ]
    if not pairs:
        return None, 0
    return sum(1 for left, right in pairs if left == right) / len(pairs), len(pairs)


def stability_metrics(
    scores: Mapping[str, scoring.MarketScore],
    robustness: Mapping[str, scoring.MarketScore],
    policy: Policy,
) -> list[dict]:
    records: list[dict] = []
    for market, score in scores.items():
        summary = _summary(score)
        window = f"{summary.first} to {summary.last}"
        records.append(
            metric(
                "B1",
                market=market,
                window=window,
                value=round(summary.changes_per_year, 4),
                threshold=policy.thresholds.changes_per_year,
                unit="changes_per_year",
                n=summary.changes,
                status=PASS if summary.changes_per_year <= policy.thresholds.changes_per_year else FAIL,
                reason=None
                if summary.changes_per_year <= policy.thresholds.changes_per_year
                else f"{summary.changes} changes over {summary.first} to {summary.last}",
            )
        )
        records.append(
            metric(
                "B2",
                market=market,
                window=window,
                value=summary.worst_year_changes,
                threshold=policy.thresholds.worst_year_changes,
                unit="changes_in_a_calendar_year",
                n=summary.changes,
                status=PASS
                if summary.worst_year_changes <= policy.thresholds.worst_year_changes
                else FAIL,
                reason=None
                if summary.worst_year_changes <= policy.thresholds.worst_year_changes
                else f"worst year {summary.worst_year} had {summary.worst_year_changes} changes",
            )
        )
        records.append(
            metric(
                "B3",
                market=market,
                window=window,
                value=round(summary.median_regime_days, 4),
                threshold=policy.thresholds.median_regime_days,
                unit="sessions",
                n=summary.regimes,
                status=PASS
                if summary.median_regime_days >= policy.thresholds.median_regime_days
                else FAIL,
                reason=None
                if summary.median_regime_days >= policy.thresholds.median_regime_days
                else f"median of {summary.regimes} regimes",
            )
        )
        records.append(
            metric(
                "B4",
                market=market,
                window=window,
                value=round(summary.short_regime_share, 4),
                threshold=policy.thresholds.short_regime_share,
                unit="share_of_regimes",
                n=summary.regimes,
                status=PASS
                if summary.short_regime_share <= policy.thresholds.short_regime_share
                else FAIL,
                reason=None
                if summary.short_regime_share <= policy.thresholds.short_regime_share
                else "share of regimes shorter than five sessions",
            )
        )
        other = robustness.get(market)
        if other is None:
            records.append(
                metric(
                    "B5",
                    market=market,
                    window=window,
                    threshold=policy.thresholds.seed_agreement,
                    unit="share_of_days",
                    status=UNAVAILABLE,
                    reason="the robustness seed run did not finish for this market",
                )
            )
            continue
        agreement, count = _label_agreement(score, other)
        records.append(
            metric(
                "B5",
                market=market,
                window=window,
                value=None if agreement is None else round(agreement, 6),
                threshold=policy.thresholds.seed_agreement,
                unit="share_of_days",
                n=count,
                status=UNAVAILABLE
                if agreement is None
                else (PASS if agreement >= policy.thresholds.seed_agreement else FAIL),
                reason=None
                if agreement is None
                else (
                    None
                    if agreement >= policy.thresholds.seed_agreement
                    else f"agreement on {count} shared dates"
                ),
                detail={"robustness_seeds": list(policy.robustness_seeds)},
            )
        )
    return records


def _summary(score: scoring.MarketScore):
    """The classifier's own turnover summary, over the replay's labels."""
    return regime_module.summary(
        SimpleNamespace(market=score.market, records=_summary_records(score))
    )


def _summary_records(score: scoring.MarketScore):
    return [
        regime_module.Record(
            as_of_date=day,
            market=score.market,
            label=str(score.labels[index]),
            confidence=float(score.confidence[index]),
            ambiguous=bool(score.ambiguous[index]),
            p_bull=float(score.p_bull[index]),
            p_bear=float(score.p_bear[index]),
            p_turbulent=float(score.p_turbulent[index]),
            days_in_regime=0,
            previous_label=None,
            exp_ret_1m=0.0,
            ret_1m_p10=0.0,
            ret_1m_p90=0.0,
            hist_ret_1m_label=None,
            hist_n_label=0,
            horizon_days=score.horizon,
            close=None,
            model_version="",
            fit_date=day,
        )
        for index, day in enumerate(score.dates)
    ]


def _holdout_mask(score: scoring.MarketScore, policy: Policy) -> np.ndarray:
    return scoring.monthly_mask(score) & samples.purged_origins(
        score.dates,
        horizon=score.horizon,
        lag=score.lag,
        start=policy.holdout.start,
        end=policy.holdout.end,
    )


def _full_mask(score: scoring.MarketScore, policy: Policy) -> np.ndarray:
    return scoring.monthly_mask(score) & samples.purged_origins(
        score.dates,
        horizon=score.horizon,
        lag=score.lag,
        start=policy.full.start,
        end=policy.full.end,
    )


def forecast_error_squared(
    score: scoring.MarketScore, mask: np.ndarray, forecast: str
) -> tuple[float | None, int]:
    """Out-of-sample R^2 of ``forecast`` against the expanding-mean benchmark."""
    estimate = score.m_headline if forecast == "headline" else score.estimator(forecast)
    valid = mask & np.isfinite(score.y) & np.isfinite(estimate) & np.isfinite(score.benchmark_mu)
    if valid.sum() < 2:
        return None, int(valid.sum())
    truth = score.y[valid]
    denominator = float(np.sum((truth - score.benchmark_mu[valid]) ** 2))
    if denominator <= 0.0:
        return None, int(valid.sum())
    numerator = float(np.sum((truth - estimate[valid]) ** 2))
    return 1.0 - numerator / denominator, int(valid.sum())


def c1_r2(score: scoring.MarketScore, mask: np.ndarray) -> tuple[float | None, int]:
    return forecast_error_squared(score, mask, "headline")


def c2_coverage(score: scoring.MarketScore, mask: np.ndarray) -> tuple[float | None, int]:
    valid = mask & np.isfinite(score.y) & np.isfinite(score.p10) & np.isfinite(score.p90)
    if valid.sum() == 0:
        return None, 0
    inside = (score.y[valid] >= score.p10[valid]) & (score.y[valid] <= score.p90[valid])
    return float(np.mean(inside)), int(valid.sum())


def c3_separation(score: scoring.MarketScore, mask: np.ndarray) -> tuple[float | None, int, int]:
    """TURBULENT vs BULL mean realised volatility *inside* each target window.

    Scope §4 C3 asks for "realised forward 1-month volatility", so the quantity
    is the annualised RMS of the daily returns in the window that starts at the
    origin's next close. Taking the standard deviation of the monthly returns
    across origins instead would mix changes in the mean into a volatility
    ratio.
    """
    realised = scoring.realised_window_volatility(score)
    turbulent = (
        mask
        & (score.labels == regime_module.LABELS[regime_module.TURBULENT])
        & np.isfinite(realised)
    )
    bull = (
        mask & (score.labels == regime_module.LABELS[regime_module.BULL]) & np.isfinite(realised)
    )
    if turbulent.sum() < 10 or bull.sum() < 10:
        return None, int(turbulent.sum()), int(bull.sum())
    lower = float(np.mean(realised[bull]))
    if lower <= 0.0:
        return None, int(turbulent.sum()), int(bull.sum())
    return float(np.mean(realised[turbulent])) / lower, int(turbulent.sum()), int(bull.sum())


def forecast_metrics(
    scores: Mapping[str, scoring.MarketScore],
    policy: Policy,
    cash: Mapping[date, float],
) -> list[dict]:
    records: list[dict] = []
    c1_positive: list[str] = []
    for market, score in scores.items():
        holdout = _holdout_mask(score, policy)
        window = f"hold-out {policy.holdout.start} to {policy.holdout.end}"

        r2, count = c1_r2(score, holdout)
        if r2 is None:
            records.append(
                metric(
                    "C1",
                    market=market,
                    window=window,
                    unit="r2_os",
                    threshold=0.0,
                    n=count,
                    status=UNAVAILABLE,
                    reason="fewer than two scored month-end hold-out origins",
                )
            )
        else:
            passed = r2 > 0.0
            if passed:
                c1_positive.append(market)
            records.append(
                metric(
                    "C1",
                    market=market,
                    window=window,
                    value=round(r2, 6),
                    threshold=0.0,
                    unit="r2_os",
                    n=count,
                    status=PASS if passed else FAIL,
                    gate=False,  # C1/aggregate carries the spec's pass rule
                    reason=None if passed else f"R2_OS {r2:.4f} on {count} month-end origins",
                    detail={
                        "headline_estimator": score.headline,
                        "gates_via": "C1/aggregate",
                    },
                )
            )

        coverage, count = c2_coverage(score, holdout)
        if coverage is None:
            records.append(
                metric(
                    "C2",
                    market=market,
                    window=window,
                    unit="share_in_band",
                    threshold=(policy.thresholds.coverage_low, policy.thresholds.coverage_high),
                    status=UNAVAILABLE,
                    reason="no matured hold-out origin carried a published band",
                )
            )
        else:
            inside = (
                policy.thresholds.coverage_low <= coverage <= policy.thresholds.coverage_high
            )
            records.append(
                metric(
                    "C2",
                    market=market,
                    window=window,
                    value=round(coverage, 6),
                    threshold=(policy.thresholds.coverage_low, policy.thresholds.coverage_high),
                    unit="share_in_band",
                    n=count,
                    status=PASS if inside else FAIL,
                    reason=None
                    if inside
                    else f"{coverage:.1%} of {count} realised returns fell inside the 10-90 band",
                )
            )

        # §4's general rule puts the C1-C4 verdict on the judgment window; only
        # C4 names the full window explicitly. The full-window ratio is reported
        # alongside it, never gated.
        for suffix, mask, gated in (
            ("judgment", holdout, True),
            ("full window", _full_mask(score, policy), False),
        ):
            ratio, turbulent_count, bull_count = c3_separation(score, mask)
            label = "C3" if gated else "C3/full"
            if ratio is None:
                records.append(
                    metric(
                        label,
                        market=market,
                        window=suffix,
                        unit="ratio",
                        threshold=policy.thresholds.volatility_ratio,
                        n=turbulent_count + bull_count,
                        status=UNAVAILABLE,
                        gate=gated,
                        reason=(
                            f"needs at least 10 month-end origins per state; got "
                            f"{turbulent_count} TURBULENT and {bull_count} BULL"
                        ),
                    )
                )
                continue
            passed = ratio >= policy.thresholds.volatility_ratio
            records.append(
                metric(
                    label,
                    market=market,
                    window=suffix,
                    value=round(ratio, 6),
                    threshold=policy.thresholds.volatility_ratio,
                    unit="ratio",
                    n=turbulent_count + bull_count,
                    status=(PASS if passed else FAIL) if gated else REPORTED,
                    gate=gated,
                    reason=None
                    if passed or not gated
                    else f"TURBULENT/BULL realised volatility {ratio:.2f} on {turbulent_count} vs {bull_count} months",
                    detail={
                        "turbulent_months": turbulent_count,
                        "bull_months": bull_count,
                        "measure": "mean annualised RMS of the daily returns inside each target window",
                    },
                )
            )

    # C1's pass rule is the spec's aggregate one: above zero for US_EQ and for at
    # least four of the six markets. A market below zero only clears its own
    # forecast_validated flag, so the per-market records above never gate.
    required = policy.thresholds.c1_markets
    us_equity_positive = "US_EQ" in c1_positive
    passed = us_equity_positive and len(c1_positive) >= required
    unscored = [market for market in policy.markets if market not in scores]
    records.append(
        metric(
            "C1/aggregate",
            market=None,
            window=f"hold-out {policy.holdout.start} to {policy.holdout.end}",
            value=len(c1_positive),
            threshold=required,
            comparator_value=us_equity_positive,
            unit="markets_with_positive_r2_os",
            n=len(scores),
            status=PASS if passed else FAIL,
            reason=None
            if passed
            else (
                f"{len(c1_positive)} of {len(scores)} scored markets beat the expanding mean"
                + (f"; {', '.join(unscored)} could not be scored" if unscored else "")
            ),
            detail={
                "positive": sorted(c1_positive),
                "required": required,
                "us_equity_positive": us_equity_positive,
                "unavailable_markets": unscored,
            },
        )
    )
    records.extend(c4_metrics(scores, policy, cash))
    return records


def _cash_return(rate_percent: float, periods: int = 252) -> float:
    return (1.0 + rate_percent / 100.0) ** (1.0 / periods) - 1.0


def hold_strategy(
    score: scoring.MarketScore,
    policy: Policy,
    cash: Mapping[date, float],
    *,
    start: date,
    end: date,
) -> dict:
    """C4: hold the market while its headline expected excess return is positive.

    The signal is the record's headline estimate minus the T-bill rate over the
    same horizon; it is executed at the next close, so the position set from the
    record at ``t`` earns the return from ``t+2`` onward. Switching costs are
    charged on the day the new position starts. Nothing is filled: a missing
    signal or a missing rate makes the strategy unavailable.
    """
    horizon = score.horizon
    cost = policy.cost_bps_for(score.market) / 10_000.0
    length = len(score.dates)
    rates = np.full(length, np.nan)
    for index, day in enumerate(score.dates):
        previous = score.dates[index - 1] if index else day
        rate = rate_on_or_before(cash, previous)
        if rate is not None:
            rates[index] = rate
    excess = score.m_headline - (rates / 100.0) * horizon / 252.0
    signal = np.where(np.isfinite(excess), excess > 0.0, np.nan)
    position = np.full(length, np.nan)
    position[2:] = signal[:-2]

    # The first two sessions of a history have no signal behind their position
    # (the execution lag is two sessions), so they cannot be traded.
    inside = [
        index
        for index, day in enumerate(score.dates)
        if index >= 2 and start <= day <= end
    ]
    if len(inside) < 30:
        return {"available": False, "reason": f"only {len(inside)} sessions inside the window"}
    missing_signal = sum(1 for index in inside if not np.isfinite(position[index]))
    if missing_signal:
        return {
            "available": False,
            "reason": (
                f"{missing_signal} of {len(inside)} sessions have no headline estimate or "
                f"no T-bill rate, so the strategy cannot be run without filling them"
            ),
        }
    weights = position[inside]
    simple = np.expm1(score.returns[inside])
    cash_leg = np.array([_cash_return(rate if np.isfinite(rate) else np.nan) for rate in rates[inside]])
    switches = np.abs(np.diff(np.concatenate([[weights[0]], weights])))
    costs = switches * cost
    strategy = weights * simple + (1.0 - weights) * cash_leg - costs
    benchmark = simple
    excess_strategy = strategy - cash_leg
    excess_benchmark = benchmark - cash_leg
    return {
        "available": True,
        "start": score.dates[inside[0]].isoformat(),
        "end": score.dates[inside[-1]].isoformat(),
        "sessions": len(inside),
        "switches": int(np.sum(switches > 0)),
        "cost_bps": cost * 10_000.0,
        "time_in_market": float(np.mean(weights)),
        "sharpe": stats.sharpe_ratio(excess_strategy, periods=252),
        "max_drawdown": stats.max_drawdown(strategy),
        "cagr": _cagr(strategy),
        "volatility": float(np.std(strategy, ddof=1) * np.sqrt(252)),
        "sortino": _sortino(excess_strategy),
        "calmar": _calmar(strategy),
        "buy_hold": {
            "sharpe": stats.sharpe_ratio(excess_benchmark, periods=252),
            "max_drawdown": stats.max_drawdown(benchmark),
            "cagr": _cagr(benchmark),
            "volatility": float(np.std(benchmark, ddof=1) * np.sqrt(252)),
        },
    }


def _cagr(returns: np.ndarray) -> float | None:
    wealth = float(np.prod(1.0 + returns))
    if wealth <= 0.0:
        return None
    return wealth ** (252.0 / len(returns)) - 1.0


def _sortino(excess: np.ndarray) -> float | None:
    downside = excess[excess < 0.0]
    if len(downside) < 2:
        return None
    deviation = float(np.std(downside, ddof=1)) * np.sqrt(252)
    if deviation <= 0.0:
        return None
    return float(np.mean(excess) * 252 / deviation)


def _calmar(returns: np.ndarray) -> float | None:
    growth = _cagr(returns)
    drawdown = stats.max_drawdown(returns)
    if growth is None or drawdown <= 0.0:
        return None
    return growth / drawdown


def c4_metrics(
    scores: Mapping[str, scoring.MarketScore],
    policy: Policy,
    cash: Mapping[date, float],
) -> list[dict]:
    records: list[dict] = []
    for market, score in scores.items():
        windows = (
            ("full window", policy.full.start, policy.full.end),
            ("hold-out", policy.holdout.start, policy.holdout.end),
        )
        gated = market == "US_EQ"
        for suffix, start, end in windows:
            result = hold_strategy(score, policy, cash, start=start, end=end)
            label = "C4" if suffix == "full window" else "C4/holdout"
            if not result["available"]:
                records.append(
                    metric(
                        label,
                        market=market,
                        window=suffix,
                        unit="strategy",
                        status=UNAVAILABLE,
                        gate=gated,
                        reason=result["reason"],
                    )
                )
                continue
            sharpe_ok = result["sharpe"] is not None and result["buy_hold"]["sharpe"] is not None and (
                result["sharpe"] >= result["buy_hold"]["sharpe"] - policy.thresholds.sharpe_margin
            )
            benchmark_drawdown = result["buy_hold"]["max_drawdown"]
            cut_ok = benchmark_drawdown > 0.0 and (
                result["max_drawdown"] <= benchmark_drawdown * (1.0 - policy.thresholds.drawdown_cut)
            )
            passed = sharpe_ok and cut_ok
            reasons = []
            if not sharpe_ok:
                reasons.append(
                    f"Sharpe {result['sharpe']:.2f} vs buy-and-hold "
                    f"{result['buy_hold']['sharpe']:.2f} (margin {policy.thresholds.sharpe_margin})"
                    if result["sharpe"] is not None and result["buy_hold"]["sharpe"] is not None
                    else "Sharpe is undefined"
                )
            if not cut_ok:
                reasons.append(
                    f"max drawdown {result['max_drawdown']:.1%} vs buy-and-hold "
                    f"{benchmark_drawdown:.1%}, needs a {policy.thresholds.drawdown_cut:.0%} cut"
                )
            records.append(
                metric(
                    label,
                    market=market,
                    window=suffix,
                    value=round(result["sharpe"], 6) if result["sharpe"] is not None else None,
                    threshold={
                        "sharpe_floor": None
                        if result["buy_hold"]["sharpe"] is None
                        else round(
                            result["buy_hold"]["sharpe"] - policy.thresholds.sharpe_margin, 6
                        ),
                        "drawdown_cap": round(
                            benchmark_drawdown * (1.0 - policy.thresholds.drawdown_cut), 6
                        ),
                    },
                    comparator_value=round(benchmark_drawdown, 6),
                    unit="sharpe",
                    n=result["sessions"],
                    status=(PASS if passed else FAIL) if gated else REPORTED,
                    gate=gated,
                    reason=None if passed or not gated else "; ".join(reasons),
                    detail=result,
                )
            )
    return records


def operations_metrics(
    policy: Policy,
    *,
    determinism: Sequence[dict],
    truncation: Sequence[dict],
    withholding: Mapping[str, dict] | None,
    scored_markets: Sequence[str],
) -> list[dict]:
    records: list[dict] = [
        metric(
            "D1",
            window="20-session live trial",
            unit="share_of_sessions_on_time",
            threshold=1.0,
            status=UNAVAILABLE,
            reason=(
                "needs a scheduled 20-session live trial against the 19:00 New York "
                "deadline; the research harness scores stored history and cannot run it"
            ),
        )
    ]

    pairs = [pair for market_report in truncation for pair in market_report.get("pairs", [])]
    matches = sum(1 for pair in pairs if pair["matches"])
    requested = policy.thresholds.lookahead_pairs
    if not pairs:
        records.append(
            metric(
                "D2",
                window="50 seeded (date, market) pairs",
                unit="share_reproduced",
                threshold=1.0,
                status=UNAVAILABLE,
                reason="the truncation check produced no comparable pairs",
            )
        )
    else:
        complete = len(pairs) >= requested
        if matches < len(pairs):
            status = FAIL
            reason = f"{matches} of {len(pairs)} records reproduced"
        elif not complete:
            # Nothing reproduced a different record, but the sample is short of
            # the requirement, so the criterion is not evidenced rather than
            # passed or failed.
            status = UNAVAILABLE
            reason = (
                f"only {len(pairs)} of the {requested} required pairs were replayed in "
                f"this run; every replayed pair reproduced its record"
            )
        else:
            status = PASS
            reason = None
        records.append(
            metric(
                "D2",
                window=f"{len(pairs)} seeded (date, market) pairs",
                value=round(matches / len(pairs), 6),
                threshold=1.0,
                unit="share_reproduced",
                n=len(pairs),
                status=status,
                reason=reason,
                detail={
                    "requested": requested,
                    "checked": len(pairs),
                    "mismatches": [pair for pair in pairs if not pair["matches"]][:10],
                },
            )
        )

    # D3's evidence is every market's independent full recompute: the
    # truncation job relabels the whole history in its own worker, so its hash
    # must equal the primary run's. The seeded repeat is the fallback for a run
    # with the truncation check disabled.
    recomputes = [
        {
            "market": entry["market"],
            "identical": bool(entry.get("identical")),
            "source": "truncation replay (independent worker)",
            "full_hash": entry.get("full_hash"),
            "expected_hash": entry.get("expected_hash"),
        }
        for entry in truncation
        if entry.get("status") == "SCORED"
    ]
    recomputes.extend(
        {
            "market": entry["market"],
            "identical": bool(entry["identical"]),
            "source": f"seeded repeat ({entry['seed_set']})",
            "full_hash": entry.get("repeat_hash"),
            "expected_hash": entry.get("first_hash"),
        }
        for entry in determinism
    )
    if not recomputes:
        records.append(
            metric(
                "D3",
                window="two full recomputes",
                unit="identical_artifacts",
                threshold=True,
                status=UNAVAILABLE,
                reason=(
                    "neither the truncation replay nor the seeded repeat ran, so no "
                    "second full recompute exists"
                ),
            )
        )
    else:
        identical = [entry for entry in recomputes if entry["identical"]]
        passed = len(identical) == len(recomputes)
        markets = sorted({entry["market"] for entry in recomputes})
        records.append(
            metric(
                "D3",
                window=f"full recompute of {', '.join(markets)}",
                value=len(identical),
                threshold=len(recomputes),
                unit="identical_artifacts",
                n=len(recomputes),
                status=PASS if passed else FAIL,
                reason=None
                if passed
                else "; ".join(
                    f"{entry['market']} {entry['source']} hash differs"
                    for entry in recomputes
                    if not entry["identical"]
                ),
                detail={"runs": recomputes, "markets_recomputed": markets},
            )
        )

    if not withholding:
        records.append(
            metric(
                "D4",
                window="one market's input removed",
                unit="withheld_market",
                threshold=True,
                status=UNAVAILABLE,
                reason=(
                    "no withholding drill ran; the scorecard needs a scored market to "
                    "compare against"
                ),
            )
        )
    else:
        failures = [market for market, entry in withholding.items() if entry["status"] != PASS]
        passed = not failures and len(scored_markets) >= 1
        records.append(
            metric(
                "D4",
                window="one market's input removed",
                value=len(withholding) - len(failures),
                threshold=len(withholding),
                unit="withheld_markets",
                n=len(withholding),
                status=PASS if passed else FAIL,
                reason=None
                if passed
                else "; ".join(f"{market}: {entry['reason']}" for market, entry in withholding.items() if entry["status"] != PASS),
                detail={
                    "drills": dict(withholding),
                    "other_markets_scored": list(scored_markets),
                },
            )
        )
    return records


def summarise(criteria: Sequence[dict]) -> dict:
    """Per-section and overall verdicts over the gating records only."""
    sections: dict[str, dict] = {}
    for letter, title in SECTIONS.items():
        records = [
            record
            for record in criteria
            if record["criterion"].startswith(letter) and record["gate"]
        ]
        counts = {PASS: 0, FAIL: 0, UNAVAILABLE: 0, OUT_OF_WINDOW: 0}
        for record in records:
            if record["status"] in counts:
                counts[record["status"]] += 1
        if counts[FAIL]:
            status = FAIL
        elif counts[UNAVAILABLE] or counts[OUT_OF_WINDOW]:
            status = "INCOMPLETE"
        else:
            status = PASS
        sections[letter] = {"title": title, "status": status, "counts": counts, "total": len(records)}
    if any(section["status"] == FAIL for section in sections.values()):
        verdict = FAIL
    elif any(section["status"] == "INCOMPLETE" for section in sections.values()):
        verdict = "INCOMPLETE"
    else:
        verdict = PASS
    return {
        "verdict": verdict,
        "sections": sections,
        "criteria_scored": sum(1 for record in criteria if record["gate"]),
        "criteria_passed": sum(1 for record in criteria if record["gate"] and record["status"] == PASS),
        "criteria_failed": sum(1 for record in criteria if record["gate"] and record["status"] == FAIL),
    }
