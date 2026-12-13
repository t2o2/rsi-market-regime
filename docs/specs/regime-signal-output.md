# Regime signal — published output contract

> Implements the **market** half of spec §3 "Output form (MARK-5)" of [`v1-scope-and-regime-taxonomy.md`](v1-scope-and-regime-taxonomy.md). The taxonomy, labels and estimator definitions live there; this file fixes the files, the field types and what a rerun may change. Spec 0.5 (MARK-11) added the sleeve files to §3 as well; they are not produced yet, for the reasons at the end of this file.

**Status:** implemented · **Owner:** Chuan Bai · **Project:** Market Regime v1 · **Version:** 1 (2026-12-12)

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

The output directory is gitignored (`/output/`). This deployment writes it to `/Users/chuanbai/code/market-regime/output` on Chuan's checkout, with the run log beside it as `output/daily-signal.log`. `history.csv` is the authoritative copy: it is read back on every run to enforce the append-only rules below, and `history.parquet` is regenerated from the merged rows each time. If the two ever disagree because of a tool that rewrote one of them, the next run restores the parquet from the CSV.

Files are written through a temporary file in the same directory and an atomic `os.replace`, in the order `history.csv`, `history.parquet`, `latest.json`. A reader therefore never sees a `latest.json` whose rows are not yet in the history. A crash mid-run can leave the pair of history files from different runs, which is why `latest.json` goes last and why a rerun is always safe.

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
| `notes` | array of strings | Standing caveats: the unvalidated forecast, the missing `BTC`, sparse-feed print counts, and each withheld reason |

A run in which every market is withheld still writes `latest.json`, with `records: []` and the reasons in `withheld`, and exits non-zero. An explicit empty signal is more honest than a file that looks current but is not; a dashboard must read `as_of_date` and `withheld` rather than assume the file is good.

## The record

Spec §3's fields, in this order, in both history files and in `latest.json`:

| Field | Type | Null? | Meaning |
|---|---|---|---|
| `as_of_date` | date | no | Trading date the record describes |
| `market` | string | no | `US_EQ`, `UST10Y`, `USD`, `GOLD`, `OIL`, `COMMOD` (see `BTC` below) |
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
| `horizon_days` | int | no | 21 sessions, or 30 for `BTC` |
| `close` | float | yes | Reference-series value on `as_of_date`, in that series' own units. Null for `UST10Y`, whose input is a derived daily return rather than a price |
| `model_version` | string | no | As in `latest.json`; also the row's version in the history |
| `fit_date` | date | no | Date of the monthly refit whose parameters produced this row |
| `published_at` | timestamp (UTC) | no | When this row entered the published files. It never changes once the row is out, so a rerun publishes the history's stamp, not the rerun's clock |

`headline_estimator` and `forecast_validated` are the two fields MARK-4 owns. Until it reports, the signal publishes them as null and false and says so in `notes`. It does not pick an estimator on MARK-4's behalf, and it does not claim the estimate failed: no test has been run. MARK-6 must grey the estimate out while `forecast_validated` is false, which is the §3 behaviour for a failed C1 anyway.

### `BTC`

Spec §1 lists seven markets; MARK-2 retired Bitcoin's series and no feed fetches it, so six markets publish and `notes` says why on every run. `BTC` is otherwise fully defined in `regime.py` (30-session window, 365-day annualisation, 30-session horizon, 3-year warm-up) and covered by tests. Restoring it is ingestion work, not a change to this contract.

## History semantics

**Published history is never edited in place.** A row that is already out keeps its values and its `published_at`; a run appends the sessions it has not published yet and touches nothing else. This is what makes the history usable for research: a row read today is the row that was readable then.

A row is identified by `(as_of_date, market, model_version)`. Consequences:

- **A normal day appends.** The run recomputes the whole history, finds every already-published row identical, and adds the new session. Rerunning the same session (`--as-of` repeated, or a retry after a partial failure) changes nothing. `history.csv` is re-sorted on `(as_of_date, market, model_version)`, so a rerun is byte-for-byte identical.
- **A new `model_version` appends beside the old rows.** Changing code or a frozen threshold changes `Config.model_version`, so the recompute is a new set of rows and the old ones stay. A consumer that wants the current view filters on `latest.json`'s `model_version`. In steady state that is one row per `(as_of_date, market)`.
- **A changed value under an unchanged version is a loud stop.** If a run would produce different values for a row already published under the same `model_version`, the inputs changed underneath a fixed model — a vendor revision, or a code change that forgot to bump `regime.MODEL_RELEASE`. The run writes nothing and exits non-zero, naming the first offending date:
  > `2020-03-02 US_EQ was already published under model version mr-v0.1.0+… and the recompute disagrees with it. … bump MODEL_RELEASE in regime.py … or publish into a fresh --out-dir. Nothing was written.`

  That is the §2 corrections rule in code: a recompute gets its own version, and history is not rewritten to make a revision disappear.

**What `published_at` does and does not mean.** It is the moment the row entered these files. A first backfill — the whole history from 2000 — stamps every row with the backfill's own timestamp, because nobody could have read those rows earlier. It is not a claim that the row was published on its `as_of_date`. A genuinely row-level vintage of *inputs* would need historical publication dates and past vendor revisions, which the store does not have (see the README's reproducibility note); this contract does not claim one.

## Cadence

Nothing here is deadline-driven. Chuan's ruling on 2026-12-12: the job runs locally, does not have to hit §3's "publishes by 19:00 New York time" exactly, and must pick up whatever it missed.

**Eligibility, not a deadline.** A session becomes publishable only after its **19:00 New York** cutoff (`calendars.PUBLICATION_CUTOFF`), the same rule ingestion uses, because the inputs for date *t* are not final before it. That is a correctness rule: a run at 02:00 publishes the previous session, and a run the next morning publishes that day's. `--as-of` selects an earlier completed session; a later one is still refused, because publishing an unfinished session would be a look-ahead.

**Schedule.** The **Daily regime signal** autopilot (`3a576770-7250-4f6e-a39c-35f610bd7c4b`, mode `run_only`) runs `scripts/daily-signal.sh` every day at **20:30 New York** (`30 20 * * *`, `America/New_York`). It starts an Engineer run with a fixed prompt, creates no issue, and leaves the result in the files and the log. Running every calendar day is deliberate: on a weekend or holiday the newest session is already published, so the run adds no rows, and a daily slot costs nothing while guaranteeing a run soon after any gap.

**Where the files land.** The run reads `/Users/chuanbai/code/market-regime/data/raw/v04`, writes `/Users/chuanbai/code/market-regime/output`, and appends `output/daily-signal.log`. That checkout is where the data actually is; `output/` is gitignored there, so writing it leaves Chuan's working tree clean.

## What a run costs

A nightly run used to refit every month of every market and re-simulate every band, which took over an hour and finished nothing. Two caches fix that, and both are keyed so they cannot serve a stale answer:

- **Fitted months** (`output/.models/<model_version>/<market>.npz`). A monthly model is reused only when its fit date matches *and* the hash of its training prefix is identical, so a cached model is exactly the model a fresh fit would produce. A revised input changes the hash, misses the cache and refits the months it touches. The directory is scoped by `model_version`, so a code or threshold change starts a fresh cache instead of mixing versions.
- **Published bands.** A band is ten thousand simulated paths and it is fixed when the row is published: the history is immutable, so re-simulating it can only reproduce it. A row that is already out keeps its band; only rows being published for the first time are simulated.

Everything else is still recomputed in full on every run — the forward filter, the labels, both expectations, and the comparison of every row against what is published. That is what keeps a revised input visible. It is not free — it is the ~6 s per market that remains in the nightlies below — but it does not grow with the length of the run's gap.

Measured on a store rebuilt from the public sources on the runner — six markets, 2000-01-03 to 2026-12-11, gold continued on the futures feed from its 2020-12-31 seam because the owner's spot export lives only in his checkout — with one writer on the output directory and no other job on the machine (`mr-v0.1.0+287177b33b97`):

| Run | Wall time |
|---|---|
| Cold publication, 6 markets, the whole history to 2026-11-27: 32 616 rows | 28 m 10 s |
| Nightly through `scripts/daily-signal.sh` after a two-week gap: 10 sessions × 6 markets, 60 rows | 73 s |
| Nightly through `scripts/daily-signal.sh`, nothing new | 52 s |
| The publisher inside those two nightlies: nothing new / the 10-session catch-up | 36 s / 56 s |

An earlier measurement of the same shape, taken while another agent's backtest shared the machine, gave 28 m 41 s for a six-market backfill and 14 m 25 s for two markets: contention moves the wall time far less than the number of markets does.

The fixed work is per market, not per row, so six markets at the nightly cadence are under a minute of publisher time; the rest of the 52-73 s is the ingest step re-reading the whole window from the sources. The backfill is dominated by the ~263 refits per market; it is one-off, it is the only part of this that takes tens of minutes, and it publishes each market as that market finishes, so an interrupted run keeps what it completed.

`market-regime-signal --workers N` controls how many markets are fitted in parallel (the default is one process per market). The backfill is a one-off: run it once in a terminal, not from the schedule. **An interrupted backfill loses almost nothing** — each market's finished months are cached as they complete and each finished market is published as it completes — so a retry is shorter than the first attempt and running it again is always safe.

## Missed runs

**Missed runs cost an append and nothing else.** Both steps re-read the whole window, so the run after a gap publishes every session that was skipped: ingestion re-reads the store's full history, and the publisher recomputes every label and appends the rows that are not published yet, each dated to its own session and stamped with the time it became public. The run reports the pick-up in `latest.json`'s `notes`:

> `US_EQ: catch-up published 5 sessions, 2026-12-08 to 2026-12-12`

There is no queue to drain and no state to repair: the store and the published history *are* the state, so a missed run, a crashed run or a run skipped because the machine was asleep all resolve on the next one. The autopilot's failure mode is a skipped run (runtime offline, admission refused), which is exactly the case this handles.

**A market that disagrees with its published history is withheld alone.** If a recomputed row differs from the row already published for the same `(as_of_date, market, model_version)` — a vendor revision, or a code change that forgot to bump `MODEL_RELEASE` — that market's rows are not touched, it is listed in `latest.json`'s `withheld` with the first offending date, and the other markets publish. The run exits non-zero. Recovery is a deliberate act: bump `regime.MODEL_RELEASE` so the recompute is a new version, or publish into a fresh `--out-dir`.

**The wrapper.** `scripts/daily-signal.sh` runs the update step and then the publisher, and exits non-zero if either failed without stopping the publisher — a market withheld for bad data must not stop the healthy markets from publishing. The publisher then re-checks coverage against the store, so a feed that is stale or holed still withholds its market rather than publishing the cached print: the staleness allowance is `regime.STALE_SESSIONS`, which MARK-3 fixed and reviewed. `DATA_DIR`, `OUT_DIR` and `LOG` point it elsewhere; the same script works from a terminal or a local cron if the daemon is ever down.

## What this contract does not cover

- **Forecast quality.** No §4 C test has been run on either estimator (MARK-4).
- **`BTC`.** No feed, so no records.
- **The dashboard.** MARK-6 consumes these files; the output directory has no retention or rotation policy beyond "grow", and a full history at six markets is tens of thousands of rows per model version.
- **Input vintage.** See `published_at` above.
- **No writer lock on the output directory.** The store takes `CsvStore.writer_lock`; `market-regime-signal` takes nothing. Two runs on one `--out-dir` race, and although every file is replaced atomically, the last writer decides what `history.csv` holds. Seen on 2026-12-12, when two of my own runs shared a directory. A lock file beside `latest.json` would close it; it is not added here.
- **A failed ingest still publishes, within the staleness allowance.** `scripts/daily-signal.sh` publishes after a failed ingest, and the coverage check accepts a tail up to `regime.STALE_SESSIONS` (3) sessions behind, so a market whose feed failed can publish a print a session or two old instead of being withheld. Whether an ingest failure should hard-withhold every market is a policy call for the owner, not a bug: the current behaviour is the staleness rule MARK-3 reviewed, and the alternative trades a stale print for a missing one.
- **The sleeve files.** Spec 0.5's §3 also specifies `latest_sleeves.json`, `sleeve_history.csv` and `sleeve_history.parquet`: eleven sector SPDRs plus `IWD`/`IWF`/`IWM`/`RSP`, each conditioned on the `US_EQ` label, with a 16-field cell schema. MARK-14 owns them. Nothing writes them yet, and the block is upstream of this file rather than inside it:

  - the sleeve ETFs and the SPY benchmark are not ingested (that is MARK-9's raw feed library, still `todo`, and MARK-2 ingests only the seven markets);
  - `forecast_validated`, `validation_status` and `scorecard_id` come from MARK-4's C5 scorecard, which does not exist, so every cell would publish `NOT_SCORED` and no numbers.

  So the sleeve publisher waits on both: until the ETFs are in the store there is nothing to estimate, and until MARK-4 scores C5 every cell would be `NOT_SCORED`. The market files above are unaffected by the addition and do not read sleeve data.
