"""The one-time sealed verification: reserve the block, check it, mark it done.

The research harness refuses a store that still holds rows from the sealed
verification block (``data.load_snapshot``), and that stays true. This module is
the single exception the evaluation-loop spec allows (§2.5, §3): a check of the
historical block, on the frozen epoch-0 baseline, against the no-regime forecast
RFS already benchmarks.

The order is the design:

1. **Reserve first.** ``reserve`` writes a reservation record naming the block,
   the policy digest, the model artifact (commit and config) and the benchmark
   and gate definitions. It reads no observation, so the block is frozen before
   any sealed row is opened.
2. **Then verify.** ``verify`` refuses a missing reservation, a reservation
   whose recorded hashes no longer match the code that would run it, a block
   that already has a completion marker, and a second reservation for the same
   block. Only after all of those checks does it load the store, and it loads it
   with the block's own end date as the cutoff.
3. **Results stay private.** The full report goes to ``--report-dir``, which
   must lie outside every git working tree. Standard output and error carry only
   the report path, the marker path and the block's two bounds: no score, no
   interval, no decision, no row count and no date inside the block.
4. **The marker holds no result.** ``verification/<block_id>.json`` names the
   block, the reservation, the hashes, the completion time and the report's
   digest, and nothing else. It is what unseals the window for publication; the
   check's pass/fail and its scores never leave the reserved report directory.

A retry of the same reservation after a crash is not a new look at the block: no
marker exists yet, the reservation is unchanged, and the same inputs reproduce
the report byte for byte. A completed block refuses a rerun, which is what keeps
the one-time check one-time.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Mapping, Sequence

import numpy as np

from ..sources import DataError
from . import criteria, data, labels as label_module, samples, scoring, stats
from .policy import Policy

RESERVATION_SCHEMA = "market-regime/verification-reservation@1"
REPORT_SCHEMA = "market-regime/verification-report@1"
REPORT_NAME = "report.json"
REPORT_MARKDOWN_NAME = "report.md"
FAILURE_NAME = "failure.txt"

# Eval loop §2.1: "Require 252 eligible forecast origins in each applicable
# historical segment as an initial coverage floor."
MIN_COVERAGE_ORIGINS = 252
# Eval loop §2.4: a stationary block bootstrap with a 63-day mean block.
BOOTSTRAP_MEAN_BLOCK = 63
BOOTSTRAP_LEVEL = 0.95

DEFAULT_MARKER_DIR = Path("verification")
_COMMIT = re.compile(r"[0-9a-f]{40}")


class VerificationError(DataError):
    """A refusal: nothing was read, nothing was written."""


class VerificationFailure(DataError):
    """The run started but could not finish; no report and no marker exist."""


def _digest(payload) -> str:
    """SHA-256 over canonical JSON, for hashing documents rather than files."""
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical_json(payload) -> str:
    """The on-disk form: sorted keys, two-space indent. Deterministic."""
    return json.dumps(payload, sort_keys=True, indent=2, ensure_ascii=True)


def _round(value: float | None) -> float | None:
    return None if value is None else float(round(float(value), 10))


def inside_git_tree(path: Path) -> bool:
    """True when ``path`` or any ancestor holds a ``.git`` entry.

    The check walks the not-yet-created path as well, so a report directory
    nested under a repository is refused before it exists.
    """
    resolved = Path(path).expanduser().resolve()
    for candidate in (resolved, *resolved.parents):
        if (candidate / ".git").exists():
            return True
    return False


@dataclass(frozen=True)
class Block:
    """A verification block: one inclusive date range, spent once."""

    identifier: str
    start: date
    end: date

    @classmethod
    def from_dates(cls, start: date, end: date) -> "Block":
        if start > end:
            raise VerificationError(f"a block cannot start {start} after it ends {end}")
        return cls(identifier=f"block-{start:%Y%m%d}-{end:%Y%m%d}", start=start, end=end)

    @classmethod
    def from_policy(cls, policy: Policy) -> "Block":
        return cls.from_dates(policy.sealed_start, policy.verification_end)

    def as_dict(self) -> dict:
        return {
            "id": self.identifier,
            "start": self.start.isoformat(),
            "end": self.end.isoformat(),
        }

    def contains(self, start: date, end: date) -> bool:
        return self.start <= start and end <= self.end


def _check_block(block: Block, policy: Policy) -> None:
    """A block is the sealed range the policy names, or a part of it."""
    if block.start <= policy.cutoff:
        raise VerificationError(
            f"{block.identifier} starts at {block.start}, at or before the {policy.cutoff} "
            f"research cutoff: only the sealed block may be verified"
        )
    if block.start < policy.sealed_start or block.end > policy.verification_end:
        raise VerificationError(
            f"{block.identifier} is outside the sealed range {policy.sealed_start} to "
            f"{policy.verification_end} that this policy names"
        )


@dataclass(frozen=True)
class Reservation:
    """The frozen record written before any sealed row is read."""

    identifier: str
    block: Block
    policy_hash: str
    artifact: dict
    benchmark: dict
    gate: dict
    markets: tuple[str, ...]
    schema: str = RESERVATION_SCHEMA

    def as_dict(self) -> dict:
        return {
            "schema": self.schema,
            "reservation_id": self.identifier,
            "block": self.block.as_dict(),
            "policy_hash": self.policy_hash,
            "artifact": self.artifact,
            "benchmark": self.benchmark,
            "gate": self.gate,
            "markets": list(self.markets),
        }

    def text(self) -> str:
        return canonical_json(self.as_dict()) + "\n"

    def write(self, path: Path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.text(), encoding="utf-8")
        return path

    @classmethod
    def load(cls, path: Path) -> "Reservation":
        try:
            document = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            raise VerificationError(f"{path} is not a readable reservation: {error}") from error
        try:
            block = document["block"]
            return cls(
                identifier=str(document["reservation_id"]),
                block=Block(
                    identifier=str(block["id"]),
                    start=date.fromisoformat(block["start"]),
                    end=date.fromisoformat(block["end"]),
                ),
                policy_hash=str(document["policy_hash"]),
                artifact=dict(document["artifact"]),
                benchmark=dict(document["benchmark"]),
                gate=dict(document["gate"]),
                markets=tuple(document["markets"]),
                schema=str(document.get("schema", RESERVATION_SCHEMA)),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise VerificationError(f"{path} is missing a reservation field: {error}") from error


def artifact_config(policy: Policy) -> dict:
    """The frozen model's config: the classifier, the horizons and the markets."""
    return {
        "model_release": policy.model_release,
        "classifier": policy.model.as_dict(),
        "target_lag": policy.target_lag,
        "horizons": {market: policy.horizon(market) for market in policy.markets},
        "markets": list(policy.markets),
    }


def artifact_hash(commit: str, config: Mapping) -> str:
    return _digest({"commit": commit, "config": dict(config)})


def benchmark_definition(policy: Policy) -> dict:
    """The comparator the block is scored against: RFS's no-regime forecast."""
    return {
        "comparator": "no-regime forecast",
        "candidate": "the published headline estimate and its band",
        "score": "RFS = 1 - sum(CRPS_candidate) / sum(CRPS_benchmark), equally weighted",
        "distribution": "Gaussian",
        "crps": "Gaussian CRPS (Gneiting and Raftery 2007)",
        "target": {
            "lag_sessions": policy.target_lag,
            "horizon_unit": "trading_session",
            "horizons": {market: policy.horizon(market) for market in policy.markets},
        },
        "mean": "expanding mean of the forward windows that had fully elapsed",
        "sigma": "expanding sample standard deviation of the same windows",
        "minimum_windows": policy.thresholds.minimum_benchmark_windows,
        "spread": "(ret_1m_p90 - ret_1m_p10) / 2.5631031310892008",
    }


def gate_definition(policy: Policy) -> dict:
    """The decision rule, frozen with the block it judges."""
    return {
        "rfs_above_zero": True,
        "lower_bound_above_zero": True,
        "bootstrap": {
            "kind": "stationary_block",
            "mean_block": BOOTSTRAP_MEAN_BLOCK,
            "paths": policy.bootstrap_paths,
            "seed": policy.bootstrap_seed,
            "level": BOOTSTRAP_LEVEL,
            "one_sided": True,
        },
        "coverage_floor_origins": MIN_COVERAGE_ORIGINS,
        "absolute_criteria": ["A3"],
    }


def reservation_identifier(block: Block, policy_hash: str, artifact_digest: str) -> str:
    payload = {
        "block": block.as_dict(),
        "policy_hash": policy_hash,
        "artifact_hash": artifact_digest,
    }
    return f"res-{_digest(payload)[:16]}"


def reserve(
    state_dir: Path,
    *,
    policy: Policy,
    commit: str,
    block: Block | None = None,
    marker_dir: Path = DEFAULT_MARKER_DIR,
) -> Reservation:
    """Freeze the block. Reads no observation, so it can run before ingest."""
    state_dir = Path(state_dir)
    block = block or Block.from_policy(policy)
    _check_block(block, policy)
    if not _COMMIT.fullmatch(commit or ""):
        raise VerificationError(
            "the model artifact is pinned to a commit; pass the 40-character SHA, "
            "for example `--commit $(git rev-parse HEAD)`"
        )
    config = artifact_config(policy)
    artifact = {"commit": commit, "config": config, "hash": artifact_hash(commit, config)}
    reservation = Reservation(
        identifier=reservation_identifier(block, policy.digest(), artifact["hash"]),
        block=block,
        policy_hash=policy.digest(),
        artifact=artifact,
        benchmark=benchmark_definition(policy),
        gate=gate_definition(policy),
        markets=tuple(policy.markets),
    )

    marker = Path(marker_dir) / f"{block.identifier}.json"
    if marker.exists():
        raise VerificationError(
            f"{block.identifier} already has a completion marker at {marker}: the block is spent"
        )

    state_dir.mkdir(parents=True, exist_ok=True)
    for other_path in sorted(state_dir.glob("*.json")):
        other = Reservation.load(other_path)
        if other.block.identifier == block.identifier and other.identifier != reservation.identifier:
            raise VerificationError(
                f"a different reservation ({other.identifier}) already claims {block.identifier}; "
                f"a block is reserved once"
            )

    path = state_dir / f"{reservation.identifier}.json"
    if path.exists():
        if path.read_text(encoding="utf-8") != reservation.text():
            raise VerificationError(
                f"{path} exists with different content than this reservation would write; "
                f"refusing to overwrite it"
            )
        return reservation
    reservation.write(path)
    return reservation


def _readable_policy(policy: Policy, block: Block) -> Policy:
    """The same frozen policy with the readable window opened to the block end.

    This is the module's one-way door: the returned policy is only ever handed to
    the label and scoring calls below. Nothing else imports it, and the research
    commands keep refusing any store that holds a sealed row.
    """
    return replace(
        policy,
        cutoff=block.end,
        sealed_start=block.end + timedelta(days=1),
        verification_end=block.end,
    )


def _block_mask(score: scoring.MarketScore, block: Block) -> np.ndarray:
    """Origins whose whole forward window lies inside the block."""
    return samples.purged_origins(
        score.dates,
        horizon=score.horizon,
        lag=score.lag,
        start=block.start,
        end=block.end,
    )


def _per_year(score: scoring.MarketScore, mask: np.ndarray, block: Block) -> dict:
    years = sorted({day.year for day in score.dates if block.start <= day <= block.end})
    out: dict[str, float | None] = {}
    for year in years:
        within = mask & np.array([day.year == year for day in score.dates], dtype=bool)
        out[str(year)] = _round(score.rfs(within))
    return out


def _a3_records(
    scores: Mapping[str, scoring.MarketScore],
    *,
    policy: Policy,
    block: Block,
    markets: Sequence[str],
    unavailable: Mapping[str, str],
) -> list[dict]:
    """A3 (the 2022 rate shock) scored on the block where it falls inside it."""
    records: list[dict] = []
    for episode in criteria.gating_episodes():
        if episode.identifier != "A3" or episode.market not in markets:
            continue
        record = {
            "id": "A3",
            "case": episode.name,
            "market": episode.market,
            "window": f"{episode.start} to {episode.end}",
            "labels": list(episode.labels),
            "threshold": getattr(policy.thresholds, episode.threshold),
            "gate": True,
        }
        if not block.contains(episode.start, episode.end):
            records.append(
                dict(
                    record,
                    gate=False,
                    status="OUT_OF_WINDOW",
                    share=None,
                    n=0,
                    reason="the episode lies outside this verification block",
                )
            )
            continue
        score = scores.get(episode.market)
        if score is None:
            records.append(
                dict(
                    record,
                    status="UNAVAILABLE",
                    share=None,
                    n=0,
                    reason=unavailable.get(episode.market, "the market was not scored"),
                )
            )
            continue
        inside = [
            str(score.labels[index])
            for index, day in enumerate(score.dates)
            if episode.start <= day <= episode.end
        ]
        if not inside:
            records.append(
                dict(
                    record,
                    status="UNAVAILABLE",
                    share=None,
                    n=0,
                    reason="the market published no record inside the episode",
                )
            )
            continue
        share = sum(1 for label in inside if label in episode.labels) / len(inside)
        threshold = float(record["threshold"])
        records.append(
            dict(
                record,
                status=criteria.PASS if share >= threshold else criteria.FAIL,
                share=_round(share),
                n=len(inside),
                reason=None
                if share >= threshold
                else f"{share:.1%} of {len(inside)} days carried {' or '.join(episode.labels)}",
            )
        )
    return records


def block_metrics(
    scores: Mapping[str, scoring.MarketScore],
    *,
    policy: Policy,
    block: Block,
    markets: Sequence[str],
    unavailable: Mapping[str, str] | None = None,
) -> dict:
    """Score the block and apply the frozen gate. Pure; reads nothing.

    ``scores`` holds the markets that could be labelled; ``unavailable`` maps the
    rest to the reason they could not, so a data failure is reported as one
    instead of being dropped.
    """
    unavailable = dict(unavailable or {})
    markets = tuple(markets)
    per_market: dict[str, dict] = {}
    exclusions: list[dict] = []
    eligible: list[str] = []

    for market in markets:
        score = scores.get(market)
        if score is None:
            exclusions.append(
                {
                    "market": market,
                    "reason": "not_scored",
                    "detail": unavailable.get(market, "the market could not be labelled"),
                }
            )
            continue
        mask = _block_mask(score, block)
        candidate = score.crps()
        benchmark = score.benchmark_crps()
        finite = mask & np.isfinite(candidate) & np.isfinite(benchmark)
        scored = int(finite.sum())
        rfs = score.rfs(mask)
        per_market[market] = {
            "rfs": _round(rfs),
            "origins": int(mask.sum()),
            "scored": scored,
            "headline": score.headline,
            "crps_sum_candidate": _round(float(np.nansum(candidate[finite]))),
            "crps_sum_benchmark": _round(float(np.nansum(benchmark[finite]))),
            "per_year": _per_year(score, mask, block),
        }
        if rfs is None or scored < MIN_COVERAGE_ORIGINS:
            exclusions.append(
                {
                    "market": market,
                    "reason": "coverage_floor",
                    "detail": f"{scored} of {MIN_COVERAGE_ORIGINS} required origins could be scored",
                }
            )
            continue
        eligible.append(market)

    aggregate_rfs = (
        None if not eligible else float(np.mean([per_market[market]["rfs"] for market in eligible]))
    )
    paired: dict = {
        "paired_skill": None,
        "se_boot": None,
        "lower95_one_sided": None,
        "upper95": None,
        "bootstrap": gate_definition(policy)["bootstrap"],
    }
    if eligible:
        # The bootstrap resamples the block's own date axis. Resampling the whole
        # published history with NaN outside the block would draw replicates that
        # hold no block date at all, which is not a sample of the block.
        block_dates = {
            market: tuple(
                day
                for day, keep in zip(scores[market].dates, _block_mask(scores[market], block))
                if keep
            )
            for market in eligible
        }
        candidates = {
            market: scores[market].crps()[_block_mask(scores[market], block)]
            for market in eligible
        }
        benchmarks = {
            market: scores[market].benchmark_crps()[_block_mask(scores[market], block)]
            for market in eligible
        }
        _, aligned_candidate = samples.common_axis(block_dates, candidates)
        _, aligned_benchmark = samples.common_axis(block_dates, benchmarks)
        interval = stats.paired_delta_rfs(
            {
                market: (aligned_candidate[market], aligned_benchmark[market], aligned_benchmark[market])
                for market in eligible
            },
            mean_block=BOOTSTRAP_MEAN_BLOCK,
            paths=policy.bootstrap_paths,
            seed=policy.bootstrap_seed,
            level=BOOTSTRAP_LEVEL,
        )
        paired = {
            "paired_skill": _round(interval.delta),
            "se_boot": _round(interval.se),
            "lower95_one_sided": _round(interval.lower95_one_sided),
            "upper95": _round(interval.upper95),
            "per_market_paired": {
                market: {
                    "paired_skill": _round(entry["delta"]),
                    "days": int(entry["n"]),
                }
                for market, entry in interval.per_market.items()
            },
            "bootstrap": {
                "kind": "stationary_block",
                "mean_block": interval.mean_block,
                "paths": interval.paths,
                "seed": interval.seed,
                "level": BOOTSTRAP_LEVEL,
                "one_sided": True,
            },
        }

    absolute = _a3_records(
        scores, policy=policy, block=block, markets=markets, unavailable=unavailable
    )

    reasons: list[str] = []
    for exclusion in exclusions:
        prefix = "COVERAGE_FLOOR" if exclusion["reason"] == "coverage_floor" else "MARKET_UNAVAILABLE"
        reasons.append(f"{prefix}:{exclusion['market']}")
    if not eligible:
        reasons.append("NO_SCORED_MARKETS")
    else:
        if aggregate_rfs is None or not aggregate_rfs > 0.0:
            reasons.append("RFS_NON_POSITIVE")
        lower = paired["lower95_one_sided"]
        if lower is None or not lower > 0.0:
            reasons.append("LOWER_BOUND_NON_POSITIVE")
    for record in absolute:
        if not record["gate"]:
            continue
        if record["status"] == criteria.FAIL:
            reasons.append(f"A3_FAILED:{record['market']}")
        elif record["status"] != criteria.PASS:
            reasons.append(f"A3_UNAVAILABLE:{record['market']}")

    if not eligible or exclusions:
        decision = "INVALID"
    elif reasons:
        decision = "FAIL"
    else:
        decision = "PASS"

    return {
        "markets": list(markets),
        "coverage": {
            "scored": eligible,
            "excluded": exclusions,
        },
        "primary": {
            "rfs": _round(aggregate_rfs),
            "origins": int(sum(per_market[market]["origins"] for market in eligible)),
            "per_market": per_market,
            **paired,
        },
        "absolute": {"A3": absolute},
        "decision": decision,
        "reason_codes": reasons,
    }


def score_block(
    snapshot: data.Snapshot,
    policy: Policy,
    block: Block,
    markets: Sequence[str],
    *,
    workers: int = 1,
    specs: dict | None = None,
    log=None,
) -> dict:
    """Label through the block end and score it. Reads sealed rows: verify only."""
    opened = _readable_policy(policy, block)
    results, _ = label_module.run_labels(
        snapshot,
        opened,
        markets=tuple(markets),
        workers=workers,
        determinism=False,
        seed_sets=(label_module.PRIMARY,),
        specs=specs,
        log=log,
    )
    scores: dict[str, scoring.MarketScore] = {}
    unavailable: dict[str, str] = {}
    for market in markets:
        primary = results.get(market, {}).get(label_module.PRIMARY)
        if primary is None or primary.status != "SCORED" or not primary.records:
            unavailable[market] = (
                primary.reason if primary is not None and primary.reason else "the market could not be labelled"
            )
            continue
        try:
            scores[market] = scoring.score_market(primary, opened)
        except DataError as error:
            unavailable[market] = str(error)
    return block_metrics(
        scores, policy=policy, block=block, markets=tuple(markets), unavailable=unavailable
    )


def _verify_reservation(
    reservation: Reservation, *, policy: Policy, commit: str | None
) -> None:
    _check_block(reservation.block, policy)
    if reservation.policy_hash != policy.digest():
        raise VerificationError(
            f"{reservation.identifier} was reserved under a different policy digest "
            f"({reservation.policy_hash[:12]}); this checkout's policy is {policy.digest()[:12]}"
        )
    config = artifact_config(policy)
    if reservation.artifact.get("config") != config:
        raise VerificationError(
            f"{reservation.identifier} froze a different model config than this checkout's"
        )
    if list(reservation.markets) != config["markets"]:
        raise VerificationError(
            f"{reservation.identifier} freezes a different market set than its artifact config"
        )
    expected = artifact_hash(str(reservation.artifact.get("commit", "")), config)
    if reservation.artifact.get("hash") != expected:
        raise VerificationError(
            f"{reservation.identifier} does not match its artifact hash; the reservation is "
            f"inconsistent with its own commit and config"
        )
    if reservation.benchmark != benchmark_definition(policy):
        raise VerificationError(
            f"{reservation.identifier} froze a different benchmark than this checkout defines"
        )
    if reservation.gate != gate_definition(policy):
        raise VerificationError(
            f"{reservation.identifier} froze a different gate than this checkout defines"
        )
    if commit is not None and commit != reservation.artifact["commit"]:
        raise VerificationError(
            f"this checkout is {commit}, but {reservation.identifier} pins "
            f"{reservation.artifact['commit']}"
        )


@dataclass(frozen=True)
class Outcome:
    """Where the private report and the public marker went."""

    report_path: Path
    marker_path: Path
    block: Block
    decision: str


def verify(
    state_dir: Path,
    reservation_id: str,
    *,
    policy: Policy,
    data_dir: Path,
    report_dir: Path,
    marker_dir: Path = DEFAULT_MARKER_DIR,
    commit: str | None = None,
    workers: int = 1,
    specs: dict | None = None,
    log=None,
) -> Outcome:
    """Run the reserved check once. Refusals happen before the block is read."""
    state_dir = Path(state_dir)
    path = state_dir / f"{reservation_id}.json"
    if not path.is_file():
        raise VerificationError(f"no reservation {reservation_id} in {state_dir}")

    report_dir = Path(report_dir)
    if inside_git_tree(report_dir):
        raise VerificationError(
            f"{report_dir} is inside a git working tree; the verification report must stay "
            f"outside the repository so a result cannot be committed"
        )

    reservation = Reservation.load(path)
    block = reservation.block
    marker_path = Path(marker_dir) / f"{block.identifier}.json"
    if marker_path.exists():
        raise VerificationError(
            f"{block.identifier} already has a completion marker at {marker_path}: the block is spent"
        )
    for other_path in sorted(state_dir.glob("*.json")):
        if other_path.name == path.name:
            continue
        other = Reservation.load(other_path)
        if other.block.identifier == block.identifier:
            raise VerificationError(
                f"a different reservation ({other.identifier}) claims {block.identifier}; "
                f"a block is reserved once"
            )

    _verify_reservation(reservation, policy=policy, commit=commit)

    # Past this point the run reads the sealed block. Nothing above wrote a file.
    try:
        snapshot = data.load_snapshot(Path(data_dir), cutoff=block.end)
        metrics = score_block(
            snapshot,
            policy,
            block,
            reservation.markets,
            workers=workers,
            specs=specs,
            log=log,
        )
        document = {
            "schema": REPORT_SCHEMA,
            "block": block.as_dict(),
            "reservation_id": reservation.identifier,
            "policy_hash": reservation.policy_hash,
            "artifact": reservation.artifact,
            "benchmark": reservation.benchmark,
            "gate": reservation.gate,
            **metrics,
        }
        report_text = canonical_json(document) + "\n"
        report_path = report_dir / REPORT_NAME
        report_dir.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report_text, encoding="utf-8")
        (report_dir / REPORT_MARKDOWN_NAME).write_text(
            render_markdown(document), encoding="utf-8"
        )
        report_sha256 = hashlib.sha256(report_path.read_bytes()).hexdigest()

        marker = {
            "block_id": block.identifier,
            "block_start": block.start.isoformat(),
            "block_end": block.end.isoformat(),
            "reservation_id": reservation.identifier,
            "policy_hash": reservation.policy_hash,
            "artifact_hash": reservation.artifact["hash"],
            "completed_at": datetime.now(UTC).replace(microsecond=0).isoformat(),
            "report_sha256": report_sha256,
            "status": "complete",
        }
        marker_path.parent.mkdir(parents=True, exist_ok=True)
        marker_path.write_text(canonical_json(marker) + "\n", encoding="utf-8")
    except Exception as error:  # noqa: BLE001 - the detail is private, stdout is not
        # A failure after the read starts may name a sealed date or value, so the
        # detail goes to the private report directory and the stream stays bare.
        failure = report_dir / FAILURE_NAME
        try:
            report_dir.mkdir(parents=True, exist_ok=True)
            failure.write_text(
                f"the check did not complete: {type(error).__name__}: {error}\n",
                encoding="utf-8",
            )
            detail = f"details in {failure}"
        except OSError:
            detail = "the private report directory could not be written"
        raise VerificationFailure(f"the check did not complete; {detail}") from error

    return Outcome(
        report_path=report_path,
        marker_path=marker_path,
        block=block,
        decision=document["decision"],
    )


def render_markdown(document: Mapping) -> str:
    """The owner's human-readable copy. Private: it carries the block's results."""
    block = document["block"]
    lines = [
        "# Sealed verification report",
        "",
        f"- Block: `{block['id']}` ({block['start']} to {block['end']})",
        f"- Reservation: `{document['reservation_id']}`",
        f"- Policy digest: `{document['policy_hash']}`",
        f"- Model artifact: commit `{document['artifact']['commit']}`, "
        f"hash `{document['artifact']['hash']}`",
        f"- Decision: **{document['decision']}**",
    ]
    if document["reason_codes"]:
        lines.append(f"- Reason codes: {', '.join(document['reason_codes'])}")
    lines += [
        "",
        "This report is private to the project owner. It is not published, committed or "
        "quoted on the site.",
        "",
        "## Primary",
        "",
        "| Measure | Value |",
        "| --- | --- |",
        f"| RFS (mean over markets) | {_format(document['primary']['rfs'])} |",
        f"| Paired skill (daily, §2.4) | {_format(document['primary']['paired_skill'])} |",
        f"| Bootstrap SE | {_format(document['primary']['se_boot'])} |",
        f"| One-sided 95% lower bound | {_format(document['primary']['lower95_one_sided'])} |",
        f"| Two-sided 95% upper bound | {_format(document['primary']['upper95'])} |",
        f"| Scored origins (eligible markets) | {document['primary']['origins']} |",
        "",
        "## Per market",
        "",
        "| Market | RFS | Origins | Scored | Headline | Paired skill |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    paired = document["primary"].get("per_market_paired", {})
    for market, entry in document["primary"]["per_market"].items():
        skill = (paired.get(market) or {}).get("paired_skill")
        lines.append(
            f"| {market} | {_format(entry['rfs'])} | {entry['origins']} | {entry['scored']} | "
            f"{entry['headline']} | {_format(skill)} |"
        )
    years = sorted(
        {year for entry in document["primary"]["per_market"].values() for year in entry["per_year"]}
    )
    if years:
        lines += ["", "## RFS per year", "", "| Market | " + " | ".join(years) + " |"]
        lines.append("| --- | " + " | ".join("---" for _ in years) + " |")
        for market, entry in document["primary"]["per_market"].items():
            lines.append(
                f"| {market} | "
                + " | ".join(_format(entry["per_year"].get(year)) for year in years)
                + " |"
            )
    lines += ["", "## Absolute criteria on the block", ""]
    for record in document["absolute"]["A3"]:
        lines.append(
            f"- A3 `{record['market']}` {record['window']}: {record['status']} "
            f"(share {_format(record['share'])}, threshold {_format(record['threshold'])}, "
            f"{record['n']} days)"
        )
    exclusions = document["coverage"]["excluded"]
    lines += ["", "## Coverage exclusions", ""]
    if exclusions:
        for exclusion in exclusions:
            lines.append(f"- `{exclusion['market']}`: {exclusion['reason']} ({exclusion['detail']})")
    else:
        lines.append("- None.")
    lines.append("")
    return "\n".join(lines)


def _format(value) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.10g}"
    return str(value)
