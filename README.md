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

## Project status and roadmap

v1 is under active development. The data layer, the raw feed library and the
classifier are implemented; the backtest and evaluation harness, the daily signal
output and the dashboard are in progress. The goal and the order of the
milestones are in [`GOAL.md`](GOAL.md); the detailed acceptance tests are in
[spec §4](docs/specs/v1-scope-and-regime-taxonomy.md#4-success-criteria-v1-acceptance-tests-scored-by-mark-4).

## Docs

- [v1 scope and regime taxonomy](docs/specs/v1-scope-and-regime-taxonomy.md) —
  universe, regime definitions, output contract and acceptance tests.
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
