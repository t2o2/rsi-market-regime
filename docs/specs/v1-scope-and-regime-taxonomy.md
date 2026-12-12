# Market Regime v1 — Scope & Regime Taxonomy Spec

> Imported from Multica doc `91dccd05-74db-4983-bbb3-d31d99f9612e` (revision 5) on 2026-12-12. This file is now the source of truth.

**Status:** draft for review · **Owner:** Chuan Bai · **Project:** Market Regime v1 · **Version:** 0.4 (2026-12-12)

Each later issue builds on this spec: data (MARK-2), classifier (MARK-3), backtest (MARK-4), signal output (MARK-5) and dashboard (MARK-6).

**What changed in 0.4.** Chuan removed Europe and Japan from v1. European and Japanese equities (Euro Stoxx 50, STOXX 600, DAX, CAC 40, FTSE 100, SMI, Nikkei 225, TOPIX) and their government curves (Bund, euro-area 10y, JGB) are dropped from the raw feed library. The ECB EUR-cross feed goes with them; the USD majors (EURUSD, USDJPY and others) stay as FX inputs from Yahoo. Open question 7 is answered: there are no European or Japanese labels, so v1 keeps seven markets.

**What changed in 0.3.** Chuan asked for a wide range of feeds as raw material: European and Japanese stocks, fed funds, 10y–2y and others. There are three changes:

- A **raw feed library** of global equities, non-US rates, US macro indicators, volatility, FX pairs, extra commodities and ETH is ingested as inputs (§1.1, with the full list in the [Raw Feed Catalogue](mention://doc/49e8b598-220b-41b7-bf94-a2305968770b)). The seven labelled markets are unchanged.
- All data starts in 2000-01, as Chuan set on MARK-2. "Evaluation from" moves to 2005-01 where it was earlier.
- Open question 7 is new.

**What changed from 0.1.** Version 0.2 applies Chuan's answers to the eight open questions:

- the signal is for internal use
- it covers seven markets
- it uses three states
- the model is HMM-based
- each label comes with a **return expectation**
- delivery is end-of-day files
- the data budget is $0

Remaining placeholders are marked **ASSUMPTION** and collected in §6.

**Product premise.** For each of seven markets, the signal publishes a daily regime label with a confidence. It also gives the **expected return over the next month** with an uncertainty band. It is an internal decision aid, not trade advice or position sizing.

## 1. Markets and assets

**v1 universe: seven markets, each labelled separately.** Each market gets its own regime label and its own return expectation; there is no cross-asset composite in v1. All seven reference series were checked against their free sources on 2026-12-12.


| Market               | ID       | Reference series (primary)                                           | Cross-check                                 | Data from                   | Evaluation from |
| -------------------- | -------- | -------------------------------------------------------------------- | ------------------------------------------- | --------------------------- | --------------- |
| US equities          | `US_EQ`  | S&amp;P 500 `^GSPC` close (Yahoo)                                    | FRED `SP500` (last 10y only)                | 2000-01                     | 2005-01         |
| US rates             | `UST10Y` | 10y Treasury **total return**, derived from FRED `DGS10` (see below) | IEF ETF (2002+)                             | 2000-01                     | 2005-01         |
| FX                   | `USD`    | US Dollar Index `DX-Y.NYB` (Yahoo)                                   | FRED `DTWEXBGS` broad USD (2006+)           | 2000-01                     | 2005-01         |
| Gold                 | `GOLD`   | Spot `XAUUSD` from a downloaded daily export, continued on `GC=F`    | GLD ETF (2004+), `GC=F`                     | 2000-01                     | 2005-01         |
| Oil                  | `OIL`    | Brent spot, FRED `DCOILBRENTEU`                                      | WTI `DCOILWTICO`, `CL=F`                    | 2000-01                     | 2005-01         |
| Commodities          | `COMMOD` | S&amp;P GSCI index `^SPGSCI` (Yahoo)                                 | GSG ETF                                     | 2000-01                     | 2005-01         |
| Crypto               | `BTC`    | Bitcoin `PriceUSD`, Coin Metrics community API                       | FRED `CBBTCUSD` (2014-12+), Yahoo `BTC-USD` | 2010-07 (used from 2013-01) | 2016-01         |
| Cash (backtest only) | n/a      | 3-month T-bill, FRED `DTB3`                                          | n/a                                         | 1954                        | n/a             |


**Instrument choices that need explaining**

- **Oil uses Brent, not WTI.** WTI spot settled at −$36.98 on 2020-04-20, which breaks log returns. Brent never went negative.
- **Gold is a downloaded spot series, not a futures series.** The primary is a daily `XAUUSD` export the user downloads by hand from a charting platform (`FX_IDC:XAUUSD`, which the platform renders from ICE's Interactive Data feed); MARK-2 reads the CSV and never scrapes the platform. Spot has no contract rolls, so the roll splice is gone. The export ends where the download was taken, and MARK-2 continues the series on the free `GC=F` feed from that point, rebasing the futures leg onto the exported level at the seam so no artificial basis jump enters the return series. The licensed alternative, ICE's own LBMA Gold Price, starts in 2015 and costs USD 8,000–34,000 a year; it was rejected for cost, not for quality. GLD and `GC=F` serve as cross-checks.
- **Rates are scored as a bond return, not a yield level.** The daily return is approximated as `r_t ≈ y_{t−1}/252 − D_{t−1}·Δy_t + ½·C_{t−1}·Δy_t²`, where `D` and `C` are the modified duration and convexity of a 10y par bond at yield `y_{t−1}`. MARK-2 must validate this approximation against IEF.
- **Crypto history starts in 2013-01.** Earlier BTC prices are too thin and erratic to fit. **ASSUMPTION:** crypto means BTC only.
- **FX means the broad dollar (DXY).** **ASSUMPTION:** FX is the broad dollar only, with no individual currency pairs.

**Frequency and calendars**

- Data is daily end-of-day.
- Six markets run on the NYSE trading calendar.
- `BTC` runs on its own 7-day calendar, using Coin Metrics' daily UTC reference rate. Its record for NYSE run date *t* uses the latest completed UTC day.
- FRED series lag by about a day. For date *t*, each market uses only observations published by the run time on *t*.
- A market whose source has no print on *t*, such as Brent on a UK holiday, carries no record for *t*. That date is not filled.

**Why these instruments:** each is the most liquid, longest-history benchmark for its market that is free. Together they cover the named stress episodes: 2008 (except BTC), 2020 and 2022.

### 1.1 Raw feed library (inputs, not labelled)

Besides the seven labelled markets, the data layer ingests a wide library of free feeds as raw material. The full list, with sources, IDs, verified history and ingestion rules, is in the [Raw Feed Catalogue](mention://doc/49e8b598-220b-41b7-bf94-a2305968770b). MARK-9 ingests it.


| Group            | Examples                                                                                                                           |
| ---------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| Global equities  | MSCI World, ACWI, EM (EEM), Hang Seng, Shanghai, KOSPI, TAIEX, Sensex/Nifty, ASX 200, TSX, Ibovespa, IPC, Nasdaq 100, Russell 2000 |
| Rates and curves | US curve, fed funds, 10y–2y, 10y–3m, real yields, breakevens, Baa spread                                                           |
| Volatility       | VIX, VIX3M, MOVE, oil and gold vol                                                                                                 |
| FX               | USD major and EM pairs (Yahoo)                                                                                                     |
| Commodities      | Silver, platinum, copper, WTI, natural gas, wheat, corn, soybeans                                                                  |
| Crypto           | ETH (Coin Metrics)                                                                                                                 |


**Rules:**

- Library feeds get **no label and no return expectation** in v1.
- Each feed is stored point-in-time in its quote currency. For NYSE run date *t*, a feature uses the latest observation published before the run, so Asia-Pacific closes on *t* qualify.
- Each feed has a staleness limit. A feed past its limit fails loudly, and whatever depends on it is withheld for *t*. The labelled markets still publish.
- **Uses (ASSUMPTION):**
   - the dashboard's "global and macro backdrop" panel
   - a challenger return estimator, which ships only where it wins test C1 and whose features are chosen and frozen on pre-2015 data
- Library feeds are **not** HMM inputs in v1, because extra dimensions destabilise the 3-state fits (test B5).
- **Gaps:** there is no free non-US volatility index (e.g. VHSI). Commodity futures carry the same roll jumps as gold, so they are used only as ratios, or with roll dates excluded, until MARK-2's splice is verified.

**Out of scope for v1:**

- intraday data and alerts
- single stocks and sectors
- **labels** for non-US equities, individual FX pairs and altcoins. They are ingested as library inputs (§1.1) but not labelled
- European and Japanese feeds of any kind: equities, government curves and volatility. Removed by Chuan in v0.4 "for now"; they can be added back to the catalogue later. Global aggregates (MSCI World, ACWI) stay, although Europe and Japan are a large share of them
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

- **Observations:** a daily vector `x_t = [r_t, ln RV21_t]`. Here `r_t` is the daily log return and `RV21_t` is the annualised realised volatility of the trailing 21 trading days (30 calendar days for `BTC`). Emissions are Gaussian with full covariance.
- **Walk-forward fitting:**
   - The model is refit on an expanding window on the first trading day of each month.
   - Each refit uses only data up to that date.
   - The first fit needs at least 5 years of data (3 years for `BTC`), which sets the "Evaluation from" column in §1.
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

**Audience:** internal only (Chuan and the investment team). That rules out external redistribution, so no S&amp;P, Cboe or vendor redistribution licence is needed.


| User                | Decision                                                                                                                       | What they need most                                                                  |
| ------------------- | ------------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| Chuan / PMs         | Tilt allocation across the seven markets toward those with better regime-conditional expected returns; cut risk in `TURBULENT` | Per-market label, confidence, **expected 1-month return with a band**, history chart |
| Systematic research | Regime and expected return as conditioning features                                                                            | Machine-readable, point-in-time, immutable history                                   |


### Return expectation

The horizon is `h` = 1 month: 21 NYSE trading days, or 30 calendar days for `BTC` (**ASSUMPTION**). Each market and date publishes two estimates, both computed walk-forward from data up to *t*:

1. **Model-implied:** `exp_ret_1m = Σ_{k=1..h} (p_t · A^k) · μ_r`, where `A` is the fitted transition matrix and `μ_r` is the per-state mean daily log return. The band `ret_1m_p10` / `ret_1m_p90` comes from 10,000 fixed-seed simulated paths of the fitted HMM.
2. **Historical by regime:** `hist_ret_1m_label` is the mean realised forward 1-month return over all past dates that carried the same published label, counting only windows that had fully elapsed by *t*. The count of those windows is published as `hist_n_label`.

The two estimators can disagree. HMM state means tend to make `TURBULENT` look negative, while realised returns *after* crashes are often strongly positive (rebounds). MARK-4 picks the headline estimator per market using pre-2015 data only, then judges it on the 2015+ hold-out (§4 C1).

A market whose headline estimate fails C1 still publishes. Its record sets `forecast_validated = false`, and the dashboard shows the estimate greyed out (**ASSUMPTION**).

### Output form (MARK-5)

**Files, not an API.** Each run writes:

- `latest.json`: one record per market
- `history.parquet` and `history.csv`: long format, one row per (date, market), point-in-time as published

**ASSUMPTION:** the files are written to an `output/` directory in the market-regime repo on the machine that runs the daily job (gitignored), until a shared location is chosen.


| Field                                      | Type                | Notes                                                    |
| ------------------------------------------ | ------------------- | -------------------------------------------------------- |
| `as_of_date`                               | date                | Trading date the record describes                        |
| `market`                                   | enum                | `US_EQ`, `UST10Y`, `USD`, `GOLD`, `OIL`, `COMMOD`, `BTC` |
| `label`                                    | enum                | `BULL`, `BEAR` or `TURBULENT`                            |
| `confidence`, `ambiguous`                  | float \[0,1\], bool | §2                                                       |
| `p_bull`, `p_bear`, `p_turbulent`          | float               | Filtered state probabilities                             |
| `days_in_regime`, `previous_label`         | int, enum           | Since the last label change                              |
| `exp_ret_1m`, `ret_1m_p10`, `ret_1m_p90`   | float               | Model-implied log return and band                        |
| `hist_ret_1m_label`, `hist_n_label`        | float, int          | Historical-by-regime estimate and its sample size        |
| `headline_estimator`, `forecast_validated` | enum, bool          | Set from the latest MARK-4 report                        |
| `horizon_days`                             | int                 | 21, or 30 for `BTC`                                      |
| `close`                                    | float               | Reference series value used                              |
| `model_version`, `fit_date`                | string, date        | Code and threshold version, and the last refit date      |
| `published_at`                             | timestamp (UTC)     | When the record was written                              |


**Cadence and latency:** the job runs once per NYSE trading day and publishes by **19:00 New York time**. There is no intraday alerting.

**Dashboard (MARK-6):**

- a seven-row table of today's label, confidence and expected 1-month return with its band
- per-market price history shaded by label
- the latest scorecard from MARK-4

## 4. Success criteria (v1 acceptance tests, scored by MARK-4)

**General rules for all tests:**

- Everything is point-in-time and walk-forward (§2), from each market's "Evaluation from" date.
- **2015-01-01 to present** is reported separately as the hold-out.
- 1-month return tests use non-overlapping month-end samples, so overlapping windows don't inflate significance.

### A. Episode alignment (gating)


| ID  | Market            | Window (inclusive)                                                     | Pass                                                             |
| --- | ----------------- | ---------------------------------------------------------------------- | ---------------------------------------------------------------- |
| A1  | `US_EQ`           | GFC, 2008-09-15 → 2009-03-09                                           | ≥ 70% of days `TURBULENT`                                        |
| A2  | `US_EQ`           | COVID, 2020-03-02 → 2020-04-09                                         | `TURBULENT` reached by 2020-03-02, and ≥ 80% of days `TURBULENT` |
| A3  | `US_EQ`, `UST10Y` | 2022 rate shock, 2022-02-01 → 2022-10-31                               | Each market ≥ 70% of days `BEAR` or `TURBULENT`                  |
| A4  | `US_EQ`           | Calm controls, calendar 2013 and calendar 2017                         | ≥ 80% `BULL` in each year                                        |
| A5  | `OIL`             | 2008 collapse, 2008-07-14 → 2008-12-31; COVID, 2020-03-06 → 2020-04-30 | ≥ 70% `BEAR` or `TURBULENT` in each window                       |
| A6  | `BTC`             | 2022 crypto winter, 2022-05-01 → 2022-12-31                            | ≥ 70% `BEAR` or `TURBULENT`                                      |


Reported but not gating: `GOLD` in 2008-10 and 2013-04, `USD` in 2008-H2 and 2022, `COMMOD` in 2008-H2 and 2014–15, and all markets during the 2025 tariff shock.

### B. Stability (each market, full window)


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
| C1  | **Forecast skill.** Out-of-sample R² of the headline 1-month estimate against the expanding historical mean, `R²_OS = 1 − Σ(r − r̂)² / Σ(r − r̄)²`, on the 2015+ hold-out | &gt; 0 for `US_EQ` and for at least 4 of the 7 markets. Every market is reported and sets `forecast_validated`                                                    |
| C2  | **Calibration.** Share of realised 1-month returns inside `[ret_1m_p10, ret_1m_p90]`                                                                                      | 70–90% for each market                                                                                                                                            |
| C3  | **Volatility separation.** Realised forward 1-month volatility, `TURBULENT` vs `BULL`                                                                                     | ≥ 1.5× for each market                                                                                                                                            |
| C4  | **Economic usefulness.** Hold `US_EQ` when its headline expected excess return over T-bills is &gt; 0, otherwise T-bills. Trades on the *t+1* close, 5 bp per switch      | Sharpe ≥ buy-and-hold − 0.05, **and** max drawdown cut by ≥ 20%, in the full window and the hold-out. Reported for the other markets (20 bp per switch for `BTC`) |


Return predictability at a 1-month horizon is weak in most markets, so C1 is the test most likely to fail. A failure there is a finding, not a reason to tune until it passes. C3 is expected to pass easily.

### D. Operations


| ID  | Metric                                                                                                      | Pass                                                                                                            |
| --- | ----------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------- |
| D1  | Freshness: all seven records for *t* published by 19:00 ET                                                  | Every trading day of a 20-trading-day live trial                                                                |
| D2  | No look-ahead: recomputing with data truncated at a random date *t* reproduces the published record for *t* | 100% on 50 random (date, market) pairs                                                                          |
| D3  | Determinism: two full recomputes from the same data                                                         | Byte-identical history                                                                                          |
| D4  | Missing or stale input for one market                                                                       | That market fails loudly and its record is withheld; the other markets publish; the run exits non-zero (tested) |


## 5. Data sources (budget: $0)

All coverage below was checked by direct download on 2026-12-12.


| Source                                               | Series used                                                                                 | Access                                                               | Notes and risks                                                                                                                                                                                       |
| ---------------------------------------------------- | ------------------------------------------------------------------------------------------- | -------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **FRED**                                             | `DGS10`, `DTB3`, `DCOILBRENTEU`, `DCOILWTICO`; cross-checks `DTWEXBGS`, `CBBTCUSD`, `SP500` | Free CSV and API, stable                                             | Public-domain US-government series. `SP500` covers only 10 years. FRED **no longer carries LBMA gold**                                                                                                |
| **Yahoo Finance** (`yfinance` or the chart endpoint) | `^GSPC`, `DX-Y.NYB`, `GC=F`, `^SPGSCI`; cross-checks `GLD`, `IEF`, `GSG`, `BTC-USD`         | Free, unofficial                                                     | Can break or change without notice. Yahoo's terms are for personal use, so using it here is an **ASSUMPTION** that is acceptable for internal research. Front-month futures (`GC=F`) carry roll jumps |
| **Coin Metrics community API**                       | BTC `PriceUSD` (daily from 2010-07-18)                                                      | Free, no key, about 10 requests per 6 s                              | Daily reference rate in UTC; MARK-2 must confirm the timestamp convention                                                                                                                             |
| ~~Stooq~~                                            | none                                                                                        | **Not usable.** CSV downloads now return a JavaScript bot-check page | Was the v0.1 primary for `^GSPC`; dropped                                                                                                                                                             |
| ~~Cboe, Tiingo~~                                     | none                                                                                        | n/a                                                                  | VIX is no longer an input, and Tiingo is paid                                                                                                                                                         |


**Recommendation:**

- **Primary sources:** FRED and Coin Metrics wherever they cover a series; Yahoo for the four index or futures series that have no free official source.
- **Cross-checks:** every primary series is cross-checked against the independent series in §1. MARK-2 data-quality checks must fail loudly on gaps, staleness, schema drift or a cross-check divergence beyond tolerance.
- **Fallback if Yahoo breaks:** Norgate Data (about $270–790/yr) or Tiingo (about $50/mo). Either would need a budget decision.

## 6. Open questions for Chuan

1. **Horizon:** is a 1-month return expectation right, or do you want 1 week or 3 months, or several horizons?
2. **Per-market vs cross-asset:** v0.2 labels each of the seven markets separately. Do you also want a single cross-asset "risk-on / risk-off / crisis" headline?
3. **Budget reading:** "no data budget" is read as $0, free sources only, accepting Yahoo's unofficial status. Is that right?
4. **Coverage:** is BTC alone enough for crypto, and the broad dollar (DXY) alone enough for FX? Or do you want ETH, EURUSD or USDJPY?
5. **Hosting:** files go to the repo's `output/` directory on the job machine for now. Should they live somewhere shared instead?
6. **Unvalidated forecasts:** where C1 fails for a market, should the forecast be published greyed out (`forecast_validated = false`, the default here) or suppressed?
7. ~~**Global labels:** should Europe and Japan get their own label?~~ **Answered in v0.4:** no. Europe and Japan are removed from v1 entirely.
