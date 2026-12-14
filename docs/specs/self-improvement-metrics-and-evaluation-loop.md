# Market Regime — Self-Improvement Metrics & Evaluation Loop Spec

> Imported from Multica doc `e2a27262-d123-4db3-9247-c4139023e7d2` (revision 14) on 2026-12-12. This file is now the source of truth.

**Status** · draft for review | **Owner** · project maintainer | **Issue** · MARK-8 | **Harness** · MARK-4 | **Verification** · MARK-24 | **Version** · 0.4 (2026-12-13)

The system pre-registers and tests changes to published per-regime return forecasts. A Reviewer agent checks for leakage before the test champion advances. An isolated verifier evaluates each production nominee on a sealed time window. The ledger drives the next research iteration and tracks verified improvement for the owner.

## 0. Decisions and scope alignment

- **Evaluation** uses three chronological segments. Training is for exploration, test is for candidate selection, and sealed verification gates production promotion. Defaults (MARK-16): training from each market's first label through 2014-12-31, test 2015-01-01 through 2020-12-31, verification from 2021-01-04 (§2.1). Scope v0.6 §4 states the same segments.
- **Operations** run unattended under a versioned policy. The Reviewer agent checks candidates, and the verifier and deployment service enforce the release gates. The owner sets policy changes. This supersedes the per-promotion approval and owner-only hold-out access in the original MARK-8 description.
- **Flexible defaults** The initial horizon remains 21 NYSE trading sessions. Split dates, supported horizons, trial budgets, and thresholds are configurable in the evaluation policy and fixed during a run. The first market remains `US_EQ`, with equal weighting as MARK-2 adds eligible markets. The data budget is $0.
- **Scope alignment (resolved in MARK-16).** Scope v0.6 selects the headline estimator on pre-2015 data (this spec's training segment), judges C1–C4 on 2015-01-01 to 2020-12-31 (this spec's test segment), and leaves 2021-01-04 to 2026-12-11 to sealed verification (§2.5). The v1 verdict is the first test scoring of the frozen epoch-0 baseline. Later test results are selection evidence.
- **The historical block is spent once, now, on the current model (owner decision, 2026-12-13; MARK-24).** The model is frozen at a named commit (the epoch-0 baseline). There is no candidate/incumbent pair, so the block scores it against the **no-regime forecast** RFS already uses as its benchmark (§1.1). The gate is `RFS > 0` with a one-sided 95% stationary-block bootstrap lower bound above zero, together with the applicable absolute criteria of §3 step 1 (A3 where the market is eligible). Later checks use the forward 504-session blocks §2.5 already defines.
- **Publication follows completion, not success.** The dashboard is published once this check has completed, whether it passes or fails. The result — pass/fail, scores and intervals — goes only to the owner, in a private report on the owner's machine. It is never published on the site, committed to the repo, quoted in an issue comment or placed in any agent's context.
- **The marker, not the result, unseals the window.** This replaces "stays sealed" in `GOAL.md`: *the sealed window (2021-01-04 to 2026-12-11) stays sealed until its one-time verification completes and its marker is on `main`; its results stay private to the owner.* The marker `verification/<block_id>.json` records completion only and carries no score and no verdict.
- **Research stays capped at 2020-12-31.** Using the window for research needs a separate owner decision.

## 1. Scorecard

**Notation**


| Symbol | Meaning                                                                                                              |
| ------ | -------------------------------------------------------------------------------------------------------------------- |
| *m*    | Market. The loop set starts as {`US_EQ`}.                                                                            |
| *t*    | Run date: the NYSE trading day.                                                                                      |
| *h*    | Horizon: 21 trading days (scope spec §3, **ASSUMPTION** initial configurable default)                                 |
| *y\_t* | Realised forward log return from the *t*+1 close over *h*. It is actionable at *t*+1, as in scope spec C4.           |
| *K\_t* | The forward windows that had fully elapsed by *t*: `{s : s+1+h ≤ t}`                                                 |
| *L\_t* | Published label for *t* (filtered probabilities, persistence rule). It is never smoothed.                            |


### 1.1 Primary objective: Regime Forecast Skill (RFS)

RFS scores **exactly what users read** on each record: the headline estimate and its band.

- **Candidate forecast:** `N(m_t, s_t²)`, where:
   - `m_t` is the headline estimate (`exp_ret_1m` or `hist_ret_1m_label`, set by `headline_estimator`)
   - `s_t = (ret_1m_p90 − ret_1m_p10) / 2.5631`, the Gaussian spread implied by the published 10–90 band. The only published band is the HMM simulation band, so `s_t` comes from it **even when the headline is `hist_ret_1m_label`** (**ASSUMPTION**: the scope spec does not define a band for the historical estimator).
- **Benchmark, the no-regime forecast:** `N(μ₀(t), σ₀(t)²)`. This is the mean and standard deviation of `{y_s : s ∈ K_t}`, scope spec §2's expanding historical mean.
- **Score:** Gaussian CRPS (Gneiting &amp; Raftery 2007, *JASA* 102:359). With `z = (y − μ)/σ`:
   > `CRPS(μ, σ; y) = σ · [ z·(2Φ(z) − 1) + 2φ(z) − 1/√π ]`
- **Per market and scoring set T:** `RFS_m(T) = 1 − Σ_t CRPS_cand / Σ_t CRPS_0`
- **Headline:** `RFS = mean over the loop markets of RFS_m`, equally weighted.

**ASSUMPTION:** the Gaussian approximation. The 10,000 simulated paths allow an exact sample CRPS, which would require a new evaluation policy and a comparable benchmark.

**Why this objective:**

1. **It is the owner's "per-regime return forecast", scored as published.** Optimising a forecast the dashboard doesn't show would be a design hole.
2. **CRPS is strictly proper.** It rewards an accurate point estimate (what C1's R²\_OS measures) and an honest band (what C2's coverage measures) in a single number. A forecast cannot game it by misstating its distribution.
3. **It uses every scored day.** Max drawdown is set by two or three episodes; optimising it would fit 2008 and 2020.
4. **It works for any market**, and the paired daily differences make the test statistic straightforward (§2.4).

**Caveat:** at a 21-day horizon the expected return is small next to the spread, so most of ΔRFS will come from the band (volatility timing) rather than the mean. The mean-only decomposition (§1.3) and the C1 guardrail (G8) are what watch the "return" part, and C1 cannot get worse under the ratchet.

**Point-in-time:** `m_t`, `s_t`, μ₀ and σ₀ use only data ≤ *t*. Any estimator that is fitted on forward returns uses only *K\_t*.

### 1.2 Guardrails

**The ratchet rule.** A candidate must pass every absolute threshold that the current champion passes. Where the champion fails a threshold, the candidate must be **no worse** on it. The epoch-0 baseline can therefore enter the loop even if, for example, it fails C1, and no accepted change can make a failing metric worse. For a two-sided range such as C2's 70–90%, "no worse" means the distance from the range does not grow.

Guardrails are evaluated per loop market on the windows listed below. Verification versions run inside the verifier on the assigned block.


| ID  | Metric (scope spec v0.2 §4)                                                                                                                        | Threshold                                                | Window                                                                                          |
| --- | -------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| G1  | Episodes: A1 GFC, A2 COVID, A4 2013 and 2017, A5 `OIL`                                                                                             | As in scope spec §4                                      | Visible. A3 (2022) is scored on initial verification for applicable markets. |
| G2  | Stability B1–B4: mean and max label changes per year, median duration, share of regimes &lt; 5 days                                                | ≤ 12; ≤ 24; ≥ 15 days; ≤ 10%                             | Visible                                                                                         |
| G3  | Robustness: each tunable scalar ±10%, or the adjacent grid point (e.g. the 0.6 switch threshold, the 3-close rule)                                 | G1 and G2 still pass, and median ΔRFS\_test ≥ 0          | Test                                                                                            |
| G4  | Seed robustness B5. Refit stability: label agreement between consecutive monthly refits over the prior 36 months.                                  | ≥ 95%; ≥ 0.85 (**ASSUMPTION**)                           | Visible                                                                                         |
| G5  | Confidence is informative: P(label unchanged at *t*+10, given the top confidence tercile) − P(label unchanged at *t*+10, given the bottom tercile) | ≥ 0.10 (**ASSUMPTION**)                                  | Visible                                                                                         |
| G6  | No look-ahead (D2): recompute on data truncated at 50 seeded dates                                                                                 | 100% match                                               | Visible                                                                                         |
| G7  | Determinism (D3) and runtime                                                                                                                       | Byte-identical; daily run ≤ 5 min; scorecard ≤ 30 min    | —                                                                                               |
| G8  | Forecast quality: C1 R²\_OS (non-overlapping month-ends); C2 band coverage; C3 volatility ratio `TURBULENT`/`BULL`                                 | &gt; 0; 70–90%; ≥ 1.5×                                   | Test                                                                                            |
| G9  | Economic usefulness (C4, `US_EQ`)                                                                                                                  | Sharpe ≥ buy-and-hold − 0.05, and max drawdown cut ≥ 20% | Visible                                                                                         |
| G10 | Regimes carry information                                                                                                                          | RFS\_m &gt; 0 on training and on test                    | Training, Test                                                                                  |
| G11 | Admissibility and integrity                                                                                                                        | Pass (Reviewer agent check)                              | —                                                                                               |


**G11 covers four checks:**

- every input series is in the MARK-2 catalogue with its publication lag
- the forecast is a function of the regime model's output (state probabilities and per-state or per-label statistics), so the loop can't swap in a regime-free return model
- no calendar dates are hard-coded
- candidate changes are limited to approved classifier and feature interfaces. The pinned evaluation policy controls the harness, thresholds, splits, verification credentials and ledger history.

### 1.3 Diagnostics (reported, never optimised or gated)

- **The per-regime return table:** μ\_k and σ\_k (annualised), bootstrap 90% CIs, and *n\_k*, per market.
- **RFS of both estimators** (model-implied and historical), whichever one is the headline.
- **RFS decomposition:**
   - mean-only: candidate *m*, benchmark *s*
   - spread-only: benchmark *m*, candidate *s*
- **Per-year ΔRFS**, and training-vs-test ΔRFS.
- **Diebold–Mariano statistic** with Newey–West HAC at lag *h*.
- **Label structure:** frequencies, transition matrix, durations, agreement and confusion against the champion, the ambiguous share, and confidence ECE.
- **Crisis timing:** from peak to the first `TURBULENT` label, and from exit to trough.
- **Reported episodes:**
   - visible: 2000–02, 2011, 2015–16, 2018 and the non-gating `GOLD`, `USD` and `COMMOD` windows that end by 2020-12-31 (scope §4)
   - sealed verification only: `USD` in 2022 and the 2025 tariff shock
- **C4 strategy:** CAGR, volatility, Sortino, Calmar, switch costs, and the probabilistic Sharpe ratio (Bailey &amp; López de Prado 2012, *J. Risk* 15(2)).
- **Model facts:** parameter count and runtime.

## 2. Overfitting defence

### 2.1 Chronological data split


| Segment          | v1 dates (all six markets)                  | Use and access                                                                                                                          |
| ---------------- | ------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------- |
| Warm-up          | Each input's first observation (2000) to the first 5-year fit (scope §2) | Point-in-time HMM initialisation. Excluded from scores. |
| **Training**     | First label (2005-02-02) through 2014-12-31 | Fit and explore. Proposers and Engineers can inspect data and trial details.                                                            |
| **Test**         | 2015-01-02 through 2020-12-31               | Score the frozen epoch-0 baseline once for the v1 verdict. Later, rank pre-registered variants and advance the test champion using test scorecards as selection evidence. |
| **Verification** | Initial block 2021-01-04 through 2026-12-11 | Sealed historical replay. One frozen candidate and comparator per block. Later blocks use forward shadow forecasts.                     |


The v1 split applies to all six markets. The testing loader cuts off all raw series at 2020-12-31. Market boundaries use the first and last eligible sessions on the NYSE calendar, so the first test session is 2015-01-02. Research scores, reports and logs stop at 2020-12-31. 'Full window' means first label through 2020-12-31. **ASSUMPTION** Require 252 eligible forecast origins in each applicable historical segment as an initial coverage floor. Short-history markets can produce diagnostics before entering the aggregate comparison. Register and report coverage exclusions before candidate scoring.

Pre-register the universe, source manifests, horizon, segment boundaries, coverage floors, gates, budgets and harness version in the evaluation policy. Validate the boundaries per calendar and score each pair on the same policy. Archive previous results with their policy hash. Changes require the owner's approval outside routine runs. A horizon change also updates target construction, purging, coverage and horizon-dependent success criteria before use. A finalized verification block stays spent under future policies.

### 2.2 Walk-forward and boundary purging

- Refit monthly on an expanding point-in-time window under the frozen policy. Candidate and comparator see the same available inputs and score on the same dates. Matured outcomes may feed later expanding estimates and automatic walk-forward refits under the pre-registered rules. The headline estimator, thresholds, costs and scoring rules are frozen before the first test scoring of the baseline. Candidate design and parameter selection stay frozen within each trial.
- An origin is eligible only when it and its whole target lie inside the same segment. Purge boundary-crossing outcomes and any training labels whose end timestamp is after the applicable fit timestamp. Trailing features can use earlier history. With the v1 horizon, the final 22 NYSE sessions have outcomes beyond the segment end. Apply the same timestamp rule to forward verification and scope return tests.
- Use effective availability timestamps and released vintages where available. A content hash identifies a snapshot. Record source-vintage gaps and bar features with unverifiable inputs from promotion. Register each market and instrument mapping as of eligibility, including missing or discontinued series. The Reviewer audits those exclusions for survivorship bias.

### 2.3 Trial ledger

- **Format:** an append-only `trials.jsonl` with one record per training or test run. Verification keeps its own restricted audit log. A correction is a new record with `supersedes` set; nothing is ever edited.
- **Artefacts:** each trial stores its daily series (date, market, label, probabilities, `m_t`, `s_t`, y, and the three CRPS values) so that PBO and the deflation can be recomputed at any time.
- **The trial count N** includes both epoch-0 estimator trials on training and the test records with a computed primary in the same test data family. Count prior variants on overlapping windows, including across horizons, data revisions and market additions that reuse test history.
   - It **never resets** between epochs. A fresh count requires previously unseen, disjoint test data under a new policy. Estimate the reference z distribution from comparable trials under the active policy.
   - Deduplicate the same candidate artifact, config, scoring policy and data snapshot. A new comparator can generate a new ledger row without adding an identical candidate to N.
   - A trial later marked INVALID still counts.
- **Selections are trials.** The headline-estimator choice, grid points and any "pick the best of" step each count.

### 2.4 Multiple-testing-adjusted acceptance

**Paired improvement series** per market, on test days:

> `d_t = (CRPS_champ − CRPS_cand) / mean(CRPS_0)`

The headline ΔRFS averages these across the loop markets.

**Standard error:** a stationary block bootstrap (Politis &amp; Romano 1994, *JASA* 89:1303).

- Blocks of dates are resampled jointly across markets.
- Mean block length 63 days.
- B = 10,000.
- The seed is fixed.

Then `z = ΔRFS / se`.

**Deflated hurdle**, adapted from the deflated Sharpe ratio (DSR; Bailey &amp; López de Prado 2014, *JPM* 40(5):94):

- `σ_z` = the sample standard deviation of comparable test trials' `z_ref` against the frozen epoch-0 reference, including the candidate under evaluation. Use 1 for fewer than five comparable z values.
- With γ = 0.5772, `E_N = (1−γ)·Φ⁻¹(1−1/N) + γ·Φ⁻¹(1−1/(N·e))`, and `E_1 = 0`.
- **Accept only if `z ≥ z* = σ_z·E_N + 1.645`.**

With σ\_z = 1, z\* is:


| N   | 1    | 5    | 10   | 30   | 100  | 200  |
| --- | ---- | ---- | ---- | ---- | ---- | ---- |
| z\* | 1.65 | 2.84 | 3.22 | 3.72 | 4.18 | 4.41 |


This is consistent with the t &gt; 3 hurdle in Harvey, Liu &amp; Zhu (2016, *RFS* 29:5). For a fixed σ\_z, the hurdle rises with trial count (§4).

**Probability of backtest overfitting** (PBO; Bailey, Borwein, López de Prado &amp; Zhu 2017, *J. Comp. Finance* 20(4)):

- Compute CSCV over unique comparable trials' paired loss differences against the frozen reference, on a common test calendar with S = 16 chronological blocks. Require eight comparable trials.
- Production promotion requires PBO ≤ 0.3 when it is estimable.
- PBO &gt; 0.5 pauses the loop.

**Minimum effect:** `δ_min = max(0.005, 0.1 × RFS_test of the reference champion)`, frozen per epoch.

The PBO limits and δ\_min are **ASSUMPTION** pending baseline measurement. Test reuse and adaptive proposals make the deflated hurdle and PBO screens heuristic. Verification supplies the independent check. Report PBO as unavailable below eight comparable trials.

### 2.5 Sealed verification

- Only an isolated verifier service account reads verification data. It executes reviewed artifacts offline with read-only, as-of inputs and fixed output fields. It provides the candidate no credentials, persistent writable storage or access to research outputs. The research ledger and prompts omit verification outcomes, metrics and rows. Public historical events may already be known to proposers. Forward blocks score timestamped shadow forecasts.
- **ASSUMPTION** The first verification opportunity uses the historical block once. Schedule later opportunities in successive, disjoint blocks of 504 US\_EQ sessions. Freeze the block, policy and candidate/comparator hashes before the first forecast origin. If there is no eligible nominee at the cutoff, skip that opportunity. Store shadow forecasts at generation and score after the included targets mature. Apply the same time interval on each eligible market's calendar.
- Reserve one candidate–comparator pair per block in a durable transaction. Interrupted executions may retry the identical pair, snapshot and policy under the same reservation. Finalize a block once. Failure, insufficient coverage or a failed gate leaves the incumbent active. The next nomination uses a new block.
- The verifier sends a signed decision to deployment and writes a restricted audit report for the owner. The research loop advances its own test champion from test results. Repeated adaptive decisions on the same hold-out can compromise inference even when the rows stay hidden. [Dwork et al., The Reusable Holdout](https://pubmed.ncbi.nlm.nih.gov/26250683/)

**The one-time historical check (MARK-24).** The first opportunity is the historical block 2021-01-04 to 2026-12-11, and it is spent once. The harness implements it as two operator commands; the runbook is §8.

- **Reserve first.** `market-regime-harness reserve` writes a reservation record *before any sealed row is read*. It freezes the block dates, the policy digest, the model artifact (commit and config), and the benchmark and gate definitions. It reads no observation, so it runs before the store is ingested.
- **Then verify.** `verify --reservation <id>` refuses a missing reservation, a reservation whose recorded hashes no longer match the code that would run it, a block that already has a completion marker, and a second reservation for the same block. Only after those checks does it read the store, and it reads it with the block's own end date as the cutoff. A retry of the same reservation after a crash is allowed and reproduces the report byte for byte; a completed block refuses a rerun.
- **Only this command scores sealed rows.** `provision` still reads a mixed store only to drop its sealed rows, and every research command still refuses a store that holds them.
- **The result stays private.** The full report goes to `--report-dir`, which must lie outside every git working tree. Standard output and error carry only the report path, the marker path and the block's two dates: no score, no interval, no pass/fail, no row count and no date inside the block.
- **The marker holds no result.** `verification/<block_id>.json` records the block id, its start and end, the reservation id, the policy digest, the artifact hash, the completion timestamp, the report's sha256 and `"status": "complete"`. It carries no score and no pass/fail. A failed or invalid check completes too: the marker is written, the results stay private, and the baseline stays in place.
- **The marker on `main` is what unseals the window** for the publication of its labels and prices (MARK-26). The report itself is never published.

## 3. Acceptance rule (mechanical; no override)

The candidate C is compared with the test champion K on common scored days. The decision is taken at the **first failing step**:


| Step           | Check                                                                                                                         | On failure                                               |
| -------------- | ----------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| 0 Valid        | The run completes, G6, G7 and the automated parts of G11 pass, and the ledger record is written                               | `INVALID` (it still counts)                              |
| 1 Guardrails   | G1–G10 pass under the ratchet rule                                                                                            | `REJECT_GUARDRAIL`                                       |
| 2 Effect       | `ΔRFS_test ≥ δ_min`                                                                                                           | Go to the simplification path, otherwise `REJECT_EFFECT` |
| 3 Significance | `z ≥ z*(N)`                                                                                                                   | `REJECT_SIGNIFICANCE`                                    |
| 4 Consistency  | `ΔRFS_train ≥ −δ_min` (markets with a training segment), and ΔRFS &gt; 0 in a strict majority of eligible test calendar years | `REJECT_CONSISTENCY`                                     |
| —              | All pass                                                                                                                      | `ACCEPT`: Reviewer can advance C to test champion        |


**Simplification path:** returns `ACCEPT_SIMPLER` when all of the following hold:

- C has strictly fewer parameters than K
- the one-sided 95% bootstrap lower bound of ΔRFS\_test is ≥ −δ\_min
- `ΔRFS_train ≥ −δ_min`
- all guardrails pass

**Tie-break** within a batch, by these keys in order:

1. higher deflated probability `Φ(z − σ_z·E_N)`
2. fewer parameters
3. fewer label changes per year
4. earlier ledger timestamp

If a losing candidate is reconsidered, rerun it against the new champion. Deduplicate identical model evaluations when counting selection trials.

**Epoch 0.** Use the MARK-3 HMM as the test reference. Choose its headline estimator per market by training RFS from the two registered estimators, and freeze it before any test scoring. Count both trials. Both estimators use the same HMM band `s_t` (§1.1), so the proper score compares their point estimates.

### Automated production gate

Nominate the current reviewer-approved test champion at the scheduled cutoff if its artifact differs from the incumbent. Freeze the exact candidate and incumbent artifacts. The verifier applies the following checks in order.

1. Confirm the reserved block, artifacts, leakage verdict and signed policy. Require sufficient point-in-time coverage and all applicable integrity and absolute release criteria. Evaluate A3 on the historical block where the corresponding market is eligible. Named episodes outside a forward block are recorded as out of window. Use 20 trading days of production-like shadow logs for operational freshness. A US\_EQ-only evaluation supports a US\_EQ rollout while the six-market scope check remains pending. For the C4 release gate, the verifier uses both the frozen pre-verification history and the assigned verification block. The v1 C4 verdict uses the research windows defined in scope §4. The research ratchet applies to test selection only.
2. Require `ΔRFS_verification ≥ δ_min` with a one-sided 95% stationary-block bootstrap lower bound above zero. Use common score dates, fixed bootstrap settings and the frozen candidate–incumbent pair. **ASSUMPTION** This is the initial practical and statistical release hurdle. A missing or degenerate estimate waits for the next opportunity.
3. Require PBO ≤ 0.3 when at least eight comparable test trials exist. Below that count, record `NOT_ESTIMABLE` and rely on the verification gate.
4. Publish a signed decision. Deploy a verified candidate by swapping the registry pointer against the expected incumbent with the frozen artifact hash. Score and deploy that exact artifact. If the incumbent changed during shadow verification, record a stale comparison and keep the current production version.

**ASSUMPTION** For first release, use the no-regime forecast as the RFS comparator and require the same release gates, including positive skill. A failed first release leaves the baseline available for research and the release state pending. Once the policy is active, each release is fully unattended.

**First release, on the historical block (MARK-24).** For v1 there is no candidate–incumbent pair: the release gate compares the frozen epoch-0 baseline with the no-regime forecast. The reserved block passes when all of the following hold:

1. every market in the loop set has at least 252 eligible forecast origins (§2.1's coverage floor);
2. `RFS > 0`, with the one-sided 95% stationary-block bootstrap lower bound of the §2.4 paired series above zero;
3. A3 (the 2022 rate shock) passes on the block for each market it covers, where that market is eligible.

Anything else is recorded as `FAIL`, and a market that could not be labelled or scored makes the run `INVALID`. Either way the check is complete and the block is spent, and the result appears only in the private report (§2.5). A pass changes no pointer: there is no separately credentialed deployment target yet, so the verified baseline remains the production model, and the dashboard publishes the window once the marker is on `main`.

**Version and rollback.** Research champions carry artifact and config hashes. Production uses `mr-vMAJOR.MINOR.PATCH`. A taxonomy or universe change requires a scope revision. Minor versions are verified model promotions, and patches are data corrections recorded with a new snapshot. The deployment registry records policy, candidate, prior version, verification receipt, artifact hash and timestamps. Promotion and rollback are idempotent and preserve published history. The Engineer's runner automatically restores the prior version after two consecutive operational failures in a new release's first 20 live sessions and records the cause. Performance alerts go to the restricted report and pause new releases when an integrity gate fails.

## 4. Unattended improvement loop


| Step                  | Owner                           | Action                                                                                                                                                                                                                   |
| --------------------- | ------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 1. Propose            | Quant Researcher agent          | Read the training/test ledger. Pre-register the hypothesis, source and family tags, expected mechanism, policy and ≤ 5 variants.                                                                                         |
| 2. Implement          | Engineer agent                  | Implement and test the registered changes on an isolated branch. Score exactly that grid.                                                                                                                                |
| 3. Decide             | Harness                         | Persist the scorecards, test decision and reason codes.                                                                                                                                                                  |
| 4. Review             | Reviewer agent                  | Review `ACCEPT` and `ACCEPT_SIMPLER` for leakage, availability, universe eligibility, candidate boundaries and ledger completeness. On pass, advance the test champion atomically. On failure, mark the trial `INVALID`. |
| 5. Continue           | Orchestrator                    | A final ledger event generates the next iteration and refreshes the report. Persist the event and retry it idempotently after restarts.                                                                                  |
| 6. Verify and release | Verifier and deployment service | At block cutoff reserve the eligible test champion, score it under §2.5, and apply §3. Historical verification runs on the isolated snapshot. Subsequent verifications use mature shadow forecasts.                      |
| 7. Monitor            | Release monitor                 | Report release health and rollback automatically on the defined operational trigger.                                                                                                                                     |


The next hypothesis uses test-only evidence such as poor regime-specific forecast skill and the outcomes of prior hypothesis families. The owner's read-only progress report includes verification and release outcomes. Separate access keeps those outcomes out of proposer context. Candidate code cannot modify evaluation policy, metrics, thresholds, splits or ledger history.

Each iteration records the hypothesis, code and policy hashes, tested variants, paired scores, verdicts, reviewer outcome, runtime and cost. **ASSUMPTION** Keep the training/test ledger on the dedicated append-only `ledger` branch and keep verification results in a separately permissioned store. Orchestration subscribes to terminal ledger events, with a durable Multica wakeup as one possible implementation. MARK-4 outputs the event contract. Wiring the workers, credentials, scheduler and release monitor is a proposed implementation follow-up.

**ASSUMPTION** End a research epoch after 30 test trials, 10 consecutive iterations without acceptance, or cumulative gain below 2·δ\_min across the last three accepts. Record the report and start the next epoch automatically with the same trial count. At N ≥ 100, prioritise new admissible information or families and label the test as saturated. PBO &gt; 0.5, two failed forward comparisons with negative ΔRFS, or an acceptance rate above 50% after ten trials triggers an integrity pause in the affected lane. Rate and PBO checks are screens. Resume automatically only after the Reviewer and pinned checks establish the recorded recovery conditions, such as repaired isolation, or after a scheduled fresh verification block clears a release-only pause. Persistent failures stay parked with a reason. A full or immature verification queue leaves research running and the production pointer stable.

## 5. Requirements for MARK-4


| ID  | Engineer deliverable                                                                                                                                                                                                                               |
| --- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| R1  | `harness score --candidate <cfg> --champion <id> --split {train,test} --policy <id>` writes a versioned scorecard and the immutable daily artifact. Terminal decision codes drive orchestration.                                                   |
| R2  | A separate verifier runs `verify --reservation <id>`. Enforce account and snapshot isolation, hash matching, one release decision per block and idempotent retries. Store metrics in the restricted audit record and send a signed release result. |
| R3  | SHA-256 source and availability manifests. A cutoff-aware loader rejects later series even when accessed through a candidate feature. Apply split, horizon and maturity checks to all inputs and scores.                                           |
| R4  | Derive deterministic seeds from the pinned policy and config, with shared split-level seeds for paired comparisons and fixed defaults for common benchmarks. Use common resamples for the paired comparison. Record seed, ordering and lockfile.   |
| R5  | Verify date-truncation invariance, target purging and same-date pairing per market. Compute all §1 metrics, §2 screens and §3 gates, with explicit missing and out-of-window results.                                                              |
| R6  | Record all unique scored variants and corrections. Make test champion updates and block reservations atomic. Keep forecast data, audit logs and release outputs outside the research role.                                                         |
| R7  | Render the reproducible MARK-4 report from JSON and support report generation with one command. Include success criteria and publish the time series in §6.                                                                                        |
| R8  | Parameterise horizons, calendars, markets and labels through the policy. Compare only matched policy versions and report coverage and data-vintage limitations.                                                                                    |
| R9  | Record and enforce permitted candidate code paths and the pinned harness. Return `INVALID` for changes to policy, harness, data access or ledger integrity.                                                                                        |
| R10 | Emit one ordered terminal event per trial with idempotency key and candidate artifact reference. On invalid, stale, incomplete, or unsigned verification, leave the release pointer untouched.                                                     |


**Scorecard contract.** Ship a JSON Schema Draft 2020-12 schema and valid examples. The types below are required in the research scorecard. Use `null` plus a reason code for unavailable metrics.


| Field group     | Required fields and types                                                                                                                                                                                                                                                                                              |
| --------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Identity        | `schema_version`, `trial_id`, `epoch_id`, `hypothesis_id`, `source`, `family`, `policy_hash`, `harness_sha`, `split` enum `train/test`, timestamp                                                                                                                                                                      |
| Models and data | Candidate, comparator and reference IDs with artifact/config hashes. Manifest hash, origins and target dates by market, horizon and unit, coverage counts, exclusions and seed.                                                                                                                                        |
| Metrics         | Market and aggregate RFS and ΔRFS, per-year results, effect and lower bound, bootstrap SE and seed, reference z, trial count, deflated hurdle, nullable PBO and sample count. Arrays of guardrail and diagnostic records with metric ID, market, value, threshold/range, units, comparator value, coverage and result. |
| Decision        | Enum `ACCEPT, ACCEPT_SIMPLER, REJECT_GUARDRAIL, REJECT_EFFECT, REJECT_SIGNIFICANCE, REJECT_CONSISTENCY, INVALID`, reason codes, reviewer state, previous and new champion IDs, terminal event ID.                                                                                                                      |
| Provenance      | Daily artifact hash, labels hash, lockfile hash and runtime. Store generated IDs and wall-clock fields outside the deterministic payload hash.                                                                                                                                                                         |


The research scorecard schema starts with the following required fields.

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "type": "object",
  "required": ["schema_version","trial_id","epoch_id","hypothesis_id","source","family","policy_hash","harness_sha","split","created_at","candidate","comparator","reference","data","primary","guardrails","diagnostics","pbo","decision","reason_codes","review","champions","terminal_event_id","artifacts","environment"],
  "properties": {
    "schema_version": {"const":"1.2"},
    "trial_id": {"type":"string"},
    "epoch_id": {"type":"string"},
    "hypothesis_id": {"type":"string"},
    "source": {"type":"string"},
    "family": {"type":"string"},
    "policy_hash": {"type":"string"},
    "harness_sha": {"type":"string"},
    "split": {"enum":["train","test"]},
    "created_at": {"type":"string","format":"date-time"},
    "candidate": {"$ref":"#/$defs/model"},
    "comparator": {"$ref":"#/$defs/model"},
    "reference": {"$ref":"#/$defs/model"},
    "data": {"type":"object","required":["manifest_hash","market_windows","seed"],"properties":{"manifest_hash":{"type":"string"},"market_windows":{"type":"array","items":{"$ref":"#/$defs/window"}},"seed":{"type":"integer"}}},
    "primary": {"type":"object","required":["rfs_candidate","rfs_comparator","delta_rfs","lower95","se_boot","bootstrap_seed","z_ref","n_trials","z_star","delta_min","per_market","per_year"],"properties":{"rfs_candidate":{"type":["number","null"]},"rfs_comparator":{"type":["number","null"]},"delta_rfs":{"type":["number","null"]},"lower95":{"type":["number","null"]},"se_boot":{"type":["number","null"]},"bootstrap_seed":{"type":"integer"},"z_ref":{"type":["number","null"]},"n_trials":{"type":"integer","minimum":0},"z_star":{"type":["number","null"]},"delta_min":{"type":"number","minimum":0},"per_market":{"type":"object"},"per_year":{"type":"object"}}},
    "guardrails": {"type":"array","items":{"$ref":"#/$defs/metric"}},
    "diagnostics": {"type":"array","items":{"$ref":"#/$defs/metric"}},
    "pbo": {"type":"object","required":["value","n_comparable","status"],"properties":{"value":{"type":["number","null"],"minimum":0,"maximum":1},"n_comparable":{"type":"integer","minimum":0},"status":{"enum":["ESTIMATED","NOT_ESTIMABLE"]}}},
    "decision": {"enum":["ACCEPT","ACCEPT_SIMPLER","REJECT_GUARDRAIL","REJECT_EFFECT","REJECT_SIGNIFICANCE","REJECT_CONSISTENCY","INVALID"]},
    "reason_codes": {"type":"array","items":{"type":"string"}},
    "review": {"enum":["PENDING","APPROVED","INVALID","NOT_REQUIRED"]},
    "champions": {"type":"object","required":["previous","current"],"properties":{"previous":{"type":["string","null"]},"current":{"type":["string","null"]}}},
    "terminal_event_id": {"type":["string","null"]},
    "artifacts": {"type":"object","required":["daily_hash","labels_hash"],"properties":{"daily_hash":{"type":["string","null"]},"labels_hash":{"type":["string","null"]}}},
    "environment": {"type":"object","required":["lockfile_hash","runtime_s"],"properties":{"lockfile_hash":{"type":"string"},"runtime_s":{"type":"number","minimum":0}}}
  },
  "$defs": {
    "model": {"type":"object","required":["id","artifact_hash","config_hash"],"properties":{"id":{"type":"string"},"artifact_hash":{"type":"string"},"config_hash":{"type":"string"}}},
    "window": {"type":"object","required":["market","origin_start","origin_end","target_end","horizon","horizon_unit","eligible_origins","coverage_exclusions"],"properties":{"market":{"type":"string"},"origin_start":{"type":["string","null"],"format":"date"},"origin_end":{"type":["string","null"],"format":"date"},"target_end":{"type":["string","null"],"format":"date"},"horizon":{"type":"integer","minimum":1},"horizon_unit":{"enum":["trading_session","calendar_day"]},"eligible_origins":{"type":"integer","minimum":0},"coverage_exclusions":{"type":"array","items":{"type":"string"}}}},
    "metric": {"type":"object","required":["id","market","value","threshold","comparator_value","unit","n","status"],"properties":{"id":{"type":"string"},"market":{"type":["string","null"]},"value":{},"threshold":{},"comparator_value":{},"unit":{"type":"string"},"n":{"type":"integer","minimum":0},"status":{"enum":["PASS","FAIL","OUT_OF_WINDOW","UNAVAILABLE","REPORTED"]},"reason":{"type":["string","null"]}}}
  }
}
```

The verifier's separate contract records `reservation_id`, `block_id`, policy and snapshot hashes, compared artifacts, eligible dates, coverage, paired score and interval, gate results, decision and signed receipt. Deployment receives only the minimum signed decision and hash checks it needs. A report exposed to research uses test evidence only. The restricted report includes verification status and audit details.

## 6. Iteration and progress reporting

Render one chronological row per completed iteration even when a candidate is rejected. Include hypothesis, family, baseline/champion versions, candidate ΔRFS and interval, guardrail failures, decision and cumulative trial count. Plot baseline and test champion RFS as a step series against iteration on a comparable policy and market set. Mark policy changes, pauses and epochs. Include flat periods so a stalled loop is visible.


| ID  | Measure                                                                                                | Use                                                                                                      |
| --- | ------------------------------------------------------------------------------------------------------ | -------------------------------------------------------------------------------------------------------- |
| M1  | Cumulative champion gain over frozen test reference and gain per unique trial                          | Show whether repeated trials produce gains on the fixed selection window.                                |
| M2  | Acceptance rate and trials per acceptance, cumulatively and over the last ten trials                   | Detect stalled proposals or implausibly frequent improvements.                                           |
| M3  | Paired ΔRFS and interval per sealed block, with ΔRFS\_verification / ΔRFS\_test when ΔRFS\_test &gt; 0 | Restricted. Show how much test lift carries forward. Mark sparse, negative and inconclusive comparisons. |
| M4  | PBO, comparable trial count, deflated hurdle and policy version                                        | Show saturation and screen for test overfitting.                                                         |
| M5  | Rank correlation of training and test ΔRFS across matched trials                                       | Check whether training exploration transfers.                                                            |
| M6  | Days planned, forecast and matured in the current verification block, plus operational health          | Restricted. Show when a fresh decision is possible and why a run is paused.                              |
| M7  | Verification and release counts, live version and rollback events                                      | Restricted. Track deployed gains separately from test champion changes.                                  |
| M8  | Acceptance rate and ΔRFS by source and family, with counts                                             | Inform the next proposal using research scores only.                                                     |


The v1 report shows improvement only when scores support it. Test champion gains are selection evidence. A positive lower bound on a sealed block is verification evidence for that pair and period. Compare production releases on their paired block results because absolute scores can move with market conditions.

## 7. Questions for the owner

- **MARK-7 alignment.** **Answered (MARK-16):** no. Selection uses training (pre-2015), C1 and C4 are judged on test (2015–2020), and verification starts on 2021-01-04.
- **Rollout ownership.** Who owns the unattended orchestration and release wiring once MARK-4 ships the event and verifier contracts? The research and one-command harness deliverables can proceed.

## 8. Runbook: the one-time sealed check

Run it once, on the owner's machine, from a fresh clone in a **new** directory. The owner's pre-rewrite copy has the old history and its own data store; do not use it. The command names and flags below are the shipped CLI; the block, policy, artifact and gate are the ones this spec pins.

```sh
# 1. A fresh clone in a new directory. The model artifact is the commit you stand on.
git clone https://github.com/t2o2/rsi-market-regime ~/market-regime-verify
cd ~/market-regime-verify
uv sync
git rev-parse HEAD

# 2. Reserve the block before any sealed row is read. It needs no data.
uv run market-regime-harness reserve \
    --state-dir ~/market-regime-verification \
    --commit "$(git rev-parse HEAD)"

# 3. Ingest the full store, including the sealed years, up to the block's last session.
#    The gold export is the owner's by-hand file: copy it in, never commit it.
cp "<path to FX_IDC_XAUUSD, 1D.csv>" "data/FX_IDC_XAUUSD, 1D.csv"
uv run market-regime-ingest backfill \
    --data-dir data/raw/v04 --as-of 2026-12-11

# 4. Run the check. Keep the report directory outside every git working tree.
uv run market-regime-harness verify \
    --reservation <the id printed in step 2> \
    --state-dir ~/market-regime-verification \
    --data-dir data/raw/v04 \
    --report-dir ~/market-regime-verification/report \
    --marker-dir verification \
    --commit "$(git rev-parse HEAD)" \
    --workers 8

# 5. Do not commit the marker. Leave it untracked in the clone and paste its
#    contents on the issue: the Engineer commits
#    verification/block-20210104-20261211.json unchanged, and the Reviewer checks
#    it before it reaches main.
```

What each command guarantees, and what the run prints:

- `reserve` prints the reservation path and id, the block's two dates, the policy digest and the artifact hash. Re-running it with the same commit is a byte-identical no-op; a different commit for the same block is refused, because a block is reserved once.
- `verify` refuses before reading anything when the reservation is missing, drifted from this checkout, already marked complete, or contradicted by another reservation. The store must hold no row after the block's last session: ingest with `--as-of 2026-12-11`, not with "today".
- On success `verify` prints exactly three lines — the report path, the marker path and the block's two dates — and exits 0 whether the check passed or failed. Exit 2 is a refusal; exit 1 means the run could not complete (the reason is in `<report-dir>/failure.txt`, which is private like the report).
- The private report (`report.json` and `report.md`) stays on the owner's machine and is never pasted or committed. The marker's JSON is pasted on the issue; the Engineer commits `verification/block-20210104-20261211.json` unchanged, and the Reviewer checks that it holds no result field before merging it to `main`.

After the marker is on `main`, the private report stays wherever the owner keeps it, and MARK-26 may publish the window's labels and prices. No result, score or in-window number goes into the repo, the site or an issue comment.

## Handoff

**MARK-4 Engineer** Build the split-aware deterministic harness, scorer, structured events, registry and verifier contract in §5. Coordinate the separate verifier credentials and release wiring with the orchestration owner.


| Test                                                                                     | Expected result                                                                                                                                                     |
| ---------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| T1. Gaussian CRPS against closed-form fixtures                                           | Absolute error ≤ 1e-10.                                                                                                                                             |
| T2. Seeded random labels and a null forecast                                             | The configured stochastic fixture stays inside the registered null tolerance and does not advance the champion.                                                     |
| T3. Known synthetic regimes                                                              | A preregistered point-in-time oracle on the fixture improves RFS and advances against a constant model when all gates pass.                                         |
| T4. Candidate uses data after the feature timestamp                                      | Truncated replay detects the change and returns `INVALID`.                                                                                                          |
| T5. Origins with targets crossing either cut, for multiple market calendars and horizons | Excluded from fitting or scoring wherever the target is ineligible.                                                                                                 |
| T6. Multiple testing and sparse PBO                                                      | Deflated hurdle matches the reference values at fixed N and σ. PBO reports `NOT_ESTIMABLE` below eight comparable trials.                                           |
| T7. Repeat the same policy, data, candidate and comparator                               | Deterministic payload and daily artifact hashes match.                                                                                                              |
| T8. Proposer or test runner reads verification data or restricted reports                | Access denied, including via logs, artifacts and direct storage. The verifier refuses unregistered code and network access.                                         |
| T9. Duplicate and overlapping-window trials                                              | Identical retries stay deduplicated, changed variants count, and overlapping policy changes preserve the trial count.                                               |
| T10. Real US\_EQ baseline and fixture verification                                       | One command renders the report. Records validate against the schemas and show applicable, unavailable and out-of-window criteria.                                   |
| T11. Candidate touches harness, boundary or evaluation policy                            | Returns `INVALID`. A candidate classifier threshold change scores normally.                                                                                         |
| T12. Candidate worsens an existing guardrail failure                                     | Reject at test. An improving candidate can advance under the test ratchet and still needs the absolute verification release gates.                                  |
| T13. Two candidates or a retry request the same verification block                       | Exactly one pair reserves the block. Same-pair retries are idempotent. Terminal blocks reject retuning and new nominations.                                         |
| T14. Replay unattended promotion, stale incumbent, and rollback                          | Valid signed results update the expected pointer once. Failed, stale and unsigned results leave it stable. Two operational failures restore the prior version once. |
| T15. Report with zero accepts, rejected trials, and failed and successful verification   | The test champion step series remains flat where appropriate. Only the restricted report displays block results and release events.                                 |
| T16. Revised data, unavailable observations and delisted-series fixture                  | The fit uses the published vintage. Late values are excluded, coverage declines are explicit, and market eligibility is computed as of the registered date.         |
| T17. Restart between a final trial and the next proposal                                 | One durable event triggers one new iteration. No manual approval or duplicate trial is required.                                                                    |
