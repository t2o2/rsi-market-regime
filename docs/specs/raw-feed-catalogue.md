# Market Regime v1 — Raw Feed Catalogue

> Imported from Multica doc `49e8b598-220b-41b7-bf94-a2305968770b` (revision 2) on 2026-12-12. This file is now the source of truth.

**Status:** draft for review · **Owner:** project maintainer · **Project:** Market Regime v1 · **Version:** 0.3 (2026-12-12) · **Companion to:** the [v1 Scope & Regime Taxonomy Spec](v1-scope-and-regime-taxonomy.md)

The owner asked for a wide range of feeds to use as raw material, plus macro series such as fed funds and 10y–2y. This catalogue lists them. Every feed is free.

**v0.3.** MARK-11 adds the US equity sector, style, size and equal-weight ETFs and a SPY total-return benchmark. Section A.1 gives their verified history and ingestion requirements.

**v0.2: Europe and Japan removed for now.** At the owner's request, every European and Japanese feed is out of v1: the equity indices (Euro Stoxx 50, STOXX 600, DAX, CAC 40, FTSE 100, SMI, Nikkei 225, TOPIX via `1306.T`/`EWJ`), the government curves (German Bund 10y, euro-area AAA 10y, JGB 1y–40y) and the ECB EUR-cross rates. The USD major pairs, EURUSD and USDJPY included, stay in section D as FX inputs. Global aggregates (MSCI World, ACWI) stay too, although Europe and Japan make up a large share of them. The v0.1 entries are in this doc's history if they come back.

**Role of the library.** Store the library point-in-time beside the six labelled markets. The sleeves in §A.1 get return expectations conditioned on the published `US_EQ` label. The other feeds serve as inputs or benchmarks.

**Window:** all feeds are ingested from **2000-01-01**, the start the owner set on MARK-2, or from their first print if later.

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

## G. Deferred (point-in-time problems)

`NFCI`, `ANFCI`, `STLFSI4`, `ICSA`, `CFNAI` and the Fed net-liquidity combination are revised after publication. They need ALFRED vintages, or the backtest leaks future information. They are not in v1. `SAHMREALTIME` is real-time-safe, but monthly; it may be added. `USREC` is used only to score the backtest, never as an input.

## Ingestion rules

- **Point-in-time.** Every observation is stored with its source, its local trading date and its UTC retrieval time, the same as the labelled markets (MARK-2).
- **As-of alignment.** For NYSE run date *t*, a feature uses the latest observation published before the 19:00 ET run. Asia-Pacific closes on *t* qualify.
- **Staleness.** Each feed has a maximum allowed age: 3 business days for daily feeds, 10 for weekly feeds. A feed past its limit fails loudly. Any output that depends on it is withheld for *t*. Nothing is forward-filled beyond the limit.
- **Local holidays.** A market that is closed on *t* keeps its last print, which counts against the staleness limit. This is not a forward fill: the record keeps the original observation date.
- **Currency.** Feeds are stored in their quote currency, exactly as published. USD-translated returns are derived from the stored FX, and each derived series carries the name of the conversion it used.
- **Data quality.** The same loud gap, staleness and schema-drift checks as MARK-2, plus a cross-check wherever a second source exists.

## How the library is used in v1 (ASSUMPTION, pending the owner)

1. **Dashboard "global and macro backdrop" panel.** It shows world equity, curve, policy, vol, FX and commodity readings next to the six labels.
2. **Challenger return estimator.** Each market's forward 1-month return is regressed on its regime plus a small set of library features. After the frozen baseline's v1 verdict, MARK-4 scores the challenger with test-window C1 as selection evidence. The challenger is eligible to ship only for markets where it beats both registered estimators on that measure and clears the evaluation loop's release gates.
   - **Selection discipline:** candidate features are chosen and frozen using data **before 2015-01-01** only. Report the number of candidates tried. The 2015-01-01 to 2020-12-31 judgment window is never used to pick features, and the sealed window (2021-01-04 to 2026-12-11) is never read.
3. **Not HMM inputs in v1.** Extra dimensions make the 3-state fits unstable (test B5) and the states hard to name. This is unchanged from v0.2.

## H. Verification recorded by MARK-9

MARK-9 downloaded every feed here for the full window before adding it to the job. This section records the method and the facts that change how the catalogue should be read. It holds no level, print date or statistic from the sealed verification window (2021-01-04 to 2026-12-11).

**FRED answered.** Every FRED row in this catalogue answered in the MARK-9 check: `DFF`, `DGS2`, `T10Y2Y`, `T10Y3M`, `DFII10`, `T10YIE`, `T5YIFR`, `BAA10Y`, `OVXCLS` and `GVZCLS`. The timeouts in the header above are gone. FRED's latest print normally runs one business day behind the run, and the computed spreads (`T10Y2Y`, `T10Y3M`, `T10YIE`, `T5YIFR`) can already carry the run date. FRED's daily series also print weekends and holidays, so they are stored on every calendar date, not only business days. The job models FRED's release as the next business day; the exact posting time of a past release is not verifiable without ALFRED vintages, so that model is deliberately conservative. Measured first prints inside the window: `DFII10`, `T10YIE` and `T5YIFR` 2003-01-02, `OVXCLS` 2007-05-10, `GVZCLS` 2008-06-03. `VIXCLS` is not in this catalogue; MARK-9 stores it only as the second source for `^VIX`.

**Negative prints are real.** FRED `T10Y3M` reached −0.96 in February 1982 and `DFII10` −1.08 on 2020-08-06, and Yahoo `^IRX` closed at −0.028 on 2020-03-19. The adapters accept a negative or zero print on every yield and spread series; rejecting them fails a whole feed over one real observation.

**Yahoo first prints, measured.** Most entries reach past 2000-01-01. Where the table's "Free history from" is approximate, the measured first print is: `ACWI` 2008-03-28, `EEM` 2003-04-14, `^NSEI` 2007-09-17, `EURUSD=X` and `GBPUSD=X` 2003-12-01, `CHF=X` and `CAD=X` 2003-09-17, `AUDUSD=X` 2006-05-16, `CNY=X` 2001-06-25, `INR=X`/`MXN=X`/`BRL=X` 2003-12-01, `SI=F`/`HG=F`/`NG=F` 2000-08-30, `ZW=F`/`ZC=F` 2000-07-17, `ZS=F` 2000-09-15, `BZ=F` 2007-07-30, `^MOVE` 2002-11-12, `^VIX3M` 2006-07-17.

Two provider quirks matter for ingestion. `^990100-USD-STRD` is a daily series that also emits a null stub stamped on the following Sunday of every week, which must not be read as a session. Platinum (`PL=F`) is genuinely monthly until about 2010, so its early history has month-long holes.

**MOVE.** Yahoo serves `^MOVE` under the instrument name "Northern Trust iBoxx 5-Year Tar", as noted above. The values are the MOVE index: they match these published levels exactly. SIFMA gives its two levels without a calendar date; they are dated by the session on which Yahoo shows the level.

| Date | Published level | Source |
| --- | --- | --- |
| 2008-10-10 | 264.60 | TradingView `TVC:MOVE` (October 2008 peak) |
| 2020-01-02 | 57.20 | SIFMA, COVID-19 market turmoil recap part II (start of 2020) |
| 2020-03-09 | 163.70 | SIFMA, same recap (2020 peak) |
| 2020-09-29 | 36.62 | TradingView `TVC:MOVE`; SentimenTrader (2020-10-26) dates the record low then to September 29 |

The cross-check uses a 0.10 tolerance so a vendor rounding difference passes and a different instrument fails. Yahoo's history is not identical to ICE's on every date, so no ICE-only print is used: the check asks whether the symbol is MOVE, not whether Yahoo matches the vendor of record print for print. Every reference print predates 2021, so the check never reads the sealed window.

**Coverage.** Free Yahoo history has holes wider than any holiday, so the coverage check fails any interior hole over ten business days except those verified here and recorded by date: `EURUSD=X` and `JPY=X` 2008-08-08 to 2008-08-26, `INR=X` 2008-07-31 to 2008-08-26, `BRL=X` 2008-07-31 to 2008-08-26 and 2004-08-26 to 2006-03-24, `CNY=X` 2003-04-29 to 2003-12-01, `BZ=F` 2009-04-14 to 2009-05-01. `PL=F` is coarse by period rather than by exception: its monthly prints until 2010 may be up to 60 business days apart, and every hole after 2010 obeys the ten-day limit. Any other wide hole fails the run, so a truncated or abandoned feed is still caught.

**Reused, not duplicated.** `DGS10` is already the labelled rates input, and `CL=F` and `GC=F` are already stored as the oil and gold cross-checks. MARK-9 reuses those rows instead of ingesting a second copy. `BAA10Y` returns to the job under its existing series key. ETH is dropped with the rest of section F.
