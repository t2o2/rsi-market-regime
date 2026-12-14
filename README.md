# market-regime

Daily, point-in-time regime labels — `BULL`, `BEAR` or `TURBULENT` — and
regime-conditional 1-month return expectations for six markets: US equities,
10-year Treasuries, the US dollar, gold, oil and commodities. Free data only.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](pyproject.toml)
![tests](https://img.shields.io/badge/tests-pytest-brightgreen.svg)

## Why

A regime label is only useful if it could have been published at the time.
Every label here is walk-forward: the model is refit monthly on an expanding
window, and each day's label uses only the data available at that close. The
acceptance tests were pre-registered in
[spec §4](docs/specs/v1-scope-and-regime-taxonomy.md#4-success-criteria-v1-acceptance-tests-scored-by-mark-4) so they
cannot be moved to fit the result. Outcomes from the sealed verification window
2021-01-04 to 2026-12-11 are deliberately kept out of this repository.

## Quick start

[uv](https://docs.astral.sh/uv/) installs the pinned Python (`.python-version`)
and the locked dependencies (`uv.lock`).

```sh
uv sync
uv run pytest -q
```

A backfill needs a daily `XAUUSD` export; the maintainer's copy is not in the
repository. Put yours at `data/FX_IDC_XAUUSD, 1D.csv` (or pass `--gold-export`);
[Ingestion](docs/ingestion.md) describes the file, the schema the reader accepts,
and how the history continues on the free `GC=F` futures feed past the export's
last session. Everything else comes from FRED and Yahoo.

```sh
uv run market-regime-ingest backfill --data-dir data/raw/v03
uv run market-regime-classify --data-dir data/raw/v03 --out-dir reports/labels
```

Both commands accept `--as-of 2020-12-31` to rehearse against the unsealed
history instead of the latest session, and `--start` to shorten the backfill;
the classifier needs five years of warm-up before its first label. A
full-history classify run refits the model every month and took about 45 minutes
for six markets on an 8-core runner, so `--markets US_EQ` is useful for a first
look. The ingestion job exits non-zero on a gap, a stale feed or a failed
cross-check, and withholds only the affected market.

The universe is six labelled inputs plus the cash rate, with no crypto. Every
input is read over one shared window that starts on January 1, 2000, the latest
first date among them, and `--start` may not precede it. Ingestion targets the
most recent NYSE session whose 19:00 New York cutoff has passed, and `--as-of`
may name an earlier completed session. Use a separate `--data-dir` for a
different `--start` window, or to keep a store from an earlier universe
separate: an update adds and revises rows but never deletes them.

**Research runs stop at the research cutoff.** `--as-of` defaults to the earlier
of the last completed NYSE session and 2020-12-31, so an ordinary run cannot
label or summarise the sealed verification block (2021-01-04 to 2026-12-11;
scope spec §4, evaluation-loop spec §2.1 and §2.5). A later `--as-of` is
refused, with both dates named, unless `--include-sealed` is passed; that flag is
for the daily production job and the verifier. The run then writes records for
the sealed sessions, but every statistic it prints stops at 2020-12-31: the
label summary and the latest-record line are computed from records at or before
the cutoff, and the per-market coverage notes and the written row count are left
out, because each would count sealed sessions. A withheld market still says why,
because a data hole is a fact about the run that production needs to see, and it
carries no label or return. Both boundaries live in `market_regime.segments`, so
a loader that must cut off the same dates imports them rather than repeating the
literals.

## Example output

Labels through 2020-12-31 from the stored history, model
`mr-v0.1.0+287177b33b97`, 191 monthly refits per market:

| Market | First label | BULL | BEAR | TURBULENT | Median regime |
| --- | --- | --- | --- | --- | --- |
| `US_EQ` | 2005-02-02 | 1910 | 1048 | 1049 | 26d |
| `UST10Y` | 2005-02-02 | 1477 | 1671 | 835 | 27d |
| `USD` | 2005-02-02 | 1511 | 1651 | 843 | 20d |
| `GOLD` | 2005-02-02 | 1237 | 1510 | 1187 | 24d |
| `OIL` | 2005-02-08 | 1906 | 1279 | 734 | 21d |
| `COMMOD` | 2005-02-02 | 1085 | 1791 | 1131 | 21d |

`labels.csv` also carries each day's confidence, filtered state probabilities,
the model-implied 1-month return with its band, and the historical by-regime
estimate with its sample count. The full stability statistics, including the
pre-registered miss, are in [Classification](docs/classification.md#behaviour-on-the-stored-history).

## How it works

- **Data.** Six labelled inputs plus the cash rate, drawn from FRED and Yahoo,
  each stored point-in-time with its source and retrieval timestamp. A primary
  feed is cross-checked against an independent series; a divergence beyond
  tolerance fails loudly. A separate raw feed library is stored the same way but
  gets no label in v1, and the 15 US equity sleeves plus the SPY benchmark are
  stored for the sleeve forecasts. See [Ingestion](docs/ingestion.md).
- **Classifier.** A separate 3-state Gaussian HMM per market on the daily vector
  `[r_t, ln RV21_t]`, refit monthly on an expanding window. Each day's state is
  the filtered probability from data up to that close — smoothed probabilities
  are never used, because they look ahead.
- **Labels.** Per refit, the highest-volatility state is `TURBULENT`; the other
  two are separated by mean return into `BULL` and `BEAR`. Entering `TURBULENT`
  is fast; every other switch needs three closes. See
  [Classification](docs/classification.md).
- **Expectations.** For each market and date, a model-implied 1-month return with
  a fixed-seed band, and the realised mean of past 1-month windows carrying the
  same published label. A label without a matured window publishes a blank, not
  a borrowed number.
- **Point-in-time discipline.** A missing or stale input withholds that market and
  exits non-zero; nothing is defaulted or forward-filled.

## Backtest and evaluation harness

`market-regime-harness run` scores the classifier's published history against the v1 scope spec's §4 acceptance tests and renders the MARK-4 report. `report` re-renders the markdown from a stored scorecard, and `validate` checks a scorecard against the shipped schema. `reserve` and `verify` are the one-time sealed check: they are described below and in the eval-loop spec's §8 runbook.

### Provision a pre-cutoff snapshot first

The research harness refuses any store holding an observation after the policy cutoff (`2020-12-31`), because the sealed verification block from `2021-01-04` is scored only by the verifier (eval-loop spec §2.5, scope spec v0.6 §4). A date filter is not isolation: the runner would still have read the sealed rows. Provisioning is one of the two explicit operator paths that touch those rows, and it only drops them.

```sh
uv run market-regime-harness provision --source data/raw/v04 --out data/raw/v04-pre2021
uv run market-regime-harness run --data-dir data/raw/v04-pre2021 --out-dir reports/mark-4 --workers 10
```

`provision` writes `provenance.json` next to the filtered store, recording the source file hash, the cutoff and how many rows were dropped. It never overwrites an existing snapshot.

### The one-time sealed check

The other operator path is the sealed check of eval-loop spec §2.5 and §3. It runs once, on the owner's machine, from a fresh clone: `reserve` freezes the block (dates, policy digest, model artifact commit and config, benchmark and gate) in a record; `verify --reservation <id>` then scores the block on that frozen model against the no-regime forecast. It refuses a missing reservation, a reservation whose hashes no longer match the code, a block that already has a completion marker, and a second reservation for the same block. Only this command scores sealed rows.

The full result goes to `--report-dir`, which must lie outside every git working tree. Standard output and error carry only the report path, the marker path and the block's two dates. `verification/<block_id>.json` is the completion marker: block id, dates, reservation id, policy and artifact hashes, completion timestamp and the report's sha256. It holds no score and no pass/fail, and it is the only file from this run that is committed. The exact commands are the eval-loop spec's §8 runbook.

### What one run produces

| File | Contents |
| --- | --- |
| `reports/mark-4/scorecard.json` | The trial scorecard of eval-loop §5 plus every §4 A-D criterion, validated against `src/market_regime/harness/schema/scorecard.schema.json` before it is written; when sleeve prices are present it also carries the C5-C7 block |
| `reports/mark-4/report.md` | The human-readable report, rendered from the JSON only |
| `reports/mark-4/daily.csv` | The immutable daily artifact: per (date, market) label, probabilities, headline estimate, spread, target, and all four CRPS values |
| `reports/mark-4/labels.csv` | The label artifact the scorecard's `labels_hash` covers |

Every gating criterion carries one of four statuses, so the report never leaves a cell blank: `PASS`, `FAIL`, `OUT_OF_WINDOW` (the episode lies inside the sealed block) or `UNAVAILABLE` (the market is not ingested, a live trial has not run, or the sample is too thin). A measured failure stays a failure; thresholds live in `Policy` and are never tuned against the window being scored.

### Method decisions that matter

- **Target.** Scope spec v0.6 §4 fixes `y_t` as the log return from the origin's next close through the close 22 NYSE sessions after it, so a scored window is `horizon + 1` sessions long and each segment purges its last 22 sessions. That is the next-close execution convention: the record published after `t` is actionable at the `t+1` close, and the return it claims is measured from there. `Policy.target_lag` is the one place the lag lives.
- **Band and spread.** The only published band is the HMM simulation's 10-90 percentile, so `s_t = (p90 - p10) / 2.5631` even when the headline estimate is `hist_ret_1m_label`.
- **Benchmark.** The no-regime forecast is `N(mu_0(t), sigma_0(t))` from the forward windows that had fully elapsed by `t`, with a floor of 20 windows so an almost empty benchmark cannot manufacture a tiny spread and a fake RFS.
- **Month-end samples.** The scope spec's 1-month tests use non-overlapping month-end origins: after the month-end filter, an origin that would start before the previous origin's exit is dropped (a short February is the case that bites). Every segment is also purged at both cuts, so an outcome is never scored on both sides of a boundary.
- **Headline estimator.** Chosen per market by RFS on the training segment (first label through `2014-12-31`) and then frozen, which is what eval-loop §2.1/§3 and scope v0.6 Q9 settled. The test segment is `2015-01-02` through the cutoff and is scored once, so the judgment window never sees a selection it influenced. The alternative choice on test data is reported as a diagnostic only.
- **C4.** The signal is the headline expected return minus the 3-month T-bill rate over the same horizon. It is executed at the next close, so the position set from the record at `t` earns the return from `t+2`, and 5 bp is charged per switch (20 bp for `BTC`). A missing estimate or a missing T-bill rate makes the strategy unavailable rather than filled.
- **C3** compares the mean *realised volatility inside each target window* (the annualised RMS of its daily returns, the classifier's own RV definition) for `TURBULENT` versus `BULL`, gated on the test segment with the full window reported alongside. Using the standard deviation of the monthly returns across origins instead would mix changes in the mean into a volatility test.
- **C1** gates on the spec's aggregate rule only — above zero for `US_EQ` and at least four of the six markets. A market below zero fails its own `forecast_validated` line but does not fail section C.
- **B5** is a second real label replay with a disjoint seed set, not a re-score of the first.
- **D2** re-runs the classifier with the store truncated at 50 seeded dates and requires every record to reproduce field for field. **D3** is the truncation job's independent full relabel of every market: its artifact hash must equal the primary run's, so every market gets a second full recompute for no extra cost. **D4** removes five sessions of one market's series in memory and requires that market to be withheld with a reason while the others still score.
- **Seeds and hashes.** Seeds are fixed in the policy; the band seed is per (market, date); the bootstrap seed is per policy. The payload hash excludes wall-clock fields, so two runs over the same snapshot and policy are byte-identical and the artifacts say which policy, harness and lockfile produced them.

### Sleeve forecasts (C5-C7)

The same run scores the 15 US equity sleeves and the SPY benchmark that MARK-12 ingests. The estimator is the scope spec §3 historical mean within each published `US_EQ` regime; C5-C7 judge it on the 2015-01-01 to 2020-12-31 judgment window. The result is an explicit `sleeves` block in `scorecard.json` and a section in the rendered report, carrying the calendar, the coverage denominator, both estimators' R², every origin's rank IC, both C7 portfolios and the lineage (`policy_hash`, `manifest_id`, `labels_hash`, `input_snapshot_id`, `scorecard_id`). A snapshot with no sleeve prices scores the market criteria as before and records `sleeves.status = NOT_SCORED` with the reason; `--no-sleeves` does the same on purpose.

The two return conventions are different, and that is deliberate:

- **Market-level `hist_ret_1m_label`** (unchanged here) averages **log** returns from the close on `s` through the close on `s+21`. Its maturity rule and convention are part of the open MARK-7 reconciliation (scope spec §6 Q9).
- **Sleeve estimator** averages **simple USD total returns** `A[s+22] / A[s+1] - 1` on the adjusted close, entry at the next close, with excess measured against SPY on the identical endpoints. A target is countable only when `s+1+21 <= t`, so a window that crosses the score boundary is purged rather than filled from the next year. This matches the next-close execution convention of the market-level target and MARK-5's publication.

The method and thresholds were frozen on data available before 2015-01-01 and are literals in `SleevePolicy`, so a change is a reviewable diff rather than a run-time choice. A cell publishes only with at least 30 matured windows **and** at least 5 disjoint ones; the floors gate independently and a cell below either stays blank. C5 scores both estimators on the identical set of origins (the intersection of their numeric estimates and the matured pairs), C6 uses average ranks for ties and treats a constant cross-section as undefined, and C7 trades at the next close, charges 10 bp per dollar bought or sold and liquidates at the last target's exit. A held sleeve that cannot be marked with a valid close withholds the strategy score and names the feed and date instead of filling a price.

### What the harness does not do

- **Not a credentialed verifier.** The one-time check of eval-loop §2.5 and §3 ships as `reserve` + `verify`, but it runs on the owner's machine with the owner's access. It isolates the result by refusing a report directory inside any git working tree, by keeping the verdict out of stdout, and by committing only a marker that holds no result. It is not account separation, and there is no signed release or unattended promotion yet: a verified baseline changes no registry pointer, and wiring that is a follow-up issue.
- **Not the trial ledger.** PBO and the deflated hurdle (§2.3-§2.4) are reported as `NOT_ESTIMABLE` with a comparable-trial count of zero: this scorecard is one epoch-0 trial, not eight. The hurdle value for the recorded trial count is printed so the decision is reproducible.
- **No vintage replay.** The store keeps one latest version per (series, date), so a revised series is replayed with its revisions rather than as originally published. `data.cash_rates` uses the rate published on or before the decision day; nothing is forward-filled.
- **No live trial.** D1 (freshness by 19:00 New York over 20 trading days) is reported as unavailable: it needs a scheduled daily job, not a research replay.

Runtime is dominated by the classifier. One market's walk-forward replay is 191 monthly refits and takes a few minutes on an idle core; a full scorecard is fourteen of them (six markets × primary and robustness, plus the determinism market's second primary run) and one replay per D2 pair. The measured run on `data/raw/v04-pre2021` with eight workers took **92 minutes** under a mixed machine load, and the 54 truncation replays were most of it. Scale `--workers` to the cores you have: each worker holds only its own market's series, and a replay is single-threaded.

## Daily signal output

`market_regime.signal` publishes the classifier's output as files: `latest.json`
for the current session, and `history.csv` / `history.parquet` for the whole
published record. The contract — every field's type and unit, what a rerun may
change — is in
[regime signal output](docs/specs/regime-signal-output.md).

The same run publishes the sleeve cells of spec §3: `latest_sleeves.json` (an
array of cells for the session), `sleeve_history.csv` and
`sleeve_history.parquet`, one row per sleeve and conditioning regime. Their
contract — the explicit statuses, the paired sample both bands rest on, and the
append-only rules — is in
[sleeve signal output](docs/specs/sleeve-signal-output.md).

```sh
uv run market-regime-signal --data-dir data/raw/v04 --out-dir output
uv run market-regime-signal --data-dir data/raw/v04 --out-dir output \
    --scorecard reports/mark-4/scorecard.json   # the C5 verdicts (the default path)
uv run market-regime-signal --data-dir data/raw/v04 --out-dir output --no-sleeves
```

`scripts/daily-signal.sh` is what the schedule runs: it ingests, then publishes,
and still attempts the publisher when ingestion failed, so a broken feed cannot
stop the healthy markets. The **Daily regime signal** autopilot runs it every day
at 20:30 New York; a missed day or week is picked up by the next run, which
appends the sessions it has not published.

Three rules decide what a run writes. Published history is never edited in place,
so rerunning a session is a byte-for-byte no-op. A recompute that would change a
published row is refused and named, because it means the inputs moved underneath
a fixed model. A market with a hole, a stale tail or a bad value is withheld on
its own, with its reason in `latest.json`, and the others publish.

The sleeve history follows the same rule with one difference, and it is
deliberate: a revised sleeve input is reported as *drift* on the rows already
out rather than refusing them, because the sleeve key carries no version to bump
and a vendor correction must not be able to turn the nightly red forever. A new
MARK-4 scorecard changes the verdict on new rows only. A missing or stale close
for one sleeve, or for SPY, marks the dependent cells `INPUT_UNAVAILABLE`, still
publishes the healthy ones, and exits non-zero.

A run takes the output directory's lock before it reads the published history, so
two runs cannot erase each other: the second waits, then merges on top of the
first. The wait is bounded at ten minutes, after which the run exits non-zero
without writing anything.

A run costs what is new: the monthly fits are cached in
`output/.models/<model_version>/` and a published row keeps the band it was
published with. Measured on this runner, six markets, one writer: the one-off
backfill took **24½ minutes** in the publisher for 32 616 rows, a nightly that
caught up ten sessions took **118 seconds**, and a nightly with nothing new took
**101 seconds** — of which the publisher is 52, the rest being the ingest step.

## Dashboard

`market_regime.dashboard` renders the published files as one static page: today's
label, confidence and expected 1-month return per market, each market's price
history shaded by its published label, the sleeves ranked by expected excess
return, the sleeve-by-regime matrix, and MARK-4's latest scorecard.

```sh
uv run market-regime-dashboard --out-dir output   # writes output/dashboard.html
```

It reads only what was published, so it cannot show a row that the history does
not hold; it refuses a `latest.json` that disagrees with its history row and a
sleeve file that is not one release with the `US_EQ` row beside it. The page is
self-contained — inline CSS and SVG, no JavaScript, no network — and the daily
wrapper renders it after publishing. See [Dashboard](docs/dashboard.md).

### Publishing the dashboard to the site

Once the one-time verification marker is on `main`, the Mac's daily run
publishes the rendered page with one command after `scripts/daily-signal.sh`:

```sh
uv run market-regime-publish-site --out-dir output
```

It checks for the marker `verification/block-20210104-20261211.json` on
`origin/main` and refuses to publish without it, naming the missing file. Only
`output/dashboard.html` is on its allow-list; the store, the gold export, the
other output files and anything under `verification/` are refused. The command
commits that one file to the long-lived `site-data` branch with the public
identity `t2o2 <12048557+t2o2@users.noreply.github.com>` and pushes to the
configured `origin` remote (the Mac's SSH remote; no GitHub token is stored
there). `.github/workflows/pages.yml` then builds the site from `main`'s docs
plus `site-data`'s dashboard page, on a push to either branch or by hand; the
site build also checks the marker. The site shows labels and prices and never
verification results. `site-data` is long-lived and is never deleted by the
Reviewer's branch cleanup.

## Project status and roadmap

v1 is under active development. The data layer, the raw feed library, the
classifier, the backtest and evaluation harness, the daily signal output (market
and sleeve files) and the dashboard over all of it are implemented. The goal and
the order of the milestones are in [`GOAL.md`](GOAL.md); the detailed acceptance
tests are in
[spec §4](docs/specs/v1-scope-and-regime-taxonomy.md#4-success-criteria-v1-acceptance-tests-scored-by-mark-4).

## Research site

The README and the docs under `docs/` are published at
<https://t2o2.github.io/rsi-market-regime/>, with the live dashboard at
<https://t2o2.github.io/rsi-market-regime/dashboard.html>. The page list is the
explicit `nav` in `mkdocs.yml`, so a page appears only when someone adds it
there; the site rebuilds from `main` (and from `site-data` after a daily
publication) on every push (`.github/workflows/pages.yml`). The landing page,
the goal page and the reports page render the root `README.md`, `GOAL.md` and
`reports/README.md` at build time, so those files stay the only source. The
live dashboard page is generated from `site-data` only while the verification
marker is on `main`.

```sh
uv run --frozen mkdocs build --strict   # build the site into site/
```

## Docs

- [v1 scope and regime taxonomy](docs/specs/v1-scope-and-regime-taxonomy.md) —
  universe, regime definitions, output contract and acceptance tests.
- [Regime signal output](docs/specs/regime-signal-output.md) — the published
  files, field types and units, and what a rerun may change.
- [Sleeve signal output](docs/specs/sleeve-signal-output.md) — the sleeve cells,
  their statuses and the append-only sleeve history.
- [Dashboard](docs/dashboard.md) — the static page over the published files:
  what it shows, what it refuses and what it does not do yet.
- [Raw feed catalogue](docs/specs/raw-feed-catalogue.md) — every free feed the
  project draws on, with sources and caveats.
- [Self-improvement metrics and evaluation loop](docs/specs/self-improvement-metrics-and-evaluation-loop.md) —
  scoring, release gates and the sealed verification window.
- [Ingestion](docs/ingestion.md) — backfill, sources, validation, the gold export
  and storage.
- [Classification](docs/classification.md) — the HMM, walk-forward rules, return
  expectations and behaviour on the stored history.

## Contributing

Changes go through reviewed branches and pull requests; [`AGENTS.md`](AGENTS.md)
holds the agent workflow and the engineering rules. Write tests first, keep every
label and feature point-in-time correct, and fail loudly on bad or stale data.
The default test run uses recorded fixtures and needs no network.

## Disclaimer

This is research software, not investment advice. It comes with no warranty and
must not be used to manage real money without independent validation.

## License

[MIT](LICENSE) © 2026 t2o2.
