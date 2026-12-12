#!/bin/sh
# One daily regime-signal publication. See docs/specs/regime-signal-output.md.
#
# Ingest first, then publish. A failure in either step is remembered and the
# exit code is the worst of the two, but the publisher is always attempted: a
# market withheld for bad data must not stop the healthy markets publishing
# (spec §2).
set -u

cd "$(dirname "$0")/.." || exit 1

DATA_DIR=${DATA_DIR:-data/raw/v04}
OUT_DIR=${OUT_DIR:-output}

status=0
uv run market-regime-ingest update --data-dir "$DATA_DIR" || status=$?
uv run market-regime-signal --data-dir "$DATA_DIR" --out-dir "$OUT_DIR" || status=$?

exit "$status"
