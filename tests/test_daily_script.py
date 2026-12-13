"""The daily wrapper: what the scheduled job actually executes.

Nothing here touches the network. ``uv`` is replaced by a stub on PATH that
records its arguments and exits with a code the test chooses, so the wrapper's
own contract is what gets checked: both steps run, the publisher runs even after
a failed ingest, the exit code survives, and ``LOG`` appends a headed record.
"""

import os
import stat
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "daily-signal.sh"

STUB = """#!/bin/sh
echo "uv $*"
case "$*" in
  *update*) exit "${UPDATE_CODE:-0}" ;;
  *dashboard*) exit "${DASHBOARD_CODE:-0}" ;;
esac
exit "${SIGNAL_CODE:-0}"
"""


def stub_bin(tmp_path):
    directory = tmp_path / "bin"
    directory.mkdir(parents=True)
    executable = directory / "uv"
    executable.write_text(STUB, encoding="utf-8")
    executable.chmod(executable.stat().st_mode | stat.S_IXUSR)
    return directory


def run(tmp_path, **codes):
    environment = dict(
        os.environ,
        PATH=f"{stub_bin(tmp_path)}:{os.environ['PATH']}",
        DATA_DIR=str(tmp_path / "data"),
        OUT_DIR=str(tmp_path / "out"),
        **{name: str(value) for name, value in codes.items()},
    )
    return subprocess.run(
        ["sh", str(SCRIPT)], env=environment, capture_output=True, text=True, timeout=60
    )


def test_every_step_runs_in_order(tmp_path):
    result = run(tmp_path)
    assert result.returncode == 0
    lines = [line for line in result.stdout.splitlines() if line.startswith("uv ")]
    assert len(lines) == 3
    assert "market-regime-ingest update" in lines[0]
    assert "market-regime-signal" in lines[1]
    assert "market-regime-dashboard" in lines[2]
    assert "update" in lines[0] and str(tmp_path / "data") in lines[0]
    assert str(tmp_path / "out") in lines[1], "the publisher must get the output directory"
    assert str(tmp_path / "out") in lines[2], "the dashboard renders beside the published files"


def test_a_failed_ingest_still_runs_the_publisher(tmp_path):
    """A withheld market must not stop the healthy ones from publishing."""
    result = run(tmp_path, UPDATE_CODE=1)
    assert result.returncode == 1
    assert "market-regime-signal" in result.stdout


def test_the_signal_failure_is_the_exit_code(tmp_path):
    assert run(tmp_path, SIGNAL_CODE=3).returncode == 3


def test_a_failed_dashboard_is_the_exit_code(tmp_path):
    """A rendered page is part of the daily product, so its failure is the run's."""
    result = run(tmp_path, DASHBOARD_CODE=4)
    assert result.returncode == 4
    assert "market-regime-dashboard" in result.stdout


def test_log_appends_a_headed_record_and_nothing_leaks(tmp_path):
    log = tmp_path / "logs" / "daily.log"
    assert run(tmp_path, UPDATE_CODE=1, LOG=str(log)).stdout == ""
    first = log.read_text(encoding="utf-8")
    assert first.startswith("=== ") and "run, data" in first
    assert "market-regime-ingest update" in first and "market-regime-signal" in first
    assert "=== exit 1 ===" in first

    result = subprocess.run(
        ["sh", str(SCRIPT)],
        env=dict(
            os.environ,
            PATH=f"{stub_bin(tmp_path / 'second')}:{os.environ['PATH']}",
            DATA_DIR=str(tmp_path / "data"),
            OUT_DIR=str(tmp_path / "out"),
            LOG=str(log),
        ),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0
    second = log.read_text(encoding="utf-8")
    assert second.startswith(first), "the log is appended to, never rewritten"
    assert second.count("=== exit") == 2
