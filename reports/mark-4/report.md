# MARK-4 backtest and evaluation report

**Verdict: FAIL** — 46 of 63 gating criteria pass, 14 fail.

Failing sections: **A** (Episode alignment (gating)), **B** (Stability and turnover), **C** (Return-expectation quality). A failure is a finding: the thresholds are frozen in the policy and were not tuned against this window.

## 1. What was scored

- **Policy** `v1-epoch0` v1.0, hash `e8cc66e9f744939d`; harness `mr-harness-v1.0` `e7896e0a6dc8a2fc`.
- **Cutoff** 2020-12-31: nothing dated after it is read. Development runs from the first label to 2014-12-31, the judgment window to the cutoff, and the sealed verification block 2021-01-04 to 2026-12-11 is excluded by construction.
- **Markets** US_EQ, UST10Y, USD, GOLD, OIL, COMMOD; the v1 universe has six. Scored windows are `horizon + 1` sessions long, measured from the origin's next close, so each segment purges its last 22 sessions.

| Segment | Start | End |
| --- | --- | --- |
| warm-up (unscored fits) | 2000-01-03 | 2005-12-30 |
| development (estimator selection) | 2005-01-01 | 2014-12-31 |
| test (development + judgment) | 2006-01-03 | 2020-12-31 |
| judgment (hold-out) | 2015-01-01 | 2020-12-31 |

**Coverage per market** (test segment, non-overlapping month-end origins)

| Market | First label | Last label | Records | Eligible origins | Headline |
| --- | --- | --- | --- | --- | --- |
| US_EQ | 2005-02-02 | 2020-12-31 | 4007 | 179 | exp_ret_1m |
| UST10Y | 2005-02-02 | 2020-12-31 | 3983 | 179 | exp_ret_1m |
| USD | 2005-02-02 | 2020-12-31 | 4005 | 179 | exp_ret_1m |
| GOLD | 2005-02-02 | 2020-12-31 | 3934 | 179 | exp_ret_1m |
| OIL | 2005-02-08 | 2020-12-31 | 3919 | 179 | exp_ret_1m |
| COMMOD | 2005-02-02 | 2020-12-31 | 4007 | 179 | exp_ret_1m |

Coverage exclusions:

- GOLD: GOLD: 78 of 5284 sessions have no print and are omitted
- OIL: OIL: 336 of 5280 sessions have no print and are omitted

## 2. Pass or fail against each success criterion

### A. Episode alignment (gating) — **FAIL** (pass 5, fail 1, unavailable 0, out of window 2)

| ID | Market | Window | Value | Threshold | Status | Note |
| --- | --- | --- | --- | --- | --- | --- |
| A1 | US_EQ | 2008-09-15 to 2009-03-09 | 100.0% | 0.7000 | PASS |  |
| A2 | US_EQ | 2020-03-02 to 2020-04-09 | 100.0% | 0.8000 | PASS |  |
| A3 | US_EQ | 2022-02-01 to 2022-10-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A3 | UST10Y | 2022-02-01 to 2022-10-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A4 | US_EQ | 2013-01-01 to 2013-12-31 | 66.3% | 0.8000 | FAIL | 66.3% of 252 days carried BULL |
| A4 | US_EQ | 2017-01-01 to 2017-12-31 | 100.0% | 0.8000 | PASS |  |
| A5 | OIL | 2008-07-14 to 2008-12-31 | 92.5% | 0.7000 | PASS |  |
| A5 | OIL | 2020-03-06 to 2020-04-30 | 100.0% | 0.7000 | PASS |  |
| A-R1 | GOLD | 2008-10-01 to 2008-10-31 | 100.0% | - | reported |  |
| A-R1 | GOLD | 2013-04-01 to 2013-04-30 | 59.1% | - | reported | 59.1% of 22 days carried TURBULENT |
| A-R2 | USD | 2008-07-01 to 2008-12-31 | 81.2% | - | reported |  |
| A-R2 | USD | 2022-01-01 to 2022-12-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R3 | COMMOD | 2008-07-01 to 2008-12-31 | 100.0% | - | reported |  |
| A-R3 | COMMOD | 2014-01-01 to 2015-12-31 | 66.9% | - | reported | 66.9% of 504 days carried BEAR or TURBULENT |
| A-R4 | US_EQ | 2025-01-01 to 2025-12-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | UST10Y | 2025-01-01 to 2025-12-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | USD | 2025-01-01 to 2025-12-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | GOLD | 2025-01-01 to 2025-12-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | OIL | 2025-01-01 to 2025-12-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | COMMOD | 2025-01-01 to 2025-12-31 | - | - | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |

### B. Stability and turnover — **FAIL** (pass 29, fail 1, unavailable 0, out of window 0)

| ID | Market | Window | Value | Threshold | Status | Note |
| --- | --- | --- | --- | --- | --- | --- |
| B1 | US_EQ | 2005-02-02 to 2020-12-31 | 5.9712 | 12.0000 | PASS |  |
| B2 | US_EQ | 2005-02-02 to 2020-12-31 | 10 | 24 | PASS |  |
| B3 | US_EQ | 2005-02-02 to 2020-12-31 | 25.5000 | 15.0000 | PASS |  |
| B4 | US_EQ | 2005-02-02 to 2020-12-31 | 2.1% | 0.1000 | PASS |  |
| B5 | US_EQ | 2005-02-02 to 2020-12-31 | 100.0% | 0.9500 | PASS |  |
| B1 | UST10Y | 2005-02-02 to 2020-12-31 | 5.8455 | 12.0000 | PASS |  |
| B2 | UST10Y | 2005-02-02 to 2020-12-31 | 9 | 24 | PASS |  |
| B3 | UST10Y | 2005-02-02 to 2020-12-31 | 27.0000 | 15.0000 | PASS |  |
| B4 | UST10Y | 2005-02-02 to 2020-12-31 | 5.3% | 0.1000 | PASS |  |
| B5 | UST10Y | 2005-02-02 to 2020-12-31 | 100.0% | 0.9500 | PASS |  |
| B1 | USD | 2005-02-02 to 2020-12-31 | 7.3540 | 12.0000 | PASS |  |
| B2 | USD | 2005-02-02 to 2020-12-31 | 15 | 24 | PASS |  |
| B3 | USD | 2005-02-02 to 2020-12-31 | 20.0000 | 15.0000 | PASS |  |
| B4 | USD | 2005-02-02 to 2020-12-31 | 9.3% | 0.1000 | PASS |  |
| B5 | USD | 2005-02-02 to 2020-12-31 | 100.0% | 0.9500 | PASS |  |
| B1 | GOLD | 2005-02-02 to 2020-12-31 | 6.0969 | 12.0000 | PASS |  |
| B2 | GOLD | 2005-02-02 to 2020-12-31 | 12 | 24 | PASS |  |
| B3 | GOLD | 2005-02-02 to 2020-12-31 | 23.5000 | 15.0000 | PASS |  |
| B4 | GOLD | 2005-02-02 to 2020-12-31 | 4.1% | 0.1000 | PASS |  |
| B5 | GOLD | 2005-02-02 to 2020-12-31 | 94.0% | 0.9500 | FAIL | agreement on 3934 shared dates |
| B1 | OIL | 2005-02-08 to 2020-12-31 | 5.3482 | 12.0000 | PASS |  |
| B2 | OIL | 2005-02-08 to 2020-12-31 | 12 | 24 | PASS |  |
| B3 | OIL | 2005-02-08 to 2020-12-31 | 21.0000 | 15.0000 | PASS |  |
| B4 | OIL | 2005-02-08 to 2020-12-31 | 5.8% | 0.1000 | PASS |  |
| B5 | OIL | 2005-02-08 to 2020-12-31 | 98.1% | 0.9500 | PASS |  |
| B1 | COMMOD | 2005-02-02 to 2020-12-31 | 7.4797 | 12.0000 | PASS |  |
| B2 | COMMOD | 2005-02-02 to 2020-12-31 | 15 | 24 | PASS |  |
| B3 | COMMOD | 2005-02-02 to 2020-12-31 | 21.0000 | 15.0000 | PASS |  |
| B4 | COMMOD | 2005-02-02 to 2020-12-31 | 8.3% | 0.1000 | PASS |  |
| B5 | COMMOD | 2005-02-02 to 2020-12-31 | 98.2% | 0.9500 | PASS |  |

### C. Return-expectation quality — **FAIL** (pass 9, fail 12, unavailable 0, out of window 0)

| ID | Market | Window | Value | Threshold | Status | Note |
| --- | --- | --- | --- | --- | --- | --- |
| C1 | US_EQ | hold-out 2015-01-01 to 2020-12-31 | -0.0619 | 0.0000 | FAIL | R2_OS -0.0619 on 71 month-end origins |
| C2 | US_EQ | hold-out 2015-01-01 to 2020-12-31 | 85.9% | 0.7000 to 0.9000 | PASS |  |
| C3 | US_EQ | full window | 2.5001 | 1.5000 | PASS |  |
| C3/holdout | US_EQ | hold-out | 2.3395 | 1.5000 | reported |  |
| C1 | UST10Y | hold-out 2015-01-01 to 2020-12-31 | -0.0283 | 0.0000 | FAIL | R2_OS -0.0283 on 71 month-end origins |
| C2 | UST10Y | hold-out 2015-01-01 to 2020-12-31 | 80.3% | 0.7000 to 0.9000 | PASS |  |
| C3 | UST10Y | full window | 1.3198 | 1.5000 | FAIL | TURBULENT/BULL volatility 1.32 on 40 vs 71 months |
| C3/holdout | UST10Y | hold-out | - | 1.5000 | unavailable | needs at least 10 month-end origins per state; got 4 TURBULENT and 25 BULL |
| C1 | USD | hold-out 2015-01-01 to 2020-12-31 | -0.0106 | 0.0000 | FAIL | R2_OS -0.0106 on 71 month-end origins |
| C2 | USD | hold-out 2015-01-01 to 2020-12-31 | 84.5% | 0.7000 to 0.9000 | PASS |  |
| C3 | USD | full window | 1.2751 | 1.5000 | FAIL | TURBULENT/BULL volatility 1.28 on 36 vs 72 months |
| C3/holdout | USD | hold-out | 0.8294 | 1.5000 | reported |  |
| C1 | GOLD | hold-out 2015-01-01 to 2020-12-31 | -0.0167 | 0.0000 | FAIL | R2_OS -0.0167 on 71 month-end origins |
| C2 | GOLD | hold-out 2015-01-01 to 2020-12-31 | 83.1% | 0.7000 to 0.9000 | PASS |  |
| C3 | GOLD | full window | 1.1877 | 1.5000 | FAIL | TURBULENT/BULL volatility 1.19 on 57 vs 61 months |
| C3/holdout | GOLD | hold-out | - | 1.5000 | unavailable | needs at least 10 month-end origins per state; got 9 TURBULENT and 21 BULL |
| C1 | OIL | hold-out 2015-01-01 to 2020-12-31 | -0.0232 | 0.0000 | FAIL | R2_OS -0.0232 on 71 month-end origins |
| C2 | OIL | hold-out 2015-01-01 to 2020-12-31 | 80.3% | 0.7000 to 0.9000 | PASS |  |
| C3 | OIL | full window | 3.2126 | 1.5000 | PASS |  |
| C3/holdout | OIL | hold-out | 3.7607 | 1.5000 | reported |  |
| C1 | COMMOD | hold-out 2015-01-01 to 2020-12-31 | -0.0301 | 0.0000 | FAIL | R2_OS -0.0301 on 71 month-end origins |
| C2 | COMMOD | hold-out 2015-01-01 to 2020-12-31 | 80.3% | 0.7000 to 0.9000 | PASS |  |
| C3 | COMMOD | full window | 1.1674 | 1.5000 | FAIL | TURBULENT/BULL volatility 1.17 on 56 vs 51 months |
| C3/holdout | COMMOD | hold-out | 0.5693 | 1.5000 | reported |  |
| C1/aggregate | all | hold-out 2015-01-01 to 2020-12-31 | 0 | 4 | FAIL | 0 of 6 scored markets beat the expanding mean |
| C4 | US_EQ | full window | 0.4257 | sharpe_floor 0.3533, drawdown_cap 0.4542 | PASS |  |
| C4/holdout | US_EQ | hold-out | 0.3445 | sharpe_floor 0.5313, drawdown_cap 0.2714 | FAIL | Sharpe 0.34 vs buy-and-hold 0.58 (margin 0.05) |
| C4 | UST10Y | full window | 0.4278 | sharpe_floor 0.4263, drawdown_cap 0.1124 | reported |  |
| C4/holdout | UST10Y | hold-out | 0.4818 | sharpe_floor 0.4318, drawdown_cap 0.0860 | reported |  |
| C4 | USD | full window | -0.0960 | sharpe_floor -0.1126, drawdown_cap 0.1820 | reported |  |
| C4/holdout | USD | hold-out | 0.0925 | sharpe_floor -0.1598, drawdown_cap 0.1139 | reported |  |
| C4 | GOLD | full window | 0.3986 | sharpe_floor 0.5097, drawdown_cap 0.3568 | reported |  |
| C4/holdout | GOLD | hold-out | 0.5107 | sharpe_floor 0.5314, drawdown_cap 0.1543 | reported |  |
| C4 | OIL | full window | 0.2314 | sharpe_floor 0.1650, drawdown_cap 0.7493 | reported |  |
| C4/holdout | OIL | hold-out | -0.2181 | sharpe_floor 0.1965, drawdown_cap 0.7152 | reported |  |
| C4 | COMMOD | full window | 0.0093 | sharpe_floor 0.0827, drawdown_cap 0.5949 | reported |  |
| C4/holdout | COMMOD | hold-out | -0.5897 | sharpe_floor 0.0101, drawdown_cap 0.4367 | reported |  |

### D. Operations — **INCOMPLETE** (pass 3, fail 0, unavailable 1, out of window 0)

| ID | Market | Window | Value | Threshold | Status | Note |
| --- | --- | --- | --- | --- | --- | --- |
| D1 | all | 20-session live trial | - | 1.0000 | unavailable | needs a scheduled 20-session live trial against the 19:00 New York deadline; the research harness scores stored history and cannot run it |
| D2 | all | 54 seeded (date, market) pairs | 100.0% | 1.0000 | PASS |  |
| D3 | all | full recompute of US_EQ | 2 | 2 | PASS |  |
| D4 | all | one market's input removed | 1 | 1 | PASS |  |

## 3. Return expectation quality

The primary objective is Regime Forecast Skill: `1 - sum(CRPS_candidate) / sum(CRPS_benchmark)`, with the no-regime expanding-mean forecast as the benchmark and the spread implied by the published 10-90 band (eval loop §1.1). It is scored here on the judgment window, with the development segment reported for comparison.

| Market | RFS | Paired delta RFS | Origins | Paired days |
| --- | --- | --- | --- | --- |
| US_EQ | 0.0264 | 0.0264 | 179 | 179 |
| UST10Y | -0.0086 | -0.0086 | 179 | 179 |
| USD | 0.0103 | 0.0103 | 179 | 179 |
| GOLD | 0.0067 | 0.0067 | 179 | 179 |
| OIL | 0.0036 | 0.0036 | 179 | 179 |
| COMMOD | -0.0083 | -0.0083 | 179 | 179 |

- Aggregate RFS over markets: **0.0050**; paired delta **0.0050** with a 95% bootstrap interval [-0.0124, 0.0245] and a one-sided lower bound of -0.0098 (10000 stationary-block resamples, mean block 3 origins, seed 20260101).
- Standard error 0.0093; `z` 0.5402 against the deflated hurdle 2.4978 for N = 3 trials (both registered estimators plus the selection step). Minimum effect delta_min = 0.0050.
- Decision for this trial: **REJECT_SIGNIFICANCE** (RATCHET_NOT_APPLICABLE_EPOCH0, SIGNIFICANCE_BELOW_DEFLATED_HURDLE).
- The ratchet step is not applicable at epoch 0: there is no previous champion, and the baseline is the epoch's reference. The guardrails above are still the v1 acceptance evidence.

## 4. Diagnostics (reported, never gated)

| ID | Market | Window | Value | Unit | n |
| --- | --- | --- | --- | --- | --- |
| RFS/exp_ret_1m | US_EQ | test | 0.0264 | rfs | 179 |
| RFS/hist_ret_1m_label | US_EQ | test | 0.0109 | rfs | 179 |
| RFS/mean_only | US_EQ | test | -0.0134 | rfs | 179 |
| RFS/spread_only | US_EQ | test | 0.0341 | rfs | 179 |
| diagnostic/diebold_mariano | US_EQ | test | 1.4409 | t_statistic_hac | 179 |
| diagnostic/label_structure | US_EQ | full window | 0.0462 | ambiguous_share | 4007 |
| RFS/exp_ret_1m | UST10Y | test | -0.0086 | rfs | 179 |
| RFS/hist_ret_1m_label | UST10Y | test | -0.0304 | rfs | 179 |
| RFS/mean_only | UST10Y | test | -0.0049 | rfs | 179 |
| RFS/spread_only | UST10Y | test | -0.0018 | rfs | 179 |
| diagnostic/diebold_mariano | UST10Y | test | -0.8946 | t_statistic_hac | 179 |
| diagnostic/label_structure | UST10Y | full window | 0.0477 | ambiguous_share | 3983 |
| RFS/exp_ret_1m | USD | test | 0.0103 | rfs | 179 |
| RFS/hist_ret_1m_label | USD | test | -0.0135 | rfs | 179 |
| RFS/mean_only | USD | test | 0.0017 | rfs | 179 |
| RFS/spread_only | USD | test | 0.0097 | rfs | 179 |
| diagnostic/diebold_mariano | USD | test | 0.7679 | t_statistic_hac | 179 |
| diagnostic/label_structure | USD | full window | 0.0597 | ambiguous_share | 4005 |
| RFS/exp_ret_1m | GOLD | test | 0.0067 | rfs | 179 |
| RFS/hist_ret_1m_label | GOLD | test | -0.0417 | rfs | 179 |
| RFS/mean_only | GOLD | test | 0.0006 | rfs | 179 |
| RFS/spread_only | GOLD | test | 0.0064 | rfs | 179 |
| diagnostic/diebold_mariano | GOLD | test | 0.5638 | t_statistic_hac | 179 |
| diagnostic/label_structure | GOLD | full window | 0.0516 | ambiguous_share | 3934 |
| RFS/exp_ret_1m | OIL | test | 0.0036 | rfs | 179 |
| RFS/hist_ret_1m_label | OIL | test | -0.0106 | rfs | 179 |
| RFS/mean_only | OIL | test | -0.0181 | rfs | 179 |
| RFS/spread_only | OIL | test | 0.0185 | rfs | 179 |
| diagnostic/diebold_mariano | OIL | test | 0.1964 | t_statistic_hac | 179 |
| diagnostic/label_structure | OIL | full window | 0.0413 | ambiguous_share | 3919 |
| RFS/exp_ret_1m | COMMOD | test | -0.0083 | rfs | 179 |
| RFS/hist_ret_1m_label | COMMOD | test | 0.0067 | rfs | 179 |
| RFS/mean_only | COMMOD | test | -0.0275 | rfs | 179 |
| RFS/spread_only | COMMOD | test | 0.0171 | rfs | 179 |
| diagnostic/diebold_mariano | COMMOD | test | -0.5224 | t_statistic_hac | 179 |
| diagnostic/label_structure | COMMOD | full window | 0.0576 | ambiguous_share | 4007 |
| diagnostic/delta_rfs_year | all | 2006 | -0.0147 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2007 | 0.0267 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2008 | 0.1331 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2009 | -0.0823 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2010 | 0.0203 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2011 | 0.0112 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2012 | 0.0006 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2013 | -0.0017 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2014 | 0.0144 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2015 | -0.0421 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2016 | -0.0393 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2017 | 0.0731 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2018 | -0.0014 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2019 | -0.0076 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2020 | -0.0166 | delta_rfs | 0 |

**Paired delta RFS by calendar year (test segment)**

2006: -0.0147 · 2007: 0.0267 · 2008: 0.1331 · 2009: -0.0823 · 2010: 0.0203 · 2011: 0.0112 · 2012: 0.0006 · 2013: -0.0017 · 2014: 0.0144 · 2015: -0.0421 · 2016: -0.0393 · 2017: 0.0731 · 2018: -0.0014 · 2019: -0.0076 · 2020: -0.0166

**Headline estimator selection** (pre-2015 selection sample by default)

| Market | Chosen | RFS model (selection) | RFS historical (selection) | RFS model (test) | RFS historical (test) | Selection origins |
| --- | --- | --- | --- | --- | --- | --- |
| US_EQ | exp_ret_1m | 0.0209 | -0.0004 | 0.0076 | 0.0027 | 2474 |
| UST10Y | exp_ret_1m | 0.0167 | -0.0292 | 0.0034 | -0.0109 | 2460 |
| USD | exp_ret_1m | 0.0153 | -0.0148 | 0.0165 | -0.0089 | 2474 |
| GOLD | exp_ret_1m | 0.0051 | -0.0375 | 0.0095 | -0.0227 | 2438 |
| OIL | exp_ret_1m | 0.0396 | -0.0165 | 0.0083 | -0.0200 | 2397 |
| COMMOD | exp_ret_1m | 0.0063 | -0.0013 | -0.0053 | 0.0002 | 2474 |

Selecting on the judgment window instead would have chosen the other estimator for COMMOD. That comparison is reported, not applied: scope spec v0.6 Q9 freezes the choice on development data so the judgment window scores a frozen baseline exactly once.

**Economic usefulness (C4): strategy versus buy-and-hold**

| Market | Window | Sharpe | B&H Sharpe | Max DD | B&H max DD | CAGR | Vol | Switches | Cost (bp) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| US_EQ | full window | 0.4257 | 0.4033 | 18.0% | 56.8% | 0.0451 | 0.0835 | 47 | 5.0 |
| US_EQ | hold-out | 0.3445 | 0.5813 | 18.0% | 33.9% | 0.0408 | 0.1050 | 18 | 5.0 |
| UST10Y | full window | 0.4278 | 0.4763 | 14.0% | 14.0% | 0.0423 | 0.0753 | 10 | 5.0 |
| UST10Y | hold-out | 0.4818 | 0.4818 | 10.8% | 10.8% | 0.0394 | 0.0654 | 0 | 5.0 |
| USD | full window | -0.0960 | -0.0626 | 17.5% | 22.7% | 0.0078 | 0.0380 | 34 | 5.0 |
| USD | hold-out | 0.0925 | -0.1098 | 7.2% | 14.2% | 0.0120 | 0.0350 | 18 | 5.0 |
| GOLD | full window | 0.3986 | 0.5597 | 45.2% | 44.6% | 0.0632 | 0.1525 | 68 | 5.0 |
| GOLD | hold-out | 0.5107 | 0.5814 | 19.0% | 19.3% | 0.0689 | 0.1283 | 12 | 5.0 |
| OIL | full window | 0.2314 | 0.2150 | 76.7% | 93.7% | 0.0385 | 0.2676 | 40 | 5.0 |
| OIL | hold-out | -0.2181 | 0.2465 | 52.3% | 89.4% | -0.0803 | 0.2651 | 35 | 5.0 |
| COMMOD | full window | 0.0093 | 0.1327 | 74.6% | 74.4% | 0.0005 | 0.1618 | 94 | 5.0 |
| COMMOD | hold-out | -0.5896 | 0.0601 | 56.6% | 54.6% | -0.0920 | 0.1581 | 47 | 5.0 |

## 5. Reproducibility and evidence

- **Data manifest** `021e00a808cbf3e5f0d00dad2a3ca542560c3c4c16e62b4ab22e4d8e2b636b7a` over a snapshot whose file hash is `8b16d6fea20a784a46045e5f545822f064707701413820ec0e7e434caef1686f`. The runner refuses any store holding observations after the cutoff, so the sealed block is not read, not filtered and not scored.
- **Artifacts**: daily series `e25c0ffa2057cebf2adaa5062a00d63f08bc3167cbe0352d74b6372d52a6326c`, labels `fd096be0da07ebf2e4732e09801543a0009c422065dfb2f01b3b627c1a09104b`, payload `e59b17f6b76eae3c640116918710e8d7ad7a69a6adec0f042271421607140e30`.
- **Environment**: lockfile `c027dae6f7ed19008e86d4d95873fc225176ae75066b07fd3a9d3eda87a535df`, python 3.11.13, runtime 5521.717s.
- **Reproduce** with `market-regime-harness run --data-dir <pre-cutoff snapshot> --out-dir reports/mark-4`; `market-regime-harness report --scorecard reports/mark-4/scorecard.json` re-renders this file without rescoring.
- **D2 truncation replay**: 54 of 54 seeded (date, market) pairs reproduced their record exactly.
- **D3 determinism**: US_EQ/primary identical; US_EQ/robustness identical.
- **D4 withholding drill**: US_EQ pass (US_EQ: 5 missing session(s), first 2010-07-07, last 2010-07-13).

### What remains unproven

- **A3** US_EQ: inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it
- **A3** UST10Y: inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it
- **D1** : needs a scheduled 20-session live trial against the 19:00 New York deadline; the research harness scores stored history and cannot run it
- **Account-level isolation and signed releases** (eval loop §2.5, §3) are not part of this harness. The seal is enforced by refusing post-cutoff stores, which is a single-machine guard, not credential separation.
- **Vintage** is not modelled: the store holds one latest version per (series, date), so a revised series is replayed with its revisions rather than as originally published.
- **The trial ledger, PBO and multiple-testing acceptance** (§2.3-§2.4) are reported as not estimable: there is one epoch-0 trial here, not eight comparable trials.
