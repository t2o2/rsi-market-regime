# Working rules for agents (and humans)

`~/code/market-regime` is the single home for all Market Regime work: code, specs, design notes and reports. Every agent works directly in this directory. Multica issues track ownership and status; they are not where the work is stored.

## Where things go
| What | Where |
|---|---|
| Specs (scope, taxonomy, metrics, data catalogue) | `docs/specs/<slug>.md` |
| Design notes per issue (Quant Researcher) | `docs/notes/MARK-<n>-<slug>.md` |
| Review reports (Reviewer) | `docs/reviews/MARK-<n>.md` |
| Evaluation / backtest output, scorecards, trial ledger | `reports/` (generated artefacts are gitignored unless the issue says to commit them) |
| Code | `src/` |
| Tests | `tests/` |
| Raw and cached data | `data/` (gitignored, never committed) |

The files in `docs/specs/` are the source of truth. If a Multica doc and a file disagree, the file wins. Update the file, and only link to it from the issue.

## Git workflow
- Agents run **in place** in this directory, one at a time. Do not create worktrees elsewhere.
- At the start of a run, check `git status`. If the tree has uncommitted changes you didn't make, stop and report it on the issue instead of touching them.
- Work on a branch named `mark-<n>-<short-slug>`, created from `main`. If the branch already exists, continue on it.
- Commit everything you produce, docs included. Before your run ends, leave the tree clean and switch back to `main`.
- Never commit to `main` and never merge. Chuan reviews and merges.
- On the issue, report the branch, the commit SHAs, the commands you ran, and their results.

## Engineering rules
- Write tests first. The default test run needs no network (use recorded fixtures); live tests are opt-in.
- Keep everything point-in-time correct: no information from after the as-of date may reach a label or feature.
- Fail loudly on bad or stale data. Never fill silent defaults.
- Synthetic or bootstrapped data may be used only for error bars and stress tests. It must never be used for training or fitting, and must never touch the locked hold-out (see `docs/specs/self-improvement-metrics-and-evaluation-loop.md`).
