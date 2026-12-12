# market-regime

Daily market-regime inputs for US equities, US Treasury bonds, the US dollar, gold, oil and commodities. The taxonomy and output contract are in `docs/specs/`, which is the source of truth.

Agents work in Multica worktrees on `agent/<agent>/<issue>` branches. The Reviewer agent tests each handed-off branch and fast-forwards `main` to it. The full working rules are in `AGENTS.md`.

## Setup

Use [uv](https://docs.astral.sh/uv/) on macOS or Linux. It installs the Python pinned in `.python-version` and the locked dependencies from `uv.lock`.

```sh
uv sync
uv run pytest -q
```

## Backfill and update

```sh
uv run market-regime-ingest backfill --data-dir data/raw/v03
uv run market-regime-ingest update --data-dir data/raw/v03
MARKET_REGIME_LIVE=1 uv run pytest -q -k live_ingestion
```

The universe is six labelled inputs plus the cash rate; Bitcoin is not ingested. Every input is read over one shared window, and that window starts on the latest first date among them: January 1, 2000, which every input can now cover. The job derives the default `--start` from the universe, and it rejects a `--start` before that date instead of returning a shorter window for some inputs. The job targets the most recent NYSE session whose 19:00 New York cutoff has passed. Use `--as-of YYYY-MM-DD` to target an earlier completed session. Use a separate `--data-dir` for a different `--start` window, or to keep a store from an earlier universe separate; an update adds and revises rows but never deletes them.

For an equity or market holiday, the job uses NYSE or SIFMA dates according to the series. The Treasury yield and cash feeds are read through the calendar day before the run. Brent uses a conservative three-NYSE-session publication allowance. The broad-dollar reference follows the Federal Reserve's weekly H.10 release. [Federal Reserve H.10 release](https://www.federalreserve.gov/releases/h10/default.htm)

Retired series values stay in the storage vocabulary, so `observations.csv` files written by earlier universes, including the Bitcoin, VIX and `BAA10Y` rows, still load and remain queryable. The job neither fetches nor deletes them.

## Sources and validation

| Input | Primary | Cross-check |
| --- | --- | --- |
| US equities | Yahoo `^GSPC` close | FRED `SP500`, 0.15% level tolerance in its rolling 10-year window |
| US rates | FRED `DGS10` in percent and derived `UST10Y_RETURN` | IEF adjusted close, 2.5 percentage points on five common sessions |
| US dollar | Yahoo `DX-Y.NYB` | FRED `DTWEXBGS`, 4 percentage points over five common sessions |
| Gold | The downloaded daily `XAUUSD` export (below), continued on Yahoo `GC=F` past its last session | GLD adjusted close at 8 points and `GC=F` at 12 points, both over five common sessions |
| Oil | FRED Brent `DCOILBRENTEU` | FRED WTI and Yahoo `CL=F`, 45% of Brent's level. A negative WTI reading requires both WTI feeds to agree within $2. |
| Commodities | Yahoo `^SPGSCI` | GSG adjusted close, 9 percentage points over five common sessions |
| Cash | FRED `DTB3` in percent | |

These tolerances are ingestion thresholds for different instruments, fixing times and trading calendars. Reference comparisons start when the specified data is available. The job omits explicitly missing prints on sparse feeds and reports their counts. A missing required session, stale feed, malformed payload or failed required cross-check exits nonzero. The job still commits healthy markets. The two recurring NYSE-open holidays missing in Yahoo's 2016 dollar and gold files are documented as date-specific exceptions.

`UST10Y_RETURN` is a daily simple return in decimal units. It uses the previous yield for carry, modified duration and convexity, with semiannual coupons on a 10-year par bond. The first yield observation has no associated return.

### Gold input: the downloaded export

Gold does not come from a live feed. The user downloads a daily `XAUUSD` export by hand from a charting platform and saves it as `data/FX_IDC_XAUUSD, 1D.csv`; `--gold-export` points somewhere else. The job only reads the file, and it never scrapes or automates the platform, whose terms licence its data for display only.

The export arrives with the platform's own conventions, so the reader is strict about them. Each bar is stamped with the open of its session, which for spot gold is 18:00 New York on the previous calendar day, so a bar belongs to the session that follows its stamp; a stamp at any other New York hour is rejected rather than reinterpreted. Indicator columns the platform adds beside the prices are ignored. The reader rejects a schema change, out-of-order or duplicate sessions, an inconsistent high/low/open/close, a non-positive close and four or more consecutive weekdays without a bar, and it reports the gap count for the sessions gold simply did not print.

The export stops at the moment of the download. Past its last session the job continues the series on the free `GC=F` futures feed, rebasing that leg onto the exported level at the seam: the seam keeps the spot close and each later price carries the futures return from it. The seam close is therefore the last real spot print, no basis jump enters the return series, and a window that ends at or before the seam never reads the futures leg at all. Rows carry their own provenance: `tradingview-export:FX_IDC:XAUUSD` for exported spot and `yahoo:rebased@<seam>` for the continuation. Re-download the export to move the seam forward; the daily job alone cannot extend the spot history.

## Storage and reproducibility

The job stores primary inputs, cross-check inputs and derived values in `observations.csv` under the chosen data directory. Every version records its series, observation date, value, source and UTC retrieval timestamp. Backfill and update revalidate the requested history and append changed observations. Yahoo's adjusted ETF feeds have a five-parts-per-million threshold for rounding noise across downloads. Earlier versions remain queryable. A writer lock and atomic replace protect concurrent runs.

Use `CsvStore(Path("data/raw/v02")).snapshot(observed_through, known_at=timestamp)` to select versions captured by a given time. A historical download records when the job retrieved the values. Historical publication dates and past vendor revisions need a vintage dataset.

## Regime classification

`market_regime.classify` turns the stored history into one regime label per market and date, with a confidence, the filtered state probabilities and a 1-month return expectation with its band. It implements §2-§3 of `docs/specs/v1-scope-and-regime-taxonomy.md`.

```sh
market-regime-classify --data-dir data/raw/v04 --out-dir reports/labels
market-regime-classify --data-dir data/raw/v04 --markets US_EQ --as-of 2020-03-02 --no-write
```

It writes `labels.csv` with one row per (date, market) in the spec's field order. `close` is the reference series value on that row's `as_of_date`, which is spec §3's `close` field; `UST10Y` has none, because its input is a derived daily return rather than a price. Beyond the format, the module is a library: `market_regime.regime.label_market` takes an observation vector and returns records.

### Method

**Observation vector.** Each market is summarised daily by `x_t = [r_t, ln RV21_t]`. `r_t` is the daily log return. `RV21_t` is the annualised realised volatility of the trailing window, `sqrt(annualisation * mean(r^2))` — realised volatility is defined without de-meaning, so drift inside the window does not shrink it. `annualisation` is 252 for the six daily calendars and 365 for a seven-day calendar, and `window` is 21 sessions (30 for `BTC`). The first observation needs a full window of returns, so nothing is back-filled.

**Model.** A separate 3-state Gaussian HMM per market, fitted to `x_t` with full-covariance emissions. Fitting is EM from ten fixed seeds; the run with the highest likelihood wins, so a refit on the same data gives the same model. EM stops when every seed's relative log-likelihood gain falls below `1e-5`, or after 100 iterations, whichever comes first — the cap bounds the slow likelihood creep of a near-degenerate state and keeps refits deterministic. Emissions are fitted in standardised units for conditioning and converted back; EM for a Gaussian HMM is equivariant under an invertible affine map, so that changes the arithmetic, not the fitted model.

**Why EM is hand-written rather than `hmmlearn`.** It is not for want of the package: `hmmlearn` installs here and was measured, and ten fixed-seed fits at the widest walk-forward window take 0.87s against 1.44s for this implementation — about 1.7× faster. It is not used because `hmmlearn`'s `predict_proba` returns the smoothed posterior, which the spec forbids, so the filtered forward pass would still be hand-written; the fitted parameters and the filter would then come from two different implementations of the same model, and a silent disagreement between them is exactly the class of bug this file cannot afford. Batching all ten starts into one pass is also what keeps the gap small: a library API pays the recursion once per start. Measured cost of a refit on this machine: 0.94s, 1.44s and 2.58s at 1,500, 3,500 and 6,756 observations, so a full-history run of 263 refits per market takes about 20 minutes for all six in parallel.

**Walk-forward.** The model is refitted on the first session of every month on an expanding window that ends at that session. The first fit needs 5 years of history (3 for `BTC`), which is what sets each market's "Evaluation from" date. Within a month the parameters are fixed, and each day's state is the *filtered* probability `p_t(s)` from data up to `t`. Smoothed probabilities are never computed: the classifier does not expose them, because using them would look ahead.

**State naming.** Per refit, the state with the highest mean `ln RV21` is `TURBULENT`; of the other two, the higher mean `r` is `BULL`. The rule reads only fitted parameters, so it holds across refits without carrying state identities forward.

**Persistence rule.** Entering `TURBULENT` happens on the first close where `p_t(TURBULENT) >= 0.6`. Every other switch, including leaving `TURBULENT`, needs the new state at `>= 0.6` on 3 consecutive closes. A switch into `TURBULENT` is only ever made by that fast rule, so a sub-threshold `TURBULENT` does not accumulate a streak. On the first labelled date the label is the argmax state. Confidence is `p_t(published label)`, and a record sets `ambiguous` when that is below 0.5.

**Return expectation.** Two walk-forward estimates, both from data up to `t`:

- `exp_ret_1m` is model-implied, `sum_{k=1..h} (p_t . A^k) . mu_r`, with `h` = 21 sessions (30 for `BTC`). Because the sum runs from `A^1`, day one already carries one transition. `ret_1m_p10` / `ret_1m_p90` are the 10th and 90th percentiles of 10,000 simulated paths from the same fitted model. The path seed is derived from the market and the date, so a published band never moves.
- `hist_ret_1m_label` is the mean realised forward 1-month return over past dates carrying the same published label, counting only windows that had fully elapsed by `t`; `hist_n_label` is that count. A label with no elapsed window yet gets an empty estimate and a count of 0 rather than a borrowed number.

**Missing or stale data.** A market whose store has a hole, a stale tail or an unparseable value is withheld and reported on stderr, the other markets still publish, and the command exits non-zero. Nothing is defaulted or forward-filled. Sparse feeds are the exception the spec carves out: Brent has no UK-holiday print, so a sparse market may skip sessions, but a gap longer than 10 expected sessions or a tail more than 3 sessions behind fails it. The session rules live in one table in `markets.py`, shared with the ingestion job, so the two cannot drift.

**Determinism and versioning.** Thresholds are a frozen `Config`. Its digest is appended to `model_version` (`mr-v0.1.0+<digest>`), and each record carries the `fit_date` of the refit that produced it. Reproducing a run needs the same code, config digest and data snapshot.

### What it does not do

- **`BTC` is not labelled.** The spec's universe is seven markets; MARK-2 retired the Bitcoin series and ingests six. The `BTC` spec is defined in `regime.py` (30-session window, 365 annualisation, 30-session horizon, 3-year warm-up) and the code path is exercised by tests, but there is no data to label until ingestion returns. The command says so on every run.
- **`headline_estimator` and `forecast_validated` are not set.** Both come from the latest MARK-4 report, so MARK-5 fills them in; guessing them here would be a silent default.
- **No threshold is tuned.** The numbers below are behaviour on the ingested history, not a fitted choice.

### Behaviour on the stored history

Statistics below cover sessions through **2020-12-31 only**. The verification block from 2021-01-04 to 2026-12-11 is sealed (`docs/specs/self-improvement-metrics-and-evaluation-loop.md` §2.5), so its outcomes stay out of this file; a run still labels those sessions, and MARK-4 scores them in the verification store.

Run on `data/raw/v04` through 2020-12-31, model `mr-v0.1.0+287177b33b97`, 191 monthly refits per market:

| Market | First label | Records | BULL | BEAR | TURBULENT | Changes/yr (worst year) | Median regime | Regimes < 5d |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `US_EQ` | 2005-02-02 | 4007 | 1910 | 1048 | 1049 | 6.0 (2010: 10) | 26d | 2.1% |
| `UST10Y` | 2005-02-02 | 3983 | 1477 | 1671 | 835 | 5.8 (2012: 9) | 27d | 5.3% |
| `USD` | 2005-02-02 | 4005 | 1511 | 1651 | 843 | 7.4 (2016: 15) | 20d | 9.3% |
| `GOLD` | 2005-02-02 | 3934 | 1237 | 1510 | 1187 | 6.1 (2015: 12) | 24d | 4.1% |
| `OIL` | 2005-02-08 | 3919 | 1906 | 1279 | 734 | 5.3 (2020: 12) | 21d | 5.8% |
| `COMMOD` | 2005-02-02 | 4007 | 1085 | 1791 | 1131 | 7.5 (2011: 15) | 21d | 8.3% |

All six sit inside the spec's §4 B1-B4 stability targets (≤ 12 changes/year average, ≤ 24 in any year, median regime ≥ 15 sessions, ≤ 10% of regimes shorter than 5 sessions). Change rates and regime lengths are counted within the window, so its final regime is truncated by the window end.

Spot-checking the pre-2021 §4 A tests on the published labels, which MARK-4 will score properly: `US_EQ` is 100% `TURBULENT` through the GFC window and 100% through COVID, reaching `TURBULENT` on 2020-02-25 before that window opens; 100% `BULL` in 2017; `OIL` is 92.5% and 100% `BEAR`/`TURBULENT` in its two collapse windows. **`US_EQ` 2013 is the one miss: 66% `BULL` against the 80% target.** The two calm states are separated mainly by mean return, so a sharp pullback inside a quiet year flips the label; 2013 had four of them. Thresholds are fixed in advance, so this is reported for MARK-4 to score rather than tuned away here.

The taxonomy separates as intended: on the 2020-12-01 US equities refit, `BULL` is +13.3%/yr at 8.7% volatility, `BEAR` +6.2%/yr at 14.7%, `TURBULENT` -7.5%/yr at 26.9%.

## Backtest and evaluation harness

`market-regime-harness run` scores the classifier's published history against the v1 scope spec's §4 acceptance tests and renders the MARK-4 report. It is the only command the report needs; `report` re-renders the markdown from a stored scorecard, and `validate` checks a scorecard against the shipped schema.

### Provision a pre-cutoff snapshot first

The research harness refuses any store holding an observation after the policy cutoff (`2020-12-31`), because the sealed verification block from `2021-01-04` is scored only by the verifier (eval-loop spec §2.5, scope spec v0.6 §4). A date filter is not isolation: the runner would still have read the sealed rows. Provisioning is a separate, explicit operator step, and it is the only code that touches those rows — to drop them.

```sh
uv run market-regime-harness provision --source data/raw/v04 --out data/raw/v04-pre2021
uv run market-regime-harness run --data-dir data/raw/v04-pre2021 --out-dir reports/mark-4 --workers 10
```

`provision` writes `provenance.json` next to the filtered store, recording the source file hash, the cutoff and how many rows were dropped. It never overwrites an existing snapshot.

### What one run produces

| File | Contents |
| --- | --- |
| `reports/mark-4/scorecard.json` | The trial scorecard of eval-loop §5 plus every §4 A-D criterion, validated against `src/market_regime/harness/schema/scorecard.schema.json` before it is written |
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

### What the harness does not do

- **Not the verifier.** The sealed block, the block reservation, the signed release and unattended promotion (eval-loop §2.5, §3) need a separately credentialed verifier and a deployment target. The seal here is enforced by refusing post-cutoff stores, which is a single-machine guard, not account separation. Wiring the verifier is a follow-up issue.
- **Not the trial ledger.** PBO and the deflated hurdle (§2.3-§2.4) are reported as `NOT_ESTIMABLE` with a comparable-trial count of zero: this scorecard is one epoch-0 trial, not eight. The hurdle value for the recorded trial count is printed so the decision is reproducible.
- **No vintage replay.** The store keeps one latest version per (series, date), so a revised series is replayed with its revisions rather than as originally published. `data.cash_rates` uses the rate published on or before the decision day; nothing is forward-filled.
- **No live trial.** D1 (freshness by 19:00 New York over 20 trading days) is reported as unavailable: it needs a scheduled daily job, not a research replay.

Runtime is dominated by the classifier. One market's walk-forward replay is 191 monthly refits and takes a few minutes on an idle core; a full scorecard is fourteen of them (six markets × primary and robustness, plus the determinism market's second primary run) and one replay per D2 pair. The measured run on `data/raw/v04-pre2021` with eight workers took **92 minutes** under a mixed machine load, and the 54 truncation replays were most of it. Scale `--workers` to the cores you have: each worker holds only its own market's series, and a replay is single-threaded.
