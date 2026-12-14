"""Publish the rendered dashboard to the ``site-data`` branch.

The Mac's daily run renders ``output/dashboard.html``. This command commits only
that file to the long-lived ``site-data`` branch and pushes it to the configured
remote; ``.github/workflows/pages.yml`` then builds the Pages site from
``main``'s docs plus that branch's dashboard.

What is enforced here, rather than by convention:

- **The verification marker is on ``main``.** The command fetches ``main`` from
  the remote and validates ``verification/<block_id>.json`` against the pinned
  policy before it touches the published branch. Without a valid completion
  marker it refuses, names the file, and publishes nothing.
- **Only the allow-list is committed.** The only source file allowed is
  ``<out-dir>/dashboard.html`` and the only path on ``site-data`` is
  ``dashboard.html``. The store, the gold export, the other output files and
  anything under ``verification/`` are refused by name.
- **No verification result reaches the branch.** The page is checked against
  the restricted verification report's fields and the marker's values before
  anything is committed.
- **No GitHub token on the Mac.** The command never reads or writes a token; it
  pushes through the configured remote (the Mac's SSH remote) and uses the
  public commit identity ``t2o2 <12048557+t2o2@users.noreply.github.com>``.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

from . import site
from .harness.policy import Policy
from .sources import DataError

DEFAULT_OUT_DIR = Path("output")
DEFAULT_BRANCH = "site-data"
DEFAULT_REMOTE = "origin"

# The one file the site-data branch may carry, and the only rendered file the
# publish command may read. Anything else is refused.
ALLOWED_FILES = ("dashboard.html",)

PUBLIC_NAME = "t2o2"
PUBLIC_EMAIL = "12048557+t2o2@users.noreply.github.com"
COMMIT_MESSAGE = "Publish the daily dashboard"


class PublishError(DataError):
    """A refusal or git failure; nothing was pushed."""


@dataclass(frozen=True)
class Published:
    branch: str
    commit: str
    files: tuple[str, ...]
    changed: bool


def _git(repo: Path, *args: str, check: bool = True, input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    # A failed login should error rather than hang. The configured remote (SSH
    # on the Mac) supplies credentials; no token is read or written here.
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_AUTHOR_NAME"] = PUBLIC_NAME
    env["GIT_AUTHOR_EMAIL"] = PUBLIC_EMAIL
    env["GIT_COMMITTER_NAME"] = PUBLIC_NAME
    env["GIT_COMMITTER_EMAIL"] = PUBLIC_EMAIL
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=input_bytes,
        capture_output=True,
        env=env,
    )
    if check and result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        raise PublishError(f"git {' '.join(args)} failed: {detail}")
    return result


def _marker_from_main(repo: Path, remote: str, policy: Policy) -> dict:
    fetched = _git(repo, "fetch", "--no-tags", remote, "refs/heads/main", check=False)
    if fetched.returncode != 0:
        detail = fetched.stderr.decode("utf-8", "replace").strip()
        raise PublishError(f"could not fetch main from {remote}: {detail}")
    relative = site.marker_relative_path(policy)
    shown = _git(repo, "show", f"FETCH_HEAD:{relative}", check=False)
    if shown.returncode != 0:
        raise site.SiteGateError(
            f"missing verification marker {relative} on {remote}/main; "
            f"nothing was published"
        )
    try:
        text = shown.stdout.decode("utf-8")
    except UnicodeDecodeError as error:
        raise site.SiteGateError(
            f"{relative}: the verification marker is not readable UTF-8: {error}"
        ) from error
    return site.validate_marker_text(text, policy=policy, where=relative)


def _remote_branch_tip(repo: Path, remote: str, branch: str) -> str | None:
    listed = _git(repo, "ls-remote", "--heads", remote, f"refs/heads/{branch}", check=False)
    if listed.returncode != 0:
        detail = listed.stderr.decode("utf-8", "replace").strip()
        raise PublishError(f"could not list {remote} branches: {detail}")
    lines = [line for line in listed.stdout.decode("utf-8", "replace").splitlines() if line.strip()]
    if not lines:
        return None
    sha, _, ref = lines[0].partition("\t")
    if ref != f"refs/heads/{branch}":
        raise PublishError(f"unexpected ls-remote output for {branch}: {lines[0]!r}")
    fetched = _git(repo, "fetch", "--no-tags", remote, f"refs/heads/{branch}")
    if fetched.returncode != 0:
        raise PublishError(f"could not fetch {remote} {branch}")
    resolved = _git(repo, "rev-parse", "FETCH_HEAD").stdout.decode("utf-8").strip()
    if resolved != sha:
        raise PublishError(
            f"{remote} {branch} moved while publishing ({sha[:12]} -> {resolved[:12]}); retry"
        )
    return resolved


def _requested_files(files: Sequence[str] | None) -> tuple[str, ...]:
    requested = tuple(files) if files else ALLOWED_FILES
    for name in requested:
        path = Path(name)
        if (
            path.is_absolute()
            or ".." in path.parts
            or path.as_posix() not in ALLOWED_FILES
        ):
            raise PublishError(
                f"refusing to publish {name!r}: the site-data allow-list is "
                f"{', '.join(ALLOWED_FILES)}"
            )
    return requested


def _payloads(repo: Path, out_dir: Path, requested: Sequence[str], marker: dict) -> dict[str, bytes]:
    payloads: dict[str, bytes] = {}
    for name in requested:
        source = out_dir / name
        if not source.is_file():
            raise PublishError(
                f"rendered file {source} does not exist; run market-regime-dashboard first"
            )
        data = source.read_bytes()
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise PublishError(f"{source} is not readable UTF-8: {error}") from error
        site.check_site_payload(text, marker=marker, where=name)
        payloads[name] = data
    return payloads


def _tree(repo: Path, payloads: dict[str, bytes]) -> str:
    entries: list[str] = []
    for path in sorted(payloads):
        if path not in ALLOWED_FILES:
            raise PublishError(f"refusing to commit {path!r}: not on the site-data allow-list")
        blob = _git(repo, "hash-object", "-w", "--stdin", input_bytes=payloads[path]).stdout.decode().strip()
        entries.append(f"100644 blob {blob}\t{path}\n")
    tree = _git(repo, "mktree", input_bytes="".join(entries).encode("utf-8")).stdout.decode().strip()
    listed = _git(repo, "ls-tree", "-r", "--name-only", tree).stdout.decode().splitlines()
    if sorted(listed) != sorted(payloads) or any(name not in ALLOWED_FILES for name in listed):
        raise PublishError(
            f"refusing to commit: the tree would hold {sorted(listed)}, "
            f"outside the allow-list {', '.join(ALLOWED_FILES)}"
        )
    return tree


def publish(
    repo: Path | str = ".",
    out_dir: Path | str = DEFAULT_OUT_DIR,
    *,
    files: Sequence[str] | None = None,
    branch: str = DEFAULT_BRANCH,
    remote: str = DEFAULT_REMOTE,
    policy: Policy | None = None,
) -> Published:
    """Commit the allow-listed dashboard file to ``branch`` and push it."""
    policy = policy or Policy()
    repo_path = Path(repo).resolve()
    output = Path(out_dir)
    if not output.is_absolute():
        output = repo_path / output
    requested = _requested_files(files)

    # Gate before reading or writing anything on the published branch.
    marker = _marker_from_main(repo_path, remote, policy)
    payloads = _payloads(repo_path, output, requested, marker)

    parent = _remote_branch_tip(repo_path, remote, branch)
    tree = _tree(repo_path, payloads)
    if parent is not None:
        parent_tree = _git(repo_path, "rev-parse", f"{parent}^{{tree}}").stdout.decode().strip()
        if parent_tree == tree:
            return Published(branch, parent, tuple(sorted(payloads)), changed=False)

    args = ["commit-tree", tree]
    if parent is not None:
        args += ["-p", parent]
    args += ["-m", COMMIT_MESSAGE]
    commit = _git(repo_path, *args).stdout.decode().strip()

    _git(repo_path, "push", "--no-tags", remote, f"{commit}:refs/heads/{branch}")
    _git(repo_path, "update-ref", f"refs/heads/{branch}", commit)
    return Published(branch, commit, tuple(sorted(payloads)), changed=True)


def main(argv: list[str] | None = None, *, policy: Policy | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="market-regime-publish-site",
        description=(
            "Publish the rendered dashboard to the site-data branch after the "
            "verification marker is on main."
        ),
    )
    parser.add_argument(
        "--repo",
        type=Path,
        default=Path("."),
        help="repository root (default: the current directory)",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"published output directory (default: {DEFAULT_OUT_DIR})",
    )
    parser.add_argument(
        "--file",
        action="append",
        dest="files",
        help=(
            "rendered file to publish, relative to --out-dir; only dashboard.html "
            "is on the allow-list"
        ),
    )
    parser.add_argument(
        "--branch",
        default=DEFAULT_BRANCH,
        help=f"long-lived publication branch (default: {DEFAULT_BRANCH})",
    )
    parser.add_argument(
        "--remote",
        default=DEFAULT_REMOTE,
        help=f"git remote to push to (default: {DEFAULT_REMOTE})",
    )
    args = parser.parse_args(argv)

    try:
        result = publish(
            args.repo,
            args.out_dir,
            files=args.files,
            branch=args.branch,
            remote=args.remote,
            policy=policy,
        )
    except DataError as error:
        print(f"publish-site refused: {error}", file=sys.stderr)
        return 2
    if result.changed:
        print(
            f"published {', '.join(result.files)} to {result.branch} "
            f"({result.commit})"
        )
    else:
        print(f"{result.branch} is already up to date ({result.commit})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
