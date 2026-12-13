# Classification

How `market-regime-classify` turns a stored history into one regime label per
market and date, with a confidence, the filtered state probabilities and a
1-month return expectation with its band. It implements §2–§3 of
[`docs/specs/v1-scope-and-regime-taxonomy.md`](specs/v1-scope-and-regime-taxonomy.md).
The library entry point is `market_regime.regime.label_market`; the command is a
thin wrapper that reads the store and writes the CSV.

## Usage

```sh
uv run market-regime-classify --data-dir data/raw/v04 --out-dir reports/labels
uv run market-regime-classify --data-dir data/raw/v04 --markets US_EQ --as-of 2020-03-02 --no-write
```

It writes `labels.csv` with one row per (date, market) in the spec's field order.
`close` is the reference series value on that row's `as_of_date`, which is spec
§3's `close` field; `UST10Y` has none, because its input is a derived daily return
rather than a price.

**Runs stop at the research cutoff.** `--as-of` defaults to the earlier of the
last completed NYSE session and 2020-12-31, so an ordinary run cannot label or
summarise the sealed verification block (2021-01-04 to 2026-12-11;
[scope spec](specs/v1-scope-and-regime-taxonomy.md) §4 and the
[evaluation loop spec](specs/self-improvement-metrics-and-evaluation-loop.md) §2.1
and §2.5). A later `--as-of` is refused, with both dates named, unless
`--include-sealed` is passed; that flag is for the daily production job and the
verifier. The run then writes records for the sealed sessions, but every
statistic it prints stops at 2020-12-31: the label summary and the latest-record
line are computed from records at or before the cutoff, and the per-market
coverage notes and the written row count are left out, because each would count
sealed sessions. A withheld market still says why, because a data hole is a fact
about the run that production needs to see, and it carries no label or return.
Both boundaries live in `market_regime.segments`, so a loader that must cut off
the same dates imports them rather than repeating the literals.

## Method

**Observation vector.** Each market is summarised daily by `x_t = [r_t, ln RV21_t]`.
`r_t` is the daily log return. `RV21_t` is the annualised realised volatility of
the trailing window, `sqrt(annualisation * mean(r^2))` — realised volatility is
defined without de-meaning, so drift inside the window does not shrink it.
`annualisation` is 252 sessions a year for every labelled market's daily
calendar, and `window` is 21 sessions. The first observation needs a full window
of returns, so nothing is back-filled.

**Model.** A separate 3-state Gaussian HMM per market, fitted to `x_t` with
full-covariance emissions. Fitting is EM from ten fixed seeds; the run with the
highest likelihood wins, so a refit on the same data gives the same model. EM
stops when every seed's relative log-likelihood gain falls below `1e-5`, or after
100 iterations, whichever comes first — the cap bounds the slow likelihood creep
of a near-degenerate state and keeps refits deterministic. Emissions are fitted
in standardised units for conditioning and converted back; EM for a Gaussian HMM
is equivariant under an invertible affine map, so that changes the arithmetic,
not the fitted model.

**Why EM is hand-written rather than `hmmlearn`.** It is not for want of the
package: `hmmlearn` installs here and was measured, and ten fixed-seed fits at
the widest walk-forward window take 0.87s against 1.44s for this implementation —
about 1.7× faster. It is not used because `hmmlearn`'s `predict_proba` returns
the smoothed posterior, which the spec forbids, so the filtered forward pass
would still be hand-written; the fitted parameters and the filter would then come
from two different implementations of the same model, and a silent disagreement
between them is exactly the class of bug this file cannot afford. Batching all
ten starts into one pass is also what keeps the gap small: a library API pays the
recursion once per start. Measured cost of a refit on this machine: 0.94s, 1.44s
and 2.58s at 1,500, 3,500 and 6,756 observations, so a full-history run of 263
refits per market takes about 20 minutes for all six in parallel.

**Walk-forward.** The model is refitted on the first session of every month on an
expanding window that ends at that session. The first fit needs 5 years of
history, which is what sets each market's "Evaluation from" date. Within a
month the parameters are fixed, and each day's state is the *filtered* probability
`p_t(s)` from data up to `t`. Smoothed probabilities are never computed: the
classifier does not expose them, because using them would look ahead.

**State naming.** Per refit, the state with the highest mean `ln RV21` is
`TURBULENT`; of the other two, the higher mean `r` is `BULL`. The rule reads only
fitted parameters, so it holds across refits without carrying state identities
forward.

**Persistence rule.** Entering `TURBULENT` happens on the first close where
`p_t(TURBULENT) >= 0.6`. Every other switch, including leaving `TURBULENT`, needs
the new state at `>= 0.6` on 3 consecutive closes. A switch into `TURBULENT` is
only ever made by that fast rule, so a sub-threshold `TURBULENT` does not
accumulate a streak. On the first labelled date the label is the argmax state.
Confidence is `p_t(published label)`, and a record sets `ambiguous` when that is
below 0.5.

**Return expectation.** Two walk-forward estimates, both from data up to `t`:

- `exp_ret_1m` is model-implied, `sum_{k=1..h} (p_t . A^k) . mu_r`, with `h` = 21
  sessions. Because the sum runs from `A^1`, day one already
  carries one transition. `ret_1m_p10` / `ret_1m_p90` are the 10th and 90th
  percentiles of 10,000 simulated paths from the same fitted model. The path seed
  is derived from the market and the date, so a published band never moves.
- `hist_ret_1m_label` is the mean realised forward 1-month return over past dates
  carrying the same published label, counting only windows that had fully elapsed
  by `t`; `hist_n_label` is that count. A label with no elapsed window yet gets an
  empty estimate and a count of 0 rather than a borrowed number.

**Missing or stale data.** A market whose store has a hole, a stale tail or an
unparseable value is withheld and reported on stderr, the other markets still
publish, and the command exits non-zero. Nothing is defaulted or forward-filled.
Sparse feeds are the exception the spec carves out: Brent has no UK-holiday
print, so a sparse market may skip sessions, but a gap longer than 10 expected
sessions or a tail more than 3 sessions behind fails it. The session rules live in
one table in `markets.py`, shared with the ingestion job, so the two cannot drift.

**Determinism and versioning.** Thresholds are a frozen `Config`. Its digest is
appended to `model_version` (`mr-v0.1.0+<digest>`), and each record carries the
`fit_date` of the refit that produced it. Reproducing a run needs the same code,
config digest and data snapshot.

## What it does not do

- **`headline_estimator` and `forecast_validated` are not set.** Both come from
  the latest MARK-4 report, so MARK-5 fills them in; guessing them here would be
  a silent default.
- **No threshold is tuned.** The numbers below are behaviour on the ingested
  history, not a fitted choice.

## Behaviour on the stored history

Statistics below cover sessions through **2020-12-31 only**. The verification
block from 2021-01-04 to 2026-12-11 is sealed
([evaluation loop spec](specs/self-improvement-metrics-and-evaluation-loop.md) §2.5),
so its outcomes stay out of this file; only `--include-sealed` labels those
sessions at all, and its printed statistics still stop at the cutoff. MARK-4
scores the sealed block in the verification store.

Run on `data/raw/v04` through 2020-12-31, model `mr-v0.1.0+287177b33b97`, 191
monthly refits per market:

| Market | First label | Records | BULL | BEAR | TURBULENT | Changes/yr (worst year) | Median regime | Regimes < 5d |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `US_EQ` | 2005-02-02 | 4007 | 1910 | 1048 | 1049 | 6.0 (2010: 10) | 26d | 2.1% |
| `UST10Y` | 2005-02-02 | 3983 | 1477 | 1671 | 835 | 5.8 (2012: 9) | 27d | 5.3% |
| `USD` | 2005-02-02 | 4005 | 1511 | 1651 | 843 | 7.4 (2016: 15) | 20d | 9.3% |
| `GOLD` | 2005-02-02 | 3934 | 1237 | 1510 | 1187 | 6.1 (2015: 12) | 24d | 4.1% |
| `OIL` | 2005-02-08 | 3919 | 1906 | 1279 | 734 | 5.3 (2020: 12) | 21d | 5.8% |
| `COMMOD` | 2005-02-02 | 4007 | 1085 | 1791 | 1131 | 7.5 (2011: 15) | 21d | 8.3% |

All six sit inside the spec's §4 B1-B4 stability targets (≤ 12 changes/year
average, ≤ 24 in any year, median regime ≥ 15 sessions, ≤ 10% of regimes shorter
than 5 sessions). Change rates and regime lengths are counted within the window,
so its final regime is truncated by the window end.

Spot-checking the pre-2021 §4 A tests on the published labels, which MARK-4 will
score properly: `US_EQ` is 100% `TURBULENT` through the GFC window and 100%
through COVID, reaching `TURBULENT` on 2020-02-25 before that window opens; 100%
`BULL` in 2017; `OIL` is 92.5% and 100% `BEAR`/`TURBULENT` in its two collapse
windows. **`US_EQ` 2013 is the one miss: 66% `BULL` against the 80% target.** The
two calm states are separated mainly by mean return, so a sharp pullback inside a
quiet year flips the label; 2013 had four of them. Thresholds are fixed in
advance, so this is reported for MARK-4 to score rather than tuned away here.

The taxonomy separates as intended: on the 2020-12-01 US equities refit, `BULL`
is +13.3%/yr at 8.7% volatility, `BEAR` +6.2%/yr at 14.7%, `TURBULENT` -7.5%/yr
at 26.9%.
