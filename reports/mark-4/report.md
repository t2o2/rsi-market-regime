# MARK-4 backtest and evaluation report

**Verdict: FAIL** — 46 of 57 gating criteria pass, 5 fail.

Failing sections: **A** (Episode alignment (gating)), **B** (Stability and turnover), **C** (Return-expectation quality). A failure is a finding: the thresholds are frozen in the policy and were not tuned against this window.

## 1. What was scored

- **Policy** `v1-epoch0` v1.0, hash `fe1a4a762427a2a1`; harness `mr-harness-v1.0` `4567813473b426e6`.
- **Cutoff** 2020-12-31: nothing dated after it is read. Development runs from the first label to 2014-12-31, the judgment window to the cutoff, and the sealed verification block 2021-01-04 to 2026-12-11 is excluded by construction.
- **Markets** US_EQ, UST10Y, USD, GOLD, OIL, COMMOD; the v1 universe has six. Scored windows are `horizon + 1` sessions long, measured from the origin's next close, so each segment purges its last 22 sessions.

| Segment | Start | End |
| --- | --- | --- |
| training (development, estimator selection) | 2005-01-01 | 2014-12-31 |
| test (judgment window) | 2015-01-02 | 2020-12-31 |

**Coverage per market** (test segment, non-overlapping month-end origins)

| Market | First label | Last label | Records | Eligible origins | Headline |
| --- | --- | --- | --- | --- | --- |
| US_EQ | 2005-02-02 | 2020-12-31 | 4007 | 51 | exp_ret_1m |
| UST10Y | 2005-02-02 | 2020-12-31 | 3983 | 50 | exp_ret_1m |
| USD | 2005-02-02 | 2020-12-31 | 4005 | 50 | exp_ret_1m |
| GOLD | 2005-02-02 | 2020-12-31 | 3934 | 45 | exp_ret_1m |
| OIL | 2005-02-08 | 2020-12-31 | 3919 | 47 | exp_ret_1m |
| COMMOD | 2005-02-02 | 2020-12-31 | 4007 | 51 | exp_ret_1m |

Coverage exclusions:

- GOLD: GOLD: 78 of 5284 sessions have no print and are omitted
- OIL: OIL: 336 of 5280 sessions have no print and are omitted

## 2. Pass or fail against each success criterion

### A. Episode alignment (gating) — **FAIL** (pass 5, fail 1, unavailable 0, out of window 2)

| ID | Market | Window | Value | Threshold | Gates | Status | Note |
| --- | --- | --- | --- | --- | --- | --- | --- |
| A1 | US_EQ | 2008-09-15 to 2009-03-09 | 100.0% | 0.7000 | yes | PASS |  |
| A2 | US_EQ | 2020-03-02 to 2020-04-09 | 100.0% | 0.8000 | yes | PASS |  |
| A3 | US_EQ | 2022-02-01 to 2022-10-31 | - | - | yes | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A3 | UST10Y | 2022-02-01 to 2022-10-31 | - | - | yes | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A4 | US_EQ | 2013-01-01 to 2013-12-31 | 66.3% | 0.8000 | yes | FAIL | 66.3% of 252 days carried BULL |
| A4 | US_EQ | 2017-01-01 to 2017-12-31 | 100.0% | 0.8000 | yes | PASS |  |
| A5 | OIL | 2008-07-14 to 2008-12-31 | 92.5% | 0.7000 | yes | PASS |  |
| A5 | OIL | 2020-03-06 to 2020-04-30 | 100.0% | 0.7000 | yes | PASS |  |
| A-R1 | GOLD | 2008-10-01 to 2008-10-31 | 100.0% | - | no | reported |  |
| A-R1 | GOLD | 2013-04-01 to 2013-04-30 | 59.1% | - | no | reported | 59.1% of 22 days carried TURBULENT |
| A-R2 | USD | 2008-07-01 to 2008-12-31 | 81.2% | - | no | reported |  |
| A-R2 | USD | 2022-01-01 to 2022-12-31 | - | - | no | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R3 | COMMOD | 2008-07-01 to 2008-12-31 | 100.0% | - | no | reported |  |
| A-R3 | COMMOD | 2014-01-01 to 2015-12-31 | 66.9% | - | no | reported | 66.9% of 504 days carried BEAR or TURBULENT |
| A-R4 | US_EQ | 2025-01-01 to 2025-12-31 | - | - | no | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | UST10Y | 2025-01-01 to 2025-12-31 | - | - | no | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | USD | 2025-01-01 to 2025-12-31 | - | - | no | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | GOLD | 2025-01-01 to 2025-12-31 | - | - | no | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | OIL | 2025-01-01 to 2025-12-31 | - | - | no | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |
| A-R4 | COMMOD | 2025-01-01 to 2025-12-31 | - | - | no | out of window | inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it |

### B. Stability and turnover — **FAIL** (pass 29, fail 1, unavailable 0, out of window 0)

| ID | Market | Window | Value | Threshold | Gates | Status | Note |
| --- | --- | --- | --- | --- | --- | --- | --- |
| B1 | US_EQ | 2005-02-02 to 2020-12-31 | 5.9712 | 12.0000 | yes | PASS |  |
| B2 | US_EQ | 2005-02-02 to 2020-12-31 | 10 | 24 | yes | PASS |  |
| B3 | US_EQ | 2005-02-02 to 2020-12-31 | 25.5000 | 15.0000 | yes | PASS |  |
| B4 | US_EQ | 2005-02-02 to 2020-12-31 | 2.1% | 0.1000 | yes | PASS |  |
| B5 | US_EQ | 2005-02-02 to 2020-12-31 | 100.0% | 0.9500 | yes | PASS |  |
| B1 | UST10Y | 2005-02-02 to 2020-12-31 | 5.8455 | 12.0000 | yes | PASS |  |
| B2 | UST10Y | 2005-02-02 to 2020-12-31 | 9 | 24 | yes | PASS |  |
| B3 | UST10Y | 2005-02-02 to 2020-12-31 | 27.0000 | 15.0000 | yes | PASS |  |
| B4 | UST10Y | 2005-02-02 to 2020-12-31 | 5.3% | 0.1000 | yes | PASS |  |
| B5 | UST10Y | 2005-02-02 to 2020-12-31 | 100.0% | 0.9500 | yes | PASS |  |
| B1 | USD | 2005-02-02 to 2020-12-31 | 7.3540 | 12.0000 | yes | PASS |  |
| B2 | USD | 2005-02-02 to 2020-12-31 | 15 | 24 | yes | PASS |  |
| B3 | USD | 2005-02-02 to 2020-12-31 | 20.0000 | 15.0000 | yes | PASS |  |
| B4 | USD | 2005-02-02 to 2020-12-31 | 9.3% | 0.1000 | yes | PASS |  |
| B5 | USD | 2005-02-02 to 2020-12-31 | 100.0% | 0.9500 | yes | PASS |  |
| B1 | GOLD | 2005-02-02 to 2020-12-31 | 6.0969 | 12.0000 | yes | PASS |  |
| B2 | GOLD | 2005-02-02 to 2020-12-31 | 12 | 24 | yes | PASS |  |
| B3 | GOLD | 2005-02-02 to 2020-12-31 | 23.5000 | 15.0000 | yes | PASS |  |
| B4 | GOLD | 2005-02-02 to 2020-12-31 | 4.1% | 0.1000 | yes | PASS |  |
| B5 | GOLD | 2005-02-02 to 2020-12-31 | 94.0% | 0.9500 | yes | FAIL | agreement on 3934 shared dates |
| B1 | OIL | 2005-02-08 to 2020-12-31 | 5.3482 | 12.0000 | yes | PASS |  |
| B2 | OIL | 2005-02-08 to 2020-12-31 | 12 | 24 | yes | PASS |  |
| B3 | OIL | 2005-02-08 to 2020-12-31 | 21.0000 | 15.0000 | yes | PASS |  |
| B4 | OIL | 2005-02-08 to 2020-12-31 | 5.8% | 0.1000 | yes | PASS |  |
| B5 | OIL | 2005-02-08 to 2020-12-31 | 98.1% | 0.9500 | yes | PASS |  |
| B1 | COMMOD | 2005-02-02 to 2020-12-31 | 7.4797 | 12.0000 | yes | PASS |  |
| B2 | COMMOD | 2005-02-02 to 2020-12-31 | 15 | 24 | yes | PASS |  |
| B3 | COMMOD | 2005-02-02 to 2020-12-31 | 21.0000 | 15.0000 | yes | PASS |  |
| B4 | COMMOD | 2005-02-02 to 2020-12-31 | 8.3% | 0.1000 | yes | PASS |  |
| B5 | COMMOD | 2005-02-02 to 2020-12-31 | 98.2% | 0.9500 | yes | PASS |  |

### C. Return-expectation quality — **FAIL** (pass 9, fail 3, unavailable 3, out of window 0)

| ID | Market | Window | Value | Threshold | Gates | Status | Note |
| --- | --- | --- | --- | --- | --- | --- | --- |
| C1 | US_EQ | hold-out 2015-01-02 to 2020-12-31 | -0.1187 | 0.0000 | no | FAIL | R2_OS -0.1187 on 51 month-end origins |
| C2 | US_EQ | hold-out 2015-01-02 to 2020-12-31 | 84.3% | 0.7000 to 0.9000 | yes | PASS |  |
| C3 | US_EQ | judgment | 1.5266 | 1.5000 | yes | PASS |  |
| C3/full | US_EQ | full window | 2.0276 | 1.5000 | no | reported |  |
| C1 | UST10Y | hold-out 2015-01-02 to 2020-12-31 | -0.0156 | 0.0000 | no | FAIL | R2_OS -0.0156 on 50 month-end origins |
| C2 | UST10Y | hold-out 2015-01-02 to 2020-12-31 | 84.0% | 0.7000 to 0.9000 | yes | PASS |  |
| C3 | UST10Y | judgment | - | 1.5000 | yes | unavailable | needs at least 10 month-end origins per state; got 4 TURBULENT and 15 BULL |
| C3/full | UST10Y | full window | 1.4553 | 1.5000 | no | reported |  |
| C1 | USD | hold-out 2015-01-02 to 2020-12-31 | -0.0169 | 0.0000 | no | FAIL | R2_OS -0.0169 on 50 month-end origins |
| C2 | USD | hold-out 2015-01-02 to 2020-12-31 | 82.0% | 0.7000 to 0.9000 | yes | PASS |  |
| C3 | USD | judgment | - | 1.5000 | yes | unavailable | needs at least 10 month-end origins per state; got 8 TURBULENT and 13 BULL |
| C3/full | USD | full window | 1.3001 | 1.5000 | no | reported |  |
| C1 | GOLD | hold-out 2015-01-02 to 2020-12-31 | -0.0359 | 0.0000 | no | FAIL | R2_OS -0.0359 on 45 month-end origins |
| C2 | GOLD | hold-out 2015-01-02 to 2020-12-31 | 80.0% | 0.7000 to 0.9000 | yes | PASS |  |
| C3 | GOLD | judgment | - | 1.5000 | yes | unavailable | needs at least 10 month-end origins per state; got 7 TURBULENT and 12 BULL |
| C3/full | GOLD | full window | 1.4818 | 1.5000 | no | reported |  |
| C1 | OIL | hold-out 2015-01-02 to 2020-12-31 | -0.0719 | 0.0000 | no | FAIL | R2_OS -0.0719 on 47 month-end origins |
| C2 | OIL | hold-out 2015-01-02 to 2020-12-31 | 83.0% | 0.7000 to 0.9000 | yes | PASS |  |
| C3 | OIL | judgment | 1.7363 | 1.5000 | yes | PASS |  |
| C3/full | OIL | full window | 1.9505 | 1.5000 | no | reported |  |
| C1 | COMMOD | hold-out 2015-01-02 to 2020-12-31 | -0.0246 | 0.0000 | no | FAIL | R2_OS -0.0246 on 51 month-end origins |
| C2 | COMMOD | hold-out 2015-01-02 to 2020-12-31 | 78.4% | 0.7000 to 0.9000 | yes | PASS |  |
| C3 | COMMOD | judgment | 1.0824 | 1.5000 | yes | FAIL | TURBULENT/BULL realised volatility 1.08 on 13 vs 16 months |
| C3/full | COMMOD | full window | 1.3819 | 1.5000 | no | reported |  |
| C1/aggregate | all | hold-out 2015-01-02 to 2020-12-31 | 0 | 4 | yes | FAIL | 0 of 6 scored markets beat the expanding mean |
| C4 | US_EQ | full window | 0.4257 | sharpe_floor 0.3533, drawdown_cap 0.4542 | yes | PASS |  |
| C4/holdout | US_EQ | hold-out | 0.3445 | sharpe_floor 0.5313, drawdown_cap 0.2714 | yes | FAIL | Sharpe 0.34 vs buy-and-hold 0.58 (margin 0.05) |
| C4 | UST10Y | full window | 0.4278 | sharpe_floor 0.4263, drawdown_cap 0.1124 | no | reported |  |
| C4/holdout | UST10Y | hold-out | 0.4818 | sharpe_floor 0.4318, drawdown_cap 0.0860 | no | reported |  |
| C4 | USD | full window | -0.0960 | sharpe_floor -0.1126, drawdown_cap 0.1820 | no | reported |  |
| C4/holdout | USD | hold-out | 0.0925 | sharpe_floor -0.1598, drawdown_cap 0.1139 | no | reported |  |
| C4 | GOLD | full window | 0.3986 | sharpe_floor 0.5097, drawdown_cap 0.3568 | no | reported |  |
| C4/holdout | GOLD | hold-out | 0.5107 | sharpe_floor 0.5314, drawdown_cap 0.1543 | no | reported |  |
| C4 | OIL | full window | 0.2314 | sharpe_floor 0.1650, drawdown_cap 0.7493 | no | reported |  |
| C4/holdout | OIL | hold-out | -0.2181 | sharpe_floor 0.1965, drawdown_cap 0.7152 | no | reported |  |
| C4 | COMMOD | full window | 0.0093 | sharpe_floor 0.0827, drawdown_cap 0.5949 | no | reported |  |
| C4/holdout | COMMOD | hold-out | -0.5897 | sharpe_floor 0.0101, drawdown_cap 0.4367 | no | reported |  |

### D. Operations — **INCOMPLETE** (pass 3, fail 0, unavailable 1, out of window 0)

| ID | Market | Window | Value | Threshold | Gates | Status | Note |
| --- | --- | --- | --- | --- | --- | --- | --- |
| D1 | all | 20-session live trial | - | 1.0000 | yes | unavailable | needs a scheduled 20-session live trial against the 19:00 New York deadline; the research harness scores stored history and cannot run it |
| D2 | all | 54 seeded (date, market) pairs | 100.0% | 1.0000 | yes | PASS |  |
| D3 | all | full recompute of COMMOD, GOLD, OIL, USD, UST10Y, US_EQ | 6 | 6 | yes | PASS |  |
| D4 | all | one market's input removed | 1 | 1 | yes | PASS |  |

## 3. Return expectation quality

The primary objective is Regime Forecast Skill: `1 - sum(CRPS_candidate) / sum(CRPS_benchmark)`, with the no-regime expanding-mean forecast as the benchmark and the spread implied by the published 10-90 band (eval loop §1.1). It is scored here on the judgment window, with the development segment reported for comparison.

| Market | RFS | Paired delta RFS | Origins | Paired days |
| --- | --- | --- | --- | --- |
| US_EQ | -0.0004 | -0.0004 | 51 | 51 |
| UST10Y | -0.0103 | -0.0103 | 50 | 50 |
| USD | 0.0115 | 0.0115 | 50 | 50 |
| GOLD | -0.0085 | -0.0085 | 45 | 45 |
| OIL | -0.0572 | -0.0572 | 47 | 47 |
| COMMOD | -0.0107 | -0.0107 | 51 | 51 |

- Aggregate RFS over markets: **-0.0126**; paired delta **-0.0126** with a 95% bootstrap interval [-0.0389, 0.0172] and a one-sided lower bound of -0.0348 (10000 stationary-block resamples, mean block 3 origins, seed 20260101).
- Standard error 0.0143; `z` -0.8835 against the deflated hurdle 2.1648 for N = 2 trials (the two registered estimators, which is what eval-loop §3 epoch 0 counts). Minimum effect delta_min = 0.0050.
- Decision for this trial: **REJECT_EFFECT** (RATCHET_NOT_APPLICABLE_EPOCH0, EFFECT_BELOW_DELTA_MIN).
- The ratchet step is not applicable at epoch 0: there is no previous champion, and the baseline is the epoch's reference. The guardrails above are still the v1 acceptance evidence.

## 4. Diagnostics (reported, never gated)

| ID | Market | Window | Value | Unit | n |
| --- | --- | --- | --- | --- | --- |
| RFS/exp_ret_1m | US_EQ | test | -0.0004 | rfs | 51 |
| RFS/hist_ret_1m_label | US_EQ | test | 0.0216 | rfs | 51 |
| RFS/mean_only | US_EQ | test | -0.0518 | rfs | 51 |
| RFS/spread_only | US_EQ | test | 0.0375 | rfs | 51 |
| diagnostic/diebold_mariano | US_EQ | test | -0.0145 | t_statistic_hac | 51 |
| diagnostic/label_structure | US_EQ | full window | 0.0462 | ambiguous_share | 4007 |
| RFS/exp_ret_1m | UST10Y | test | -0.0103 | rfs | 50 |
| RFS/hist_ret_1m_label | UST10Y | test | 0.0050 | rfs | 50 |
| RFS/mean_only | UST10Y | test | -0.0121 | rfs | 50 |
| RFS/spread_only | UST10Y | test | 0.0053 | rfs | 50 |
| diagnostic/diebold_mariano | UST10Y | test | -0.8536 | t_statistic_hac | 50 |
| diagnostic/label_structure | UST10Y | full window | 0.0477 | ambiguous_share | 3983 |
| RFS/exp_ret_1m | USD | test | 0.0115 | rfs | 50 |
| RFS/hist_ret_1m_label | USD | test | 0.0168 | rfs | 50 |
| RFS/mean_only | USD | test | -0.0093 | rfs | 50 |
| RFS/spread_only | USD | test | 0.0242 | rfs | 50 |
| diagnostic/diebold_mariano | USD | test | 0.5176 | t_statistic_hac | 50 |
| diagnostic/label_structure | USD | full window | 0.0597 | ambiguous_share | 4005 |
| RFS/exp_ret_1m | GOLD | test | -0.0085 | rfs | 45 |
| RFS/hist_ret_1m_label | GOLD | test | -0.0175 | rfs | 45 |
| RFS/mean_only | GOLD | test | -0.0154 | rfs | 45 |
| RFS/spread_only | GOLD | test | 0.0091 | rfs | 45 |
| diagnostic/diebold_mariano | GOLD | test | -0.3114 | t_statistic_hac | 45 |
| diagnostic/label_structure | GOLD | full window | 0.0516 | ambiguous_share | 3934 |
| RFS/exp_ret_1m | OIL | test | -0.0572 | rfs | 47 |
| RFS/hist_ret_1m_label | OIL | test | -0.0619 | rfs | 47 |
| RFS/mean_only | OIL | test | -0.0367 | rfs | 47 |
| RFS/spread_only | OIL | test | -0.0262 | rfs | 47 |
| diagnostic/diebold_mariano | OIL | test | -2.3777 | t_statistic_hac | 47 |
| diagnostic/label_structure | OIL | full window | 0.0413 | ambiguous_share | 3919 |
| RFS/exp_ret_1m | COMMOD | test | -0.0107 | rfs | 51 |
| RFS/hist_ret_1m_label | COMMOD | test | -0.0054 | rfs | 51 |
| RFS/mean_only | COMMOD | test | -0.0091 | rfs | 51 |
| RFS/spread_only | COMMOD | test | -0.0006 | rfs | 51 |
| diagnostic/diebold_mariano | COMMOD | test | -0.5530 | t_statistic_hac | 51 |
| diagnostic/label_structure | COMMOD | full window | 0.0576 | ambiguous_share | 4007 |
| diagnostic/delta_rfs_year | all | 2015 | -0.0589 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2016 | -0.0375 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2017 | 0.0920 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2018 | 0.0025 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2019 | -0.0227 | delta_rfs | 0 |
| diagnostic/delta_rfs_year | all | 2020 | -0.0304 | delta_rfs | 0 |

**Paired delta RFS by calendar year (test segment)**

2015: -0.0589 · 2016: -0.0375 · 2017: 0.0920 · 2018: 0.0025 · 2019: -0.0227 · 2020: -0.0304

**Headline estimator selection** (training-segment RFS, frozen before any test scoring)

| Market | Chosen | RFS model (training) | RFS historical (training) | RFS model (test) | RFS historical (test) | Training origins |
| --- | --- | --- | --- | --- | --- | --- |
| US_EQ | exp_ret_1m | 0.0209 | -0.0004 | -0.0092 | 0.0072 | 2474 |
| UST10Y | exp_ret_1m | 0.0167 | -0.0292 | -0.0116 | 0.0049 | 2460 |
| USD | exp_ret_1m | 0.0153 | -0.0148 | 0.0199 | 0.0097 | 2474 |
| GOLD | exp_ret_1m | 0.0051 | -0.0375 | 0.0160 | 0.0091 | 2438 |
| OIL | exp_ret_1m | 0.0396 | -0.0165 | -0.0248 | -0.0279 | 2397 |
| COMMOD | exp_ret_1m | 0.0063 | -0.0013 | -0.0131 | -0.0048 | 2474 |

Selecting on the judgment window instead would have chosen the other estimator for US_EQ, UST10Y, COMMOD. That comparison is reported, not applied: scope spec v0.6 Q9 freezes the choice on development data so the judgment window scores a frozen baseline exactly once.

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
- **Artifacts**: daily series `e25c0ffa2057cebf2adaa5062a00d63f08bc3167cbe0352d74b6372d52a6326c`, labels `fd096be0da07ebf2e4732e09801543a0009c422065dfb2f01b3b627c1a09104b`, payload `245d561a41cb5ee56ccc16d2b3f5d4a895ca8c2fb24c0410532165dbbc04eaf6`.
- **Environment**: lockfile `c027dae6f7ed19008e86d4d95873fc225176ae75066b07fd3a9d3eda87a535df`, python 3.11.13, runtime 5409.2s.
- **Reproduce** with `market-regime-harness run --data-dir <pre-cutoff snapshot> --out-dir reports/mark-4`; `market-regime-harness report --scorecard reports/mark-4/scorecard.json` re-renders this file without rescoring.
- **D2 truncation replay**: 54 of 54 seeded (date, market) pairs reproduced their record exactly.
- **D3 determinism**: no repeat was run.
- **D4 withholding drill**: US_EQ pass (US_EQ: 5 missing session(s), first 2010-07-07, last 2010-07-13).

### What remains unproven

- **A3** US_EQ: inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it
- **A3** UST10Y: inside the sealed verification block 2021-01-04 to 2026-12-11; the research harness does not read it
- **C3** UST10Y: needs at least 10 month-end origins per state; got 4 TURBULENT and 15 BULL
- **C3** USD: needs at least 10 month-end origins per state; got 8 TURBULENT and 13 BULL
- **C3** GOLD: needs at least 10 month-end origins per state; got 7 TURBULENT and 12 BULL
- **D1** : needs a scheduled 20-session live trial against the 19:00 New York deadline; the research harness scores stored history and cannot run it
- **Account-level isolation and signed releases** (eval loop §2.5, §3) are not part of this harness. The seal is enforced by refusing post-cutoff stores, which is a single-machine guard, not credential separation.
- **Vintage** is not modelled: the store holds one latest version per (series, date), so a revised series is replayed with its revisions rather than as originally published.
- **The trial ledger, PBO and multiple-testing acceptance** (§2.3-§2.4) are reported as not estimable: there is one epoch-0 trial here, not eight comparable trials.
