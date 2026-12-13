# Goal

Ship v1: a daily, point-in-time regime signal for six markets that passes the v1 acceptance tests ([spec §4](docs/specs/v1-scope-and-regime-taxonomy.md)) and is published live. After that, improve it through the [evaluation loop](docs/specs/self-improvement-metrics-and-evaluation-loop.md).

## Milestones, in order

1. Research runs are capped at 2020-12-31 and cover six markets (MARK-17).
2. A committed scorecard gives every A/B/C test a PASS, FAIL or INSUFFICIENT_EVIDENCE verdict (MARK-4).
3. The daily signal publishes (MARK-5) and passes D1–D4, including a 20-trading-day live trial.
4. The dashboard shows the current regime and its history (MARK-6).
5. The raw feed library is ingested (MARK-9).
6. Sleeves are done, with C5–C7 scored (MARK-12 → MARK-15).
7. The research site is live (MARK-19).
8. The sealed window is checked once on the frozen epoch-0 baseline, and its completion marker is on `main` (MARK-24).

## Rules

- A failed C1 is a finding, not a reason to tune until it passes.
- The sealed window (2021-01-04 to 2026-12-11) stays sealed until its one-time verification completes and its marker is on `main`; its results stay private to the owner.
- The one-time check runs on the epoch-0 baseline against the no-regime forecast. The dashboard is published when it completes, whether it passes or fails ([spec §2.5, §3](docs/specs/self-improvement-metrics-and-evaluation-loop.md)).
- Research stays capped at 2020-12-31. Using the sealed window for research needs a separate owner decision.
- Every day at least one milestone issue changes status, or the daily nudge says why none could.
