"""Tests for the site gate and the dashboard publication path (MARK-26).

The dashboard is published to the long-lived ``site-data`` branch only after
the one-time verification marker is on ``main``. Both the publish command and
the MkDocs site build use the same gate, so neither can publish before the
marker exists, and neither can carry a verification result.

Every fixture here is synthetic and dated on or before 2020-12-31; no price,
label or statistic from the sealed window (2021-01-04 to 2026-12-11) appears in
this file.
"""

import json
import os
import subprocess
from datetime import UTC, date, datetime, time
from pathlib import Path

import pytest

from market_regime import dashboard, publish_site, signal, site
from market_regime.harness import verification
from market_regime.harness.policy import Policy
from market_regime.regime import MARKET_NAMES, Record
from market_regime.sources import NEW_YORK

ROOT = Path(__file__).resolve().parents[1]
MARKER_REL = "verification/block-20210104-20261211.json"
PUBLIC_NAME = "t2o2"
PUBLIC_EMAIL = "12048557+t2o2@users.noreply.github.com"
VERSION = "mr-test+0123456789ab"
DASHBOARD = (
    "<!doctype html><html><body><h1>Live dashboard</h1>"
    "<p>Synthetic labels and prices through 2020-12-31.</p></body></html>\n"
)


# --- synthetic marker and git fixtures -----------------------------------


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


def run_git(*args, cwd=None, check=True, input_bytes=None):
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    result = subprocess.run(
        ["git", *args],
        cwd=None if cwd is None else str(cwd),
        input=input_bytes,
        capture_output=True,
        env=env,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"git {' '.join(args)} failed: {result.stderr.decode('utf-8', 'replace')}"
        )
    return result


def seed_commit(repo, relpath, text, *, message="seed"):
    path = repo / relpath
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    run_git("add", relpath, cwd=repo)
    run_git(
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit",
        "--quiet",
        "-m",
        message,
        cwd=repo,
    )


def make_repo(tmp_path, *, marker="valid", dashboard_html=DASHBOARD, extra_files=()):
    """A local clone of a bare ``origin`` whose ``main`` holds ``marker``.

    The working tree also holds files outside the allow-list (a published
    history row, the by-hand gold export and a private verification report)
    so a test can prove the publish command never commits them.
    """
    origin = tmp_path / "origin.git"
    run_git("init", "--bare", "--quiet", str(origin))
    work = tmp_path / "work"
    run_git("init", "--quiet", str(work))
    run_git("symbolic-ref", "HEAD", "refs/heads/main", cwd=work)
    run_git("config", "user.name", "Test", cwd=work)
    run_git("config", "user.email", "test@example.com", cwd=work)
    run_git("remote", "add", "origin", str(origin), cwd=work)

    seed_commit(work, "README.md", "# Synthetic fixture repo\n")
    if marker == "valid":
        seed_commit(
            work, MARKER_REL, json.dumps(marker_document(), indent=2) + "\n", message="marker"
        )
    elif marker is not None:
        seed_commit(work, MARKER_REL, json.dumps(marker, indent=2) + "\n", message="marker")
    run_git("push", "--quiet", "origin", "main", cwd=work)

    out = work / "output"
    out.mkdir(parents=True, exist_ok=True)
    if dashboard_html is not None:
        (out / "dashboard.html").write_text(dashboard_html, encoding="utf-8")
    (out / "history.csv").write_text("as_of_date,market,label\n2020-12-31,US_EQ,BULL\n", encoding="utf-8")
    (out / "latest.json").write_text('{"synthetic": true}\n', encoding="utf-8")
    (work / "data").mkdir(exist_ok=True)
    (work / "data" / "FX_IDC_XAUUSD, 1D.csv").write_text(
        "Date,Open,High,Low,Close\n2020-12-31,1,1,1,1\n", encoding="utf-8"
    )
    (work / "verification").mkdir(parents=True, exist_ok=True)
    (work / "verification" / "report.json").write_text(
        '{"decision": "PASS"}\n', encoding="utf-8"
    )
    for relpath, content in extra_files:
        path = work / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return work, origin


def publish_cli(work, *extra):
    return publish_site.main(["--repo", str(work), "--out-dir", "output", *extra])


def remote_branches(origin):
    text = run_git("show-ref", "--heads", cwd=origin).stdout.decode().strip()
    return sorted(line.split("refs/heads/", 1)[1] for line in text.splitlines() if line)


def remote_tree(origin, branch, path):
    return run_git("show", f"{branch}:{path}", cwd=origin).stdout.decode("utf-8")


# --- the marker gate ------------------------------------------------------


def test_a_valid_marker_passes_and_the_committed_one_matches_the_policy():
    policy = Policy()
    marker = marker_document()
    assert site.validate_marker(marker, policy=policy)["status"] == "complete"

    committed = json.loads((ROOT / MARKER_REL).read_text(encoding="utf-8"))
    validated = site.validate_marker(committed, policy=policy)
    assert validated["block_id"] == "block-20210104-20261211"
    assert validated["status"] == "complete"
    assert set(validated) == site.MARKER_FIELDS


@pytest.mark.parametrize(
    "mutate, expected",
    [
        (lambda m: m.pop("status"), "fields"),
        (lambda m: m.update({"decision": "PASS"}), "fields"),
        (lambda m: m.update({"status": "failed"}), "status"),
        (lambda m: m.update({"policy_hash": "c" * 64}), "policy_hash"),
        (lambda m: m.update({"reservation_id": "res-0000000000000000"}), "reservation_id"),
        (lambda m: m.update({"artifact_hash": "short"}), "artifact_hash"),
        (lambda m: m.update({"report_sha256": "d" * 63}), "report_sha256"),
        (lambda m: m.update({"block_start": "2021-01-05"}), "block_start"),
        (lambda m: m.update({"completed_at": "not-a-time"}), "completed_at"),
        (lambda m: m.update({"completed_at": "2026-12-14T17:10:09"}), "completed_at"),
    ],
)
def test_an_invalid_marker_is_refused_with_the_file_name(mutate, expected):
    marker = marker_document()
    mutate(marker)
    with pytest.raises(site.SiteGateError) as error:
        site.validate_marker(marker, policy=Policy())
    message = str(error.value)
    assert MARKER_REL in message
    assert expected in message


def test_require_marker_names_the_missing_file(tmp_path):
    with pytest.raises(site.SiteGateError) as error:
        site.require_marker(tmp_path)
    assert MARKER_REL in str(error.value)

    path = tmp_path / MARKER_REL
    path.parent.mkdir(parents=True)
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(site.SiteGateError) as error:
        site.require_marker(tmp_path)
    assert MARKER_REL in str(error.value)


# --- publishing to site-data ---------------------------------------------


def test_publish_commits_only_the_dashboard_to_site_data_with_the_public_identity(tmp_path):
    work, origin = make_repo(tmp_path)
    main_before = run_git("rev-parse", "main", cwd=origin).stdout.decode().strip()

    assert publish_cli(work) == 0

    assert remote_branches(origin) == ["main", "site-data"]
    names = run_git(
        "ls-tree", "-r", "--name-only", "site-data", cwd=origin
    ).stdout.decode().splitlines()
    assert names == ["dashboard.html"]
    assert remote_tree(origin, "site-data", "dashboard.html") == DASHBOARD

    identity = run_git(
        "log", "-1", "--format=%an%n%ae%n%cn%n%ce", "site-data", cwd=origin
    ).stdout.decode().splitlines()
    assert identity == [PUBLIC_NAME, PUBLIC_EMAIL, PUBLIC_NAME, PUBLIC_EMAIL]
    assert run_git("rev-parse", "main", cwd=origin).stdout.decode().strip() == main_before

    # A second run with the same page is a no-op.
    tip = run_git("rev-parse", "site-data", cwd=origin).stdout.decode().strip()
    assert publish_cli(work) == 0
    assert run_git("rev-parse", "site-data", cwd=origin).stdout.decode().strip() == tip


def test_publish_fails_without_the_marker_and_publishes_nothing(tmp_path, capsys):
    work, origin = make_repo(tmp_path, marker=None)
    assert publish_cli(work) != 0
    error = capsys.readouterr().err
    assert MARKER_REL in error
    assert remote_branches(origin) == ["main"]


def test_publish_requires_the_marker_on_origin_main_not_only_the_working_tree(tmp_path, capsys):
    work, origin = make_repo(tmp_path, marker=None)
    marker = work / MARKER_REL
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps(marker_document()) + "\n", encoding="utf-8")

    assert publish_cli(work) != 0
    assert MARKER_REL in capsys.readouterr().err
    assert remote_branches(origin) == ["main"]


def test_publish_refuses_an_invalid_marker_on_main(tmp_path, capsys):
    bad = marker_document(policy_hash="c" * 64)
    work, origin = make_repo(tmp_path, marker=bad)
    assert publish_cli(work) != 0
    error = capsys.readouterr().err
    assert MARKER_REL in error
    assert remote_branches(origin) == ["main"]


@pytest.mark.parametrize(
    "name",
    [
        "history.csv",
        "latest.json",
        "../data/FX_IDC_XAUUSD, 1D.csv",
        "../verification/report.json",
        "../verification/block-20210104-20261211.json",
        "/etc/passwd",
    ],
)
def test_publish_refuses_anything_outside_its_allow_list(tmp_path, capsys, name):
    work, origin = make_repo(tmp_path)
    assert publish_cli(work, "--file", name) != 0
    error = capsys.readouterr().err
    assert "allow-list" in error
    assert remote_branches(origin) == ["main"]


def test_publish_refuses_a_missing_dashboard(tmp_path, capsys):
    work, origin = make_repo(tmp_path, dashboard_html=None)
    assert publish_cli(work) != 0
    assert "dashboard.html" in capsys.readouterr().err
    assert remote_branches(origin) == ["main"]


@pytest.mark.parametrize(
    "leak",
    [
        '"verification-report@1"',
        '"lower95_one_sided": 0.012',
        '"RFS (mean over markets)"',
        "MARKER_REPORT_SHA",
    ],
)
def test_publish_refuses_a_page_carrying_verification_results(tmp_path, capsys, leak):
    if leak == "MARKER_REPORT_SHA":
        leak = marker_document()["report_sha256"]
    work, origin = make_repo(
        tmp_path,
        dashboard_html=f'<!doctype html><html><body><pre>{leak}</pre></body></html>\n',
    )
    assert publish_cli(work) != 0
    error = capsys.readouterr().err
    assert "verification" in error
    assert remote_branches(origin) == ["main"]


# --- a realistically rendered dashboard ----------------------------------


def record(market="US_EQ", day=date(2020, 3, 2)):
    return Record(
        as_of_date=day,
        market=market,
        label="BULL",
        confidence=0.71,
        ambiguous=False,
        p_bull=0.71,
        p_bear=0.19,
        p_turbulent=0.10,
        days_in_regime=12,
        previous_label="BEAR",
        exp_ret_1m=0.0123,
        ret_1m_p10=-0.031,
        ret_1m_p90=0.055,
        hist_ret_1m_label=0.004,
        hist_n_label=40,
        horizon_days=21,
        close=3200.5,
        model_version=VERSION,
        fit_date=day,
        headline_estimator=None,
        forecast_validated=False,
        published_at=datetime(2020, 3, 2, 23, 30, tzinfo=UTC),
    )


def write_dashboard(out, scorecard_path):
    records = [record(market=market, day=date(2020, 3, 2)) for market in MARKET_NAMES]
    run = signal.Run(
        as_of=date(2020, 3, 2),
        published_at=datetime(2020, 3, 2, 23, 30, tzinfo=UTC),
        model_version=VERSION,
        records=records,
        withheld=[],
        notes=[],
        added=len(records),
    )
    out.mkdir(parents=True, exist_ok=True)
    signal.write_history(records, out)
    signal.write_latest(run, out)
    scorecard_path.write_text(
        json.dumps(
            {
                "schema_version": "1.2",
                "trial_id": "MARK-4/test",
                "created_at": "2020-03-02T23:56:37+00:00",
                "policy_hash": "fe1a",
                "summary": {
                    "verdict": "FAIL",
                    "sections": {
                        "A": {
                            "title": "Episode alignment (gating)",
                            "status": "PASS",
                            "counts": {"PASS": 1, "FAIL": 0, "UNAVAILABLE": 0, "OUT_OF_WINDOW": 0},
                            "total": 1,
                        }
                    },
                    "criteria_scored": 1,
                    "criteria_passed": 1,
                    "criteria_failed": 0,
                },
                "criteria": [
                    {
                        "criterion": "A1",
                        "market": "US_EQ",
                        "value": 0.71,
                        "threshold": 0.70,
                        "status": "PASS",
                        "gate": True,
                        "reason": None,
                        "detail": {},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    now = datetime.combine(date(2020, 3, 2), time(19, 30), tzinfo=NEW_YORK)
    return dashboard.build(out, scorecard_path, now=now)


def test_the_rendered_dashboard_publishes_clean_and_has_no_verification_fields(tmp_path):
    work, origin = make_repo(tmp_path, dashboard_html="")
    scorecard_path = tmp_path / "scorecard.json"
    page = write_dashboard(work / "output", scorecard_path)
    html = page.read_text(encoding="utf-8")
    assert "As of" in html and "2020-03-02" in html
    assert "PASS" in html, "MARK-4's own scorecard verdict is part of the page"

    assert publish_cli(work) == 0
    published = remote_tree(origin, "site-data", "dashboard.html")
    assert published == html
    marker = marker_document()
    for token in (*site.FORBIDDEN_PUBLISHED_TOKENS, "RFS (mean over markets)", "Paired skill (daily"):
        assert token not in published, token
    for field in ("policy_hash", "artifact_hash", "reservation_id", "report_sha256", "completed_at"):
        assert marker[field] not in published, field
