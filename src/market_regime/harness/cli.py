"""``market-regime-harness``: score, render, validate, provision, reserve, verify.

Seven commands:

- ``run`` is the one the issue asks for: it scores the history and writes the
  scorecard, the daily artifact, the label artifact and the markdown report.
- ``score`` is the same job without rendering the report.
- ``report`` re-renders the markdown from a stored scorecard, so the report can
  be rebuilt (or diffed) without rescoring.
- ``validate`` checks a scorecard against the shipped JSON Schema.
- ``provision`` copies a store's rows at or before a cutoff into a new store. It
  is one of the two operator paths that touch sealed rows, and the only one that
  must run with the operator's access; everything else refuses a store that
  still holds them.
- ``reserve`` freezes the sealed block (dates, policy, model artifact, benchmark
  and gate) in a reservation record. It reads no observation.
- ``verify --reservation <id>`` is the one-time check of the sealed block on the
  frozen model. It is the second operator path: the only command that *scores*
  sealed rows. Its results go to a private report outside every git working
  tree, and its standard output carries only paths and the block's two bounds.
  ``verification/<block_id>.json`` is the completion marker, and it holds no
  result.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path
from typing import Sequence

from . import runner, verification
from .data import DataError, provision
from .policy import Policy
from .report import render
from .scorecard import load_scorecard, validate

DEFAULT_DATA_DIR = Path("data/raw/v04")


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="pre-cutoff snapshot directory")
    parser.add_argument("--out-dir", type=Path, default=runner.DEFAULT_OUT, help="where the artifacts are written")
    parser.add_argument(
        "--markets",
        help="comma-separated subset of the policy's universe (default: all of it)",
    )
    parser.add_argument(
        "--workers", type=int, default=0, help="processes for the label runs (0 = all cores)"
    )
    parser.add_argument(
        "--lookahead-pairs",
        type=int,
        default=None,
        help="D2 truncation replays to run (policy default; 0 disables)",
    )
    parser.add_argument("--no-withholding", action="store_true", help="skip the D4 drill")
    parser.add_argument(
        "--no-sleeves",
        action="store_true",
        help="skip the C5-C7 sleeve scorecard even when the snapshot holds sleeve prices",
    )


def main(
    argv: list[str] | None = None,
    *,
    policy: Policy | None = None,
    specs: dict | None = None,
) -> int:
    """The command line. ``policy`` and ``specs`` are test hooks, never flags.

    The command line always runs the pinned ``Policy()``; a test may pass a
    shrunken policy so the walk-forward machinery runs on a synthetic store in
    seconds. Nothing on the command line can widen what the harness reads.
    """
    parser = argparse.ArgumentParser(
        prog="market-regime-harness",
        description="Score the v1 success criteria and render the MARK-4 report.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="score and render the report")
    _common(run_parser)
    score_parser = subparsers.add_parser("score", help="score without rendering the report")
    _common(score_parser)
    report_parser = subparsers.add_parser("report", help="re-render the report from a scorecard")
    report_parser.add_argument("--scorecard", type=Path, required=True)
    report_parser.add_argument("--out", type=Path, default=None)
    validate_parser = subparsers.add_parser("validate", help="validate a scorecard against the schema")
    validate_parser.add_argument("--scorecard", type=Path, required=True)
    provision_parser = subparsers.add_parser(
        "provision", help="copy a store's rows at or before a cutoff into a new store"
    )
    provision_parser.add_argument("--source", type=Path, required=True)
    provision_parser.add_argument("--out", type=Path, required=True)
    provision_parser.add_argument("--cutoff", type=date.fromisoformat, default=Policy().cutoff)
    reserve_parser = subparsers.add_parser(
        "reserve", help="freeze the sealed block before any sealed row is read"
    )
    reserve_parser.add_argument(
        "--state-dir", type=Path, required=True, help="where the reservation record is written"
    )
    reserve_parser.add_argument(
        "--commit",
        required=True,
        help="the frozen model commit, as a 40-character SHA (git rev-parse HEAD)",
    )
    reserve_parser.add_argument(
        "--marker-dir",
        type=Path,
        default=verification.DEFAULT_MARKER_DIR,
        help="where a completion marker would make the block spent",
    )
    verify_parser = subparsers.add_parser(
        "verify", help="run the one-time sealed check under a reservation"
    )
    verify_parser.add_argument("--reservation", required=True, help="the reservation id to run")
    verify_parser.add_argument("--state-dir", type=Path, required=True)
    verify_parser.add_argument("--data-dir", type=Path, required=True, help="the full store, sealed years included")
    verify_parser.add_argument(
        "--report-dir",
        type=Path,
        required=True,
        help="the private report directory; must be outside every git working tree",
    )
    verify_parser.add_argument(
        "--marker-dir",
        type=Path,
        default=verification.DEFAULT_MARKER_DIR,
        help="where the completion marker is written",
    )
    verify_parser.add_argument(
        "--commit", help="assert the running checkout is this commit before reading"
    )
    verify_parser.add_argument(
        "--workers", type=int, default=0, help="processes for the label runs (0 = one per market)"
    )

    args = parser.parse_args(argv)
    policy = policy or Policy()

    if args.command == "reserve":
        try:
            reservation = verification.reserve(
                args.state_dir,
                policy=policy,
                commit=args.commit,
                marker_dir=args.marker_dir,
            )
        except verification.VerificationError as error:
            print(f"reserve refused: {error}", file=sys.stderr)
            return 2
        print(f"reservation: {args.state_dir / (reservation.identifier + '.json')}")
        print(f"id: {reservation.identifier}")
        print(f"block: {reservation.block.start} to {reservation.block.end}")
        print(f"policy: {reservation.policy_hash}")
        print(f"artifact: {reservation.artifact['hash']}")
        return 0

    if args.command == "verify":
        try:
            outcome = verification.verify(
                args.state_dir,
                args.reservation,
                policy=policy,
                data_dir=args.data_dir,
                report_dir=args.report_dir,
                marker_dir=args.marker_dir,
                commit=args.commit,
                workers=max(1, args.workers or min(10, len(policy.markets))),
                specs=specs,
            )
        except verification.VerificationError as error:
            print(f"verify refused: {error}", file=sys.stderr)
            return 2
        except verification.VerificationFailure as error:
            print(f"verification did not complete: {error}", file=sys.stderr)
            return 1
        except DataError as error:
            print(f"verification did not complete: {error}", file=sys.stderr)
            return 1
        # The three lines the check is allowed to print: two paths and the
        # block's bounds. No score, no interval, no decision, no row count and
        # no date inside the block.
        print(f"report: {outcome.report_path}")
        print(f"marker: {outcome.marker_path}")
        print(f"block: {outcome.block.start} to {outcome.block.end}")
        return 0

    if args.command == "provision":
        try:
            result = provision(args.source, cutoff=args.cutoff, destination=args.out)
        except DataError as error:
            print(f"provision failed: {error}", file=sys.stderr)
            return 1
        print(
            f"provisioned {result['rows_kept']} of {result['rows_read']} observations "
            f"at or before {result['cutoff']} into {args.out}"
        )
        print(f"manifest {result['manifest_hash']}")
        print(f"snapshot {result['snapshot_hash']}")
        return 0

    if args.command == "report":
        try:
            target = runner.write_report(args.scorecard, args.out)
        except DataError as error:
            print(f"report failed: {error}", file=sys.stderr)
            return 1
        print(f"wrote {target}")
        return 0

    if args.command == "validate":
        try:
            document = load_scorecard(args.scorecard)
            validate(document)
        except DataError as error:
            print(f"invalid: {error}", file=sys.stderr)
            return 1
        print(f"{args.scorecard} matches the shipped scorecard schema")
        return 0

    markets = None
    if args.markets:
        markets = tuple(part.strip().upper() for part in args.markets.split(",") if part.strip())
    workers = args.workers or min(10, len(policy.markets) * 3)
    try:
        output = runner.run(
            args.data_dir,
            args.out_dir,
            policy=policy,
            markets=markets,
            workers=max(1, workers),
            lookahead_pairs=args.lookahead_pairs,
            withholding=not args.no_withholding,
            sleeves=not args.no_sleeves,
            specs=specs,
            log=lambda message: print(message, file=sys.stderr),
        )
    except DataError as error:
        print(f"harness failed: {error}", file=sys.stderr)
        return 1

    document = output.scorecard
    summary = document["summary"]
    print(
        f"verdict {summary['verdict']}: {summary['criteria_passed']} of "
        f"{summary['criteria_scored']} gating criteria pass, {summary['criteria_failed']} fail"
    )
    for letter, section in summary["sections"].items():
        counts = section["counts"]
        print(
            f"  {letter}: {section['status']:10} pass {counts['PASS']}  fail {counts['FAIL']}  "
            f"unavailable {counts['UNAVAILABLE']}  out of window {counts['OUT_OF_WINDOW']}"
        )
    print(f"decision {document['decision']} ({', '.join(document['reason_codes'])})")
    print(f"wrote {output.scorecard_path}")
    print(f"wrote {output.daily_path}")
    print(f"wrote {output.report_path}")
    if output.withheld:
        print(
            f"{len(output.withheld)} market(s) withheld: {', '.join(output.withheld)}",
            file=sys.stderr,
        )
    return run_exit_code(output.withheld)


def run_exit_code(withheld: Sequence[str]) -> int:
    """A withheld market is a loud failure that still writes the scorecard (D4)."""
    return 1 if withheld else 0


if __name__ == "__main__":
    raise SystemExit(main())
