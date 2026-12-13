"""Guards for the scheduled job's workflow (MARK-25 Stage A).

The job publishes on a public repository. These tests read
``.github/workflows/daily.yml`` as data, so a later edit cannot:

- run it on a pull request, or publish a page from it (Stage A renders none);
- cache the workspace before the sealed-row scan has passed;
- cache anything but the raw store and the published live rows;
- turn the sealed log guard off;
- stop running the publisher's own commands.

The commit-SHA pin on every action is checked for every workflow by
``tests/test_docs_site.py``.
"""

from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "daily.yml"


@pytest.fixture(scope="module")
def document():
    assert WORKFLOW.is_file(), f"{WORKFLOW.relative_to(ROOT)} is missing"
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def steps(document):
    return document["jobs"]["publish"]["steps"]


def triggers(workflow):
    # PyYAML reads the bare `on:` key as the boolean True.
    return workflow.get("on", workflow.get(True))


def commands(steps):
    return "\n".join(step.get("run", "") for step in steps)


def position(steps, needle):
    for index, step in enumerate(steps):
        if needle in str(step):
            return index
    raise AssertionError(f"no step mentions {needle!r}")


def test_the_job_runs_after_the_cutoff_on_trading_evenings(document):
    config = triggers(document)
    assert config["schedule"] == [{"cron": "30 0 * * 2-6"}], (
        "00:30 UTC Tuesday-Saturday is 19:30 New York in winter, after the 19:00 cutoff"
    )
    assert "workflow_dispatch" in config, "the first live run is started by hand"


def test_the_job_never_runs_on_a_pull_request(document):
    config = triggers(document)
    assert "pull_request" not in config
    assert "pull_request_target" not in config
    assert set(config) == {"schedule", "workflow_dispatch"}


def test_the_job_reads_the_repository_and_nothing_else(document):
    assert document["permissions"] == {"contents": "read"}
    assert document["concurrency"]["group"]
    assert document["concurrency"]["cancel-in-progress"] is False


def test_the_job_turns_on_the_sealed_log_guard(document):
    environment = document["env"]
    assert str(environment["MARKET_REGIME_SEALED_LOG"]) == "1"
    assert environment["DATA_DIR"] == "data/raw/v04"
    assert environment["OUT_DIR"] == "output"


def test_the_job_runs_the_publishers_own_commands(steps):
    text = commands(steps)
    assert "market-regime-ingest update --data-dir" in text
    assert "market-regime-signal" in text, "the signal step is the product"
    assert "market-regime-ingest backfill" in text, (
        "`update` refuses an empty store, and a first run has no cache"
    )
    assert "market-regime-dashboard" not in text, "Stage A publishes no dashboard"


def test_the_job_never_uploads_an_artifact(document, steps):
    text = WORKFLOW.read_text(encoding="utf-8")
    assert "upload-artifact" not in text
    assert "market-regime-dashboard" not in commands(steps)


def test_the_cache_is_the_raw_store_and_the_published_rows_only(steps):
    caches = [step for step in steps if str(step.get("uses", "")).startswith("actions/cache/")]
    assert [step["uses"].split("@")[0] for step in caches] == [
        "actions/cache/restore",
        "actions/cache/save",
    ]
    for step in caches:
        paths = [line.strip() for line in step["with"]["path"].splitlines() if line.strip()]
        assert paths == ["data/raw/v04", "output"], (
            "only the public raw store and the published rows may leave the job"
        )


def test_the_scan_runs_after_the_prune_and_before_the_cache_is_saved(steps):
    assert position(steps, "market-regime-daily prune") < position(steps, "market-regime-daily scan")
    assert position(steps, "market-regime-daily scan") < position(steps, "actions/cache/save")


def test_the_cache_is_saved_only_after_a_clean_scan(steps):
    save = next(step for step in steps if str(step.get("uses", "")).startswith("actions/cache/save"))
    assert "always()" in save["if"], "a failed publish must still keep the store"
    assert "steps.scan.outcome == 'success'" in save["if"]


def test_a_failed_publish_is_not_cached_away(steps):
    """The job ends non-zero when a publish step failed, even though both ran."""
    gate = next(step for step in steps if "did not publish cleanly" in str(step.get("run", "")))
    assert "always()" in gate["if"]
    assert "steps.ingest.outcome" in gate["run"] and "steps.publish.outcome" in gate["run"]


def test_a_failed_ingest_does_not_stop_the_publisher(steps):
    ingest = next(step for step in steps if "market-regime-ingest" in str(step.get("run", "")))
    assert ingest["continue-on-error"] is True
