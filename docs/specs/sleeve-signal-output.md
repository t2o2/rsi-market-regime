# Sleeve signal — published output contract

> Implements the **sleeve** half of spec §3 ("Sleeve files") of [`v1-scope-and-regime-taxonomy.md`](v1-scope-and-regime-taxonomy.md). The estimator, its target convention and the two publication floors live in §3 and in `src/market_regime/sleeve_forecast.py`; this file fixes the files, the field types and what a rerun may change. The market half is [`regime-signal-output.md`](regime-signal-output.md).

**Status:** implemented (MARK-14) · **Project:** Market Regime v1 · **Version:** 1 (2026-12-12)

`market-regime-signal` publishes the sleeve cells as part of the same run as the market rows, under the same output lock. The files land beside `latest.json` in the output directory (§3: `output/`, gitignored), and the whole sleeve view for a date is one coherent release with that date's `US_EQ` record.

```sh
uv run market-regime-ingest update --data-dir data/raw/v04
uv run market-regime-signal --data-dir data/raw/v04 --out-dir output \
    --scorecard reports/mark-4/scorecard.json
```

`--no-sleeves` publishes the market files only. `--scorecard` names the MARK-4 scorecard that carries the C5 verdicts; it defaults to `reports/mark-4/scorecard.json`, which is where the harness writes it.

## Files

| File | Contents |
|---|---|
| `latest_sleeves.json` | An **array** of cells for the run's date (§3), in release order. Exactly forty-five entries — fifteen sleeves × three regimes — or `[]` when the day's view is withheld |
| `sleeve_history.csv` | Every row ever published, sorted by `(as_of_date, sleeve, conditioning_regime)`, one row per that key |
| `sleeve_history.parquet` | The same rows with typed columns (dates, timestamps, booleans, nullable numbers) |
| `history.lock` | The run's writer lock, shared with the market files (see [`regime-signal-output.md`](regime-signal-output.md#one-writer-at-a-time)) |

There is one lock, not two: the market and sleeve files are written by one run under `history.lock`, and the sleeve files are written before `latest.json`. A reader that polls `latest.json` therefore never sees a market pointer published before the sleeve view beside it.

`sleeve_history.csv` is the authoritative copy: it is read back on every run to enforce the append-only rules below, and `sleeve_history.parquet` is regenerated from the merged rows each time. Every file is replaced through a temporary file in the same directory and an atomic `os.replace`, in the order `sleeve_history.csv`, `sleeve_history.parquet`, `latest_sleeves.json`.

## The cell

Spec §3's fields, in this order:

| Field | Type | Null? | Meaning |
|---|---|---|---|
| `as_of_date` | date | no | The NYSE session the cell describes |
| `sleeve` | string | no | §1.2 ticker, e.g. `XLE` |
| `sleeve_group` | string | no | `SECTOR`, `STYLE`, `SIZE` or `EQUAL_WEIGHT` |
| `conditioning_market` | string | no | `US_EQ` |
| `conditioning_regime` | string | no | The matrix column: `BULL`, `BEAR` or `TURBULENT` |
| `current_regime` | string | no | Today's published `US_EQ` label for `as_of_date` |
| `benchmark` | string | no | `SPY` |
| `horizon_days` | int | no | 21 |
| `estimator` | string | no | `HISTORICAL_BY_REGIME` |
| `exp_ret_1m` | float | yes | Mean absolute simple total return of the cell, decimal |
| `ret_1m_p10`, `ret_1m_p90` | float | yes | Empirical 10th/90th percentile of the same sample, decimal |
| `exp_excess_1m` | float | yes | Mean excess return over SPY on identical endpoints, decimal |
| `excess_1m_p10`, `excess_1m_p90` | float | yes | Empirical band of the same excess sample, decimal |
| `n` | int | yes | Matured daily origins in the cell |
| `n_disjoint` | int | yes | Disjoint windows in the same cell (§3's greedy rule) |
| `estimate_status` | string | no | `AVAILABLE`, `PRE_INCEPTION`, `INACTIVE`, `INSUFFICIENT_HISTORY` or `INPUT_UNAVAILABLE` |
| `forecast_validated` | bool | no | True only when the sleeve's C5 verdict is `PASS` |
| `validation_status` | string | no | `PASS`, `FAIL`, `INSUFFICIENT_EVIDENCE` or `NOT_SCORED` |
| `scorecard_id` | string | yes | The MARK-4 sleeve scorecard id behind the verdict; null when `NOT_SCORED` |
| `model_version` | string | no | The `US_EQ` classifier version whose published label conditions the row |
| `sleeve_method_version` | string | no | The frozen algorithm version (`market_regime.sleeve_forecast.SleevePolicy.method_version`) |
| `input_snapshot_id` | string | no | The download identity behind the sleeve's adjusted closes (see below) |
| `published_at` | timestamp (UTC) | no | When the row entered the published files; it never changes once the row is out |

Missing numbers are a JSON `null`, a Parquet null, or an empty CSV field — never `nan`, `""` in the parquet, or a default.

## The status is explicit, always

Every planned cell is published on every date, including the ones that cannot be estimated. There are exactly forty-five rows per date.

| Status | Means | Numbers | `n` / `n_disjoint` |
|---|---|---|---|
| `AVAILABLE` | the cell met both §3 floors | both bands | the sample counts |
| `INSUFFICIENT_HISTORY` | the cell has matured windows but is below 30 windows or 5 disjoint windows | null | the sample counts |
| `PRE_INCEPTION` | the session is before the sleeve's manifest eligibility date | null | 0 / 0 |
| `INACTIVE` | the session is after a documented cessation of trading | null | the counts the realised history still supports |
| `INPUT_UNAVAILABLE` | the sleeve's or SPY's same-session adjusted close is missing | null | null: a failed input cannot give a reliable count |

A record refuses to exist in an inconsistent shape: an `AVAILABLE` cell without both bands and both counts, a non-`AVAILABLE` cell carrying a number, an `INPUT_UNAVAILABLE` cell carrying a count, `forecast_validated` true without a `PASS`, or a `NOT_SCORED` cell carrying a `scorecard_id` all raise before anything is written.

`INACTIVE` is not a data failure. A fund that stopped trading keeps the realised windows it contributed while it traded, which is what `n` reports; it publishes no estimate because §3 publishes numbers only for `AVAILABLE`.

The lifecycle statuses win over `INPUT_UNAVAILABLE`: a sleeve that had not launched, or had stopped trading, has no estimate for a failed feed to make unavailable. A missing SPY close therefore marks every *live* sleeve's cells unavailable and leaves a pre-inception one at `PRE_INCEPTION`.

## The bands share one paired sample

A window enters a cell only when **both** the sleeve and SPY have both endpoints: the entry close at `s+1` and the exit close at `s+22`, on the adjusted path. The absolute band is read off that same sample, so it can never be computed from windows the excess band excluded — and a hole in SPY narrows both bands, not just one. The sample is the §3 estimator's; the band is linear interpolation at zero-indexed sorted position `(n-1)q` with `q = 0.10, 0.90`.

An **unresolved corporate action** never enters a published path: ingestion reconciles every action against the issuer's own distribution and fails the sleeve loudly rather than storing an adjusted close it cannot justify (Catalogue §A.1). A sleeve in that state is `INPUT_UNAVAILABLE` for the run; the windows already in the store are on a reconciled basis.

## Which labels condition the cells

The cells condition on the **`US_EQ` rows this run publishes under its model version**, by session. Each origin carries the label that version published for it, and the monthly refit that produced it is never replayed against a later model (§3 "Maturity"). A later refit under a new version is a new set of labels: it cannot rewrite the sleeve rows already out (see below), and it is why `model_version` is on every row.

A run with no published `US_EQ` record for its own session — for example because that market was withheld for a stale feed — withholds the day's sleeve view instead of publishing cells conditioned on yesterday's label.

## `forecast_validated`, `validation_status` and `scorecard_id`

These three come from the latest MARK-4 scorecard, and only from one that **matches** this publication: the scorecard's sleeve block must be `SCORED`, and its sleeve method version, universe-manifest id, benchmark, horizon and classifier model version must equal the ones in use. A scorecard scored before any of those changed describes a different estimator, so its verdict does not transfer.

Until a matching scorecard is available, every cell publishes `NOT_SCORED`, `forecast_validated` false and a null `scorecard_id`. That is the absence of a verdict, not a claim that the estimate failed; MARK-6 greys those rows out, which is the same display as a failed C5.

## History semantics

**Published history is never edited in place.** A row is identified by `(as_of_date, sleeve, conditioning_regime)`. Consequences:

- **A normal day appends.** A run recomputes the whole sleeve history from the archived labels and the store, and appends the sessions the published history does not hold. Rerunning the same session is byte-for-byte identical, including `published_at`.
- **A later MARK-4 scorecard changes new rows only.** When a matching scorecard appears, the cells recomputed for the run's date carry the new `validation_status`, `forecast_validated` and `scorecard_id`; the rows already published keep the verdict they were published with. A scorecard-only difference is *not* drift.
- **A revised input is drift, and never a rewrite.** If a recompute disagrees with a published row on an analytical field, the published row stays exactly as it was, the run reports the count and the first offending key in `latest.json`'s notes and on stderr, and the other sessions still publish. Unlike the market contract, this is not an error that withholds the table: the key carries no version to bump, and a vendor correction must not be able to turn the nightly run red forever. A historical row that was published from the earlier vintage is the point-in-time record.
- **Lineage fields may differ without drift.** `model_version`, `sleeve_method_version`, `input_snapshot_id` and `published_at` describe the run that produced the row; each row records its own. A new sleeve method version therefore leaves earlier rows labelled with the method that produced them.
- **The start of the history is a backfill.** The first run publishes a cell for every session from the first archived `US_EQ` label, stamped with that run's time: nobody could have read those rows earlier.

`published_at` is when the row entered these files, not the session it describes.

The price path is read as a **vintage**, not as a coverage snapshot. The store is append-only on `(series, date, retrieved_at)`: a corrected print, or the re-adjusted path a corporate action implies, is a *new version* of an old row, never an overwrite. A run reads the newest version of each print retrieved at or before its own instant — called `known_at` in the code — and never a version retrieved after it. A live run's instant is its publication time; a replay passes that session's 19:00 New York cutoff. The same instant selects `input_snapshot_id`, so the identity on a row names the download the prices actually came from. This is the rule that keeps a correction published after a run out of that run's replay.

## `input_snapshot_id`

The identity of the download that produced the sleeve's adjusted closes, from `snapshots.csv` (Catalogue §A.1). It is the identity the run knew at its `known_at` instant — the same instant the prices were read at, so the identity and the prices cannot come from different downloads. `unrecorded` says the store carries no download identity for that sleeve, which is a store that was filled by hand rather than by `market-regime-ingest`; it is an explicit value, never a silent default.

## Withheld views

`latest_sleeves.json` is an empty array, and nothing is appended to the history, when the day's view cannot be conditioned or estimated:

- the run withheld `US_EQ` (its record is in `latest.json`'s `withheld`), or
- the published history holds no `US_EQ` label for the run's session, or
- the store holds no sleeve adjusted closes at all.

The reason is a note in `latest.json`, on stderr, and (for the first two) it does not make the run exit non-zero: a missing conditioning label is already a market-level failure. A missing or stale close for one sleeve, or for SPY, does make the run exit non-zero — the healthy cells still publish (§3 and D4), and `latest.json`'s notes name the feed and the session.

## Point-in-time replay

A replay for a run date `t` reproduces every analytical field of `t`'s forty-five cells, all three regimes included, when it is given:

- the store truncated at `t` **by date and by vintage** — only prints dated on or before `t` whose version was retrieved by `t`'s 19:00 New York cutoff;
- the published `US_EQ` history up to `t`;
- `known_at` set to that cutoff, and the scorecard that was available at `t`.

This is the D2 rule applied to the sleeves: no window in a cell at `t` ends after `t`, no label is a refit from after `t`, no corrected price retrieved after `t` reaches a cell, and the scorecard used is the one available at `t` — which is why a scorecard's verdict is frozen into the row rather than recomputed at read time. A test replays a session after appending a late correction and a late corporate-action restatement, and requires all forty-five cells to be identical.

The remaining Catalogue §A.1 limit is the store's own history. A store filled by a single backfill carries one vintage — the backfill's retrieval time — so a replay before that vintage has no usable prices and marks its cells `INPUT_UNAVAILABLE` rather than pretending to know what the vendor showed. Certifying an old replay needs the versions to have been stored live, or archived vendor vintages.

## What this contract does not cover

- **Forecast quality.** C5–C7 are MARK-4's; this file only carries their verdict.
- **The dashboard.** MARK-15 (§3 "Dashboard") reads these files; sorting the table for display is the dashboard's job, not the file's. It shows a release only while its `as_of_date` matches the `US_EQ` record beside it and its `current_regime` matches that record's label, and suppresses it with the reason otherwise ([`../dashboard.md`](../dashboard.md)).
- **A shared location.** The files land in the run's output directory (§3's **ASSUMPTION**).
- **A retention policy.** The history grows by up to forty-five rows per session per version.
- **Non-US sleeves, single names and intraday data.** Out of scope for v1 (§1.2).
