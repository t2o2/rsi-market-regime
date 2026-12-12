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
