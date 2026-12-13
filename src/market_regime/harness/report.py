"""Render the MARK-4 report from the scorecard JSON.

One function, no data access: everything the report states is a field of the
scorecard, so the rendering step can never disagree with the scored record and
``market-regime-harness report`` can regenerate the markdown from a stored JSON
without re-running anything.
"""

from __future__ import annotations

from typing import Mapping, Sequence

STATUS_ORDER = ("FAIL", "INCOMPLETE", "PASS")
STATUS_GLYPH = {
    "PASS": "PASS",
    "FAIL": "FAIL",
    "OUT_OF_WINDOW": "out of window",
    "UNAVAILABLE": "unavailable",
    "INSUFFICIENT_EVIDENCE": "insufficient evidence",
    "REPORTED": "reported",
}


def number(value, digits: int = 4) -> str:
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (int,)):
        return str(value)
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def share(value) -> str:
    return "-" if value is None else f"{value:.1%}"


def table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def threshold_text(record: Mapping) -> str:
    value = record.get("threshold")
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return " to ".join(number(item) for item in value)
    if isinstance(value, dict):
        parts = [f"{key} {number(item)}" for key, item in value.items() if item is not None]
        return ", ".join(parts) if parts else "-"
    return number(value)


def criteria_rows(records: Sequence[Mapping]) -> list[list[str]]:
    rows = []
    for record in records:
        window = record.get("window") or "-"
        value = record.get("value")
        shown = share(value) if record.get("unit", "").startswith("share") else number(value)
        rows.append(
            [
                record["id"],
                record.get("market") or "all",
                window,
                shown,
                threshold_text(record),
                "yes" if record.get("gate", True) else "no",
                STATUS_GLYPH[record["status"]],
                (record.get("reason") or "").replace("|", "/"),
            ]
        )
    return rows


def render(document: Mapping) -> str:
    policy = document.get("policy", {})
    summary = document.get("summary", {})
    primary = document.get("primary", {})
    criteria = document.get("criteria", [])
    lines: list[str] = []

    verdict = summary.get("verdict", "UNKNOWN")
    sections = summary.get("sections", {})
    failed_sections = [key for key, value in sections.items() if value["status"] == "FAIL"]
    lines.append("# MARK-4 backtest and evaluation report")
    lines.append("")
    lines.append(
        f"**Verdict: {verdict}** — {summary.get('criteria_passed', 0)} of "
        f"{summary.get('criteria_scored', 0)} gating criteria pass, "
        f"{summary.get('criteria_failed', 0)} fail."
    )
    if failed_sections:
        lines.append("")
        lines.append(
            "Failing sections: "
            + ", ".join(f"**{key}** ({sections[key]['title']})" for key in failed_sections)
            + ". A failure is a finding: the thresholds are frozen in the policy and were "
            "not tuned against this window."
        )
    lines.append("")

    # ------------------------------------------------------------------ 1
    lines.append("## 1. What was scored")
    lines.append("")
    segments = policy.get("segments", {})
    lines.append(
        f"- **Policy** `{policy.get('identifier')}` v{policy.get('version')}, hash "
        f"`{document.get('policy_hash', '')[:16]}`; harness `{document.get('harness_release')}` "
        f"`{document.get('harness_sha', '')[:16]}`."
    )
    lines.append(
        f"- **Cutoff** {policy.get('cutoff')}: nothing dated after it is read. Development "
        "runs from the first label to 2014-12-31, the judgment window to the cutoff, and the "
        f"sealed verification block {policy.get('sealed_start')} to "
        f"{policy.get('verification_end')} is excluded by construction."
    )
    lines.append(
        f"- **Markets** {', '.join(policy.get('markets', []))}; the v1 universe has six. "
        f"Scored windows are `horizon + {policy.get('target_lag', 1)}` sessions long, measured "
        "from the origin's next close, so each segment purges its last 22 sessions."
    )
    # Eval loop §2.1 names two scoring segments; `selection` and `holdout` are
    # aliases of them, so listing all four would double-count the same dates.
    labels = {
        "training": "training (development, estimator selection)",
        "test": "test (judgment window)",
    }
    segment_rows = []
    for key in ("training", "test"):
        segment = segments.get(key)
        if segment:
            segment_rows.append([labels[key], segment["start"], segment["end"]])
    lines.append("")
    lines.append(table(["Segment", "Start", "End"], segment_rows))
    lines.append("")
    windows = document.get("data", {}).get("market_windows", [])
    if windows:
        lines.append("**Coverage per market** (test segment, non-overlapping month-end origins)")
        lines.append("")
        lines.append(
            table(
                ["Market", "First label", "Last label", "Records", "Eligible origins", "Headline"],
                [
                    [
                        window["market"],
                        window.get("first_label") or "-",
                        window.get("last_label") or "-",
                        str(window.get("records", "-")),
                        str(window.get("eligible_origins", 0)),
                        window.get("headline_estimator") or "-",
                    ]
                    for window in windows
                ],
            )
        )
        notes = [
            f"- {window['market']}: {note}"
            for window in windows
            for note in window.get("coverage_exclusions", [])
        ]
        if notes:
            lines.append("")
            lines.append("Coverage exclusions:")
            lines.append("")
            lines.extend(notes)
        lines.append("")

    # ------------------------------------------------------------------ 2
    lines.append("## 2. Pass or fail against each success criterion")
    lines.append("")
    for letter, section in sections.items():
        records = [record for record in criteria if record.get("criterion", "").startswith(letter)]
        gating = [record for record in records if record.get("gate")]
        if not gating and not records:
            continue
        lines.append(
            f"### {letter}. {section['title']} — **{section['status']}** "
            f"(pass {section['counts'].get('PASS', 0)}, fail {section['counts'].get('FAIL', 0)}, "
            f"unavailable {section['counts'].get('UNAVAILABLE', 0)}, "
            f"out of window {section['counts'].get('OUT_OF_WINDOW', 0)})"
        )
        lines.append("")
        lines.append(
            table(
                ["ID", "Market", "Window", "Value", "Threshold", "Gates", "Status", "Note"],
                criteria_rows(records),
            )
        )
        lines.append("")

    # ------------------------------------------------------------------ 3
    lines.append("## 3. Return expectation quality")
    lines.append("")
    lines.append(
        "The primary objective is Regime Forecast Skill: `1 - sum(CRPS_candidate) / "
        "sum(CRPS_benchmark)`, with the no-regime expanding-mean forecast as the benchmark "
        "and the spread implied by the published 10-90 band (eval loop §1.1). It is scored "
        "here on the judgment window, with the development segment reported for comparison."
    )
    lines.append("")
    rfs_rows = []
    for market, entry in (primary.get("per_market") or {}).items():
        rfs_rows.append(
            [
                market,
                number(entry.get("rfs_candidate")),
                number(entry.get("delta_rfs")),
                str(entry.get("origins", 0)),
                str(entry.get("n", 0)),
            ]
        )
    lines.append(table(["Market", "RFS", "Paired delta RFS", "Origins", "Paired days"], rfs_rows))
    lines.append("")
    lines.append(
        f"- Aggregate RFS over markets: **{number(primary.get('rfs_candidate'))}**; paired "
        f"delta **{number(primary.get('delta_rfs'))}** with a 95% bootstrap interval "
        f"[{number(primary.get('lower95'))}, {number(primary.get('upper95'))}] and a one-sided "
        f"lower bound of {number(primary.get('lower95_one_sided'))} "
        f"({primary.get('bootstrap_paths')} stationary-block resamples, mean block "
        f"{primary.get('bootstrap_mean_block')} origins, seed {primary.get('bootstrap_seed')})."
    )
    lines.append(
        f"- Standard error {number(primary.get('se_boot'))}; `z` {number(primary.get('z_ref'))} "
        f"against the deflated hurdle {number(primary.get('z_star'))} for "
        f"N = {primary.get('n_trials')} trials (the two registered estimators, which is what "
        f"eval-loop §3 epoch 0 counts). Minimum effect delta_min = "
        f"{number(primary.get('delta_min'))}."
    )
    lines.append(
        f"- Decision for this trial: **{document.get('decision')}** "
        f"({', '.join(document.get('reason_codes', []))})."
    )
    if document.get("reason_codes") and "RATCHET_NOT_APPLICABLE_EPOCH0" in document["reason_codes"]:
        lines.append(
            "- The ratchet step is not applicable at epoch 0: there is no previous champion, "
            "and the baseline is the epoch's reference. The guardrails above are still the v1 "
            "acceptance evidence."
        )
    lines.append("")

    # ------------------------------------------------------------------ 4
    diagnostics = [
        record for record in document.get("diagnostics", []) if record.get("criterion", "").startswith(("RFS", "diag"))
    ]
    if diagnostics:
        lines.append("## 4. Diagnostics (reported, never gated)")
        lines.append("")
        lines.append(
            table(
                ["ID", "Market", "Window", "Value", "Unit", "n"],
                [
                    [
                        record["id"],
                        record.get("market") or "all",
                        record.get("window") or "-",
                        number(record.get("value")),
                        record.get("unit", ""),
                        str(record.get("n", 0)),
                    ]
                    for record in diagnostics
                ],
            )
        )
        lines.append("")
    if primary.get("per_year"):
        lines.append("**Paired delta RFS by calendar year (test segment)**")
        lines.append("")
        lines.append(
            " · ".join(f"{year}: {number(value)}" for year, value in primary["per_year"].items())
        )
        lines.append("")
    lines.extend(_estimator_section(document))
    lines.extend(_c4_section(criteria))
    lines.extend(_sleeves_section(document))

    # ------------------------------------------------------------------ 5
    lines.append("## 5. Reproducibility and evidence")
    lines.append("")
    lines.append(
        f"- **Data manifest** `{document.get('data', {}).get('manifest_hash', '')}` over a "
        f"snapshot whose file hash is "
        f"`{document.get('data', {}).get('snapshot', {}).get('source_hash', '')}`. "
        "The runner refuses any store holding observations after the cutoff, so the sealed "
        "block is not read, not filtered and not scored."
    )
    lines.append(
        f"- **Artifacts**: daily series `{document.get('artifacts', {}).get('daily_hash', '')}`, "
        f"labels `{document.get('artifacts', {}).get('labels_hash', '')}`, payload "
        f"`{document.get('payload_hash', '')}`."
    )
    lines.append(
        f"- **Environment**: lockfile `{document.get('environment', {}).get('lockfile_hash', '')}`, "
        f"python {document.get('environment', {}).get('python')}, "
        f"runtime {document.get('environment', {}).get('runtime_s')}s."
    )
    lines.append(
        "- **Reproduce** with `market-regime-harness run --data-dir <pre-cutoff snapshot> "
        "--out-dir reports/mark-4`; `market-regime-harness report --scorecard "
        "reports/mark-4/scorecard.json` re-renders this file without rescoring."
    )
    truncation = document.get("truncation") or []
    pairs = [pair for entry in truncation for pair in entry.get("pairs", [])]
    lines.append(
        f"- **D2 truncation replay**: {sum(1 for pair in pairs if pair['matches'])} of "
        f"{len(pairs)} seeded (date, market) pairs reproduced their record exactly."
    )
    lines.append(
        f"- **D3 determinism**: "
        + (
            "; ".join(
                f"{entry['market']}/{entry['seed_set']} "
                + ("identical" if entry["identical"] else "DIFFERS")
                for entry in document.get("determinism", [])
            )
            or "no repeat was run"
        )
        + "."
    )
    withholding = document.get("withholding") or {}
    if withholding:
        lines.append(
            "- **D4 withholding drill**: "
            + "; ".join(
                f"{market} {entry['status'].lower()}"
                + (f" ({entry.get('reason')})" if entry.get("reason") else "")
                for market, entry in withholding.items()
            )
            + "."
        )
    lines.append("")
    lines.append("### What remains unproven")
    lines.append("")
    unavailable = [
        record
        for record in criteria
        if record.get("gate") and record["status"] in ("UNAVAILABLE", "OUT_OF_WINDOW")
    ]
    for record in unavailable:
        lines.append(
            f"- **{record['id']}** {record.get('market') or ''}: {record.get('reason') or record['status']}"
        )
    lines.append(
        "- **Account-level isolation and signed releases** (eval loop §2.5, §3) are not part "
        "of this harness. The seal is enforced by refusing post-cutoff stores, which is a "
        "single-machine guard, not credential separation."
    )
    lines.append(
        "- **Vintage** is not modelled: the store holds one latest version per (series, date), "
        "so a revised series is replayed with its revisions rather than as originally published."
    )
    lines.append(
        "- **The trial ledger, PBO and multiple-testing acceptance** (§2.3-§2.4) are reported "
        "as not estimable: there is one epoch-0 trial here, not eight comparable trials."
    )
    lines.append("")
    return "\n".join(lines)


def _estimator_section(document: Mapping) -> list[str]:
    table_data = document.get("headline_estimators") or {}
    if not table_data:
        return []
    lines = [
        "**Headline estimator selection** (training-segment RFS, frozen before any "
        "test scoring)"
    ]
    lines.append("")
    rows = []
    for market, detail in table_data.items():
        rows.append(
            [
                market,
                detail.get("chosen") or "-",
                number(detail.get("rfs", {}).get("exp_ret_1m")),
                number(detail.get("rfs", {}).get("hist_ret_1m_label")),
                number(detail.get("test_rfs", {}).get("exp_ret_1m")),
                number(detail.get("test_rfs", {}).get("hist_ret_1m_label")),
                str(detail.get("origins", 0)),
            ]
        )
    lines.append(
        table(
            [
                "Market",
                "Chosen",
                "RFS model (training)",
                "RFS historical (training)",
                "RFS model (test)",
                "RFS historical (test)",
                "Training origins",
            ],
            rows,
        )
    )
    differing = [
        market
        for market, detail in table_data.items()
        if detail.get("alternative_would_differ")
    ]
    if differing:
        lines.append("")
        lines.append(
            f"Selecting on the judgment window instead would have chosen the other estimator "
            f"for {', '.join(differing)}. That comparison is reported, not applied: scope spec "
            f"v0.6 Q9 freezes the choice on development data so the judgment window scores a "
            f"frozen baseline exactly once."
        )
    lines.append("")
    return lines


def _c4_section(criteria: Sequence[Mapping]) -> list[str]:
    records = [
        record
        for record in criteria
        if record["id"].startswith("C4") and record.get("detail", {}).get("sharpe") is not None
    ]
    if not records:
        return []
    lines = ["**Economic usefulness (C4): strategy versus buy-and-hold**"]
    lines.append("")
    rows = []
    for record in records:
        detail = record["detail"]
        buy_hold = detail["buy_hold"]
        rows.append(
            [
                record.get("market") or "-",
                record.get("window") or "-",
                number(detail.get("sharpe")),
                number(buy_hold.get("sharpe")),
                share(detail.get("max_drawdown")),
                share(buy_hold.get("max_drawdown")),
                number(detail.get("cagr")),
                number(detail.get("volatility")),
                str(detail.get("switches", 0)),
                number(detail.get("cost_bps"), 1),
            ]
        )
    lines.append(
        table(
            [
                "Market",
                "Window",
                "Sharpe",
                "B&H Sharpe",
                "Max DD",
                "B&H max DD",
                "CAGR",
                "Vol",
                "Switches",
                "Cost (bp)",
            ],
            rows,
        )
    )
    lines.append("")
    return lines


def _sleeves_section(document: Mapping) -> list[str]:
    """C5-C7: the sleeve validation block, when the run scored one."""
    block = document.get("sleeves") or {}
    if block.get("status") != "SCORED":
        return []
    policy = block.get("policy") or {}
    judgment = policy.get("judgment") or {}
    calendar = block.get("calendar") or {}
    lines = [
        "**Sleeve forecasts (C5-C7): historical mean by `US_EQ` regime**",
        "",
        f"- Method `{block.get('method_version')}`, policy hash "
        f"`{str(block.get('policy_hash', ''))[:16]}`, universe manifest "
        f"`{str(block.get('manifest_id', ''))[:16]}`, labels "
        f"`{str(block.get('labels_hash') or '')[:16]}`, scorecard "
        f"`{block.get('scorecard_id')}`.",
        f"- Target is the simple total return from the close on `s+1` through the close on "
        f"`s+22`, and excess is net of `{block.get('benchmark')}` on identical endpoints. "
        f"Thresholds were frozen through {(policy.get('frozen_through') or '-')} and are "
        f"judged on {judgment.get('start')} to {judgment.get('end')}.",
        f"- Calendar: {len(calendar.get('origins') or [])} scheduled month-end origins, "
        f"{len(calendar.get('skipped') or [])} skipped. Every accepted target lies wholly "
        "inside the judgment segment, so no window is scored twice.",
        "",
    ]
    rows = []
    for ticker, row in (block.get("sleeves") or {}).items():
        rows.append(
            [
                ticker,
                share(row.get("coverage")),
                str(row.get("paired_scores", 0)),
                str(row.get("eligible_origins", 0)),
                number(row.get("excess_r2")),
                number(row.get("absolute_r2")),
                number(row.get("band_coverage_excess")),
                row.get("status", "-"),
            ]
        )
    lines.append(
        table(
            [
                "Sleeve",
                "Coverage",
                "Paired",
                "Eligible",
                "Excess R2",
                "Absolute R2",
                "Band coverage",
                "C5 status",
            ],
            rows,
        )
    )
    lines.append("")
    c6 = block.get("c6") or {}
    lines.append(
        f"- **C6 rank IC**: {c6.get('status')} with mean IC {number(c6.get('mean_ic'))} over "
        f"{c6.get('defined_origins', 0)} defined origins "
        f"({c6.get('undefined_origins', 0)} undefined on a constant vector, "
        f"{c6.get('thin_origins', 0)} below the six-sleeve cross-section)"
        + (f": {c6.get('reason')}" if c6.get("reason") else ".")
    )
    c7 = block.get("c7") or {}
    tilt = c7.get("tilt") or {}
    equal = c7.get("equal_weight") or {}
    if tilt:
        lines.append(
            f"- **C7 net tilt**: {c7.get('status')} with tilt annualised "
            f"{number(tilt.get('annualised_return'))} against equal weight "
            f"{number(equal.get('annualised_return'))}, drawdowns "
            f"{number(tilt.get('max_drawdown'))} and "
            f"{number(equal.get('max_drawdown'))}, {c7.get('active_rebalances', 0)} active "
            f"rebalances of {c7.get('rebalances', 0)} at {c7.get('cost_bps')} bp"
            + (f": {c7.get('reason')}" if c7.get("reason") else ".")
        )
    else:
        lines.append(
            f"- **C7 net tilt**: {c7.get('status')}"
            + (f" — {c7.get('reason')}" if c7.get("reason") else ".")
        )
    lines.append("")
    return lines
