"""The MARK-4 scorecard: one JSON document, rendered into the report.

The document carries both of the things MARK-8 §5 asks for:

- the **trial scorecard** (identity, models, data, primary RFS test, guardrails,
  diagnostics, PBO placeholder, decision, artifacts, environment), validated
  against the shipped JSON Schema before it is written;
- the **v1 criteria table** (every §4 A-D criterion with an explicit status),
  which is what makes the report answer "pass or fail" for each one.

Wall-clock fields (``created_at``, ``runtime_s``) are excluded from the payload
hash, so two runs over the same data, policy and code produce the same hash and
two genuinely different runs never do.
"""

from __future__ import annotations

import hashlib
import json
import platform
import sys
from datetime import UTC, date, datetime
from importlib import resources
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np

from ..sources import DataError
from . import criteria, samples, scoring, stats
from .labels import MarketLabels, label_text
from .policy import HARNESS_RELEASE, Policy

SCHEMA_VERSION = "1.2"
SCHEMA_NAME = "scorecard.schema.json"
EXAMPLE_NAME = "scorecard.example.json"
TRIAL_TEMPLATE = "MARK-4/{policy}/{split}"

# §2.4's minimum effect, expressed as the comparator's share of RFS.
DELTA_MIN_FLOOR = 0.005
DELTA_MIN_FRACTION = 0.1


def harness_fingerprint() -> str:
    """SHA-256 over the harness package's own source files.

    A scorecard has to say which code produced it. The git SHA is unavailable
    from an installed wheel, so the modules' bytes are the identifier.
    """
    root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.py")):
        digest.update(path.relative_to(root).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    # The sleeve estimator lives outside the harness package but produces this
    # scorecard's C5-C7 block, so its bytes belong to the harness identity too.
    estimator = root.parent / "sleeve_forecast.py"
    if estimator.exists():
        digest.update(estimator.name.encode("utf-8"))
        digest.update(estimator.read_bytes())
    return digest.hexdigest()


def lockfile_hash(root: Path | None = None) -> str:
    for candidate in (root, Path.cwd(), *Path.cwd().parents):
        if candidate is None:
            continue
        lock = candidate / "uv.lock"
        if lock.exists():
            return hashlib.sha256(lock.read_bytes()).hexdigest()
    raise DataError("uv.lock not found from the working directory; cannot record the environment")


def segment_mask(score: scoring.MarketScore, policy: Policy, kind: str) -> np.ndarray:
    """Month-end, matured, purged origins for one segment."""
    windows = {
        "training": (policy.training.start, policy.training.end),
        "test": (policy.test.start, policy.test.end),
        "selection": (policy.selection.start, policy.selection.end),
        "holdout": (policy.holdout.start, policy.holdout.end),
        "full": (policy.full.start, policy.full.end),
    }
    if kind not in windows:
        raise DataError(f"unknown segment {kind!r}")
    start, end = windows[kind]
    return scoring.monthly_mask(score) & samples.purged_origins(
        score.dates, horizon=score.horizon, lag=score.lag, start=start, end=end
    )


def rfs_by_market(
    scores: Mapping[str, scoring.MarketScore], policy: Policy, kind: str
) -> dict[str, dict]:
    table: dict[str, dict] = {}
    for market, score in scores.items():
        mask = segment_mask(score, policy, kind)
        entry = {"origins": int(mask.sum()), "rfs": {}, "crps": {}}
        for estimator in policy.headline_candidates:
            value = score.rfs(mask, estimator)
            entry["rfs"][estimator] = None if value is None else float(value)
        chosen = score.rfs(mask)
        entry["rfs"]["headline"] = None if chosen is None else float(chosen)
        candidate = score.crps()
        benchmark = score.benchmark_crps()
        valid = mask & np.isfinite(candidate) & np.isfinite(benchmark)
        entry["crps"] = {
            "candidate": float(np.sum(candidate[valid])) if valid.any() else None,
            "comparator": float(np.sum(benchmark[valid])) if valid.any() else None,
            "n": int(valid.sum()),
        }
        table[market] = entry
    return table


def _moment_differences(
    scores: Mapping[str, scoring.MarketScore], policy: Policy, kind: str
) -> tuple[dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]], list[date]]:
    """Per-market paired differences on a shared date axis."""
    dates: dict[str, tuple[date, ...]] = {}
    candidate_crps: dict[str, np.ndarray] = {}
    benchmark_crps: dict[str, np.ndarray] = {}
    for market, score in scores.items():
        mask = segment_mask(score, policy, kind)
        valid = mask & np.isfinite(score.crps()) & np.isfinite(score.benchmark_crps())
        dates[market] = tuple(day for day, keep in zip(score.dates, valid) if keep)
        candidate_crps[market] = score.crps()[valid]
        benchmark_crps[market] = score.benchmark_crps()[valid]
    axis, aligned_candidate = samples.common_axis(dates, candidate_crps)
    _, aligned_benchmark = samples.common_axis(dates, benchmark_crps)
    series = {
        market: (aligned_candidate[market], aligned_benchmark[market], aligned_benchmark[market])
        for market in scores
    }
    return series, list(axis)


def primary_result(
    scores: Mapping[str, scoring.MarketScore], policy: Policy
) -> tuple[dict, dict]:
    """The §1.1 RFS test on the test segment, with its joint bootstrap."""
    table = rfs_by_market(scores, policy, "test")
    series, axis = _moment_differences(scores, policy, "test")
    if not axis:
        raise DataError("the test segment has no scored month-end origin in any market")
    delta = stats.paired_delta_rfs(
        series,
        mean_block=policy.bootstrap_mean_block,
        paths=policy.bootstrap_paths,
        seed=policy.bootstrap_seed,
        level=0.95,
    )
    positive = [market for market, entry in table.items() if entry["rfs"]["headline"] is not None]
    candidate = float(np.mean([table[market]["rfs"]["headline"] for market in positive])) if positive else None
    per_market = {
        market: {
            "rfs_candidate": table[market]["rfs"]["headline"],
            "rfs_comparator": 0.0 if table[market]["rfs"]["headline"] is not None else None,
            "delta_rfs": delta.per_market.get(market, {}).get("delta"),
            "n": delta.per_market.get(market, {}).get("n", 0),
            "origins": table[market]["origins"],
        }
        for market in table
    }
    per_year = _delta_by_year(scores, policy, "test")
    primary = {
        "rfs_candidate": candidate,
        "rfs_comparator": 0.0,
        "delta_rfs": delta.delta,
        "lower95": delta.lower95,
        "lower95_one_sided": delta.lower95_one_sided,
        "upper95": delta.upper95,
        "se_boot": delta.se,
        "bootstrap_seed": policy.bootstrap_seed,
        "bootstrap_paths": policy.bootstrap_paths,
        "bootstrap_mean_block": policy.bootstrap_mean_block,
        "z_ref": None,
        "n_trials": 0,
        "z_star": None,
        "delta_min": DELTA_MIN_FLOOR,
        "per_market": per_market,
        "per_year": per_year,
        "sample": "month-end non-overlapping origins, matured and purged at both cuts",
        "origins": len(axis),
    }
    return primary, {"rfs": table, "delta": delta}


def _delta_by_year(
    scores: Mapping[str, scoring.MarketScore], policy: Policy, kind: str
) -> dict[str, float | None]:
    per_year: dict[str, list[float]] = {}
    for market, score in scores.items():
        mask = segment_mask(score, policy, kind)
        candidate = score.crps()
        benchmark = score.benchmark_crps()
        valid = mask & np.isfinite(candidate) & np.isfinite(benchmark)
        scale = float(np.mean(benchmark[valid])) if valid.any() else 0.0
        if scale <= 0.0:
            continue
        for index in np.flatnonzero(valid):
            year = str(score.dates[index].year)
            per_year.setdefault(year, []).append(
                float((benchmark[index] - candidate[index]) / scale)
            )
    return {year: float(np.mean(values)) for year, values in sorted(per_year.items())}


def diagnostic_records(
    scores: Mapping[str, scoring.MarketScore],
    policy: Policy,
    primary_detail: Mapping[str, dict],
) -> list[dict]:
    """§1.3 diagnostics: both estimators, decomposition, DM, per-year, labels."""
    records: list[dict] = []
    for market, score in scores.items():
        test_mask = segment_mask(score, policy, "test")
        for estimator in policy.headline_candidates:
            value = score.rfs(test_mask, estimator)
            records.append(
                criteria.metric(
                    f"RFS/{estimator}",
                    market=market,
                    window="test",
                    value=None if value is None else round(value, 6),
                    unit="rfs",
                    n=int(test_mask.sum()),
                    status=criteria.REPORTED,
                    gate=False,
                    detail={"headline": score.headline == estimator},
                )
            )
        # Mean-only and spread-only decompositions of the same candidate.
        for name, mean_part, spread_part in (
            (
                "mean_only",
                score.m_headline,
                score.benchmark_sigma,
            ),
            (
                "spread_only",
                score.benchmark_mu,
                score.spread,
            ),
        ):
            valid = (
                test_mask
                & np.isfinite(score.y)
                & np.isfinite(mean_part)
                & np.isfinite(spread_part)
                & (spread_part > 0)
            )
            benchmark_valid = (
                test_mask
                & np.isfinite(score.y)
                & np.isfinite(score.benchmark_mu)
                & np.isfinite(score.benchmark_sigma)
            )
            if valid.sum() < 2 or benchmark_valid.sum() < 2:
                continue
            candidate = stats.gaussian_crps(mean_part[valid], spread_part[valid], score.y[valid])
            benchmark = stats.gaussian_crps(
                score.benchmark_mu[benchmark_valid],
                score.benchmark_sigma[benchmark_valid],
                score.y[benchmark_valid],
            )
            records.append(
                criteria.metric(
                    f"RFS/{name}",
                    market=market,
                    window="test",
                    value=round(float(1.0 - candidate.sum() / benchmark.sum()), 6),
                    unit="rfs",
                    n=int(valid.sum()),
                    status=criteria.REPORTED,
                    gate=False,
                )
            )
        difference = _paired_differences(score, test_mask)
        records.append(
            criteria.metric(
                "diagnostic/diebold_mariano",
                market=market,
                window="test",
                value=None
                if difference is None
                else round(
                    stats.newey_west_t(difference, lag=max(1, score.horizon)) or 0.0, 6
                ),
                unit="t_statistic_hac",
                n=int(test_mask.sum()),
                status=criteria.REPORTED,
                gate=False,
                reason=None if difference is not None else "no paired score on the test segment",
            )
        )
        records.append(
            criteria.metric(
                "diagnostic/label_structure",
                market=market,
                window="full window",
                value=round(float(np.mean(score.ambiguous)), 6),
                unit="ambiguous_share",
                n=len(score.dates),
                status=criteria.REPORTED,
                gate=False,
                detail={
                    "counts": {
                        label: int(np.sum(score.labels == label)) for label in ("BULL", "BEAR", "TURBULENT")
                    },
                    "headline": score.headline,
                    "selection": score.selection,
                },
            )
        )
    for year, value in (primary_detail.get("per_year") or {}).items():
        records.append(
            criteria.metric(
                "diagnostic/delta_rfs_year",
                window=year,
                value=round(value, 6),
                unit="delta_rfs",
                status=criteria.REPORTED,
                gate=False,
            )
        )
    return records


def _paired_differences(score: scoring.MarketScore, mask: np.ndarray) -> np.ndarray | None:
    candidate = score.crps()
    benchmark = score.benchmark_crps()
    valid = mask & np.isfinite(candidate) & np.isfinite(benchmark)
    if valid.sum() < 2:
        return None
    scale = float(np.mean(benchmark[valid]))
    if scale <= 0.0:
        return None
    return (benchmark[valid] - candidate[valid]) / scale


def market_windows(
    scores: Mapping[str, scoring.MarketScore], policy: Policy, labels: Mapping[str, MarketLabels]
) -> list[dict]:
    windows = []
    for market, score in scores.items():
        test_mask = segment_mask(score, policy, "test")
        selected = [day for day, keep in zip(score.dates, test_mask) if keep]
        coverage_notes = list(score.notes)
        if not selected:
            coverage_notes.append("no matured month-end origin inside the test segment")
        windows.append(
            {
                "market": market,
                "origin_start": selected[0].isoformat() if selected else None,
                "origin_end": selected[-1].isoformat() if selected else None,
                "target_end": None
                if not selected
                else score.dates[
                    min(len(score.dates) - 1, score.dates.index(selected[-1]) + score.horizon)
                ].isoformat(),
                "horizon": score.horizon,
                "horizon_unit": "trading_session",
                "eligible_origins": len(selected),
                "coverage_exclusions": coverage_notes,
                "first_label": score.dates[0].isoformat(),
                "last_label": score.dates[-1].isoformat(),
                "records": len(score.dates),
                "refits": labels[market].refits if market in labels else None,
                "headline_estimator": score.headline,
            }
        )
    return windows


def build_scorecard(
    *,
    policy: Policy,
    snapshot_description: Mapping,
    scores: Mapping[str, scoring.MarketScore],
    robustness_scores: Mapping[str, scoring.MarketScore],
    labels: Mapping[str, MarketLabels],
    label_results: Mapping[str, Mapping[str, MarketLabels]],
    criteria_records: Sequence[dict],
    determinism: Sequence[dict],
    truncation: Sequence[dict],
    withholding: Mapping[str, dict],
    daily_rows: Sequence[dict],
    runtime_s: float,
    created_at: datetime | None = None,
    sleeves: Mapping | None = None,
    sleeve_criteria: Sequence[dict] = (),
) -> dict:
    # The sleeve records belong to the criteria table only. The market-level
    # guardrails and diagnostics arrays stay exactly what the A-D criteria
    # emit, so a sleeve row is never counted twice.
    market_records = list(criteria_records)
    criteria_records = market_records + list(sleeve_criteria)
    primary, detail = primary_result(scores, policy)
    # Eval loop §3 epoch 0: "Count both trials", so N is the two registered
    # estimators. The selection is implied by comparing them, not a third trial.
    n_trials = len(policy.headline_candidates)
    primary["n_trials"] = n_trials
    primary["z_star"] = round(stats.deflated_hurdle(n_trials, sigma_z=1.0), 6)
    primary["delta_min"] = max(
        DELTA_MIN_FLOOR,
        DELTA_MIN_FRACTION * float(primary["rfs_comparator"] or 0.0),
    )
    if primary["se_boot"] and primary["se_boot"] > 0:
        primary["z_ref"] = round(primary["delta_rfs"] / primary["se_boot"], 6)
    else:
        primary["z_ref"] = None

    training = rfs_by_market(scores, policy, "training")
    training_delta = _mean_delta(scores, policy, "training")
    holdout = rfs_by_market(scores, policy, "holdout")
    selection = rfs_by_market(scores, policy, "selection")

    decision, reason_codes = decide(
        policy,
        primary,
        training_delta,
        criteria_records,
        determinism,
        truncation,
    )
    daily_hash = scoring.daily_hash(list(daily_rows))
    labels_hash = hashlib.sha256(
        "".join(
            labels[market].artifact_hash for market in sorted(labels)
        ).encode("utf-8")
    ).hexdigest()
    document = {
        "schema_version": SCHEMA_VERSION,
        "trial_id": TRIAL_TEMPLATE.format(policy=policy.digest()[:12], split="test"),
        "epoch_id": "epoch-0",
        "hypothesis_id": "mark3-baseline-taxonomy",
        "source": "market-regime/MARK-4",
        "family": "baseline-taxonomy",
        "policy_hash": policy.digest(),
        "harness_sha": harness_fingerprint(),
        "harness_release": HARNESS_RELEASE,
        "split": "test",
        "created_at": (created_at or datetime.now(UTC)).isoformat(),
        "candidate": {
            "id": f"mark3-hmm/{','.join(sorted(market for market in scores))}",
            "artifact_hash": labels_hash,
            "config_hash": policy.digest(),
        },
        "comparator": {
            "id": "no-regime-expanding-mean",
            "artifact_hash": hashlib.sha256(
                json.dumps(
                    {
                        market: [float(value) for value in scores[market].benchmark_mu[~np.isnan(scores[market].benchmark_mu)]]
                        for market in sorted(scores)
                    },
                    separators=(",", ":"),
                ).encode("utf-8")
            ).hexdigest(),
            "config_hash": policy.digest(),
        },
        "reference": {
            "id": "mark3-hmm-baseline",
            "artifact_hash": labels_hash,
            "config_hash": policy.digest(),
        },
        "data": {
            "manifest_hash": snapshot_description["manifest_hash"],
            "seed": policy.bootstrap_seed,
            "market_windows": market_windows(scores, policy, labels),
            "snapshot": dict(snapshot_description),
        },
        "primary": primary,
        "guardrails": [record for record in market_records if record["gate"]],
        "diagnostics": [record for record in market_records if not record["gate"]]
        + diagnostic_records(scores, policy, primary),
        "pbo": {
            "value": None,
            "n_comparable": 0,
            "status": "NOT_ESTIMABLE",
            "reason": (
                "fewer than the eight comparable trials §2.4 requires; the trial ledger "
                "and the PBO screen belong to the evaluation loop, not to this scorecard"
            ),
        },
        "decision": decision,
        "reason_codes": reason_codes,
        "review": "NOT_REQUIRED",
        "champions": {"previous": None, "current": "mark3-hmm-baseline"},
        "terminal_event_id": None,
        "artifacts": {"daily_hash": daily_hash, "labels_hash": labels_hash},
        "environment": {
            "lockfile_hash": lockfile_hash(),
            "runtime_s": round(float(runtime_s), 3),
            "python": sys.version.split()[0],
            "platform": platform.platform(),
        },
        # --- the v1 report, which the markdown renderer reads back ---------
        "policy": policy.as_dict(),
        "criteria": list(criteria_records),
        "summary": criteria.summarise(criteria_records),
        "coverage": {
            "snapshot": dict(snapshot_description),
            "markets": {
                market: {
                    seed_set: label_results.get(market, {})[seed_set].as_dict()
                    for seed_set in ("primary", "robustness")
                    if seed_set in label_results.get(market, {})
                }
                for market in sorted(scores)
            },
            "unavailable_markets": [
                market for market in policy.markets if market not in scores
            ],
        },
        "segments": {
            kind: {
                market: {
                    "rfs_headline": table[market]["rfs"]["headline"],
                    "origins": table[market]["origins"],
                }
                for market in scores
            }
            for kind, table in (
                ("training", training),
                ("selection", selection),
                ("holdout", holdout),
            )
        },
        "training_delta_rfs": training_delta,
        "determinism": list(determinism),
        "truncation": list(truncation),
        "withholding": dict(withholding),
        "headline_estimators": {
            market: score.selection for market, score in scores.items()
        },
        # MARK-13's C5-C7 block. Absent sleeve inputs are an explicit NOT_SCORED
        # record, never a silently missing section.
        "sleeves": dict(sleeves)
        if sleeves is not None
        else {
            "status": "NOT_SCORED",
            "reason": "this run did not score the sleeve universe",
        },
    }
    document["payload_hash"] = payload_hash(document)
    return document


def _mean_delta(
    scores: Mapping[str, scoring.MarketScore], policy: Policy, kind: str
) -> float | None:
    values = []
    for market, score in scores.items():
        mask = segment_mask(score, policy, kind)
        differences = _paired_differences(score, mask)
        if differences is not None and len(differences):
            values.append(float(np.mean(differences)))
    return float(np.mean(values)) if values else None


def decide(
    policy: Policy,
    primary: Mapping,
    training_delta: float | None,
    criteria_records: Sequence[dict],
    determinism: Sequence[dict],
    truncation: Sequence[dict],
) -> tuple[str, list[str]]:
    """The §3 decision for the epoch-0 trial, first failing step wins."""
    reasons: list[str] = []
    by_id = {record["id"]: record for record in criteria_records}
    if "D2" in by_id and by_id["D2"]["status"] != criteria.PASS:
        reasons.append("G6_TRUNCATION_CHECK_FAILED")
    if determinism and not all(entry["identical"] for entry in determinism):
        reasons.append("G7_DETERMINISM_FAILED")
    if reasons:
        return "INVALID", reasons
    reasons.append("RATCHET_NOT_APPLICABLE_EPOCH0")
    delta_min = primary["delta_min"]
    if primary["delta_rfs"] is None or primary["delta_rfs"] < delta_min:
        reasons.append("EFFECT_BELOW_DELTA_MIN")
        return "REJECT_EFFECT", reasons
    if primary["z_ref"] is None or primary["z_ref"] < primary["z_star"]:
        reasons.append("SIGNIFICANCE_BELOW_DEFLATED_HURDLE")
        return "REJECT_SIGNIFICANCE", reasons
    if training_delta is not None and training_delta < -delta_min:
        reasons.append("TRAINING_DELTA_NEGATIVE")
        return "REJECT_CONSISTENCY", reasons
    years = primary.get("per_year") or {}
    positive = sum(1 for value in years.values() if value is not None and value > 0)
    if years and positive * 2 <= len(years):
        reasons.append("NOT_POSITIVE_IN_MAJORITY_OF_YEARS")
        return "REJECT_CONSISTENCY", reasons
    reasons.append("PBO_NOT_ESTIMABLE")
    return "ACCEPT", reasons


def payload_hash(document: Mapping) -> str:
    """SHA-256 of the document without its wall-clock and identifier fields."""
    excluded = {"created_at", "environment", "payload_hash"}
    payload = {key: value for key, value in document.items() if key not in excluded}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def schema() -> dict:
    return json.loads(resources.files(__package__).joinpath("schema", SCHEMA_NAME).read_text())


def example() -> dict:
    return json.loads(resources.files(__package__).joinpath("schema", EXAMPLE_NAME).read_text())


def validate(document: Mapping) -> None:
    """Validate against the shipped Draft 2020-12 schema; raise on any violation."""
    import jsonschema

    validator = jsonschema.Draft202012Validator(schema())
    errors = sorted(validator.iter_errors(document), key=lambda error: list(error.path))
    if errors:
        first = errors[0]
        raise DataError(
            f"scorecard does not match {SCHEMA_NAME}: "
            f"{'/'.join(str(part) for part in first.path) or '<root>'}: {first.message}"
        )


def write_scorecard(document: Mapping, path: Path) -> None:
    validate(document)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def load_scorecard(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_labels(labels: Sequence[MarketLabels], path: Path) -> str:
    """Write the label artifact for the runs this scorecard scored."""
    text = "".join(label_text(labels_run) for labels_run in labels)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_daily(rows: Sequence[dict], path: Path) -> str:
    text = scoring.daily_text(list(rows))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()
