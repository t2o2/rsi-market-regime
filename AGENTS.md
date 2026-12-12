# Working rules for agents (and humans)

`~/code/market-regime` is the single home for all Market Regime work: code, specs, design notes and reports. Multica issues track ownership and status; they are not where the work is stored.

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
- Each Multica run gets its own git worktree on the branch `agent/<agent>/<issue>`, starting from a `chore(agent): baseline` commit on top of `main`. Work and commit there.
- Chuan's copy, `~/code/market-regime`, stays on a clean `main`. Agents never edit, commit in, or check out branches in it. The one exception is the Reviewer's fast-forward of `main` (below).
- Ignored data (`data/`, including the gold export) exists only in Chuan's copy. Read it by absolute path, for example `--data-dir ~/code/market-regime/data/raw/v03`, and never copy it into a worktree commit.
- Never rewrite commits at or below the baseline: no rebase, amend, squash or reset past it. To pick up newer `main`, or another branch's tip, merge it (`git merge main`, `git merge <sha>`).

## Multica-managed files
During a run the daemon writes these into the worktree. They are expected:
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
- At the start of a run, if the worktree has uncommitted changes that are neither yours nor Multica-managed, stop and report them on the issue.

## Python and tests
- uv manages the environment: `uv sync` once per worktree, then `uv run pytest -q`. Add or change dependencies with `uv add` / `uv remove` and commit `pyproject.toml` and `uv.lock` together. Don't use `pip`.
- `pytest` puts the worktree's `src/` first on the path, and `tests/test_import_source.py` fails if `market_regime` is imported from anywhere else.

## Issue status and handoffs
The project workflow "Market Regime: review and auto-merge" drives the handoffs:

| Status | Meaning |
|---|---|
| `backlog` | Parked. Nothing runs. |
| `todo` | Ready. The assignee's run starts. Rework also comes back here, assigned to the author. |
| `in_progress` | The assignee is working. |
| `in_review` | Handed off. The Reviewer's run starts automatically. |
| `blocked` | Waiting on a decision from Chuan. The comment says what is needed. |
| `done` | Set by the Reviewer after it fast-forwards `main`. |
| `cancelled` | — |

- **Handing off for review:** merge in the latest `main` and check that `git merge-base --is-ancestor main HEAD` succeeds. Run `uv run pytest -q`. Comment with the branch, the tip SHA and the test summary line, then move the issue to `in_review`. Don't mention the Reviewer: the status change already starts its run.
- **Reviewer:** tests the branch tip. If it passes, runs `git -C ~/code/market-regime merge --ff-only <tip>` on `main`, deletes the branch and sets `done`. Otherwise it comments what must change and sends the issue back to the author in `todo`.
- **Quant Researcher → Engineer:** commit the design note on your branch, comment with the branch and tip SHA, and reassign the issue to the Engineer in `todo`. The Engineer starts by merging that tip.
- Only the Reviewer sets `done`. To reach Chuan, for example when `blocked`, copy `[@Chuan Bai](mention://member/68846771-2713-4afe-8aad-29cfa00ab21b)` into the comment without the backticks: inside backticks or a code block it doesn't fire.

Agent ids for `multica issue assign <issue> --to-id <id>`: Quant Researcher `e93aae58-c42d-466d-9209-012288c77569`, Engineer `81987f24-e3e1-4f13-9834-476b21633b06`, Reviewer `cfcd79cc-9222-4580-823d-206b9462e49e`.

## Engineering rules
- Write tests first. The default test run needs no network (use recorded fixtures); live tests are opt-in.
- Keep everything point-in-time correct: no information from after the as-of date may reach a label or feature.
- Fail loudly on bad or stale data. Never fill silent defaults.
- Synthetic or bootstrapped data may be used only for error bars and stress tests. It must never be used for training or fitting, and must never touch the locked hold-out (see `docs/specs/self-improvement-metrics-and-evaluation-loop.md`).
