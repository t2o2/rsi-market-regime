"""Walk-forward label runs for the harness, one job per market and seed set.

Labels come from the shipped classifier (``market_regime.regime``); this module
only orchestrates them:

- every run reads a validated pre-cutoff snapshot (``data.load_snapshot``);
- the primary seed set and the robustness seed set are separate jobs, so B5 is a
  second real replay rather than a re-scored first one;
- each run's label records hash canonically, which is what makes D3 (two
  recomputes are byte-identical) a comparison of hashes rather than of hopes;
- a market whose data fails coverage is recorded as ``UNAVAILABLE`` with the
  classifier's own reason, so one bad market cannot take the scorecard down.

Jobs are module-level and take only picklable arguments, so they run unchanged
in a process pool. Each worker re-validates the snapshot's seal on purpose: a
worker that somehow received a later cutoff must fail, not label.
"""

from __future__ import annotations

import hashlib
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import numpy as np

from ..regime import MarketSpec, Record, label_market, refit_plan
from ..sources import DataError
from .data import Snapshot, load_snapshot, market_panel, market_view, snapshot_from_rows
from .policy import Policy

PRIMARY = "primary"
ROBUSTNESS = "robustness"

_FLOAT_FORMAT = ".17g"


@dataclass
class MarketLabels:
    """One market's labelled history for one seed set."""

    market: str
    seed_set: str
    records: list[Record] = field(default_factory=list)
    returns: np.ndarray = field(default_factory=lambda: np.empty(0))
    status: str = "SCORED"
    reason: str | None = None
    refits: int = 0
    notes: list[str] = field(default_factory=list)
    artifact_hash: str = ""

    def __len__(self) -> int:
        return len(self.records)

    @property
    def first(self) -> date | None:
        return self.records[0].as_of_date if self.records else None

    @property
    def last(self) -> date | None:
        return self.records[-1].as_of_date if self.records else None

    def as_dict(self) -> dict:
        return {
            "market": self.market,
            "seed_set": self.seed_set,
            "status": self.status,
            "reason": self.reason,
            "records": len(self.records),
            "first": None if self.first is None else self.first.isoformat(),
            "last": None if self.last is None else self.last.isoformat(),
            "refits": self.refits,
            "artifact_hash": self.artifact_hash or None,
            "notes": list(self.notes),
            "model_version": self.records[0].model_version if self.records else None,
        }


def label_text(labels: MarketLabels) -> str:
    """The canonical text form of a label run, used for hashing and for audits."""
    lines = [
        "as_of_date,market,label,confidence,ambiguous,p_bull,p_bear,p_turbulent,"
        "days_in_regime,previous_label,exp_ret_1m,ret_1m_p10,ret_1m_p90,"
        "hist_ret_1m_label,hist_n_label,horizon_days,close,fit_date,model_version,seed_set"
    ]
    for record in labels.records:
        close = "" if record.close is None else format(record.close, _FLOAT_FORMAT)
        historical = (
            ""
            if record.hist_ret_1m_label is None
            else format(record.hist_ret_1m_label, _FLOAT_FORMAT)
        )
        fields = (
            record.as_of_date.isoformat(),
            record.market,
            record.label,
            format(record.confidence, _FLOAT_FORMAT),
            "true" if record.ambiguous else "false",
            format(record.p_bull, _FLOAT_FORMAT),
            format(record.p_bear, _FLOAT_FORMAT),
            format(record.p_turbulent, _FLOAT_FORMAT),
            str(record.days_in_regime),
            record.previous_label or "",
            format(record.exp_ret_1m, _FLOAT_FORMAT),
            format(record.ret_1m_p10, _FLOAT_FORMAT),
            format(record.ret_1m_p90, _FLOAT_FORMAT),
            historical,
            str(record.hist_n_label),
            str(record.horizon_days),
            close,
            record.fit_date.isoformat(),
            record.model_version,
            labels.seed_set,
        )
        lines.append(",".join(fields))
    return "\n".join(lines) + "\n"


def hash_labels(labels: MarketLabels) -> str:
    return hashlib.sha256(label_text(labels).encode("utf-8")).hexdigest()


def label_from_snapshot(
    snapshot: Snapshot,
    policy: Policy,
    market: str,
    *,
    seed_set: str = PRIMARY,
    spec: MarketSpec | None = None,
) -> MarketLabels:
    """Label one market; a data failure is recorded, never raised past the caller."""
    market_spec = spec or policy.market_spec(market)
    seeds = policy.model.seeds if seed_set == PRIMARY else policy.robustness_seeds
    result = MarketLabels(market=market, seed_set=seed_set)
    try:
        panel = market_panel(snapshot, market_spec, policy)
        everything = label_market(
            market_spec,
            panel.built,
            panel.closes,
            config=policy.classifier_config(seeds=seeds),
            notes=panel.notes,
        )
        plan = refit_plan(panel.built.dates, market_spec.minimum_history_years)
        first = plan[0]
        result.records = everything.records
        result.returns = panel.built.values[first:, 0].copy()
        result.refits = everything.refits
        result.notes = list(everything.notes)
        result.artifact_hash = hash_labels(result)
    except DataError as error:
        result.status = "UNAVAILABLE"
        result.reason = str(error)
        result.records = []
        result.returns = np.empty(0)
        result.artifact_hash = ""
    return result


def _label_job(arguments) -> tuple[str, str, int, MarketLabels]:
    directory, cutoff, policy, market, seed_set, repeat, spec = arguments
    spec = spec or policy.market_spec(market)
    view = market_view(Path(directory), spec, cutoff)
    return (
        market,
        seed_set,
        repeat,
        label_from_snapshot(view, policy, market, seed_set=seed_set, spec=spec),
    )


def run_labels(
    snapshot: Snapshot,
    policy: Policy,
    *,
    markets: tuple[str, ...] | None = None,
    workers: int = 1,
    determinism: bool = True,
    seed_sets: tuple[str, ...] = (PRIMARY, ROBUSTNESS),
    specs: dict[str, MarketSpec] | None = None,
    log=None,
) -> tuple[dict[str, dict[str, MarketLabels]], list[dict]]:
    """Label every market under the primary and robustness seed sets.

    Returns ``(results, determinism)`` where ``results[market][seed_set]`` holds
    the labels and ``determinism`` records whether a second primary run
    reproduced each market's artifact hash.

    ``seed_sets`` narrows the job set. The research run always wants both (B5
    is a second real replay); the sealed verification wants only the primary
    set, because a block is scored on the production seeds alone.
    """
    chosen = markets or policy.markets
    specs = specs or {}
    unknown = [name for name in seed_sets if name not in (PRIMARY, ROBUSTNESS)]
    if unknown:
        raise DataError(f"unknown seed set(s): {', '.join(unknown)}")
    seed_sets = tuple(seed_sets)
    if not seed_sets:
        raise DataError("at least one seed set is required")
    repeated = [market for market in chosen if market in policy.determinism_markets]
    if determinism and not repeated:
        repeated = [chosen[0]]
    if not determinism:
        repeated = []
    jobs = [
        (
            str(snapshot.directory),
            snapshot.cutoff,
            policy,
            market,
            seed_set,
            repeat,
            specs.get(market),
        )
        for market in chosen
        for seed_set in seed_sets
        for repeat in range(1, (1 + policy.determinism_repeats if market in repeated else 1) + 1)
    ]
    results: dict[str, dict[str, MarketLabels]] = {market: {} for market in chosen}
    collected: dict[tuple[str, str, int], MarketLabels] = {}
    if workers <= 1 or len(jobs) == 1:
        for job in jobs:
            market, seed_set, repeat, labels = _label_job(job)
            collected[(market, seed_set, repeat)] = labels
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(_label_job, job): job for job in jobs}
            for index, future in enumerate(as_completed(futures), start=1):
                market, seed_set, repeat, labels = future.result()
                collected[(market, seed_set, repeat)] = labels
                if log:
                    log(
                        f"  [{index}/{len(jobs)}] {market} {seed_set}"
                        f"{'' if repeat == 1 else f' repeat {repeat}'}: {labels.status}"
                    )

    determinism_report: list[dict] = []
    for market in chosen:
        for seed_set in seed_sets:
            first = collected.get((market, seed_set, 1))
            if first is None:
                continue
            results[market][seed_set] = first
            limit = 1 + policy.determinism_repeats if market in repeated else 1
            for repeat in range(2, limit + 1):
                again = collected.get((market, seed_set, repeat))
                identical = again is not None and again.artifact_hash == first.artifact_hash
                determinism_report.append(
                    {
                        "market": market,
                        "seed_set": seed_set,
                        "repeat": repeat,
                        "identical": identical,
                        "first_hash": first.artifact_hash,
                        "repeat_hash": None if again is None else again.artifact_hash,
                        "status": "PASS" if identical else "FAIL",
                    }
                )
    return results, determinism_report


def sample_truncation_dates(
    labels: MarketLabels, policy: Policy, *, count: int, seed: int
) -> list[date]:
    """Deterministic sample of labelled dates for the truncation check."""
    eligible = [
        record.as_of_date
        for record in labels.records
        if policy.evaluation_from <= record.as_of_date <= policy.cutoff
    ]
    if not eligible:
        return []
    wanted = min(count, len(eligible))
    rng = np.random.default_rng(seed)
    positions = rng.choice(len(eligible), size=wanted, replace=False)
    return sorted(eligible[int(position)] for position in positions)


def _truncated_run(
    snapshot: Snapshot, policy: Policy, market: str, seed_set: str, day: date, spec: MarketSpec
) -> MarketLabels:
    result = MarketLabels(market=market, seed_set=seed_set)
    try:
        panel = market_panel(snapshot, spec, policy, as_of=day)
        everything = label_market(
            spec,
            panel.built,
            panel.closes,
            config=policy.classifier_config(
                seeds=policy.model.seeds if seed_set == PRIMARY else policy.robustness_seeds
            ),
            notes=panel.notes,
        )
        result.records = everything.records
        result.refits = everything.refits
    except DataError as error:
        result.status = "UNAVAILABLE"
        result.reason = str(error)
    return result


def _truncation_job(arguments) -> dict:
    directory, cutoff, policy, market, seed_set, pairs, spec, expected_hash = arguments
    spec = spec or policy.market_spec(market)
    snapshot = market_view(Path(directory), spec, cutoff)
    full = label_from_snapshot(snapshot, policy, market, seed_set=seed_set, spec=spec)
    if full.status != "SCORED":
        return {
            "market": market,
            "seed_set": seed_set,
            "status": "UNAVAILABLE",
            "reason": full.reason,
            "pairs": [],
            "full_hash": None,
            "expected_hash": expected_hash,
            "identical": False,
        }
    by_date = {record.as_of_date: record for record in full.records}
    comparisons: list[dict] = []
    for day in pairs:
        truncated = _truncated_run(snapshot, policy, market, seed_set, day, spec)
        expected = by_date[day]
        actual = truncated.records[-1] if truncated.records else None
        matches = actual is not None and actual == expected
        comparisons.append(
            {
                "market": market,
                "date": day.isoformat(),
                "matches": matches,
                "expected_label": expected.label,
                "actual_label": None if actual is None else actual.label,
                "reason": None
                if matches
                else ("the truncated run published no record" if actual is None else "field mismatch"),
            }
        )
    return {
        "market": market,
        "seed_set": seed_set,
        "status": "SCORED",
        "pairs": comparisons,
        # This worker relabelled the market's whole history independently; the
        # hash is D3's second full recompute for every market, not just one.
        "full_hash": full.artifact_hash,
        "expected_hash": expected_hash,
        "identical": expected_hash is not None and full.artifact_hash == expected_hash,
    }


def run_truncation_checks(
    snapshot: Snapshot,
    policy: Policy,
    results: dict[str, dict[str, MarketLabels]],
    *,
    markets: tuple[str, ...] | None = None,
    workers: int = 1,
    pairs: int | None = None,
    specs: dict[str, MarketSpec] | None = None,
    log=None,
) -> list[dict]:
    """D2: recompute with data truncated at a date and reproduce that date's record."""
    chosen = markets or policy.markets
    specs = specs or {}
    wanted = policy.thresholds.lookahead_pairs if pairs is None else pairs
    per_market = max(1, -(-wanted // max(1, len(chosen))))
    jobs = []
    for position, market in enumerate(chosen):
        labels = results.get(market, {}).get(PRIMARY)
        if labels is None or labels.status != "SCORED":
            continue
        days = sample_truncation_dates(
            labels, policy, count=per_market, seed=policy.lookahead_seed + position
        )
        if days:
            jobs.append(
                (
                    str(snapshot.directory),
                    snapshot.cutoff,
                    policy,
                    market,
                    PRIMARY,
                    tuple(days),
                    specs.get(market),
                    labels.artifact_hash,
                )
            )
    if not jobs:
        return []
    if workers <= 1 or len(jobs) == 1:
        reports = [_truncation_job(job) for job in jobs]
        if log:
            for report in reports:
                _log_truncation(log, report)
        return reports
    with ProcessPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(_truncation_job, job) for job in jobs]
        reports = []
        for future in as_completed(futures):
            report = future.result()
            reports.append(report)
            if log:
                _log_truncation(log, report)
        # Keep the report order stable regardless of completion order.
        order = {market: position for position, market in enumerate(chosen)}
        return sorted(reports, key=lambda report: order.get(report["market"], len(order)))


def _log_truncation(log, report: dict) -> None:
    pairs = report.get("pairs", [])
    matches = sum(1 for pair in pairs if pair["matches"])
    identical = "identical" if report.get("identical") else "DIFFERS"
    log(
        f"  truncation {report['market']}: {matches}/{len(pairs)} records reproduced, "
        f"full replay {identical}"
    )


def run_withholding_drill(
    snapshot: Snapshot, policy: Policy, market: str, *, spec: MarketSpec | None = None
) -> dict:
    """D4: remove five sessions of one market's input and confirm it is withheld.

    The holed market must fail loudly with a reason while the run carries on.
    Five consecutive sessions inside the history is a hole no sparse feed would
    have, so the classifier's own coverage rule is what fires; nothing in the
    drill is stubbed or monkeypatched.
    """
    spec = spec or policy.market_spec(market)
    series_rows = sorted(
        (row for row in snapshot.rows if row.series is spec.series), key=lambda row: row.date
    )
    if len(series_rows) < 60:
        return {
            "market": market,
            "status": "UNAVAILABLE",
            "reason": f"only {len(series_rows)} stored sessions; too few to hole",
        }
    middle = len(series_rows) // 2
    removed = {row.date for row in series_rows[middle : middle + 5]}
    rows = tuple(row for row in snapshot.rows if not (row.series is spec.series and row.date in removed))
    holed = snapshot_from_rows(rows, cutoff=snapshot.cutoff, directory=snapshot.directory)
    result = label_from_snapshot(holed, policy, market, seed_set=PRIMARY, spec=spec)
    withheld = result.status == "UNAVAILABLE" and bool(result.reason)
    return {
        "market": market,
        "status": "PASS" if withheld else "FAIL",
        "reason": result.reason
        if withheld
        else f"the holed market was not withheld (status {result.status})",
        "sessions_removed": len(removed),
        "first_removed": min(removed).isoformat(),
    }
