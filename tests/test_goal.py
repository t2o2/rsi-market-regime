"""Guards for GOAL.md, the daily nudge's source of truth.

A daily autopilot reads `GOAL.md` from `main` every morning, so the file has
to stay at the repo root with its name, keep the approved milestone order and
rules, and stay reachable from the README.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
GOAL = ROOT / "GOAL.md"
README = ROOT / "README.md"


@pytest.fixture(scope="module")
def goal_text():
    assert GOAL.is_file(), "GOAL.md is missing from the repo root"
    return GOAL.read_text(encoding="utf-8")


def test_goal_md_sits_at_the_repo_root():
    assert GOAL.name == "GOAL.md"
    assert GOAL.parent == ROOT


def test_goal_states_the_v1_goal(goal_text):
    assert goal_text.startswith("# Goal\n")
    assert "regime" in goal_text.lower()
    assert "docs/specs/v1-scope-and-regime-taxonomy.md" in goal_text
    assert "docs/specs/self-improvement-metrics-and-evaluation-loop.md" in goal_text


def test_goal_keeps_the_milestone_order(goal_text):
    milestones = [
        "MARK-17",
        "MARK-4",
        "MARK-5",
        "MARK-6",
        "MARK-9",
        "MARK-12",
        "MARK-15",
        "MARK-19",
    ]
    positions = [goal_text.index(key) for key in milestones]
    assert positions == sorted(positions), "milestones are out of order"
    # The research cap and the sealed window are the goal's load-bearing rules.
    assert "2020-12-31" in goal_text
    assert "2021-01-04" in goal_text and "2026-12-11" in goal_text


def test_goal_keeps_the_rule_about_a_failed_test(goal_text):
    assert "A failed C1 is a finding" in goal_text
    assert "not a reason to tune" in goal_text


def test_goal_records_the_one_time_verification_decision(goal_text):
    # MARK-24: the window stays sealed until the check completes and its marker
    # is on main, and its results stay private to the owner. A later edit must
    # not quietly restore the old "stays sealed" wording, which would forbid
    # the publication the owner approved.
    assert "stays sealed until its one-time verification completes" in goal_text
    assert "marker is on `main`" in goal_text
    assert "results stay private to the owner" in goal_text
    assert "no-regime forecast" in goal_text
    assert "whether it passes or fails" in goal_text
    assert "Research stays capped at 2020-12-31" in goal_text
    assert "MARK-24" in goal_text


def test_readme_links_to_the_goal():
    text = README.read_text(encoding="utf-8")
    assert "GOAL.md" in text
    assert "[`GOAL.md`](GOAL.md)" in text
