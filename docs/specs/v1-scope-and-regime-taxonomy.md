# Market Regime v1 — Scope & Regime Taxonomy Spec

> Imported from Multica doc `91dccd05-74db-4983-bbb3-d31d99f9612e` (revision 5) on 2026-12-12. This file is now the source of truth.

**Status:** draft for review · **Owner:** project maintainer · **Project:** Market Regime v1 · **Version:** 0.6 (2026-12-12)

Each later issue builds on this spec: data (MARK-2), classifier (MARK-3), backtest (MARK-4), signal output (MARK-5) and dashboard (MARK-6).

**What changed in 0.6.** MARK-16 confirms grey display for unvalidated sleeve estimates, aligns market-level evaluation with the development, judgment and sealed verification segments, and sets the v1 universe at six labelled markets with no crypto ingestion.

**What changed in 0.5.** MARK-11 adds US equity sectors and style, size and equal-weight sleeves to v1. Their 1-month total-return estimates are conditioned on the published `US_EQ` regime. The seven labelled markets and three states carry forward.

**What changed in 0.4.** The owner removed Europe and Japan from v1. European and Japanese equities (Euro Stoxx 50, STOXX 600, DAX, CAC 40, FTSE 100, SMI, Nikkei 225, TOPIX) and their government curves (Bund, euro-area 10y, JGB) are dropped from the raw feed library. The ECB EUR-cross feed goes with them; the USD majors (EURUSD, USDJPY and others) stay as FX inputs from Yahoo. Open question 7 is answered: there are no European or Japanese labels, so v1 keeps seven markets.

**What changed in 0.3.** The owner asked for a wide range of feeds as raw material: European and Japanese stocks, fed funds, 10y–2y and others. There are three changes:

- A **raw feed library** of global equities, non-US rates, US macro indicators, volatility, FX pairs, extra commodities and ETH is ingested as inputs (§1.1, with the full list in the [Raw Feed Catalogue](mention://doc/49e8b598-220b-41b7-bf94-a2305968770b)). The seven labelled markets are unchanged.
- All data starts in 2000-01, as the owner set on MARK-2. "Evaluation from" moves to 2005-01 where it was earlier.
- Open question 7 is new.

**What changed from 0.1.** Version 0.2 applies the owner's answers to the eight open questions:

- the signal is for internal use
- it covers seven markets
- it uses three states
- the model is HMM-based
- each label comes with a **return expectation**
- delivery is end-of-day files
- the data budget is $0

Remaining placeholders are marked **ASSUMPTION** and collected in §6.

**Product premise.** For each of six markets, the signal publishes a daily regime label with a confidence and the expected return over the next month with an uncertainty band. It also shows how US equity sector and style sleeves are expected to perform relative to broad US equities under each `US_EQ` regime. The signal supports internal investment research.

## 1. Markets and assets

**v1 universe: six markets, each labelled separately.** Each market gets its own regime label and its own return expectation; there is no cross-asset composite in v1. All six reference series were checked against their free sources on 2026-12-12.


| Market               | ID       | Reference series (primary)                                           | Cross-check                                 | Data from                   | Evaluation from |
| -------------------- | -------- | -------------------------------------------------------------------- | ------------------------------------------- | --------------------------- | --------------- |
| US equities          | `US_EQ`  | S&amp;P 500 `^GSPC` close (Yahoo)                                    | FRED `SP500` (last 10y only)                | 2000-01                     | 2005-01         |
| US rates             | `UST10Y` | 10y Treasury **total return**, derived from FRED `DGS10` (see below) | IEF ETF (2002+)                             | 2000-01                     | 2005-01         |
| FX                   | `USD`    | US Dollar Index `DX-Y.NYB` (Yahoo)                                   | FRED `DTWEXBGS` broad USD (2006+)           | 2000-01                     | 2005-01         |
| Gold                 | `GOLD`   | Spot `XAUUSD` from a downloaded daily export, continued on `GC=F`    | GLD ETF (2004+), `GC=F`                     | 2000-01                     | 2005-01         |
| Oil                  | `OIL`    | Brent spot, FRED `DCOILBRENTEU`                                      | WTI `DCOILWTICO`, `CL=F`                    | 2000-01                     | 2005-01         |
| Commodities          | `COMMOD` | S&amp;P GSCI index `^SPGSCI` (Yahoo)                                 | GSG ETF                                     | 2000-01                     | 2005-01         |
| Cash (backtest only) | n/a      | 3-month T-bill, FRED `DTB3`                                          | n/a                                         | 1954                        | n/a             |


**Instrument choices that need explaining**

- **Oil uses Brent, not WTI.** WTI spot settled at −$36.98 on 2020-04-20, which breaks log returns. Brent never went negative.
- **Gold is a downloaded spot series, not a futures series.** The primary is a daily `XAUUSD` export the user downloads by hand from a charting platform (`FX_IDC:XAUUSD`, which the platform renders from ICE's Interactive Data feed); MARK-2 reads the CSV and never scrapes the platform. Spot has no contract rolls, so the roll splice is gone. The export ends where the download was taken, and MARK-2 continues the series on the free `GC=F` feed from that point, rebasing the futures leg onto the exported level at the seam so no artificial basis jump enters the return series. The licensed alternative, ICE's own LBMA Gold Price, starts in 2015 and costs USD 8,000–34,000 a year; it was rejected for cost, not for quality. GLD and `GC=F` serve as cross-checks.
- **Rates are scored as a bond return, not a yield level.** The daily return is approximated as `r_t ≈ y_{t−1}/252 − D_{t−1}·Δy_t + ½·C_{t−1}·Δy_t²`, where `D` and `C` are the modified duration and convexity of a 10y par bond at yield `y_{t−1}`. MARK-2 must validate this approximation against IEF.
- **No crypto in v1.** BTC and ETH were dropped (MARK-2, MARK-16).
- **FX means the broad dollar (DXY).** **ASSUMPTION:** FX is the broad dollar only, with no individual currency pairs.

**Frequency and calendars**

- Data is daily end-of-day.
- All six markets run on the NYSE trading calendar.
- FRED series lag by about a day. For date *t*, each market uses only observations published by the run time on *t*.
- A market whose source has no print on *t*, such as Brent on a UK holiday, carries no record for *t*. That date is not filled.

**Why these instruments:** each is the most liquid, longest-history benchmark for its market that is free. Together they cover the named stress episodes: 2008, 2020 and 2022.

### 1.1 Raw feed library (inputs, not labelled)

Besides the six labelled markets, the data layer ingests a wide library of free feeds as raw material. MARK-9 ingests the feeds listed in the [Raw Feed Catalogue](raw-feed-catalogue.md).


| Group            | Examples                                                                                                                           |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| Global equities  | MSCI World, ACWI, EM (EEM), Hang Seng, Shanghai, KOSPI, TAIEX, Sensex/Nifty, ASX 200, TSX, Ibovespa, IPC, Nasdaq 100, Russell 2000 |
| Rates and curves | US curve, fed funds, 10y–2y, 10y–3m, real yields, breakevens, Baa spread                                                           |
| Volatility       | VIX, VIX3M, MOVE, oil and gold vol                                                                                                 |
| FX               | USD major and EM pairs (Yahoo)                                                                                                     |
| Commodities      | Silver, platinum, copper, WTI, natural gas, wheat, corn, soybeans                                                                  |


**Rules:**

- Library feeds get no label. The ETFs designated as sleeves in §1.2 get the return estimates in §3.
- Each feed is stored point-in-time in its quote currency. For NYSE run date *t*, a feature uses the latest observation published before the run, so Asia-Pacific closes on *t* qualify.
- Each feed has a staleness limit. A feed past its limit fails loudly, and whatever depends on it is withheld for *t*. The labelled markets still publish.
- **Uses (ASSUMPTION):**
   - the dashboard's "global and macro backdrop" panel
   - a post-baseline challenger return estimator with features chosen and frozen on development data. It is eligible to ship only where it beats both registered estimators on test-window C1 and clears the evaluation loop's release gates
- Library feeds are **not** HMM inputs in v1, because extra dimensions destabilise the 3-state fits (test B5).
- **Gaps:** there is no free non-US volatility index (e.g. VHSI). Commodity futures carry the same roll jumps as gold, so they are used only as ratios, or with roll dates excluded, until MARK-2's splice is verified.

### 1.2 US equity sleeves

- **Sectors:** the eleven Select Sector SPDR ETFs. The original nine are `XLB`, `XLE`, `XLF`, `XLI`, `XLK`, `XLP`, `XLU`, `XLV` and `XLY` (first Yahoo prints in December 1998). `XLRE` starts in October 2015 and `XLC` in June 2018.
- **Style and size:** keep `IWD` (value) and `IWF` (growth) as a matched Russell 1000 pair, `IWM` (small cap) as the Russell 2000 ETF with distributions, and `RSP` (equal weight) to isolate a weighting choice within the S&P 500. `^RUT` stays a raw price-index feed for context.
- **Return benchmark:** SPY adjusted close represents the total-return leg of `US_EQ` for sleeve comparisons. Using the `^GSPC` price index for excess returns would credit sleeves for dividends missing from the benchmark. The `US_EQ` label still comes from the `^GSPC` classifier. SPY is a benchmark feed.
- **Eligibility:** start each ETF on the later of its own first verified print and 2000-01-01. Sleeve eligibility depends on actual point-in-time ETF and benchmark availability. Use the fund as it traded, including changes to its sector mandate. Before launch and until the observed regime cell has enough matured outcomes, the estimate stays blank (§3). Keep launch dates and any future delistings in the versioned universe manifest. The historical test describes this designated ETF family and has limited scope for claims about the full historical fund universe. Verified dates and source rules are in the [Raw Feed Catalogue, §A.1](raw-feed-catalogue.md#a1-us-equity-sleeves-and-return-benchmark).

**Out of scope for v1:**

- intraday data and alerts
- single stocks
- **labels** for non-US equities and individual FX pairs. They are ingested as library inputs (§1.1) but not labelled
- crypto of any kind (BTC, ETH), neither labelled nor ingested
- European and Japanese feeds of any kind: equities, government curves and volatility. Removed by the owner in v0.4 "for now"; they can be added back to the catalogue later. Global aggregates (MSCI World, ACWI) stay, although Europe and Japan are a large share of them
- a cross-asset composite regime
- position sizing and trade advice
- an HTTP API

## 2. Regime taxonomy

Each market has **three mutually exclusive, exhaustive states**:


| Label       | Definition (per market)                             | Equity-language reading | Example (US equities) |
| ----------- | --------------------------------------------------- | ----------------------- | --------------------- |
| `BULL`      | Normal-volatility state with the higher mean return | Risk-on                 | 2013, 2017            |
| `BEAR`      | Normal-volatility state with the lower mean return  | Risk-off                | Much of 2022          |
| `TURBULENT` | Highest-volatility state                            | Crisis                  | Late 2008, Mar 2020   |


**ASSUMPTION:** labels are named by price direction in *that* market, so `USD` = `BULL` means the dollar is strengthening, and `BULL`/`BEAR`/`TURBULENT` map onto "risk-on / risk-off / crisis" for equities only. In gold or the dollar, a `TURBULENT` state can carry positive returns. The return expectation (§3) says which way it points.

### Model (v1 is model-based)

A separate **3-state Gaussian hidden Markov model (HMM)** is fitted to each market.

- **Observations:** a daily vector `x_t = [r_t, ln RV21_t]`. Here `r_t` is the daily log return and `RV21_t` is the annualised realised volatility of the trailing 21 trading days. Emissions are Gaussian with full covariance.
- **Walk-forward fitting:**
   - The model is refit on an expanding window on the first trading day of each month.
   - Each refit uses only data up to that date.
   - The first fit needs at least 5 years of data, which sets the "Evaluation from" column in §1. Each input's history from its first observation in 2000 to the first fit serves as unscored warm-up. The first published label is 2005-02-02 for all six markets.
   - Each refit runs EM from 10 fixed-seed starts and keeps the one with the highest likelihood, so results are deterministic.
- **State naming:** a deterministic rule that holds across refits. The state with the highest mean `ln RV21` is `TURBULENT`. Of the other two, the state with the higher mean `r` is `BULL` and the other is `BEAR`.
- **Filtering:** each day the forward algorithm, with the current month's parameters, gives **filtered** probabilities `p_t(s)` from data up to *t*. Smoothed probabilities are never used, because they look ahead.

**Published label (persistence rule, to limit turnover):**

- Switching **into** `TURBULENT` happens on the first close where `p_t(TURBULENT) ≥ 0.6`, so stress is called fast.
- Any other switch needs the new state at `p_t ≥ 0.6` on **3 consecutive closes**, so recovery is called slowly.
- Otherwise the previous label persists.
- On the first labelled date, the label is the argmax state.

**Confidence** is `p_t(published label)`. When confidence is below 0.5, the record sets `ambiguous = true`. The label is still emitted; there is no "unknown" label. Days with a pending transition therefore get flagged automatically.

**Missing data:**

- A missing or stale input for a market fails that market loudly. Its record for *t* is withheld, and the run exits non-zero.
- The other markets still publish.
- Nothing is defaulted.

**Corrections:** a correction to past data triggers a full recompute under a new `model_version`. Published history is never edited in place.

**Benchmarks (not shipped):**

- **Return benchmark:** the expanding-window historical mean return, which the return tests in §4 compare against.
- **Sanity benchmark for US equities:** the v0.1 trend × VIX rules, collapsed to three states.

## 3. Users, use cases and output

**Audience:** internal only (portfolio managers and the investment team). That rules out external redistribution, so no S&amp;P, Cboe or vendor redistribution licence is needed.


| User                | Decision                                                                                                                       | What they need most                                                                  |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| Portfolio manager   | Tilt allocation across the six markets toward those with better regime-conditional expected returns; cut risk in `TURBULENT` | Per-market label, confidence, **expected 1-month return with a band**, history chart |
| Portfolio manager   | Compare US equity sleeves under the current `US_EQ` regime | Ranked 1-month expected excess returns, bands, sample counts and validation status |
| Systematic research | Regime and expected return as conditioning features                                                                            | Machine-readable, point-in-time, immutable history                                   |


### Return expectation

The one-month horizon `h` is 21 NYSE trading days. Each market and date publishes two estimates, both computed walk-forward from data up to *t*:

1. **Model-implied:** `exp_ret_1m = Σ_{k=1..h} (p_t · A^k) · μ_r`, where `A` is the fitted transition matrix and `μ_r` is the per-state mean daily log return. The band `ret_1m_p10` / `ret_1m_p90` comes from 10,000 fixed-seed simulated paths of the fitted HMM.
2. **Historical by regime:** `hist_ret_1m_label` is the mean realised forward 1-month return over all past dates that carried the same published label, counting only windows that had fully elapsed by *t*. The count of those windows is published as `hist_n_label`.

The two estimators can disagree. HMM state means tend to make `TURBULENT` look negative, while realised returns *after* crashes are often strongly positive (rebounds). MARK-4 picks the headline estimator per market by RFS on the development segment (first label through 2014-12-31) and freezes it. It then judges the estimator once on the 2015-01-01 to 2020-12-31 judgment window (§4 C1). The sealed window 2021-01-04 to 2026-12-11 is scored only by the verifier (evaluation loop spec §2.5).

Count both registered estimators as trials. Both use the same HMM band `s_t` (evaluation loop spec §1.1), so RFS compares their point estimates under a proper score.

A market whose headline estimate fails C1 still publishes. Its record sets `forecast_validated = false`, and the dashboard shows the estimate greyed out (**ASSUMPTION**).

### Sleeve return expectation

Condition each sleeve on the published `US_EQ` label on the origin date, including ambiguous dates. The v0.5 estimator is the historical mean within each of the three `US_EQ` states.

- **Target:** for an origin `s`, measure the 21 NYSE close-to-close intervals from the close on `s+1` through the close on `s+22`, where offsets count NYSE sessions. This makes the forecast horizon consistent with next-close execution and the MARK-8 target. For each sleeve and SPY use simple USD total returns, `A[s+22]/A[s+1] − 1`, where `A` is adjusted close. Excess is the sleeve return minus the SPY return on those identical endpoints, in decimal return units.
- **Maturity:** at the 19:00 ET run for `t`, use origins with an archived or point-in-time replayed label and valid paired ETF/SPY windows whose end close and underlying data were available by the run. The origin must be on or after the sleeve's eligibility date. Carry forward the label as published on that origin even if the HMM was later refit. Exclude windows with a missing expected price or unresolved corporate action on either path. Use real observations only.
- **Cell:** on the same paired sample, calculate the arithmetic mean and empirical p10/p90 separately for absolute and excess returns. Use linear interpolation at zero-indexed sorted position `(n−1)q`, for `q = 0.10, 0.90`. The sample size `n` counts all eligible daily origins, so windows can overlap. Also count disjoint windows by taking the earliest origin first, then the next whose entry is at or after the last selected exit. **ASSUMPTION** Publish numeric estimates at `n ≥ 30` and at least 5 disjoint windows within the cell. The disjoint floor limits how quickly a cluster of overlapping returns makes a cell publishable. The band describes historical outcomes.
- **Matrix:** produce one cell for each sleeve and each of `BULL`, `BEAR` and `TURBULENT` using data available by the same `t`. The current estimate is the cell for today's published `US_EQ` label.

**Second-market screen.** MARK-11 compared the baseline with a mean in the joint `US_EQ × OIL` cell for `XLE` and in `US_EQ × UST10Y` for `XLF` and `XLU`. The replay used the MARK-3 monthly HMMs and persistence rule from their 2000 warm-up, with Yahoo `^GSPC`, FRED Brent spot and Treasury returns derived from FRED `DGS10`. **ASSUMPTION** The latest available secondary label used a one-calendar-day Treasury lag and a three-NYSE-session Brent lag, counting from the first NYSE session on or after the Brent observation. Labels more than three NYSE sessions past effective availability were stale. Both predictions used the 30-window and 5-disjoint-window floors. The comparison used the §4 month-end calendar on 2008–2014, matching both predictions on dates with joint-cell support and completed targets by 2014-12-31.

**ASSUMPTION** The admission rule required at least 18 matched origins, coverage of at least half the baseline origins, a matched excess-return squared-error reduction of at least 2%, and lower error in at least three calendar years with three or more matched observations each.

| Sleeve and second market | Matched of baseline origins | Matched squared-error change vs `US_EQ` only | Years with lower error |
| --- | ---: | ---: | ---: |
| `XLE` with `OIL` | 57 of 62 | +3.22% | 2 |
| `XLF` with `UST10Y` | 56 of 62 | +0.41% | 2 |
| `XLU` with `UST10Y` | 56 of 62 | +0.85% | 1 |

All three comparisons increased error. Several joint cells contributed zero matched score dates. Keep `US_EQ` as the only conditioning market and use the historical estimator for v0.5. This diagnostic replay used bounded historical downloads and modelled release lags. Archived market and vendor vintages would be needed to certify availability.

### Output form (MARK-5)

**Files, not an API.** Each run writes:

- `latest.json`: one record per market
- `history.parquet` and `history.csv`: long format, one row per (date, market), point-in-time as published

**ASSUMPTION:** the files are written to an `output/` directory in the market-regime repo on the machine that runs the daily job (gitignored), until a shared location is chosen.


| Field                                      | Type                | Notes                                                    |
| ------------------------------------------ | ------------------- | -------------------------------------------------------- |
| `as_of_date`                               | date                | Trading date the record describes                        |
| `market`                                   | enum                | `US_EQ`, `UST10Y`, `USD`, `GOLD`, `OIL`, `COMMOD`        |
| `label`                                    | enum                | `BULL`, `BEAR` or `TURBULENT`                            |
| `confidence`, `ambiguous`                  | float \[0,1\], bool | §2                                                       |
| `p_bull`, `p_bear`, `p_turbulent`          | float               | Filtered state probabilities                             |
| `days_in_regime`, `previous_label`         | int, enum           | Since the last label change                              |
| `exp_ret_1m`, `ret_1m_p10`, `ret_1m_p90`   | float               | Model-implied log return and band                        |
| `hist_ret_1m_label`, `hist_n_label`        | float, int          | Historical-by-regime estimate and its sample size        |
| `headline_estimator`, `forecast_validated` | enum, bool          | Set from the latest MARK-4 report                        |
| `horizon_days`                             | int                 | 21                                                      |
| `close`                                    | float               | Reference series value used                              |
| `model_version`, `fit_date`                | string, date        | Code and threshold version, and the last refit date      |
| `published_at`                             | timestamp (UTC)     | When the record was written                              |


**Sleeve files.** Write `latest_sleeves.json` (an array of cells for one date) and `sleeve_history.parquet` / `sleeve_history.csv` next to the market files. The unique key in a release is `(as_of_date, sleeve, conditioning_regime)`. Sort by date, sleeve ticker and regime order `BULL`, `BEAR`, `TURBULENT`. Use JSON null / Parquet null / an empty CSV field for missing numbers. Each coherent release carries one row per planned cell, including unavailable cells. Publish sleeve files as a coherent same-date update with the `US_EQ` record.

| Field | Type | Meaning |
| --- | --- | --- |
| `as_of_date`, `published_at` | date, UTC timestamp | NYSE session and publication timestamp |
| `sleeve`, `sleeve_group` | enum, enum | §1.2 ticker and `SECTOR`, `STYLE`, `SIZE` or `EQUAL_WEIGHT` |
| `conditioning_market`, `conditioning_regime`, `current_regime` | enum, enum, enum | `US_EQ`, matrix column and today's published `US_EQ` label, respectively. Regimes use the §2 enum |
| `benchmark`, `horizon_days`, `estimator` | enum, int, enum | `SPY`, `21`, `HISTORICAL_BY_REGIME` |
| `exp_ret_1m`, `ret_1m_p10`, `ret_1m_p90` | nullable float | Absolute mean and empirical band |
| `exp_excess_1m`, `excess_1m_p10`, `excess_1m_p90` | nullable float | Excess mean and empirical band |
| `n`, `n_disjoint` | nullable int | Counts for the cell. Use zero before inception and null when the input failure prevents a reliable count |
| `estimate_status` | enum | `AVAILABLE`, `PRE_INCEPTION`, `INACTIVE`, `INSUFFICIENT_HISTORY` or `INPUT_UNAVAILABLE`. Only `AVAILABLE` has numeric estimates and bands. Use `INACTIVE` from the first session after a documented cessation of trading |
| `forecast_validated`, `validation_status`, `scorecard_id` | bool, enum, nullable string | Sleeve-wide result from C5 repeated across cells. Status is `PASS`, `FAIL`, `INSUFFICIENT_EVIDENCE` or `NOT_SCORED`. Use true only for `PASS` |
| `model_version`, `sleeve_method_version`, `input_snapshot_id` | strings | `US_EQ` classifier version, frozen sleeve policy version and input snapshot identifier |

Use only a matching MARK-4 scorecard already available at publication, including the classifier, benchmark, eligibility and sleeve policy versions. Use `NOT_SCORED` and null `scorecard_id` until one is available. Preserve previously published rows when that status later changes. For a missing same-date `US_EQ` label, withhold the day's sleeve view. For a missing or stale sleeve input, mark its cells `INPUT_UNAVAILABLE`. A SPY failure makes all sleeve estimates unavailable. Log the failed feed and exit non-zero while publishing healthy market and sleeve records when available. The dashboard checks dates before showing a latest view.

**Cadence and latency:** the job runs once per NYSE trading day. A session becomes publishable once its **19:00 New York** cutoff has passed, because its inputs are not final before it; the run then publishes as soon as it finishes. There is no hard publication deadline and no intraday alerting: the project owner's ruling on 2026-12-12 is that the job runs locally, need not hit 19:00 to the minute, and a missed run is picked up by the next one (see `regime-signal-output.md` § Cadence).

**Dashboard (MARK-6):**

- a six-row table of today's label, confidence and expected 1-month return with its band
- per-market price history shaded by label
- the latest scorecard from MARK-4
- today's `US_EQ` regime and the sleeve table sorted by descending expected excess return, then ticker for ties. Show expected absolute and excess returns, both bands, sample size and validation status. Grey out unvalidated estimates, place unavailable rows at the bottom with their reason and show the as-of date
- a sleeve-by-regime matrix with the three regime columns and today's column highlighted. Show each cell's expected excess, band and count, with an absolute-return view and explicit blanks for unavailable cells

## 4. Success criteria (v1 acceptance tests, scored by MARK-4)

**General rules for all tests:**

- Everything is point-in-time and walk-forward (§2), from each market's "Evaluation from" date.
- Segments: development = first label through 2014-12-31; judgment (hold-out) = 2015-01-01 through 2020-12-31; sealed verification = 2021-01-04 through 2026-12-11. A forecast origin is eligible only if its whole target lies inside the same segment.
- Research scores, reports and logs stop at 2020-12-31. 'Full window' means first label through 2020-12-31. The sealed window is scored only by the verifier (evaluation loop spec §2.5).
- The v1 C1–C4 verdict is the first scoring of the frozen baseline on the judgment window. Later improvement-loop champions reuse it as test (selection) data.
- Before any judgment scoring, freeze each market's headline estimator, thresholds, costs and scoring rules on development data. The target runs from the origin's next close through the close 22 NYSE sessions after the origin, so purge the last 22 sessions before each segment cut. Matured outcomes can feed subsequent expanding estimates under the frozen rules.
- 1-month return tests use non-overlapping month-end samples, so overlapping windows don't inflate significance.

### A. Episode alignment (gating)


| ID  | Market            | Window (inclusive)                                                     | Pass                                                             |
| --- | ----------------- | ---------------------------------------------------------------------- | ---------------------------------------------------------------- |
| A1  | `US_EQ`           | GFC, 2008-09-15 → 2009-03-09                                           | ≥ 70% of days `TURBULENT`                                        |
| A2  | `US_EQ`           | COVID, 2020-03-02 → 2020-04-09                                         | `TURBULENT` reached by 2020-03-02, and ≥ 80% of days `TURBULENT` |
| A3  | `US_EQ`, `UST10Y` | 2022 rate shock, 2022-02-01 → 2022-10-31                               | Each market ≥ 70% of days `BEAR` or `TURBULENT`. Scored only in sealed verification. |
| A4  | `US_EQ`           | Calm controls, calendar 2013 and calendar 2017                         | ≥ 80% `BULL` in each year                                        |
| A5  | `OIL`             | 2008 collapse, 2008-07-14 → 2008-12-31; COVID, 2020-03-06 → 2020-04-30 | ≥ 70% `BEAR` or `TURBULENT` in each window                       |


Reported but not gating: `GOLD` in 2008-10 and 2013-04, `USD` in 2008-H2, `COMMOD` in 2008-H2 and 2014–15, and, in sealed verification only, all markets during the 2025 tariff shock. The non-gating `USD` episode in 2022 is also restricted to sealed verification.

### B. Stability (each market, first label through 2020-12-31)


| ID  | Metric                                                       | Pass                        |
| --- | ------------------------------------------------------------ | --------------------------- |
| B1  | Average label changes per year                               | ≤ 12                        |
| B2  | Maximum label changes in any calendar year                   | ≤ 24                        |
| B3  | Median regime duration                                       | ≥ 15 trading days           |
| B4  | Regimes lasting fewer than 5 days, as a share of all regimes | ≤ 10%                       |
| B5  | Seed robustness: rerun with a different set of 10 seeds      | Same label on ≥ 95% of days |


### C. Return expectation quality (the core v1 test)


| ID  | Metric                                                                                                                                                                    | Pass                                                                                                                                                              |
| --- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| C1  | **Forecast skill.** Out-of-sample R² of the headline 1-month estimate against the expanding historical mean, `R²_OS = 1 − Σ(r − r̂)² / Σ(r − r̄)²`, on the 2015-01-01 to 2020-12-31 judgment window | &gt; 0 for `US_EQ` and for at least 4 of the 6 markets. Every market is reported and sets `forecast_validated` |
| C2  | **Calibration.** Share of realised 1-month returns inside `[ret_1m_p10, ret_1m_p90]`                                                                                      | 70–90% for each market                                                                                                                                            |
| C3  | **Volatility separation.** Realised forward 1-month volatility, `TURBULENT` vs `BULL`                                                                                     | ≥ 1.5× for each market                                                                                                                                            |
| C4  | **Economic usefulness.** Hold `US_EQ` when its headline expected excess return over T-bills is &gt; 0, otherwise T-bills. Trades on the *t+1* close, 5 bp per switch      | Sharpe ≥ buy-and-hold − 0.05, **and** max drawdown cut by ≥ 20%, in the full window (first label through 2020-12-31) and the judgment window (2015–2020). Reported for the other markets |


Return predictability at a 1-month horizon is weak in most markets, so C1 is the test most likely to fail. A failure there is a finding, not a reason to tune until it passes. C3 is expected to pass easily.

#### C5–C7. Sleeve forecast skill and tilt

**Split and schedule.** Select and freeze the sleeve method, input manifest, thresholds, costs and scoring rules using data available before 2015-01-01. The sleeve judgment window is 2015-01-01 through 2020-12-31. Both forecast origin and the entire target must be inside the scoring segment. Under the fixed method, matured outcomes can update later expanding estimates, but judgment results cannot change the rules. §2.5 of the [evaluation loop spec](self-improvement-metrics-and-evaluation-loop.md#25-sealed-verification) controls the independent sealed verification window (2021-01-04 through 2026-12-11). Research loaders, reports and logs cut off at 2020-12-31. Market-level C1–C4 use the same segments (§4 general rules).

Set the common origin calendar before filtering for sleeve availability. Take the earliest true NYSE month-end in the segment with a complete 21-session target from the next close. Then accept the earliest subsequent month-end whose next close is at or after the previous accepted target's exit. Repeat to the end of the segment. A shared exit and entry price is allowed. Report the calendar, including skipped dates and reasons for exclusions. The coverage denominator counts scheduled origins at which the ETF was eligible to trade and `US_EQ` had begun publishing, before filtering for cell support and missing data.

The following thresholds are **ASSUMPTION** and are fixed for the judgment run. The pre-2015 screen had 63 scheduled origins and each of the 13 then-launched sleeves had estimates and targets on 62. Use coverage floors to distinguish weak evidence from weak forecast performance. The judgment calendar and XLC's first print allow at most 21 XLC origins, so C5 will record insufficient evidence for XLC in this window.

| ID | Metric | Pass |
| --- | --- | --- |
| C5 | Per-sleeve `R²_OS = 1 − SSE_conditional / SSE_expanding` for excess returns. The baseline pools all matured paired windows from labelled origins across the three regimes. Use the same return target, date eligibility and scored origins for both estimates | Excess `R²_OS ≥ 0.01` with at least 24 paired scores and 50% coverage of eligible origins for that sleeve. Calculate absolute-return `R²_OS` on the same dates as a diagnostic |
| C6 | On each origin with at least 6 eligible sleeves, compute Spearman rank IC on predicted vs realised excess returns, using average ranks for ties. Eligible sleeves have both a numeric current-regime estimate and a realised target. Report counts and IC by origin and equal-weight the defined ICs | Mean IC ≥ 0.05 with at least 24 defined origins. A constant vector has undefined IC |
| C7 | Annualised net return and peak-to-trough drawdown of a long-only top/bottom tilt vs equal weight, using the execution rules below | At least 24 executed rebalances with an active tilt, annualised net return ≥ equal weight + 0.50 percentage points, and max drawdown magnitude ≤ equal weight + 2 percentage points |

**C5 status.** A finite excess score clearing the threshold and coverage floors sets `PASS` and `forecast_validated = true` for that sleeve. A finite score below threshold with sufficient coverage sets `FAIL`. Low coverage or a zero baseline denominator sets `INSUFFICIENT_EVIDENCE`. Report coverage, the score and both SSEs, and empirical band coverage for absolute and excess as diagnostics. C6 and C7 apply to the universe and are reported separately from the sleeve flag. Report insufficient evidence when a cross-sectional or economic gate lacks the required sample.

**C7 execution.** At each scheduled origin form the investable set from sleeves with an available point estimate and eligible inputs at that run. Use that same set in both portfolios and retain sleeves regardless of eventual C5 status. Start each sleeve at weight `1/m` for `m` eligible sleeves. If `m ≥ 6` and at least two distinct excess forecasts exist, sort descending by excess with ticker as the tie-breaker. Add `1/(2m)` to each of the top two and subtract it from each of the bottom two. Otherwise hold equal weight in both portfolios, or cash in both if the set is empty. Cash earns zero in this comparison. Trade at the next NYSE close, then let weights drift through the next scheduled trade. Liquidate both portfolios at the last scheduled target's exit. Charge each portfolio 10 bp per dollar bought or sold, including entry and liquidation, using drifted pre-trade holdings and post-cost target weights with self-financing trades. Mark daily wealth with simple ETF total returns and compute drawdown from the running peak including starting wealth. Annualise compounded net growth by elapsed NYSE sessions at 252 sessions per year. If an already selected sleeve cannot be traded or marked with valid data, surface a data error and withhold the affected strategy score. Realised target availability may not be used to reconstruct past weights.

**Interpretation.** Predictability at a 1-month horizon is weak and many sleeves may fail. Treat a negative or inconclusive result as a finding and retain it in the scorecard. Keep the specification frozen on the judgment window. Correlated ETFs, overlapping economic exposure and sector reconstitutions limit generalisation. Report comparisons within sector and style groups as diagnostics where coverage permits. [Campbell and Thompson, out-of-sample return forecasting](https://www.nber.org/papers/w11468).

### D. Operations


| ID  | Metric                                                                                                      | Pass                                                                                                            |
| --- | ----------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| D1  | Freshness: all six records for the newest completed session are published by the run after its 19:00 ET cutoff; a missed day is caught up by the next run | Every trading day of a 20-trading-day live trial, with no session behind by more than one run |
| D2  | No look-ahead: recomputing with data truncated at a random date *t* ≤ 2020-12-31 reproduces the published record for *t* | 100% on 50 random (date, market) pairs |
| D3  | Determinism: two full recomputes from the same data                                                         | Byte-identical history                                                                                          |
| D4  | Missing or stale input for one market                                                                       | That market fails loudly and its record is withheld; the other markets publish; the run exits non-zero (tested) |


## 5. Data sources (budget: $0)

All coverage below was checked by direct download on 2026-12-12.


| Source                                               | Series used                                                                                 | Access                                                               | Notes and risks                                                                                                                                                                                       |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **FRED**                                             | `DGS10`, `DTB3`, `DCOILBRENTEU`, `DCOILWTICO`; cross-checks `DTWEXBGS`, `SP500` | Free CSV and API, stable                                             | Public-domain US-government series. `SP500` covers only 10 years. FRED **no longer carries LBMA gold**                                                                                                |
| **Yahoo Finance** (`yfinance` or the chart endpoint) | `^GSPC`, `DX-Y.NYB`, `GC=F`, `^SPGSCI`; §1.2 ETFs and SPY; cross-checks `GLD`, `IEF`, `GSG` | Free, unofficial | Can break or change without notice. Yahoo's terms are for personal use, so using it here is an **ASSUMPTION** that is acceptable for internal research. Front-month futures (`GC=F`) carry roll jumps |
| ~~Coin Metrics community API~~                      | none                                                                                        | **Not used.**                                                       | BTC and ETH dropped in v0.6 |
| ~~Stooq~~                                            | none                                                                                        | **Not usable.** CSV downloads now return a JavaScript bot-check page | Was the v0.1 primary for `^GSPC`; dropped                                                                                                                                                             |
| ~~Cboe, Tiingo~~                                     | none                                                                                        | n/a                                                                  | VIX is no longer an input, and Tiingo is paid                                                                                                                                                         |


**Recommendation:**

- **Primary sources:** FRED wherever it covers a series. Use Yahoo for the four index or futures series that have no free official source.
- **Cross-checks:** every primary series is cross-checked against the independent series in §1. MARK-2 data-quality checks must fail loudly on gaps, staleness, schema drift or a cross-check divergence beyond tolerance.
- **Fallback if Yahoo breaks:** Norgate Data (about $270–790/yr) or Tiingo (about $50/mo). Either would need a budget decision.

## 6. Open questions for the owner

1. **Horizon:** is a 1-month return expectation right, or do you want 1 week or 3 months, or several horizons?
2. **Per-market vs cross-asset:** v0.2 labels each of the seven markets separately. Do you also want a single cross-asset "risk-on / risk-off / crisis" headline?
3. **Budget reading:** "no data budget" is read as $0, free sources only, accepting Yahoo's unofficial status. Is that right?
4. **Coverage:** ~~is BTC alone enough for crypto, or do you want ETH?~~ **Answered in v0.6:** no crypto in v1, see Q10. Is the broad dollar (DXY) alone enough for FX, or do you want EURUSD or USDJPY?
5. **Hosting:** files go to the repo's `output/` directory on the job machine for now. Should they live somewhere shared instead?
6. **Unvalidated forecasts:** where C1 fails for a market, should the forecast be published greyed out (`forecast_validated = false`, the default here) or suppressed?
7. ~~**Global labels:** should Europe and Japan get their own label?~~ **Answered in v0.4:** no. Europe and Japan are removed from v1 entirely.
8. ~~**Sleeve display (MARK-11).** Should numeric but unvalidated sleeve estimates stay visible in grey or be suppressed for portfolio managers?~~ **Answered in v0.6:** The owner confirmed that numeric but unvalidated sleeve estimates stay visible in grey (§3). They remain in the scorecard for research.
9. ~~**Existing evaluation policy (MARK-7).** Confirm the market-level C1/C4 split reconciliation with MARK-8.~~ **Answered in v0.6:** select on development through 2014-12-31, judge the frozen baseline once on 2015-01-01 through 2020-12-31, and score 2021-01-04 through 2026-12-11 only in sealed verification (§4).
10. ~~**Existing crypto coverage.** Should v1 include BTC?~~ **Answered in v0.6:** v1 labels six markets (§1). BTC and ETH are out of scope for both ingestion and labelling.

## Handoff

These additions can be filed as follow-ups under the corresponding implementation issues. The owner of each is the Engineer.

| Issue | Proposed follow-up | Depends on | Build and verify |
| --- | --- | --- | --- |
| MARK-9 | Ingest point-in-time sleeve and SPY total returns | MARK-11 and MARK-2 adapters | Register the ETFs, per-ticker start dates, distribution and adjustment checks, dated vintages and staleness rules from Catalogue §A.1. Test direct first-print dates, XLF's distribution, idempotence, and a missing or stale ETF that leaves the core market feed available |
| MARK-4 | Score sleeve forecasts, rank IC and net tilt | MARK-11, MARK-9 sleeve inputs and MARK-3 labels | Build the shared walk-forward estimator and C5–C7 scorer. Record coverage, validation and lineage in the scorecard. Test that boundary-crossing targets are purged, overlapping windows count once on the score calendar, 29/30 windows and 4/5 disjoint windows gate independently, ties and degenerate scores are handled, and portfolio entry, drift and cost match hand-calculated returns |
| MARK-5 | Publish daily sleeve forecasts and regime matrix cells | MARK-11, MARK-9 sleeve inputs and MARK-4 estimator/scorecard contract | Emit §3 files and schema with point-in-time versions and isolated input failures. Test pre-inception and weak support, separate bands on paired samples, and immutability on a later scorecard or source correction. Truncated replay must reproduce all same-date analytical fields, including all three cells, using only the vintages and scorecard then available |
| MARK-6 | Display ranked sleeves and the regime matrix | MARK-11 and MARK-5 sleeve files | Render the current label, ranked table, matrix and MARK-4 validation status. Test tie sorting, unavailable cells, grey styling for unvalidated values and stale-date suppression |

Include a fixture in which a historically eligible fund is subsequently discontinued, a label is later revised, and an action is published after the simulated run. The replay must keep the historical eligibility and published label and ignore the unavailable action. Exercise leakage and short sample cases with recorded or isolated fixtures. §6 lists the outstanding decisions for the owner.
