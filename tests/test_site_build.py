"""Tests for the Pages build gate and the published dashboard page (MARK-26).

The site build (`mkdocs build --strict` with `tools/mkdocs_hooks.py`) checks the
verification marker on `main` and generates the live dashboard page from the
long-lived `site-data` branch. Without a valid marker the build fails, names
the file, and publishes nothing.

All page content here is synthetic; no real 2021-2026 price, label or result is
used.
"""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from market_regime import site
from market_regime.harness import verification
from market_regime.harness.policy import Policy

ROOT = Path(__file__).resolve().parents[1]
MARKER_REL = "verification/block-20210104-20261211.json"
DASHBOARD = (
    "<!doctype html><html><body><h1>Live dashboard</h1>"
    "<p>Synthetic labels and prices through 2020-12-31.</p></body></html>\n"
)


def marker_document(**overrides):
    policy = Policy()
    block = verification.Block.from_dates(policy.sealed_start, policy.verification_end)
    artifact_hash = "a" * 64
    document = {
        "block_id": block.identifier,
        "block_start": block.start.isoformat(),
        "block_end": block.end.isoformat(),
        "reservation_id": verification.reservation_identifier(
            block, policy.digest(), artifact_hash
        ),
        "policy_hash": policy.digest(),
        "artifact_hash": artifact_hash,
        "completed_at": "2026-12-14T17:10:09+00:00",
        "report_sha256": "b" * 64,
        "status": "complete",
    }
    document.update(overrides)
    return document


def copy_site(tmp_path, *, marker="valid", dashboard=DASHBOARD):
    root = tmp_path / "site_repo"
    root.mkdir()
    for name in ("mkdocs.yml", "README.md", "GOAL.md", "LICENSE", "pyproject.toml", "AGENTS.md"):
        shutil.copy2(ROOT / name, root / name)
    shutil.copytree(ROOT / "docs", root / "docs")
    (root / "reports").mkdir()
    shutil.copy2(ROOT / "reports" / "README.md", root / "reports" / "README.md")
    (root / "tools").mkdir()
    shutil.copy2(ROOT / "tools" / "mkdocs_hooks.py", root / "tools" / "mkdocs_hooks.py")

    if marker == "valid":
        marker_path = root / MARKER_REL
        marker_path.parent.mkdir(parents=True)
        marker_path.write_text(json.dumps(marker_document(), indent=2) + "\n", encoding="utf-8")
    elif marker is not None:
        marker_path = root / MARKER_REL
        marker_path.parent.mkdir(parents=True)
        marker_path.write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")

    if dashboard is not None:
        data_dir = root / site.SITE_DATA_DIR
        data_dir.mkdir()
        (data_dir / site.DASHBOARD_FILE).write_text(dashboard, encoding="utf-8")
    return root


def build(root):
    return subprocess.run(
        [sys.executable, "-m", "mkdocs", "build", "--strict"],
        cwd=root,
        capture_output=True,
        text=True,
    )


def test_site_build_fails_without_the_marker_and_names_the_file(tmp_path):
    root = copy_site(tmp_path, marker=None)
    result = build(root)
    assert result.returncode != 0
    assert MARKER_REL in result.stderr
    assert not (root / "site" / "dashboard.html").exists()


def test_site_build_fails_with_an_invalid_marker(tmp_path):
    root = copy_site(tmp_path, marker=marker_document(policy_hash="c" * 64))
    result = build(root)
    assert result.returncode != 0
    assert MARKER_REL in result.stderr
    assert "policy_hash" in result.stderr


def test_site_build_with_a_valid_marker_publishes_the_dashboard_page(tmp_path):
    root = copy_site(tmp_path)
    result = build(root)
    assert result.returncode == 0, result.stderr
    built = root / "site" / "dashboard.html"
    assert built.is_file()
    assert built.read_text(encoding="utf-8") == DASHBOARD

    index = (root / "site" / "index.html").read_text(encoding="utf-8")
    assert "Live dashboard" in index
    assert "dashboard.html" in index

    page = built.read_text(encoding="utf-8")
    for token in (*site.FORBIDDEN_PUBLISHED_TOKENS, "RFS (mean over markets)", "Paired skill (daily"):
        assert token not in page, token
    marker = marker_document()
    for field in ("policy_hash", "artifact_hash", "reservation_id", "report_sha256", "completed_at"):
        assert marker[field] not in page, field

    # Nothing from verification/ other than the marker's existence reaches any
    # built page: the marker's digests and ids do not appear anywhere on the site.
    for path in (root / "site").rglob("*.html"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        for field in ("policy_hash", "artifact_hash", "reservation_id", "report_sha256", "completed_at"):
            assert marker[field] not in text, f"{path}: marker {field} leaked onto the site"


def test_site_build_with_a_valid_marker_and_no_published_dashboard_shows_a_notice(tmp_path):
    root = copy_site(tmp_path, dashboard=None)
    result = build(root)
    assert result.returncode == 0, result.stderr
    built = root / "site" / "dashboard.html"
    assert built.is_file()
    text = built.read_text(encoding="utf-8")
    assert "not been published yet" in text
    assert DASHBOARD not in text
