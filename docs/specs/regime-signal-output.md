# Regime signal — published output contract

> Implements the **market** half of spec §3 "Output form (MARK-5)" of [`v1-scope-and-regime-taxonomy.md`](v1-scope-and-regime-taxonomy.md). The taxonomy, labels and estimator definitions live there; this file fixes the files, the field types and what a rerun may change. Spec 0.5 (MARK-11) added the sleeve files to §3 as well: the same run publishes them, and their contract is [`sleeve-signal-output.md`](sleeve-signal-output.md).

**Status:** implemented · **Project:** Market Regime v1 · **Version:** 1 (2026-12-12)

The signal is produced by `market-regime-signal` (`src/market_regime/signal.py`). Each run writes three files into an output directory and prints a one-line summary. Nothing is served over HTTP and nothing is pushed anywhere; these files are the product.

```sh
uv run market-regime-ingest update --data-dir data/raw/v04
uv run market-regime-signal --data-dir data/raw/v04 --out-dir output
```

## Files

| File | Contents |
|---|---|
| `latest.json` | This run's signal: one record per market, plus which markets were withheld and why |
| `history.csv` | Every row ever published, sorted by `(as_of_date, market, model_version)`, one row per that key |
| `history.parquet` | The same rows with typed columns (dates, timestamps, booleans) |
| `history.lock` | The writer lock for this directory, held by the run that is publishing (see below) |

The output directory is gitignored (`/output/`). The scheduled deployment writes it to `output/` beside its checkout, with the run log beside it as `output/daily-signal.log`. `history.csv` is the authoritative copy: it is read back on every run to enforce the append-only rules below, and `history.parquet` is regenerated from the merged rows each time. If the two ever disagree because of a tool that rewrote one of them, the next run restores the parquet from the CSV.

Files are written through a temporary file in the same directory and an atomic `os.replace`, in the order `history.csv`, `history.parquet`, `latest.json`. A reader therefore never sees a `latest.json` whose rows are not yet in the history. A crash mid-run can leave the pair of history files from different runs, which is why `latest.json` goes last and why a rerun is always safe.

## One writer at a time

A run takes an exclusive lock on `history.lock` in the output directory before it reads the published history, and holds it through every file write, with `latest.json` written last. It is the store's own `writer_lock` (`src/market_regime/storage.py`), so the codebase has one locking mechanism rather than two, and the kernel releases it if the process dies.

A second run on the same `--out-dir` waits for it. Once it holds the lock it reads what the first run published and merges on top of it, so two runs that overlap — the scheduled one and a manual one, say — both land and no rows are lost.

The wait is bounded at **ten minutes**. A run that cannot take the lock in that time writes no files, names the lock file and how long it waited, and exits non-zero; there is no fallback that publishes without the lock. `--lock-timeout SECONDS` moves the bound (the tests use a short one). `--no-write` writes nothing and takes no lock.

## `latest.json`

An object, not a bare list, so the run's provenance travels with the records:

| Key | Type | Meaning |
|---|---|---|
| `schema_version` | int | `1`. Bumped when the layout changes shape, so a consumer can refuse a version it does not know |
| `as_of_date` | date | The NYSE session this run published |
| `published_at` | timestamp (UTC) | When this run wrote the files. A record's own `published_at` is its stamp in the history, so rerunning a session re-dates the envelope but not the row |
| `model_version` | string | `regime.Config.model_version`: code release plus a digest of the frozen thresholds |
| `records` | array | One record per market that published. Each record's own `as_of_date` is the session it describes, which for a sparse feed such as Brent can trail the run's session (§1 of the scope spec: a date with no print is not filled) |
| `withheld` | array | `{market, reason}` for every market that was withheld, and the failing check |
| `notes` | array of strings | Standing caveats: the unvalidated forecast, sparse-feed print counts, and each withheld reason |

A run in which every market is withheld still writes `latest.json`, with `records: []` and the reasons in `withheld`, and exits non-zero. An explicit empty signal is more honest than a file that looks current but is not; a dashboard must read `as_of_date` and `withheld` rather than assume the file is good.

## The record

Spec §3's fields, in this order, in both history files and in `latest.json`:

| Field | Type | Null? | Meaning |
|---|---|---|---|
| `as_of_date` | date | no | Trading date the record describes |
| `market` | string | no | `US_EQ`, `UST10Y`, `USD`, `GOLD`, `OIL`, `COMMOD` |
| `label` | string | no | `BULL`, `BEAR` or `TURBULENT` after the §2 persistence rule |
| `confidence` | float | no | `p_t(published label)`, in `[0, 1]` |
| `ambiguous` | bool | no | `confidence < 0.5`. The label is still emitted |
| `p_bull`, `p_bear`, `p_turbulent` | float | no | Filtered state probabilities; the three sum to 1 |
| `days_in_regime` | int | no | Sessions since the last label change, counting the first as 1 |
| `previous_label` | string | yes | The label before the current regime; null on the first published date |
| `exp_ret_1m` | float | no | Model-implied log return over the horizon, decimal (not percent) |
| `ret_1m_p10`, `ret_1m_p90` | float | no | 10th and 90th percentile of the same simulated band, decimal |
| `hist_ret_1m_label` | float | yes | Mean realised forward 1-month log return for this label, over windows that had elapsed by `as_of_date`. Null until one has |
| `hist_n_label` | int | no | How many elapsed windows that mean is over; 0 when the estimate is null |
| `headline_estimator` | string | yes | Which of the two estimates MARK-4 chose. **Unset (`null`) until MARK-4 publishes a report** |
| `forecast_validated` | bool | no | Whether the headline estimate passed the §4 C1 hold-out test. **`false` until MARK-4 publishes a report** — unvalidated, not rejected |
| `horizon_days` | int | no | 21 sessions |
| `close` | float | yes | Reference-series value on `as_of_date`, in that series' own units. Null for `UST10Y`, whose input is a derived daily return rather than a price |
| `model_version` | string | no | As in `latest.json`; also the row's version in the history |
| `fit_date` | date | no | Date of the monthly refit whose parameters produced this row |
| `published_at` | timestamp (UTC) | no | When this row entered the published files. It never changes once the row is out, so a rerun publishes the history's stamp, not the rerun's clock |

`headline_estimator` and `forecast_validated` are the two fields MARK-4 owns. Until it reports, the signal publishes them as null and false and says so in `notes`. It does not pick an estimator on MARK-4's behalf, and it does not claim the estimate failed: no test has been run. MARK-6 must grey the estimate out while `forecast_validated` is false, which is the §3 behaviour for a failed C1 anyway.

## History semantics

**Published history is never edited in place.** A row that is already out keeps its values and its `published_at`; a run appends the sessions it has not published yet and touches nothing else. This is what makes the history usable for research: a row read today is the row that was readable then.

A row is identified by `(as_of_date, market, model_version)`. Consequences:

- **A normal day appends.** The run recomputes the whole history, finds every already-published row identical, and adds the new session. Rerunning the same session (`--as-of` repeated, or a retry after a partial failure) changes nothing. `history.csv` is re-sorted on `(as_of_date, market, model_version)`, so a rerun is byte-for-byte identical.
- **A new `model_version` appends beside the old rows.** Changing code or a frozen threshold changes `Config.model_version`, so the recompute is a new set of rows and the old ones stay. A consumer that wants the current view filters on `latest.json`'s `model_version`. In steady state that is one row per `(as_of_date, market)`.
- **A changed value under an unchanged version withholds that market.** If a run would produce different values for a row already published under the same `model_version`, the inputs changed underneath a fixed model — a vendor revision, or a code change that forgot to bump `regime.MODEL_RELEASE`. That market is withheld, named in `withheld` with the first offending date, its published rows are left exactly as they were, the other markets still publish, and the run exits non-zero:
  > `2020-03-02 US_EQ was already published under model version mr-v0.1.0+… and the recompute disagrees with it. … bump MODEL_RELEASE in regime.py … or publish into a fresh --out-dir. This market was withheld.`

  That is the §2 corrections rule in code: a recompute gets its own version, and history is not rewritten to make a revision disappear.

**What `published_at` does and does not mean.** It is the moment the row entered these files. A first backfill — the whole history from 2000 — stamps every row with the backfill's own timestamp, because nobody could have read those rows earlier. It is not a claim that the row was published on its `as_of_date`. A genuinely row-level vintage of *inputs* would need historical publication dates and past vendor revisions, which the store does not have (see the README's reproducibility note); this contract does not claim one.

## Cadence

Nothing here is deadline-driven. The project owner's ruling on 2026-12-12: the job runs locally, does not have to hit §3's "publishes by 19:00 New York time" exactly, and must pick up whatever it missed.

**Eligibility, not a deadline.** A session becomes publishable only after its **19:00 New York** cutoff (`calendars.PUBLICATION_CUTOFF`), the same rule ingestion uses, because the inputs for date *t* are not final before it. That is a correctness rule: a run at 02:00 publishes the previous session, and a run the next morning publishes that day's. `--as-of` selects an earlier completed session; a later one is still refused, because publishing an unfinished session would be a look-ahead.

**Schedule.** `.github/workflows/daily.yml` runs the signal on every NYSE trading evening at **00:30 UTC, Tuesday to Saturday** (`30 0 * * 2-6`), which is 19:30 New York in winter and 20:30 in summer — after the cutoff, never before it. `workflow_dispatch` starts a run by hand; there is no `pull_request` trigger, because the job publishes rather than tests. A concurrency group makes a second run of the job wait instead of overlapping, and the publisher's own writer lock covers a manual run that reaches the same output directory. The **Daily regime signal** autopilot (`3a576770-7250-4f6e-a39c-35f610bd7c4b`) is paused; the workflow replaces it.

The job runs `market-regime-ingest update` and then `market-regime-signal`, and stops there: **Stage A publishes no dashboard** (MARK-25), so `output/dashboard.html` and the Pages site are unchanged. A run whose last completed session is already published exits cleanly and appends no row — that is what a holiday, or a weekend `workflow_dispatch`, looks like; a gap left by a failed run is still picked up, because the gate asks the published history rather than the weekday. A first run with no cache backfills the store before the update, because `update` refuses an empty one.

**Where the files land.** The job reads `data/raw/v04` and writes `output/` in the runner's workspace, and carries nothing between runs except the Actions cache described below. `DATA_DIR`, `OUT_DIR` and `LOG` still point `scripts/daily-signal.sh` elsewhere for a local run; the job does not set `LOG`, because the Actions run log is its record.

### The cache and the log of a public job

The repository is public, so the Actions log and the cache are public with it. Two rules keep the sealed verification block (2021-01-04 to 2026-12-11) out of both, and `market-regime-daily` implements them.

**The cache holds the raw store and the live rows only.** The store is public market data: the prices of the sealed years are the inputs a label is rebuilt from, and caching them is not caching an outcome. The published files are not. A run has to rebuild the labels of the earlier years in order to label the newest session, so `market-regime-daily prune` deletes every history row dated on or before 2026-12-11 — from `history.csv`/`history.parquet` and from the sleeve pair — and removes `latest.json`, `latest_sleeves.json`, `dashboard.html`, the fit cache (`.models/`), and any `*.log`. `market-regime-daily scan` then reads every signal file the workspace still holds and fails the job if a row, or a pointer's own date, falls inside the block; the cache is saved only after that scan passes. A live row keeps its `published_at`: the next run recomputes it, finds it already out, and does not re-date or move it.

**The log names no sealed date.** The job sets `MARKET_REGIME_SEALED_LOG=1`, which wraps stdout and stderr: every date inside the block prints as `[sealed]`, including a date a vendor or a library quotes back in an error. A record published for a sealed session is counted, not printed — its label, confidence and band are the outcomes the block is sealed for. A failure still names the market and the failing step; only the date is withheld.

Deleting the fit cache is the price of that rule: nothing fitted on the sealed years may persist. The measured nightly below assumed a warm fit cache, so a scheduled run pays the ~25-minute cold fit of the backfill every evening; the job's 120-minute timeout allows it. Caching the fits would need the project owner's ruling, because a fitted model carries the sealed years' distribution.

### Where the live trial's record is

MARK-5's D1–D4 live trial is the sequence of scheduled runs, and its record is the job's run history on GitHub: **Actions → Daily signal**. Each run is one row there with the session it published or the reason it published none, and its log carries the summary line (markets published, markets withheld, rows appended), the withheld reasons, and the failing step when one failed. A holiday, or a run with nothing new, is a green run that appends no row. `latest.json` is not the record: it is deleted before the cache is saved, because it points at one session and can carry that record's values while the seal is open.

## What a run costs

A nightly run used to refit every month of every market and re-simulate every band, which took over an hour and finished nothing. Two caches fix that, and both are keyed so they cannot serve a stale answer:

- **Fitted months** (`output/.models/<model_version>/<market>.npz`). A monthly model is reused only when its fit date matches *and* the hash of its training prefix is identical, so a cached model is exactly the model a fresh fit would produce. A revised input changes the hash, misses the cache and refits the months it touches. The directory is scoped by `model_version`, so a code or threshold change starts a fresh cache instead of mixing versions.
- **Published bands.** A band is ten thousand simulated paths and it is fixed when the row is published: the history is immutable, so re-simulating it can only reproduce it. A row that is already out keeps its band; only rows being published for the first time are simulated.

Everything else is still recomputed in full on every run — the forward filter, the labels, both expectations, and the comparison of every row against what is published. That is what keeps a revised input visible. It is not free — it is the ~6 s per market that remains in the nightlies below — but it does not grow with the length of the run's gap. Both caches live in the output directory; the scheduled job keeps the published bands, because they are part of the rows, and deletes the fit cache before saving, so a scheduled run fits cold (see above).

Measured on a store rebuilt from the public sources on the runner — six markets, 2000-01-03 to 2026-12-11, gold continued on the futures feed from its 2020-12-31 seam because the maintainer's spot export lives only in the maintainer's checkout — with one writer on the output directory and no other job on the machine (`mr-v0.1.0+287177b33b97`):

| Run | Wall time |
|---|---|
| Cold publication, 6 markets, the whole history to 2026-11-27: 32 616 rows | 24 m 31 s |
| Nightly through `scripts/daily-signal.sh` after a two-week gap: 10 sessions × 6 markets, 60 rows | 118 s |
| Nightly through `scripts/daily-signal.sh`, nothing new | 101 s |
| The publisher inside those two nightlies: the 10-session catch-up / nothing new | 64 s / 52 s |
| The ingest step inside those two nightlies (labelled, library and sleeve feeds) | ~50 s |

An earlier measurement of the same shape, taken while another agent's backtest shared the machine, gave 28 m 41 s for a six-market backfill and 14 m 25 s for two markets: contention moves the wall time far less than the number of markets does.

The fixed work is per market, not per row, so six markets at the nightly cadence are about a minute of publisher time; the rest of the 101-118 s is the ingest step re-reading the whole window from every source. The backfill is dominated by the ~263 refits per market; it is one-off, it is the only part of this that takes tens of minutes, and it publishes each market as that market finishes, so an interrupted run keeps what it completed.

`market-regime-signal --workers N` controls how many markets are fitted in parallel (the default is one process per market). The backfill is a one-off: run it once in a terminal, not from the schedule. **An interrupted backfill loses almost nothing** — each market's finished months are cached as they complete and each finished market is published as it completes — so a retry is shorter than the first attempt and running it again is always safe.

## Missed runs

**Missed runs cost an append and nothing else.** Both steps re-read the whole window, so the run after a gap publishes every session that was skipped: ingestion re-reads the store's full history, and the publisher recomputes every label and appends the rows that are not published yet, each dated to its own session and stamped with the time it became public. The run reports the pick-up in `latest.json`'s `notes`:

> `US_EQ: catch-up published 5 sessions, 2026-12-08 to 2026-12-12`

There is no queue to drain and no state to repair: the store and the published history *are* the state, so a missed run, a crashed run or a run skipped because the machine was asleep all resolve on the next one. The scheduled job's failure mode is a run that is skipped or fails, which is exactly the case this handles.

**A market that disagrees with its published history is withheld alone.** If a recomputed row differs from the row already published for the same `(as_of_date, market, model_version)` — a vendor revision, or a code change that forgot to bump `MODEL_RELEASE` — that market's rows are not touched, it is listed in `latest.json`'s `withheld` with the first offending date, and the other markets publish. The run exits non-zero. Recovery is a deliberate act: bump `regime.MODEL_RELEASE` so the recompute is a new version, or publish into a fresh `--out-dir`.

**The wrapper.** `scripts/daily-signal.sh` runs the update step and then the publisher, and exits non-zero if either failed without stopping the publisher — a market withheld for bad data must not stop the healthy markets from publishing. The publisher then re-checks coverage against the store, so a feed that is stale or holed still withholds its market rather than publishing the cached print: the staleness allowance is `regime.STALE_SESSIONS`, which MARK-3 fixed and reviewed. `DATA_DIR`, `OUT_DIR` and `LOG` point it elsewhere; the same script works from a terminal or a local cron if the daemon is ever down. The scheduled workflow runs those two commands itself rather than the wrapper, because Stage A renders no page; it keeps the wrapper's rule by still attempting the publisher after a failed ingest and failing the run at the end.

## What this contract does not cover

- **Forecast quality.** No §4 C test has been run on either estimator (MARK-4).
- **Crypto.** v1 labels six markets; BTC and ETH are out of scope for ingestion and labelling (§1), so nothing crypto is published.
- **The dashboard.** MARK-6 consumes these files and renders `dashboard.html` beside them ([Dashboard](../dashboard.md)); the output directory has no retention or rotation policy beyond "grow", and a full history at six markets is tens of thousands of rows per model version.
- **Input vintage.** See `published_at` above.
- **A failed ingest still publishes, within the staleness allowance.** `scripts/daily-signal.sh` publishes after a failed ingest, and the coverage check accepts a tail up to `regime.STALE_SESSIONS` (3) sessions behind, so a market whose feed failed can publish a print a session or two old instead of being withheld. Whether an ingest failure should hard-withhold every market is a policy call for the owner, not a bug: the current behaviour is the staleness rule MARK-3 reviewed, and the alternative trades a stale print for a missing one.
- **The sleeve files.** Spec §3's `latest_sleeves.json`, `sleeve_history.csv` and `sleeve_history.parquet` are published by the same run, under the same lock, and are specified in [`sleeve-signal-output.md`](sleeve-signal-output.md). This contract covers the market files only; the sleeve files do not read them beyond the published `US_EQ` label history, and a sleeve failure does not withhold a market.
