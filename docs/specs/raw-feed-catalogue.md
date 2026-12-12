# Market Regime v1 — Raw Feed Catalogue

> Imported from Multica doc `49e8b598-220b-41b7-bf94-a2305968770b` (revision 2) on 2026-12-12. This file is now the source of truth.

**Status:** draft for review · **Owner:** Chuan Bai · **Project:** Market Regime v1 · **Version:** 0.3 (2026-12-12) · **Companion to:** the [v1 Scope & Regime Taxonomy Spec](v1-scope-and-regime-taxonomy.md)

Chuan asked for a wide range of feeds to use as raw material, plus macro series such as fed funds and 10y–2y. This catalogue lists them. Every feed is free.

**v0.3.** MARK-11 adds the US equity sector, style, size and equal-weight ETFs and a SPY total-return benchmark. Section A.1 gives their verified history and ingestion requirements.

**v0.2: Europe and Japan removed for now.** At Chuan's request, every European and Japanese feed is out of v1: the equity indices (Euro Stoxx 50, STOXX 600, DAX, CAC 40, FTSE 100, SMI, Nikkei 225, TOPIX via `1306.T`/`EWJ`), the government curves (German Bund 10y, euro-area AAA 10y, JGB 1y–40y) and the ECB EUR-cross rates. The USD major pairs, EURUSD and USDJPY included, stay in section D as FX inputs. Global aggregates (MSCI World, ACWI) stay too, although Europe and Japan make up a large share of them. The v0.1 entries are in this doc's history if they come back.

**Role of the library.** Store the library point-in-time beside the seven labelled markets. The sleeves in §A.1 get return expectations conditioned on the published `US_EQ` label. The other feeds serve as inputs or benchmarks.

**Window:** all feeds are ingested from **2000-01-01**, the start Chuan set on MARK-2, or from their first print if later.

**Verification.** The v0.2 check on 2026-12-12 downloaded the Yahoo and Coin Metrics histories. FRED timed out in that check. Rows marked *(FRED)* rely on the earlier MARK-7 check pending MARK-9 re-verification. Section A.1 records the separate MARK-11 download.

## A. Equities (local currency, price index unless noted)


| Region       | Feed                     | Source / ID              | Free history from | Notes                                                                         |
| ------------ | ------------------------ | ------------------------ | ----------------- | ----------------------------------------------------------------------------- |
| Global       | MSCI World               | Yahoo `^990100-USD-STRD` | 1972              | USD                                                                           |
| Global       | MSCI ACWI (ETF)          | Yahoo `ACWI`             | 2008-03           | USD                                                                           |
| Emerging     | MSCI EM (ETF)            | Yahoo `EEM`              | 2003-04           | USD. The MSCI EM index symbol returns only one day                            |
| Hong Kong    | Hang Seng                | Yahoo `^HSI`             | 1986-12           |                                                                               |
| China        | Shanghai Composite       | Yahoo `000001.SS`        | 1997-07           | CSI 300 (`000300.SS`) returns only one day. `FXI` (USD, 2004) is the fallback |
| Korea        | KOSPI                    | Yahoo `^KS11`            | 1996-12           |                                                                               |
| Taiwan       | TAIEX                    | Yahoo `^TWII`            | 1997-07           |                                                                               |
| India        | Sensex / Nifty 50        | Yahoo `^BSESN` / `^NSEI` | 1997-07 / 2007-09 |                                                                               |
| Australia    | ASX 200                  | Yahoo `^AXJO`            | 1992-11           |                                                                               |
| Canada       | S&amp;P/TSX              | Yahoo `^GSPTSE`          | 1979              |                                                                               |
| Brazil       | Ibovespa                 | Yahoo `^BVSP`            | 1993-04           |                                                                               |
| Mexico       | IPC                      | Yahoo `^MXX`             | 1991-11           |                                                                               |
| US internals | Nasdaq 100, Russell 2000 | Yahoo `^NDX`, `^RUT`     | 1985, 1987        | Growth vs. small caps relative to `^GSPC`                                     |

### A.1 US equity sleeves and return benchmark

All rows below use Yahoo daily USD adjusted closes. MARK-11 verified each ticker directly on 2026-12-12 with the Yahoo chart endpoint, `interval=1d`, `includeAdjustedClose=true` and a request from 1990-01-01 UTC up to 2021-01-01 UTC, exclusive. The first and last positive adjusted closes in that bounded response were as follows. The first print is the trading date in New York and can differ from issuer inception. [Bounded XLC request](https://query1.finance.yahoo.com/v8/finance/chart/XLC?period1=631152000&period2=1609459200&interval=1d&includeAdjustedClose=true), [State Street inception dates](https://www.sectorspdrs.com/api/documents/by-fullname/General%20Documents/2025%20Investing%20With%20Sector%20SPDRs#page=9).

| Yahoo ID | Sleeve or benchmark | First verified print | Last checked print |
| --- | --- | --- | --- |
| `XLB` | Materials | 1998-12-22 | 2020-12-31 |
| `XLE` | Energy | 1998-12-22 | 2020-12-31 |
| `XLF` | Financials | 1998-12-22 | 2020-12-31 |
| `XLI` | Industrials | 1998-12-22 | 2020-12-31 |
| `XLK` | Technology | 1998-12-22 | 2020-12-31 |
| `XLP` | Consumer staples | 1998-12-22 | 2020-12-31 |
| `XLU` | Utilities | 1998-12-22 | 2020-12-31 |
| `XLV` | Health care | 1998-12-22 | 2020-12-31 |
| `XLY` | Consumer discretionary | 1998-12-22 | 2020-12-31 |
| `XLRE` | Real estate | 2015-10-08 | 2020-12-31 |
| `XLC` | Communication services | 2018-06-19 | 2020-12-31 |
| `IWD` | Russell 1000 Value | 2000-05-26 | 2020-12-31 |
| `IWF` | Russell 1000 Growth | 2000-05-26 | 2020-12-31 |
| `IWM` | Russell 2000 small cap | 2000-05-26 | 2020-12-31 |
| `RSP` | S&P 500 equal weight | 2003-05-01 | 2020-12-31 |
| `SPY` | S&P 500 total-return proxy for sleeve excess | 1993-01-29 | 2020-12-31 |

Use `IWM` for the small-cap forecast because it reflects fund distributions and investable returns. The Russell 2000 price index `^RUT` remains in §A as a comparison feed. `IWD` and `IWF` give paired value and growth exposures, and `RSP` adds a weighting contrast with the SPY benchmark. [State Street SPY fund objective](https://www.ssga.com/us/en/intermediary/etfs/state-street-spdr-sp-500-etf-trust-spy).

**MARK-9 ingestion requirements**

- Backfill from the later of 2000-01-01 and the ticker's first verified print, on its US trading calendar. Keep per-ticker first and last eligible trading dates in the versioned universe manifest. Retain closed funds and their realised history. Late launches must leave earlier market and sleeve coverage intact.
- Collect close, adjusted close and dividend, split and other distribution events when available. Reuse the Yahoo adapter and versioned store. Require positive, finite adjusted closes and one row per expected session after launch. Compare known action days and adjustment factors against issuer distributions, including XLF's September 2016 distribution of XLRE shares. Yahoo can encode an action in another form. Reconcile the adjusted return to the economic distribution and apply it once. [Yahoo adjustment methodology](https://help.yahoo.com/kb/SLN28256.html), [XLF distribution filing](https://www.sec.gov/Archives/edgar/data/1064641/000119312516719418/R2.htm).
- Persist trading date, source, retrieval time, available-at evidence and snapshot identity. The same-day ETF and SPY close must be available by 19:00 ET for sleeve publication. Preserve as-published vintages where available. Use adjusted-close ratios on one consistent adjustment basis. Later ex-date factors that scale both endpoints equally cancel. For action-based reconstruction, use split-consistent closes and actions effective by the return endpoint and known by the relevant as-of time. Validate adjustment ratios with truncated replays. Today's historical download shows coverage and does not establish what Yahoo published on each old date.
- Missing adjustment data, an unresolved action, a gap or an unavailable same-day close fails the dependent live sleeve output loudly. A SPY failure affects all sleeve estimates. Keep unaffected feeds available. In historical scoring, report exclusions and remove any affected return windows. Forward-filling ETF closes and substituting a price return for a total return are data errors. Flag any unverifiable replay vintage and exclude it from promotion under MARK-8's point-in-time rules. Write corrections as new snapshots and release versions.


## B. Rates and curves


| Feed                          | Source / ID                                                    | From               | Notes                                                            |
| ----------------------------- | -------------------------------------------------------------- | ------------------ | ---------------------------------------------------------------- |
| US curve: 3m, 5y, 10y, 30y    | Yahoo `^IRX`, `^FVX`, `^TNX`, `^TYX`; *(FRED)* `DGS2`, `DGS10` | 1962 (30y: 1977)   |                                                                  |
| US policy and curve spreads   | *(FRED)* `DFF`, `T10Y2Y`, `T10Y3M`                             | 1954 / 1976 / 1982 |                                                                  |
| US real yields and breakevens | *(FRED)* `DFII10`, `T10YIE`, `T5YIFR`                          | 2003               |                                                                  |
| US credit                     | *(FRED)* `BAA10Y`                                              | 1986               | Replaces ICE BofA HY/IG, which FRED now serves only from 2023-12 |


## C. Volatility


| Feed              | Source / ID                 | From        | Notes                                                                                                                                                                                        |
| ----------------- | --------------------------- | ----------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| VIX, VIX3M        | Yahoo `^VIX`, `^VIX3M`      | 1990 / 2006 |                                                                                                                                                                                              |
| MOVE (rates vol)  | Yahoo `^MOVE`               | 2002-11     | Yahoo shows the wrong name for this symbol ("Northern Trust iBoxx…"), but the values (86–94 in December 2026) are in MOVE's normal range. MARK-9 cross-checks them against a published print |
| Oil and gold vol  | *(FRED)* `OVXCLS`, `GVZCLS` | 2007 / 2008 |                                                                                                                                                                                              |
| Non-US vol (VHSI) | none                        | n/a         | **No free feed found.** Yahoo returns 404 for every symbol tried                                                                                                                             |


## D. FX


| Feed                                                   | Source / ID                                                         | From                  | Notes                                                                                        |
| ------------------------------------------------------ | ------------------------------------------------------------------- | --------------------- | -------------------------------------------------------------------------------------------- |
| Majors: EURUSD, USDJPY, GBPUSD, USDCHF, AUDUSD, USDCAD | Yahoo `EURUSD=X`, `JPY=X`, `GBPUSD=X`, `CHF=X`, `AUDUSD=X`, `CAD=X` | 2003–06 (USDJPY 1996) | No pre-2003 source now that the ECB fix is dropped; this is before the 2005 evaluation start |
| EM: USDCNY, USDINR, USDMXN, USDBRL                     | Yahoo `CNY=X`, `INR=X`, `MXN=X`, `BRL=X`                            | 2001–03               |                                                                                              |
| FRED H.10 (`DEX*`)                                     | *(FRED)*                                                            | n/a                   | Not used: last print 2026-12-04, a week stale                                                |


## E. Commodities (front-month futures unless noted)


| Feed                                          | Source / ID                  | From                        |
| --------------------------------------------- | ---------------------------- | --------------------------- |
| Silver, platinum                              | Yahoo `SI=F`, `PL=F`         | 2000-08 / 1997-10           |
| Copper (copper/gold ratio as a growth signal) | Yahoo `HG=F`                 | 2000-08                     |
| WTI, Brent futures, natural gas               | Yahoo `CL=F`, `BZ=F`, `NG=F` | 2000-08 / 2007-07 / 2000-08 |
| Wheat, corn, soybeans                         | Yahoo `ZW=F`, `ZC=F`, `ZS=F` | 2000                        |


**Futures roll caveat:** these feeds carry the same roll jumps. MARK-2 solved that for gold by switching to a downloaded spot export (see §1 of the scope spec), not by verifying a futures splice, so the caveat still applies to every other futures feed here: use them only as ratios (e.g. copper/gold) or as returns with roll dates excluded. Raw levels must not feed returns.

## F. Crypto


| Feed     | Source / ID                                                            | From              |
| -------- | ---------------------------------------------------------------------- | ----------------- |
| Ethereum | Coin Metrics `eth` `PriceUSD` (primary), Yahoo `ETH-USD` (cross-check) | 2015-08 / 2017-11 |


## G. Deferred (point-in-time problems)

`NFCI`, `ANFCI`, `STLFSI4`, `ICSA`, `CFNAI` and the Fed net-liquidity combination are revised after publication. They need ALFRED vintages, or the backtest leaks future information. They are not in v1. `SAHMREALTIME` is real-time-safe, but monthly; it may be added. `USREC` is used only to score the backtest, never as an input.

## Ingestion rules

- **Point-in-time.** Every observation is stored with its source, its local trading date and its UTC retrieval time, the same as the labelled markets (MARK-2).
- **As-of alignment.** For NYSE run date *t*, a feature uses the latest observation published before the 19:00 ET run. Asia-Pacific closes on *t* qualify.
- **Staleness.** Each feed has a maximum allowed age: 3 business days for daily feeds, 10 for weekly feeds. A feed past its limit fails loudly. Any output that depends on it is withheld for *t*. Nothing is forward-filled beyond the limit.
- **Local holidays.** A market that is closed on *t* keeps its last print, which counts against the staleness limit. This is not a forward fill: the record keeps the original observation date.
- **Currency.** Feeds are stored in their quote currency, exactly as published. USD-translated returns are derived from the stored FX, and each derived series carries the name of the conversion it used.
- **Data quality.** The same loud gap, staleness and schema-drift checks as MARK-2, plus a cross-check wherever a second source exists (Coin Metrics vs. Yahoo ETH).

## How the library is used in v1 (ASSUMPTION, pending Chuan)

1. **Dashboard "global and macro backdrop" panel.** It shows world equity, curve, policy, vol, FX and commodity readings next to the seven labels.
2. **Challenger return estimator.** Each market's forward 1-month return is regressed on its regime plus a small set of library features. MARK-4 scores it with test C1. It ships only for markets where it beats the other two estimators.
   - **Selection discipline:** candidate features are chosen and frozen using data **before 2015-01-01** only. The number of candidates tried is reported, and the 2015+ hold-out is never used to pick features.
3. **Not HMM inputs in v1.** Extra dimensions make the 3-state fits unstable (test B5) and the states hard to name. This is unchanged from v0.2.
