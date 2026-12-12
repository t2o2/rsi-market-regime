# market-regime

Daily market-regime classifier for US large-cap equities (S&P 500), with four labels:
- BULL_CALM
- BULL_VOLATILE
- BEAR_CALM
- BEAR_VOLATILE

The scope and taxonomy are defined in the Multica doc "Market Regime v1 — Scope & Regime Taxonomy Spec" (issue MARK-7).

Agents deliver work on `agent/<agent>/<issue>` branches. Chuan reviews and merges into `main`.

## Market data ingestion

Use Python 3.11 or newer on macOS or Linux. Set up the virtual environment once, then run the offline tests with `python -m pytest`.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest
```

The ingestion job uses Stooq's S&P 500 price index (`^spx`), checked against Yahoo Finance's `^GSPC`. Set `STOOQ_API_KEY` to the key issued by [Stooq's historical-data page](https://stooq.com/q/d/?s=%5Espx&get_apikey). The cross-check compares unadjusted closes on every requested NYSE session. It allows the greater of 0.10 index points or one basis point. Cboe provides VIX closes and FRED provides `BAA10Y` and `DTB3`. Use `--equity-source yahoo` on both commands to choose Yahoo explicitly for research when the Stooq key is unavailable.

```sh
market-regime-ingest backfill
market-regime-ingest update
MARKET_REGIME_LIVE=1 python -m pytest -k live_ingestion
```

The default window starts on 1990-01-02. Each run targets the latest NYSE session whose 19:00 New York time cutoff has passed. Equity and VIX must cover every NYSE session. Rates use a bond calendar, through the calendar day before the target session. This gives FRED its publication window and leaves the raw observation dates available to downstream consumers for lagged joins.

The strict backfill currently detects three NYSE sessions with no VIX close in either Cboe file (1991-03-01, 1997-01-31 and 1997-11-26). The 1999-12-31 close is available from Cboe's archive. [Cboe VIX historical data](https://www.cboe.com/tradable-products/vix/vix-historical-data)

For local research on a complete window, use an explicit `--start` and reuse it with each update.

```sh
market-regime-ingest backfill --start 1997-11-28 --equity-source yahoo
market-regime-ingest update --start 1997-11-28 --equity-source yahoo
```

Both commands support `--as-of YYYY-MM-DD` for a completed session and `--data-dir` for an independent store. Run `update` from a scheduler at or after 19:00 New York time after the initial backfill. Updates resume from the last stored market close with a 14-calendar-day overlap. Rerun a backfill to retrieve corrections outside that overlap.

The local store is `data/raw/observations.csv`. Every version records its series, observation date, value, source and UTC retrieval timestamp. A failed validation exits nonzero and leaves the previous CSV intact. Identical values from the same source retain their original retrieval timestamp. Changed values or source changes add a version.

Downstream code can use `CsvStore(Path("data/raw")).snapshot(observed_through, known_at=timestamp)` to select the latest locally observed version by date and timestamp. Historical backfills record when the data was downloaded. In particular, the backdated VIX history and the current FRED series cannot establish which values were published or available on past observation dates.
