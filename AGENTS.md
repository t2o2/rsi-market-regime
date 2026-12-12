# Working rules for agents (and humans)

`~/code/market-regime` is the single home for all Market Regime work: code, specs, design notes and reports. Every agent works directly in this directory. Multica issues track ownership and status; they are not where the work is stored.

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

## Multica-managed files
While a run is active, the Multica daemon writes these into the directory, and it removes them when the run ends:
- a `MULTICA-RUNTIME` block holding the run's agent brief, appended to `CLAUDE.md` on Claude runs and to `AGENTS.md` on other runtimes
- `.multica/` (task context and project resources)
- the `multica-*` skills under `.claude/skills/` on Claude runs and under `.pi/skills/` on Pi runs

Never edit, stage or commit them, and never count them as changes you didn't make. `.gitignore` covers the directories. The block can't be ignored, so `AGENTS.md` or `CLAUDE.md` showing as modified is expected when `git diff` on that file shows only the block.

To commit your own change to a file that holds the block, stage a copy with the block stripped and leave the working file alone:
```sh
f=AGENTS.md   # or CLAUDE.md
git update-index --cacheinfo 100644,"$(perl -0pe 's/\n*<!--\sBEGIN MULTICA-RUNTIME.*?<!--\sEND MULTICA-RUNTIME\s-->\n?/\n/s' "$f" | git hash-object -w --stdin)","$f"
git show ":$f" | grep -cE '^<!--\s*BEGIN MULTICA-RUNTIME'   # must print 0
```
If `git switch main` then refuses because of that file, stay on the issue branch and say so on the issue. Don't stash or discard the block.

## Git workflow
- Agents run **in place** in this directory, one at a time. Do not create worktrees elsewhere.
- At the start of a run, check `git status`. Apart from the Multica-managed files above, if the tree has uncommitted changes you didn't make, stop and report it on the issue instead of touching them.
- Work on a branch named `mark-<n>-<short-slug>`, created from `main`. If the branch already exists, continue on it.
- Commit what you produce, docs included. Stage only the files you created or changed, by explicit path. Never use `git add -A`, `git add .` or `git commit -a`. Check `git diff --cached --stat` before committing.
- Before your run ends, leave the tree clean apart from the Multica-managed files, and switch back to `main`.
- Never commit to `main` and never merge. Chuan reviews and merges.
- On the issue, report the branch, the commit SHAs, the commands you ran, and their results.

## Issue status and handoffs
Nothing moves issues automatically. Set statuses by hand:

| Status | Meaning |
|---|---|
| `backlog` | Parked. Nothing runs. |
| `todo` | Ready. The assigned agent starts. |
| `in_progress` | The assignee is working. |
| `in_review` | Work is committed on the issue branch and handed off. |
| `blocked` | Waiting on a decision from Chuan. The comment says what is needed. |
| `done` | Set **only by Chuan**, after merging the issue branch into `main`. |
| `cancelled` | — |

Agents never set `done`. The handoffs are:
- **Quant Researcher → Engineer:** commit the design note on the issue branch, then reassign the issue to the Engineer.
- **Engineer:** commit, move the issue to `in_review`, and mention the Reviewer in the handoff comment.
- **Reviewer, changes needed:** mention the Engineer with `CHANGES NEEDED` and what must change.
- **Reviewer, approved:** mention Chuan with `APPROVED`.

Copy these links into the comment as plain text. Inside backticks or a code block they don't fire. An agent mention starts a run for that agent, so use one only at a handoff above. Chuan's link only sends a notification.

| Who | Mention link |
|---|---|
| Quant Researcher | `[@Quant Researcher](mention://agent/e93aae58-c42d-466d-9209-012288c77569)` |
| Engineer | `[@Engineer](mention://agent/81987f24-e3e1-4f13-9834-476b21633b06)` |
| Reviewer | `[@Reviewer](mention://agent/cfcd79cc-9222-4580-823d-206b9462e49e)` |
| Chuan | `[@Chuan Bai](mention://member/68846771-2713-4afe-8aad-29cfa00ab21b)` |

## Engineering rules
- Write tests first. The default test run needs no network (use recorded fixtures); live tests are opt-in.
- Keep everything point-in-time correct: no information from after the as-of date may reach a label or feature.
- Fail loudly on bad or stale data. Never fill silent defaults.
- Synthetic or bootstrapped data may be used only for error bars and stress tests. It must never be used for training or fitting, and must never touch the locked hold-out (see `docs/specs/self-improvement-metrics-and-evaluation-loop.md`).
