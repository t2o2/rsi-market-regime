"""The site gate: the verification marker, and what may be published.

The dashboard publishes the labels and prices from the sealed window
(2021-01-04 to 2026-12-11) only after the one-time verification has completed
and its marker ``verification/<block_id>.json`` is on ``main`` (evaluation loop
§2.5). Verification results never appear on the site, and nothing from
``verification/`` other than the marker's existence reaches a page or the
published ``site-data`` branch.

Both the publish command (``market_regime.publish_site``) and the MkDocs site
build (``tools/mkdocs_hooks.py``) call ``require_marker`` and
``check_site_payload`` here, so neither path can publish before the marker or
carry a verification result.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Mapping

from .harness.policy import Policy
from .harness.verification import Block, reservation_identifier
from .sources import DataError

MARKER_DIR = Path("verification")
SITE_DATA_DIR = Path("site-data")
DASHBOARD_FILE = "dashboard.html"

# The completion marker schema from verification.py: exactly these fields, and
# no result field. A marker with anything extra is refused.
MARKER_FIELDS = frozenset(
    {
        "block_id",
        "block_start",
        "block_end",
        "reservation_id",
        "policy_hash",
        "artifact_hash",
        "completed_at",
        "report_sha256",
        "status",
    }
)

_HEX64 = re.compile(r"[0-9a-f]{64}")

# Exact strings that belong to the restricted verification report or marker and
# never to a published dashboard page. They are specific enough that the
# dashboard's ordinary content (MARK-4's PASS/FAIL scorecard, p10/p90 bands)
# passes untouched.
FORBIDDEN_PUBLISHED_TOKENS = (
    "verification-report@1",
    "report_sha256",
    "reservation_id",
    "artifact_hash",
    "policy_hash",
    "completed_at",
    "block_id",
    "block_start",
    "block_end",
    "lower95_one_sided",
    "paired_skill",
    "se_boot",
    "crps_sum_candidate",
    "crps_sum_benchmark",
    "reason_codes",
    "per_market_paired",
    "RFS (mean over markets)",
    "Paired skill (daily",
    "One-sided 95% lower bound",
    "Absolute criteria on the block",
)

# Marker values that must not be copied onto a page or published branch. The
# block's two boundary dates are deliberately absent: the dashboard's history
# legitimately spans them once the marker unseals publication.
_MARKER_VALUE_FIELDS = (
    "policy_hash",
    "artifact_hash",
    "reservation_id",
    "report_sha256",
    "completed_at",
)


class SiteGateError(DataError):
    """A refusal: the marker is missing or invalid, or the payload is unsafe."""


def marker_relative_path(policy: Policy | None = None) -> str:
    policy = policy or Policy()
    block = Block.from_dates(policy.sealed_start, policy.verification_end)
    return (MARKER_DIR / f"{block.identifier}.json").as_posix()


def validate_marker(document, *, policy: Policy | None = None, where: str | None = None) -> dict:
    """Return the marker if it is the completion marker for the pinned policy.

    The marker must carry the exact completion fields, status ``complete``, the
    policy block's dates, the policy digest, and a reservation id that
    recomputes from the block, policy digest and artifact hash. A result field
    or a stale policy digest is refused, naming the file.
    """
    policy = policy or Policy()
    label = where or marker_relative_path(policy)
    if not isinstance(document, Mapping):
        raise SiteGateError(f"{label}: the verification marker is not a JSON object")

    keys = set(document)
    if keys != MARKER_FIELDS:
        missing = sorted(MARKER_FIELDS - keys)
        extra = sorted(keys - MARKER_FIELDS)
        raise SiteGateError(
            f"{label}: the verification marker fields are wrong "
            f"(missing {missing}, unexpected {extra})"
        )

    block = Block.from_dates(policy.sealed_start, policy.verification_end)
    if document["block_id"] != block.identifier:
        raise SiteGateError(
            f"{label}: block_id {document['block_id']!r} is not the policy block "
            f"{block.identifier}"
        )
    if document["block_start"] != policy.sealed_start.isoformat():
        raise SiteGateError(
            f"{label}: block_start {document['block_start']!r} does not match "
            f"{policy.sealed_start.isoformat()}"
        )
    if document["block_end"] != policy.verification_end.isoformat():
        raise SiteGateError(
            f"{label}: block_end {document['block_end']!r} does not match "
            f"{policy.verification_end.isoformat()}"
        )
    if document["status"] != "complete":
        raise SiteGateError(
            f"{label}: status is {document['status']!r}, not 'complete'; the check has not completed"
        )

    policy_hash = document["policy_hash"]
    if not isinstance(policy_hash, str) or policy_hash != policy.digest():
        raise SiteGateError(
            f"{label}: policy_hash does not match the pinned policy "
            f"({policy.digest()[:12]}); the marker is stale"
        )
    for field in ("artifact_hash", "report_sha256"):
        value = document[field]
        if not isinstance(value, str) or not _HEX64.fullmatch(value):
            raise SiteGateError(
                f"{label}: {field} is not a 64-character SHA-256 hex digest"
            )
    expected = reservation_identifier(block, policy_hash, document["artifact_hash"])
    if document["reservation_id"] != expected:
        raise SiteGateError(
            f"{label}: reservation_id does not match the block, policy and artifact hashes"
        )
    completed_at = document["completed_at"]
    if not isinstance(completed_at, str):
        raise SiteGateError(f"{label}: completed_at is not a timestamp")
    try:
        moment = datetime.fromisoformat(completed_at)
    except ValueError as error:
        raise SiteGateError(f"{label}: completed_at is not an ISO timestamp: {completed_at!r}") from error
    if moment.tzinfo is None:
        raise SiteGateError(f"{label}: completed_at has no timezone: {completed_at!r}")
    return dict(document)


def require_marker(repo_root: Path | str = ".", *, policy: Policy | None = None) -> dict:
    """Read and validate the marker on ``main``'s checkout, or fail naming it."""
    policy = policy or Policy()
    relative = marker_relative_path(policy)
    path = Path(repo_root) / relative
    if not path.is_file():
        raise SiteGateError(
            f"missing verification marker {relative} on main; the site publishes only "
            f"after the one-time verification completes and its marker is on main"
        )
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise SiteGateError(f"{relative}: the verification marker is not readable JSON: {error}") from error
    return validate_marker(document, policy=policy, where=relative)


def validate_marker_text(text: str, *, policy: Policy | None = None, where: str | None = None) -> dict:
    """Parse and validate marker JSON read out of git, naming the file on failure."""
    policy = policy or Policy()
    label = where or marker_relative_path(policy)
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise SiteGateError(f"{label}: the verification marker is not readable JSON: {error}") from error
    return validate_marker(document, policy=policy, where=label)


def check_site_payload(
    text: str,
    *,
    marker: Mapping | None = None,
    where: str = DASHBOARD_FILE,
) -> None:
    """Refuse a page that carries a verification report field or marker value."""
    hits = [token for token in FORBIDDEN_PUBLISHED_TOKENS if token in text]
    if hits:
        raise SiteGateError(
            f"{where} carries restricted verification fields ({', '.join(hits)}); "
            f"refusing to publish"
        )
    if marker is not None:
        for field in _MARKER_VALUE_FIELDS:
            value = marker.get(field)
            if isinstance(value, str) and value and value in text:
                raise SiteGateError(
                    f"{where} carries the verification marker's {field}; refusing to publish"
                )
