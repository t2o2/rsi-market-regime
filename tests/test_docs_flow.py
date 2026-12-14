"""Guards for the working rules and the public docs.

These tests keep the git-flow and data rules describing the push-based flow, so
a later edit cannot quietly bring back a local check-out, an absolute Mac data
path or a hand-off that bypasses GitHub. They also pin the public README to the
docs that carry the reference material.
"""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
AGENTS = ROOT / "AGENTS.md"
README = ROOT / "README.md"
INGESTION = ROOT / "docs" / "ingestion.md"
CLASSIFICATION = ROOT / "docs" / "classification.md"


@pytest.fixture(params=[AGENTS, README], ids=["AGENTS.md", "README.md"])
def doc(request):
    return request.param.read_text(encoding="utf-8"), request.param.name


def test_docs_do_not_point_at_a_local_copy(doc):
    text, name = doc
    assert "~/code/market-regime" not in text, f"{name} still names a local checkout"
    assert "git -C ~/code" not in text, f"{name} still merges in a local checkout"


def test_docs_hand_off_through_github(doc):
    text, name = doc
    # A hand-off merges the latest main, pushes the issue branch and hands to review.
    if name == "AGENTS.md":
        assert "git merge origin/main" in text
        assert "git ls-remote" in text
        assert "in_review" in text
        assert "refs/heads/agent/<agent>/<issue>" in text
    else:
        assert "reviewed branches" in text
        assert "AGENTS.md" in text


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
    # Public sources first; the hand-downloaded gold export is maintainer-only.
    assert "data/" in text
    assert "gold export" in text.lower()
    assert "blocked" in text


def test_docs_keep_the_sealed_window_out_of_the_public_repo():
    text = AGENTS.read_text(encoding="utf-8")
    assert "2021-01-04" in text and "2026-12-11" in text
    assert "synthetic" in text
    assert "public" in text.lower()


def test_agents_names_the_repository_as_the_single_home():
    text = AGENTS.read_text(encoding="utf-8")
    assert "https://github.com/t2o2/rsi-market-regime" in text
    assert "single home" in text.lower()


def test_readme_quick_start_names_every_command():
    text = README.read_text(encoding="utf-8")
    for command in (
        "uv sync",
        "uv run market-regime-ingest backfill",
        "uv run market-regime-classify",
        "uv run pytest -q",
    ):
        assert command in text
    assert "data/FX_IDC_XAUUSD, 1D.csv" in text


def test_readme_links_the_public_docs_and_licence():
    text = README.read_text(encoding="utf-8")
    for target in (
        "docs/specs/v1-scope-and-regime-taxonomy.md",
        "docs/specs/raw-feed-catalogue.md",
        "docs/specs/self-improvement-metrics-and-evaluation-loop.md",
        "docs/ingestion.md",
        "docs/classification.md",
        "LICENSE",
    ):
        assert target in text
        assert (ROOT / target).exists(), f"README links a missing file: {target}"


def test_moved_reference_material_keeps_the_gold_rule():
    text = INGESTION.read_text(encoding="utf-8")
    assert "gold export" in text.lower()
    assert "blocked" in text
    assert "display only" in text
    assert "GC=F" in text


def test_classification_docs_keep_the_pre_2021_cutoff():
    text = CLASSIFICATION.read_text(encoding="utf-8")
    assert "2020-12-31" in text
    assert "2021-01-04" in text and "2026-12-11" in text


EVAL_LOOP = ROOT / "docs" / "specs" / "self-improvement-metrics-and-evaluation-loop.md"


def test_the_spec_records_the_owner_verification_decisions():
    """MARK-24's four decisions live in the spec, not only in an issue."""
    text = EVAL_LOOP.read_text(encoding="utf-8")
    # 1. The historical block is spent now, on the frozen model, against the
    #    no-regime forecast, with the coverage floor and A3 as absolute gates.
    assert "The historical block is spent once, now, on the current model" in text
    assert "no-regime forecast" in text
    assert "252 eligible forecast origins" in text
    assert "A3 (the 2022 rate shock)" in text
    # 2. Publication follows completion; results are owner-private.
    assert "Publication follows completion, not success" in text
    assert "private report" in text
    # 3. The marker unseals the window; it holds no result.
    assert "stays sealed until its one-time verification completes" in text
    assert "verification/<block_id>.json" in text
    # 4. Research stays capped before the window.
    assert "Research stays capped at 2020-12-31" in text


def test_the_spec_ships_the_runbook_for_the_one_time_check():
    text = EVAL_LOOP.read_text(encoding="utf-8")
    assert "## 8. Runbook: the one-time sealed check" in text
    for command in (
        "market-regime-harness reserve",
        "market-regime-harness verify",
        "--reservation",
        "--report-dir",
        "--marker-dir verification",
        "market-regime-ingest backfill",
        "--as-of 2026-12-11",
        "verification/block-20210104-20261211.json",
    ):
        assert command in text, command
    # A fresh clone in a new directory, never the pre-rewrite copy.
    assert "git clone https://github.com/t2o2/rsi-market-regime" in text
    assert "new directory" in text


def test_the_spec_keeps_the_check_off_the_public_site():
    """The report is private; the spec must never tell a reader to publish it."""
    text = EVAL_LOOP.read_text(encoding="utf-8")
    assert "must lie outside every git working tree" in text
    assert "never published" in text or "never published on the site" in text


def test_readme_documents_publishing_the_dashboard():
    text = README.read_text(encoding="utf-8")
    assert "market-regime-publish-site" in text
    assert "site-data" in text
    assert "12048557+t2o2@users.noreply.github.com" in text
    assert "verification/block-20210104-20261211.json" in text


def test_agents_marks_site_data_as_a_long_lived_branch():
    text = AGENTS.read_text(encoding="utf-8")
    assert "site-data" in text
    assert "never deleted" in text
