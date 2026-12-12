# market-regime

Daily market-regime inputs for US equities, US Treasury bonds, the US dollar, gold, oil and commodities. The taxonomy and output contract are in the Multica doc “Market Regime v1 — Scope & Regime Taxonomy Spec” (MARK-7).

Agents deliver work on `agent/<agent>/<issue>` branches. Chuan reviews and merges into `main`.

## Setup

Use Python 3.11 or newer on macOS or Linux.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
```

## Backfill and update

```sh
market-regime-ingest backfill --data-dir data/raw/v03
market-regime-ingest update --data-dir data/raw/v03
MARKET_REGIME_LIVE=1 python -m pytest -q -k live_ingestion
```

The universe is six labelled inputs plus the cash rate; Bitcoin is not ingested. Every input is read over one shared window, and that window starts on the latest first date among them: gold's first Yahoo futures observation, August 30, 2000. The job derives the default `--start` from the universe, and it rejects a `--start` before that date instead of returning a shorter window for some inputs. The job targets the most recent NYSE session whose 19:00 New York cutoff has passed. Use `--as-of YYYY-MM-DD` to target an earlier completed session. Use a separate `--data-dir` for a different `--start` window, or to keep a store from an earlier universe separate; an update adds and revises rows but never deletes them.

For an equity or market holiday, the job uses NYSE or SIFMA dates according to the series. The Treasury yield and cash feeds are read through the calendar day before the run. Brent uses a conservative three-NYSE-session publication allowance. The broad-dollar reference follows the Federal Reserve's weekly H.10 release. [Federal Reserve H.10 release](https://www.federalreserve.gov/releases/h10/default.htm)

Retired series values stay in the storage vocabulary, so `observations.csv` files written by earlier universes, including the Bitcoin, VIX and `BAA10Y` rows, still load and remain queryable. The job neither fetches nor deletes them.

## Sources and validation

| Input | Primary | Cross-check |
| --- | --- | --- |
| US equities | Yahoo `^GSPC` close | FRED `SP500`, 0.15% level tolerance in its rolling 10-year window |
| US rates | FRED `DGS10` in percent and derived `UST10Y_RETURN` | IEF adjusted close, 2.5 percentage points on five common sessions |
| US dollar | Yahoo `DX-Y.NYB` | FRED `DTWEXBGS`, 4 percentage points over five common sessions |
| Gold | Yahoo `GC=F` raw front-month close, no roll splice | GLD adjusted close, 8 percentage points over five common sessions |
| Oil | FRED Brent `DCOILBRENTEU` | FRED WTI and Yahoo `CL=F`, 45% of Brent's level. A negative WTI reading requires both WTI feeds to agree within $2. |
| Commodities | Yahoo `^SPGSCI` | GSG adjusted close, 9 percentage points over five common sessions |
| Cash | FRED `DTB3` in percent | |

These tolerances are ingestion thresholds for different instruments, fixing times and trading calendars. Reference comparisons start when the specified data is available. The job omits explicitly missing prints on sparse feeds and reports their counts. A missing required session, stale feed, malformed payload or failed required cross-check exits nonzero. The job still commits healthy markets. The two recurring NYSE-open holidays missing in Yahoo's 2016 dollar and gold files are documented as date-specific exceptions.

`UST10Y_RETURN` is a daily simple return in decimal units. It uses the previous yield for carry, modified duration and convexity, with semiannual coupons on a 10-year par bond. The first yield observation has no associated return.

### Gold as a raw futures close

Gold is the raw front-month COMEX close, `GC=F`, with no roll splice. The job stores it, and it uses the GLD adjusted close only as the cross-check. This is a deliberate choice with measured support, not a silent default:

- Yahoo publishes the continuous front-month series without the contract changes and matched settlements needed to verify a splice, so a verified `GOLD_ADJUSTED` never became available. The splice path is removed rather than left failing.
- Over 2004-11-18 to 2026-12-11 the raw series compounds at 10.45%/yr against 9.97%/yr for GLD, a 0.48 point gap that is almost entirely GLD's own 0.40%/yr fee. The residual difference in return is about 0.08 points a year.
- The raw series carries no month-end roll signature. Daily return differences against GLD average 0.10 basis points on the last two sessions of a month and 0.18 basis points elsewhere.
- The 55 basis point standard deviation of daily differences is measurement timing rather than a level drift: the futures close is 13:30 New York and the ETF's is 16:00, and those differences revert with a −0.51 one-session autocorrelation.
- The largest divergences are genuine dislocations between futures and spot, such as the September 2008 basis blowout, where the five-session difference reaches 7.1%. None of the 5,539 common sessions breaches the 8 point tolerance above.

GLD starts on 2004-11-18 and IAU on 2005-01-28, so either would move the shared window later and delay the gold evaluation start by about five years. There is no free daily gold index left: the LBMA price feed answers 403 to automated requests, FRED dropped the LBMA series, Stooq returns a bot-check page, Yahoo has no `XAUUSD=X`, and `^XAU` is the PHLX gold miners equity index rather than the metal.

## Storage and reproducibility

The job stores primary inputs, cross-check inputs and derived values in `observations.csv` under the chosen data directory. Every version records its series, observation date, value, source and UTC retrieval timestamp. Backfill and update revalidate the requested history and append changed observations. Yahoo's adjusted ETF feeds have a five-parts-per-million threshold for rounding noise across downloads. Earlier versions remain queryable. A writer lock and atomic replace protect concurrent runs.

Use `CsvStore(Path("data/raw/v03")).snapshot(observed_through, known_at=timestamp)` to select versions captured by a given time. A historical download records when the job retrieved the values. Historical publication dates and past vendor revisions need a vintage dataset.
