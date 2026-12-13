"""The end-to-end harness run: load, label, score, decide, write, render.

``run`` is the whole job. It is deterministic: the label runs are seeded by the
policy, the bootstrap is seeded, the parallel workers return in policy order,
and the payload hash excludes wall-clock fields. Two runs over the same snapshot
and policy therefore produce the same scorecard hash and the same daily hash
(D3).

The order matters for the seal: the snapshot is validated before any worker
starts, so a mixed store aborts the run instead of scoring part of it.
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass
from pathlib import Path

from ..regime import MarketSpec
from ..sources import DataError
from . import (
    criteria,
    data,
    labels as label_module,
    report,
    scorecard,
    scoring,
    sleeve_scoring,
)
from ..sleeve_forecast import DEFAULT_POLICY as DEFAULT_SLEEVE_POLICY, SleevePolicy
from .policy import Policy

DEFAULT_OUT = Path("reports/mark-4")
SCORECARD_NAME = "scorecard.json"
DAILY_NAME = "daily.csv"
REPORT_NAME = "report.md"
LABELS_NAME = "labels.csv"


@dataclass
class RunOutput:
    scorecard: dict
    report_text: str
    scorecard_path: Path
    daily_path: Path
    report_path: Path
    withheld: list[str]


def run(
    data_dir: Path,
    out_dir: Path = DEFAULT_OUT,
    *,
    policy: Policy,
    markets: tuple[str, ...] | None = None,
    workers: int = 1,
    lookahead_pairs: int | None = None,
    withholding: bool = True,
    specs: dict[str, MarketSpec] | None = None,
    sleeves: bool = True,
    sleeve_policy: SleevePolicy = DEFAULT_SLEEVE_POLICY,
    log=None,
) -> RunOutput:
    started = time.monotonic()
    effective = policy
    if markets:
        unknown = [market for market in markets if market not in policy.markets]
        if unknown:
            raise DataError(f"cannot score {', '.join(unknown)}: not in the policy's universe")
        effective = replace_markets(policy, markets)
    say = log or (lambda message: None)

    say("validating the snapshot against the seal")
    snapshot = data.load_snapshot(data_dir, cutoff=effective.cutoff)
    say(
        f"snapshot {snapshot.directory} holds {len(snapshot.rows)} observations, "
        f"all dated at or before {effective.cutoff}"
    )
    cash = data.cash_rates(snapshot)

    say(f"labelling {len(effective.markets)} market(s) with {workers} worker(s)")
    # With the truncation check on, its jobs relabel every market in full, which
    # is D3's second recompute; the seeded repeat is only the fallback.
    repeat_market = lookahead_pairs == 0
    results, determinism = label_module.run_labels(
        snapshot,
        effective,
        workers=workers,
        determinism=repeat_market,
        specs=specs,
        log=say,
    )
    scores: dict[str, scoring.MarketScore] = {}
    robustness: dict[str, scoring.MarketScore] = {}
    for market in effective.markets:
        primary = results.get(market, {}).get(label_module.PRIMARY)
        if primary is None or primary.status != "SCORED":
            say(f"{market}: withheld, {None if primary is None else primary.reason}")
            continue
        scores[market] = scoring.score_market(primary, effective)
        robust = results.get(market, {}).get(label_module.ROBUSTNESS)
        if robust is not None and robust.status == "SCORED":
            robustness[market] = scoring.score_market(robust, effective)
    if not scores:
        raise DataError("no market could be labelled, so there is nothing to score")

    truncation = []
    if lookahead_pairs != 0:
        say("replaying truncated histories for the look-ahead check")
        truncation = label_module.run_truncation_checks(
            snapshot,
            effective,
            results,
            workers=workers,
            pairs=lookahead_pairs,
            specs=specs,
            log=say,
        )
    drill: dict[str, dict] = {}
    if withholding and scores:
        target = next(iter(scores))
        say(f"removing five sessions of {target} to exercise the withholding path")
        drill[target] = label_module.run_withholding_drill(
            snapshot, effective, target, spec=(specs or {}).get(target)
        )

    sleeve_block: dict
    sleeve_records: list[dict] = []
    us_equity = results.get("US_EQ", {}).get(label_module.PRIMARY)
    if not sleeves:
        sleeve_block = sleeve_scoring.not_scored(
            "sleeve scoring was disabled for this run", sleeve_policy
        )
    elif not sleeve_scoring.has_sleeve_inputs(snapshot.rows):
        sleeve_block = sleeve_scoring.not_scored(
            "the snapshot holds no sleeve adjusted closes, so C5-C7 could not be scored",
            sleeve_policy,
        )
    elif us_equity is None or us_equity.status != "SCORED":
        sleeve_block = sleeve_scoring.not_scored(
            "US_EQ could not be labelled, so no sleeve cell has a conditioning state",
            sleeve_policy,
        )
    else:
        say("estimating sleeve cells and scoring C5-C7")
        panel = sleeve_scoring.load_panel(
            snapshot.rows, us_equity, cutoff=effective.cutoff
        )
        scored = sleeve_scoring.score_sleeves(
            panel,
            policy=effective,
            sleeve_policy=sleeve_policy,
            labels_hash=us_equity.artifact_hash,
            snapshot_id=snapshot.manifest_hash,
            classifier_version=(
                us_equity.records[0].model_version if us_equity.records else None
            ),
            seed_set=us_equity.seed_set,
        )
        sleeve_block = scored.block
        sleeve_records = list(scored.criteria)
        say(
            f"sleeves: C5 {sleeve_block['c5']['status']} "
            f"({len(sleeve_block['c5']['validated'])} of {len(sleeve_block['sleeves'])} "
            f"validated), C6 {sleeve_block['c6']['status']}, "
            f"C7 {sleeve_block['c7']['status']}"
        )

    say("scoring the success criteria")
    criteria_records = (
        criteria.episode_metrics(scores, effective)
        + criteria.stability_metrics(scores, robustness, effective)
        + criteria.forecast_metrics(scores, effective, cash)
        + criteria.operations_metrics(
            effective,
            determinism=determinism,
            truncation=truncation,
            withholding=drill,
            scored_markets=sorted(scores),
        )
    )
    daily_rows = [
        row
        for market in effective.markets
        if market in scores
        for row in scoring.daily_rows(scores[market])
    ]
    label_results = {
        market: {
            seed_set: labels
            for seed_set, labels in results.get(market, {}).items()
        }
        for market in effective.markets
    }
    primary_labels = {
        market: label_results[market][label_module.PRIMARY]
        for market in effective.markets
        if label_module.PRIMARY in label_results.get(market, {})
    }
    document = scorecard.build_scorecard(
        policy=effective,
        snapshot_description=snapshot.describe(),
        scores=scores,
        robustness_scores=robustness,
        labels=primary_labels,
        label_results=label_results,
        criteria_records=criteria_records,
        determinism=determinism,
        truncation=truncation,
        withholding=drill,
        daily_rows=daily_rows,
        runtime_s=time.monotonic() - started,
        sleeves=sleeve_block,
        sleeve_criteria=sleeve_records,
    )

    scorecard_path = out_dir / SCORECARD_NAME
    daily_path = out_dir / DAILY_NAME
    report_path = out_dir / REPORT_NAME
    labels_path = out_dir / LABELS_NAME
    scorecard.write_scorecard(document, scorecard_path)
    written_daily = scorecard.write_daily(daily_rows, daily_path)
    scorecard.write_labels(
        [primary_labels[market] for market in effective.markets if market in primary_labels],
        labels_path,
    )
    if written_daily != document["artifacts"]["daily_hash"]:
        raise DataError(
            "the daily artifact changed between hashing and writing; refusing to publish a "
            "scorecard whose recorded hash does not match its artifact"
        )
    text = report.render(document)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(text, encoding="utf-8")
    withheld = [market for market in effective.markets if market not in scores]
    return RunOutput(
        scorecard=document,
        report_text=text,
        scorecard_path=scorecard_path,
        daily_path=daily_path,
        report_path=report_path,
        withheld=withheld,
    )


def replace_markets(policy: Policy, markets: tuple[str, ...]) -> Policy:
    from dataclasses import replace

    return replace(policy, markets=markets)


def write_report(scorecard_path: Path, out_path: Path | None = None) -> Path:
    """Re-render the markdown report from a stored scorecard."""
    document = scorecard.load_scorecard(scorecard_path)
    scorecard.validate(document)
    target = out_path or Path(scorecard_path).parent / REPORT_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(report.render(document), encoding="utf-8")
    return target


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
