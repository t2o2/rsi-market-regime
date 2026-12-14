# Working rules for agents (and humans)

The GitHub repository `https://github.com/t2o2/rsi-market-regime` is the single home for all Market Regime work: code, specs, design notes and reports. Multica issues track ownership and status; they are not where the work is stored. The project owner's Mac copy is not where work happens; it only follows `main` with `git pull`.

## Where things go
| What | Where |
|---|---|
| Specs (scope, taxonomy, metrics, data catalogue) | `docs/specs/<slug>.md` |
| Design notes per issue (Quant Researcher) | `docs/notes/MARK-<n>-<slug>.md` |
| Review reports (Reviewer) | `docs/reviews/MARK-<n>.md` |
| Evaluation / backtest output, scorecards, trial ledger | `reports/` (gitignored; when the issue says to commit one, add it with `git add -f`, see `reports/README.md`) |
| Code | `src/` |
| Tests | `tests/` |
| Raw and cached data | `data/` (gitignored, never committed) |

The files in `docs/specs/` are the source of truth. If a Multica doc and a file disagree, the file wins. Update the file, and only link to it from the issue.

## Where runs happen
- Get the code with `multica repo checkout https://github.com/t2o2/rsi-market-regime`. For rework on an issue that already has a branch, add `--ref agent/<agent>/<issue>` with the issue key in lower case, for example `agent/engineer/mark-17`.
- Whatever the local branch is called, the branch on GitHub is always `agent/<agent>/<issue>`. Push there, and nowhere else.
- Work and commit in that checkout. A run may start from a `chore(agent): baseline` commit on top of `main`; do not rewrite commits at or below it.
- Never rebase, amend or reset a pushed branch, and never force-push. To pick up newer `main`, or another branch's tip, merge it: `git fetch origin`, then `git merge origin/main` (or `git merge <sha>`).

## Data
- Data is not in the repo and is never committed: `data/` is gitignored. Download it from the public sources the code uses, into a local `data/` directory, for example `uv run market-regime-ingest backfill --data-dir data/raw/v03`. The cloud runner has none of the project owner's local files.
- The gold export `data/FX_IDC_XAUUSD, 1D.csv` is downloaded by hand from a charting platform and only the project owner has it. It is unavailable on the cloud runner. If an issue needs it (or any other data only the project owner has), say so on the issue and set the issue to `blocked`. Never substitute another series, skip the input silently, or point at a path on the project owner's Mac.

## The repo is public
Everything pushed is public at once. Never commit outcomes, statistics, price levels or spot checks from the sealed verification window 2021-01-04 to 2026-12-11, in code, tests, fixtures, reports or docs. Test data after 2020-12-31 must be synthetic. Never commit data files, secrets or a token.

## Pushing
- `GITHUB_TOKEN` in the environment can push to this repository. Never print, echo, log or store it: no `env`, `printenv` or `set -x`, and never put it in a remote URL, `git config`, a file or a comment. Pass it to git only through a per-command credential helper:
  ```sh
  GIT_TERMINAL_PROMPT=0 git -c credential.helper= -c 'credential.helper=!f() { echo username=x-access-token; echo "password=$GITHUB_TOKEN"; }; f' push origin <src>:<dst>
  ```
  `GIT_TERMINAL_PROMPT=0` makes a failed login error instead of hanging.
- Push the issue branch with `HEAD:refs/heads/agent/<agent>/<issue>`, then check that `git ls-remote origin refs/heads/agent/<agent>/<issue>` equals `git rev-parse HEAD`.
- Never push to `main`; only the Reviewer fast-forwards it. Never force-push.

## Multica-managed files
During a run the daemon writes these into the checkout. They are expected:
- a `MULTICA-RUNTIME` block holding the run's brief, appended to `CLAUDE.md` on Claude runs (the daemon marks the file skip-worktree, so `git status` doesn't show it) and to `AGENTS.md` on other runtimes
- `.multica/` (task context and project resources)
- the `multica-*` skills under `.claude/skills/` (Claude) or `.pi/skills/` (Pi)

Never edit, stage or commit them, and never count them as changes you didn't make. `.gitignore` covers the directories. To commit your own change to a file that holds the block, stage a copy with the block stripped and leave the working file alone:
```sh
f=AGENTS.md   # or CLAUDE.md
git update-index --cacheinfo 100644,"$(perl -0pe 's/\n*<!--\sBEGIN MULTICA-RUNTIME.*?<!--\sEND MULTICA-RUNTIME\s-->\n?/\n/s' "$f" | git hash-object -w --stdin)","$f"
git show ":$f" | grep -cE '^<!--\s*BEGIN MULTICA-RUNTIME'   # must print 0
```

## Committing
- Commit what you produce, docs included. Stage only the files you created or changed, by explicit path. Never use `git add -A`, `git add .` or `git commit -a`. Check `git diff --cached --stat` before committing.
- At the start of a run, if the checkout has uncommitted changes that are neither yours nor Multica-managed, stop and report them on the issue.

## Python and tests
- uv manages the environment: `uv sync` once per checkout, then `uv run pytest -q`. Add or change dependencies with `uv add` / `uv remove` and commit `pyproject.toml` and `uv.lock` together. Don't use `pip`.
- `pytest` puts the checkout's `src/` first on the path, and `tests/test_import_source.py` fails if `market_regime` is imported from anywhere else.

## Issue status and handoffs
The project workflow "Market Regime: review and auto-merge" drives the handoffs:

| Status | Meaning |
|---|---|
| `backlog` | Parked. Nothing runs. |
| `todo` | Ready. The assignee's run starts. Rework also comes back here, assigned to the author. |
| `in_progress` | The assignee is working. |
| `in_review` | Handed off. The Reviewer's run starts automatically. |
| `blocked` | Waiting on the project owner: a decision, or data only the project owner has (for example the gold export). The comment says what is needed. |
| `done` | Set by the Reviewer after it fast-forwards `main`. |
| `cancelled` | — |

- **Handing off for review:** `git fetch origin`, then `git merge origin/main` (never rebase), and check that `git merge-base --is-ancestor origin/main HEAD` succeeds. Run `uv run pytest -q`. Push the branch to `agent/<agent>/<issue>` and check `git ls-remote` against `HEAD`. Comment with the branch, the tip SHA and the test summary line, then move the issue to `in_review`. Don't mention the Reviewer: the status change already starts its run.
- **Reviewer:** tests the branch tip. If it passes, fast-forwards `main` on GitHub by pushing the tip to `refs/heads/main` (never force), deletes `agent/<agent>/<issue>` on GitHub and sets the issue to `done`. The long-lived `site-data` branch that carries the published dashboard is never deleted. The project owner's Mac copy follows with `git pull`. Otherwise the Reviewer comments what must change and sends the issue back to the author in `todo`.
- **Quant Researcher → Engineer:** commit the design note on your branch, push it, comment with the branch and tip SHA, and reassign the issue to the Engineer in `todo`. The Engineer starts by merging that tip.
- Only the Reviewer sets `done`. To reach the project owner, for example when `blocked`, mention the project owner as your instructions describe.

Agent ids for `multica issue assign <issue> --to-id <id>`: Quant Researcher `e93aae58-c42d-466d-9209-012288c77569`, Engineer `81987f24-e3e1-4f13-9834-476b21633b06`, Reviewer `cfcd79cc-9222-4580-823d-206b9462e49e`.

## Engineering rules
- Write tests first. The default test run needs no network (use recorded fixtures); live tests are opt-in.
- Keep everything point-in-time correct: no information from after the as-of date may reach a label or feature.
- Fail loudly on bad or stale data. Never fill silent defaults.
- Synthetic or bootstrapped data may be used only for error bars and stress tests. It must never be used for training or fitting, and must never touch the locked hold-out (see `docs/specs/self-improvement-metrics-and-evaluation-loop.md`).
