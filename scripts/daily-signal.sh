#!/bin/sh
# One daily regime-signal publication. See docs/specs/regime-signal-output.md.
#
# Ingest first, then publish, then render the dashboard. A failure in any step is
# remembered and the exit code is the last step that failed, but every later step
# is still attempted: a market withheld for bad data must not stop the healthy
# markets publishing (spec §2), and a published run should get a page. Publishing
# after a failed ingest is safe because the publisher re-checks each market's
# coverage against the store and withholds a market whose newest print is too old
# -- it never fills the gap with the cached value.
#
# A missed day needs no special handling: the steps read the whole window, so the
# next run appends every session that was skipped. The dashboard always renders
# the newest published session, so it catches up too.
#
# Environment:
#   DATA_DIR  store to read; defaults to data/raw/v04 beside this script's repo
#   OUT_DIR   publication target; defaults to output beside this script's repo
#   LOG       append the whole run to this file instead of only stdout
set -u

cd "$(dirname "$0")/.." || exit 1

DATA_DIR=${DATA_DIR:-data/raw/v04}
OUT_DIR=${OUT_DIR:-output}

if [ -n "${LOG:-}" ]; then
    mkdir -p "$(dirname "$LOG")" || exit 1
    exec >>"$LOG" 2>&1
fi

printf '=== %s run, data %s, output %s ===\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$DATA_DIR" "$OUT_DIR"

status=0
uv run market-regime-ingest update --data-dir "$DATA_DIR" || status=$?
uv run market-regime-signal --data-dir "$DATA_DIR" --out-dir "$OUT_DIR" || status=$?
uv run market-regime-dashboard --out-dir "$OUT_DIR" || status=$?

printf '=== exit %s ===\n' "$status"
exit "$status"
