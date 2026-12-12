# market-regime

Daily market-regime inputs for US equities, US Treasury bonds, the US dollar, gold, oil, commodities and Bitcoin. The taxonomy and output contract are in the Multica doc “Market Regime v1 — Scope & Regime Taxonomy Spec” (MARK-7).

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
market-regime-ingest backfill --data-dir data/raw/v02
market-regime-ingest update --data-dir data/raw/v02
MARKET_REGIME_LIVE=1 python -m pytest -q -k live_ingestion
```

The default window starts on January 1, 2000. Gold starts on its first Yahoo futures observation on August 30, 2000. Bitcoin starts on January 1, 2013. The job targets the most recent NYSE session whose 19:00 New York cutoff has passed. Use `--as-of YYYY-MM-DD` to target an earlier completed session. Use a separate `--data-dir` for a different `--start` window or to keep an existing v0.1 store separate.

For an equity or market holiday, the job uses NYSE, SIFMA or UTC dates according to the series. The Treasury yield and cash feeds are read through the calendar day before the run. Brent uses a conservative three-NYSE-session publication allowance. The broad-dollar reference follows the Federal Reserve's weekly H.10 release. Coin Metrics `PriceUSD` dates identify the UTC interval that starts at that midnight. Its closing value is available after that interval ends, so the NYSE cutoff uses BTC through the previous UTC date and retains weekends. [Coin Metrics timestamp conventions](https://github.com/coinmetrics/docs-website/blob/master/market-data/market-data-faqs.md) · [Federal Reserve H.10 release](https://www.federalreserve.gov/releases/h10/default.htm)

## Sources and validation

| Input | Primary | Cross-check |
| --- | --- | --- |
| US equities | Yahoo `^GSPC` close | FRED `SP500`, 0.15% level tolerance in its rolling 10-year window |
| US rates | FRED `DGS10` in percent and derived `UST10Y_RETURN` | IEF adjusted close, 2.5 percentage points on five common sessions |
| US dollar | Yahoo `DX-Y.NYB` | FRED `DTWEXBGS`, 4 percentage points over five common sessions |
| Gold | Yahoo `GC=F` | GLD adjusted close, 8 percentage points over five common sessions |
| Oil | FRED Brent `DCOILBRENTEU` | FRED WTI and Yahoo `CL=F`, 45% of Brent's level. A negative WTI reading requires both WTI feeds to agree within $2. |
| Commodities | Yahoo `^SPGSCI` | GSG adjusted close, 9 percentage points over five common sessions |
| Bitcoin | Coin Metrics BTC `PriceUSD` | Yahoo `BTC-USD`, 6% level tolerance. FRED `CBBTCUSD` is a second check with a different fixing time. Divergences beyond 15% are reported. |
| Cash | FRED `DTB3` in percent | |

These tolerances are ingestion thresholds for different instruments, fixing times and trading calendars. Reference comparisons start when the specified data is available. The job omits explicitly missing prints on sparse feeds and reports their counts. A missing required session, stale feed, malformed payload or failed required cross-check exits nonzero. The job still commits healthy markets. The two recurring NYSE-open holidays missing in Yahoo's 2016 dollar and gold files are documented as date-specific exceptions.

`UST10Y_RETURN` is a daily simple return in decimal units. It uses the previous yield for carry, modified duration and convexity, with semiannual coupons on a 10-year par bond. The first yield observation has no associated return.

### Gold roll evidence

Yahoo supplies continuous closing prices without the historical contract changes and matched outgoing and incoming settlements needed to verify rolls. The job can store raw `GC=F`, but returns nonzero and withholds `GOLD_ADJUSTED` until supplied with verified evidence covering its requested gold window. Supply a UTF-8 JSON file with `--gold-rolls`. Use `start` and `through` for the verified date range. In the `rolls` array use `date` for the first session on the incoming contract, `old_previous_close` and `new_previous_close` for the two contracts' settlements on the preceding observation session, and `evidence` for the source reference. The outgoing settlement must agree with the prior continuous close. The adjustment applies forward from the roll session.

## Storage and reproducibility

The job stores primary inputs, cross-check inputs and derived values in `observations.csv` under the chosen data directory. Every version records its series, observation date, value, source and UTC retrieval timestamp. Backfill and update revalidate the requested history and append changed observations. Yahoo's adjusted ETF feeds have a five-parts-per-million threshold for rounding noise across downloads. Earlier versions remain queryable. A writer lock and atomic replace protect concurrent runs.

Use `CsvStore(Path("data/raw/v02")).snapshot(observed_through, known_at=timestamp)` to select versions captured by a given time. A historical download records when the job retrieved the values. Historical publication dates and past vendor revisions need a vintage dataset.
