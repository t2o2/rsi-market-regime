"""Guards for the working rules and the README.

The project moved from Chuan's Mac copy to GitHub. These tests keep the
git-flow and data rules describing the push-based flow, so a later edit
cannot quietly bring back a local check-out, an absolute Mac data path or
a hand-off that bypasses GitHub.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "AGENTS.md"
README = ROOT / "README.md"


@pytest.fixture(params=[AGENTS, README], ids=["AGENTS.md", "README.md"])
def doc(request):
    return request.param.read_text(encoding="utf-8"), request.param.name


def test_docs_do_not_point_at_chuans_mac_copy(doc):
    text, name = doc
    assert "~/code/market-regime" not in text, f"{name} still names the Mac checkout"
    assert "git -C ~/code" not in text, f"{name} still merges in the Mac checkout"


def test_docs_hand_off_through_github(doc):
    text, name = doc
    # A hand-off merges the latest main, pushes the issue branch and hands to review.
    if name == "AGENTS.md":
        assert "git merge origin/main" in text
        assert "git ls-remote" in text
        assert "in_review" in text
        assert "refs/heads/agent/<agent>/<issue>" in text
    else:
        assert "agent/<agent>/<issue>" in text


def test_agents_keeps_the_reviewer_on_github():
    text = AGENTS.read_text(encoding="utf-8")
    # The Reviewer advances main by pushing the tip, never by merging locally.
    assert "refs/heads/main" in text
    assert "fast-forward" in text.lower()
    assert "force-push" in text.lower()
    assert "git pull" in text


def test_agents_keeps_the_token_out_of_output():
    text = AGENTS.read_text(encoding="utf-8")
    assert "GITHUB_TOKEN" in text
    assert "credential.helper" in text
    assert "never print" in text.lower()
    assert "set -x" in text


def test_agents_states_the_data_sources_and_the_blocked_rule():
    text = AGENTS.read_text(encoding="utf-8")
    # Public sources first; the hand-downloaded gold export is Chuan-only.
    assert "data/" in text
    assert "gold export" in text.lower()
    assert "blocked" in text


def test_docs_keep_the_sealed_window_out_of_the_public_repo():
    text = AGENTS.read_text(encoding="utf-8")
    assert "2021-01-04" in text and "2026-12-11" in text
    assert "synthetic" in text
    assert "public" in text.lower()


def test_readme_names_the_repository_as_the_single_home():
    text = README.read_text(encoding="utf-8")
    assert "https://github.com/t2o2/rsi-market-regime" in text
    assert "single home" in text.lower()
