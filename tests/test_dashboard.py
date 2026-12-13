"""Tests for the MARK-6 dashboard (scope spec §3 "Dashboard (MARK-6)").

The dashboard is a view over files that are already published: ``latest.json``,
``history.csv`` and MARK-4's scorecard. It fits no model and reads no store. Every
fixture here is synthetic and dated on or before 2020-12-31, so no row from the
sealed verification window (2021-01-04 to 2026-12-11) appears in this file.

The load-bearing tests are ``test_a_later_session_cannot_reach_an_earlier_view``
(the view never looks ahead), ``test_a_latest_record_that_is_not_in_the_history_stops_the_run``
(the view can never show a row that was not published) and
``test_the_page_has_no_external_references`` (the file opens with no network).
"""

import fcntl
import json
import subprocess
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pytest

from market_regime import dashboard, signal
from market_regime.calendars import sessions
from market_regime.features import Metric
from market_regime.regime import MARKET_NAMES, Config, MarketSpec, Record
from market_regime.sources import NEW_YORK, DataError, Series
from market_regime.storage import CsvStore, Observation

VERSION = "mr-test+0123456789ab"
ROOT = Path(__file__).resolve().parents[1]


def record(market="US_EQ", day=date(2020, 3, 2), **overrides):
    """One published row, in the types the history reader parses."""
    values = dict(
        as_of_date=day,
        market=market,
        label="BULL",
        confidence=0.71,
        ambiguous=False,
        p_bull=0.71,
        p_bear=0.19,
        p_turbulent=0.10,
        days_in_regime=12,
        previous_label="BEAR",
        exp_ret_1m=0.0123,
        ret_1m_p10=-0.031,
        ret_1m_p90=0.055,
        hist_ret_1m_label=0.004,
        hist_n_label=40,
        horizon_days=21,
        close=3200.5,
        model_version=VERSION,
        fit_date=date(2020, 3, 2),
        headline_estimator=None,
        forecast_validated=False,
        published_at=datetime(2020, 3, 2, 23, 30, tzinfo=UTC),
    )
    values.update(overrides)
    return Record(**values)


def six(day=date(2020, 3, 2), **overrides):
    """One row for each of the six labelled markets."""
    return [
        record(market=market, day=day, close=100.0 + index, **overrides)
        for index, market in enumerate(MARKET_NAMES)
    ]


def publish(out, records, *, as_of=None, withheld=(), notes=(), version=VERSION):
    """Write a real publication, through the publisher's own serialisers."""
    records = list(records)
    as_of = as_of or max(item.as_of_date for item in records)
    run = signal.Run(
        as_of=as_of,
        published_at=datetime(2020, 3, 2, 23, 30, tzinfo=UTC),
        model_version=version,
        records=records,
        withheld=list(withheld),
        notes=list(notes),
        added=len(records),
    )
    write_history(out, records)
    signal.write_latest(run, out)
    return out


def write_history(out, records):
    ordered = sorted(records, key=lambda item: (item.as_of_date, item.market, item.model_version))
    signal.write_history(ordered, out)


def scorecard(**overrides):
    """A small scorecard with MARK-4's shape, for the renderer's contract."""
    document = {
        "schema_version": "1.2",
        "trial_id": "MARK-4/test",
        "created_at": "2020-03-02T23:56:37+00:00",
        "policy_hash": "fe1a",
        "summary": {
            "verdict": "FAIL",
            "sections": {
                "A": {
                    "title": "Episode alignment (gating)",
                    "status": "PASS",
                    "counts": {"PASS": 2, "FAIL": 0, "UNAVAILABLE": 0, "OUT_OF_WINDOW": 0},
                    "total": 2,
                },
                "C": {
                    "title": "Return-expectation quality",
                    "status": "FAIL",
                    "counts": {"PASS": 1, "FAIL": 1, "UNAVAILABLE": 0, "OUT_OF_WINDOW": 0},
                    "total": 2,
                },
            },
            "criteria_scored": 2,
            "criteria_passed": 1,
            "criteria_failed": 1,
        },
        "criteria": [
            {
                "criterion": "C1",
                "market": "US_EQ",
                "value": -0.1187,
                "threshold": 0.0,
                "status": "FAIL",
                "gate": False,
                "reason": "R2_OS -0.1187 on 51 month-end origins",
                "detail": {},
            },
            {
                "criterion": "C2",
                "market": "US_EQ",
                "value": 0.8431,
                "threshold": [0.7, 0.9],
                "status": "PASS",
                "gate": True,
                "reason": None,
                "detail": {},
            },
        ],
    }
    document.update(overrides)
    return document


def write_scorecard(path, document=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document or scorecard(), indent=2), encoding="utf-8")
    return path


def evening(day):
    """The run clock: the session is final and its 19:00 cutoff has passed."""
    return datetime.combine(day, time(19, 30), tzinfo=NEW_YORK)


def build(out, tmp_path, *, now=None, as_of=None, card=None):
    card = card or write_scorecard(tmp_path / "scorecard.json")
    return dashboard.build(out, card, now=now or evening(date(2020, 3, 2)), as_of=as_of)


def page(out, tmp_path, **kwargs):
    return Path(build(out, tmp_path, **kwargs)).read_text(encoding="utf-8")


# --- the market table -----------------------------------------------------


def test_the_six_markets_render_in_the_spec_order(tmp_path):
    html = page(publish(tmp_path / "out", six()), tmp_path)
    positions = [html.index(f'data-market="{market}"') for market in MARKET_NAMES]
    assert positions == sorted(positions), "the table must follow the spec §1 universe order"


def test_each_row_carries_the_label_confidence_and_band(tmp_path):
    html = page(publish(tmp_path / "out", six()), tmp_path)
    for market in MARKET_NAMES:
        row = html.split(f'data-market="{market}"', 1)[1].split("</tr>", 1)[0]
        assert "BULL" in row
        assert "0.71" in row, "confidence is shown to two decimals"
        assert "+1.23%" in row, "the point estimate is a decimal return, shown as a percentage"
        assert "-3.10%" in row and "+5.50%" in row, "the band is the published p10/p90"
        assert "2020-03-02" in row


def test_a_withheld_market_is_named_with_its_reason(tmp_path):
    reason = "US_EQ: stale, 4 consecutive sessions without a print"
    out = publish(tmp_path / "out", six()[1:], withheld=[("US_EQ", reason)])
    html = page(out, tmp_path)
    assert 'id="withheld"' in html
    assert reason in html
    row = html.split('data-market="US_EQ"', 1)[1].split("</tr>", 1)[0]
    assert "withheld" in row, "a withheld market keeps its row; it is not silently dropped"


def test_a_market_absent_from_the_run_is_shown_as_not_published(tmp_path):
    """``--markets US_EQ`` is a legitimate run; the other five are not invented."""
    html = page(publish(tmp_path / "out", [record()]), tmp_path)
    for market in MARKET_NAMES[1:]:
        row = html.split(f'data-market="{market}"', 1)[1].split("</tr>", 1)[0]
        assert "not published" in row


def test_an_unvalidated_estimate_is_greyed_out(tmp_path):
    html = page(publish(tmp_path / "out", [record(forecast_validated=False)]), tmp_path)
    row = html.split('data-market="US_EQ"', 1)[1].split("</tr>", 1)[0]
    assert 'class="estimate unvalidated"' in row
    assert '<span class="tag">unvalidated</span>' in row


def test_a_validated_estimate_is_not_greyed_out(tmp_path):
    out = publish(
        tmp_path / "out", [record(forecast_validated=True, headline_estimator="exp_ret_1m")]
    )
    html = page(out, tmp_path)
    row = html.split('data-market="US_EQ"', 1)[1].split("</tr>", 1)[0]
    assert "unvalidated" not in row
    assert 'class="estimate unvalidated"' not in html
    assert "exp_ret_1m" in row, "a validated forecast names the headline estimator"


def test_an_ambiguous_label_is_flagged(tmp_path):
    html = page(publish(tmp_path / "out", [record(ambiguous=True, confidence=0.41)]), tmp_path)
    assert "ambiguous" in html
    assert "0.41" in html


# --- price history shaded by label ---------------------------------------


def label_runs(start=date(2020, 2, 3), labels=("BULL", "BEAR", "TURBULENT")):
    """Two consecutive sessions per label, so the ribbon has one run per label."""
    days = sessions("NYSE", start, start + timedelta(days=40))
    return [
        record(day=day, label=label, close=3000.0 + index)
        for index, (day, label) in enumerate(
            zip(days, [label for label in labels for _ in range(2)])
        )
    ]


def test_history_shading_is_one_run_per_label_stretch(tmp_path):
    records = label_runs()
    out = publish(tmp_path / "out", records[-1:])
    write_history(out, records)  # the labelled history lives in history.csv
    html = page(out, tmp_path)
    assert html.count('class="ribbon ribbon-bull"') == 1
    assert html.count('class="ribbon ribbon-bear"') == 1
    assert html.count('class="ribbon ribbon-turbulent"') == 1
    assert 'class="price-path"' in html, "the close series is drawn"


def test_a_market_without_a_price_still_shows_its_label_history(tmp_path):
    """UST10Y's input is a derived daily return, so spec §3 publishes ``close`` null."""
    records = [
        record(market="UST10Y", day=item.as_of_date, label=item.label, close=None)
        for item in label_runs()
    ]
    out = publish(tmp_path / "out", records[-1:])
    write_history(out, records)
    html = page(out, tmp_path)
    assert "no price series" in html
    assert html.count('class="ribbon ribbon-bull"') == 1


# --- freshness ------------------------------------------------------------


def test_a_stale_publication_is_announced(tmp_path):
    out = publish(tmp_path / "out", six(day=date(2020, 3, 2)), as_of=date(2020, 3, 2))
    html = page(out, tmp_path, now=evening(date(2020, 3, 6)))
    behind = len(sessions("NYSE", date(2020, 3, 3), date(2020, 3, 6)))
    assert 'id="staleness"' in html
    assert f"{behind} sessions behind" in html
    assert "2020-03-02" in html and "2020-03-06" in html


def test_a_current_publication_has_no_staleness_banner(tmp_path):
    out = publish(tmp_path / "out", six(day=date(2020, 3, 6)), as_of=date(2020, 3, 6))
    html = page(out, tmp_path, now=evening(date(2020, 3, 6)))
    assert 'id="staleness"' not in html


def test_a_later_session_cannot_reach_an_earlier_view(tmp_path):
    """No look-ahead: a replay of 2020-03-02 shows nothing dated after it."""
    records = [
        record(day=date(2020, 3, 2), label="BULL", close=3200.5),
        record(day=date(2020, 12, 31), label="TURBULENT", close=9876.5),
    ]
    out = publish(tmp_path / "out", records, as_of=date(2020, 12, 31))
    html = page(out, tmp_path, as_of=date(2020, 3, 2), now=evening(date(2020, 3, 2)))
    assert "9876.5" not in html, "a later close must not be plotted"
    row = html.split('data-market="US_EQ"', 1)[1].split("</tr>", 1)[0]
    assert "TURBULENT" not in row
    assert "2020-12-31" not in html


def test_a_replayed_view_says_so(tmp_path):
    records = [
        record(day=date(2020, 3, 2), close=3200.5),
        record(day=date(2020, 3, 6), close=3210.5),
    ]
    out = publish(tmp_path / "out", records, as_of=date(2020, 3, 6))
    html = page(out, tmp_path, as_of=date(2020, 3, 2))
    assert 'id="replay"' in html
    assert "Rows after 2020-03-02 are not shown" in html


def test_a_replay_must_name_a_trading_session(tmp_path):
    records = [record(day=date(2020, 3, 6)), record(day=date(2020, 3, 9))]
    out = publish(tmp_path / "out", records, as_of=date(2020, 3, 9))
    with pytest.raises(DataError, match="not an NYSE session"):
        build(out, tmp_path, as_of=date(2020, 3, 7))  # a Saturday, before the newest row


def test_a_replay_after_the_publication_is_refused(tmp_path):
    out = publish(tmp_path / "out", six(day=date(2020, 3, 2)), as_of=date(2020, 3, 2))
    with pytest.raises(DataError, match="after the newest published session"):
        build(out, tmp_path, as_of=date(2020, 3, 6))


def test_a_replay_shows_a_market_published_then_withheld(tmp_path):
    """The page that rehearses a session must show what that session published.

    A market published on S and withheld on S+1 is the case the replay exists
    for: its S row is in the history, so the table must show it rather than
    calling the market "not published" while its own history panel draws it.
    """
    later = [item for item in six(day=date(2020, 3, 3)) if item.market != "GOLD"]
    out = publish(
        tmp_path / "out", later, as_of=date(2020, 3, 3),
        withheld=[("GOLD", "GOLD: feed failed")],
    )
    write_history(out, six(day=date(2020, 3, 2)) + later)
    html = page(out, tmp_path, as_of=date(2020, 3, 2))
    row = html.split('data-market="GOLD"', 1)[1].split("</tr>", 1)[0]
    assert "not published" not in row, "GOLD published a row for 2020-03-02"
    assert "BULL" in row
    assert "2020-03-02" in row, "the row is the replayed session's, not the latest run's"
    assert 'id="withheld"' not in html, "the last run's reason is not carried back"


def test_a_replay_with_no_row_for_a_market_still_says_so(tmp_path):
    out = publish(tmp_path / "out", six(day=date(2020, 3, 6)), as_of=date(2020, 3, 6))
    html = page(out, tmp_path, as_of=date(2020, 3, 2))
    for market in MARKET_NAMES:
        row = html.split(f'data-market="{market}"', 1)[1].split("</tr>", 1)[0]
        assert "not published" in row, "nothing was published for this market by 2020-03-02"


def test_a_replay_is_not_announced_as_stale(tmp_path):
    """A replay is deliberately historical; the replay banner is the notice."""
    out = publish(tmp_path / "out", six(day=date(2020, 3, 6)), as_of=date(2020, 3, 6))
    html = page(out, tmp_path, as_of=date(2020, 3, 2), now=evening(date(2020, 3, 6)))
    assert 'id="replay"' in html
    assert 'id="staleness"' not in html


def test_a_row_whose_last_print_trails_the_session_is_tagged(tmp_path):
    """A sparse feed publishes its last print; the page says it is not the session's."""
    out = publish(
        tmp_path / "out", [record(market="OIL", day=date(2020, 2, 28), close=61.0)],
        as_of=date(2020, 3, 2),
    )
    html = page(out, tmp_path)
    row = html.split('data-market="OIL"', 1)[1].split("</tr>", 1)[0]
    assert "2020-02-28" in row
    assert "last print" in row


def test_a_missing_history_count_renders_as_a_dash(tmp_path):
    out = publish(tmp_path / "out", [record(hist_ret_1m_label=None, hist_n_label=0)])
    html = page(out, tmp_path)
    row = html.split('data-market="US_EQ"', 1)[1].split("</tr>", 1)[0]
    assert "n=0" in row
    assert "None" not in row


def test_a_replay_does_not_carry_the_last_runs_metadata_back(tmp_path):
    """Withholding reasons and notes describe the last run, not the replayed session."""
    out = publish(
        tmp_path / "out", [record(day=date(2020, 3, 2)), record(day=date(2020, 3, 6))],
        as_of=date(2020, 3, 6), withheld=[("USD", "USD: stale, 4 consecutive sessions")],
        notes=["a note from the last run"],
    )
    html = page(out, tmp_path, as_of=date(2020, 3, 2))
    assert 'id="withheld"' not in html
    assert "USD: stale, 4 consecutive sessions" not in html
    assert "a note from the last run" not in html


def test_a_scorecard_written_after_the_replay_is_withheld(tmp_path):
    """A later verdict on an earlier view would be look-ahead by another route."""
    records = [record(day=date(2020, 3, 2)), record(day=date(2020, 12, 31))]
    out = publish(tmp_path / "out", records, as_of=date(2020, 12, 31))
    card = write_scorecard(
        tmp_path / "scorecard.json", scorecard(created_at="2020-12-31T23:56:37+00:00")
    )
    html = page(out, tmp_path, as_of=date(2020, 3, 2), card=card)
    assert "Withheld from this replay" in html
    assert "R2_OS -0.1187 on 51 month-end origins" not in html
    assert ">FAIL<" not in html, "no verdict is shown for a report that did not exist yet"


# --- fail loudly ----------------------------------------------------------


def test_a_latest_record_that_is_not_in_the_history_stops_the_run(tmp_path):
    """The view may only show what was published: the pointer must match its row."""
    out = publish(tmp_path / "out", six())
    latest = json.loads((out / "latest.json").read_text(encoding="utf-8"))
    latest["records"][0]["exp_ret_1m"] = 0.5
    (out / "latest.json").write_text(json.dumps(latest), encoding="utf-8")

    with pytest.raises(DataError, match="latest.json"):
        build(out, tmp_path)


def test_the_same_market_cannot_be_both_published_and_withheld(tmp_path):
    out = publish(tmp_path / "out", six(), withheld=[("US_EQ", "conflicting reason")])
    with pytest.raises(DataError, match="US_EQ"):
        build(out, tmp_path)


def test_an_unknown_schema_version_stops_the_run(tmp_path):
    out = publish(tmp_path / "out", six())
    latest = json.loads((out / "latest.json").read_text(encoding="utf-8"))
    latest["schema_version"] = 2
    (out / "latest.json").write_text(json.dumps(latest), encoding="utf-8")

    with pytest.raises(DataError, match="schema_version"):
        build(out, tmp_path)


def test_schema_drift_in_latest_json_stops_the_run(tmp_path):
    out = publish(tmp_path / "out", six())
    latest = json.loads((out / "latest.json").read_text(encoding="utf-8"))
    del latest["records"][0]["confidence"]
    (out / "latest.json").write_text(json.dumps(latest), encoding="utf-8")

    with pytest.raises(DataError, match="latest.json"):
        build(out, tmp_path)


def test_schema_drift_in_the_history_stops_the_run(tmp_path):
    out = publish(tmp_path / "out", six())
    lines = (out / "history.csv").read_text(encoding="utf-8").splitlines()
    lines[0] = lines[0].replace("confidence", "certainty")
    (out / "history.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")

    with pytest.raises(DataError, match="schema drift"):
        build(out, tmp_path)


def test_a_row_from_another_model_version_is_not_shown(tmp_path):
    """The current view filters on latest.json's model_version (output contract)."""
    published = record(day=date(2020, 3, 2), label="BULL")
    older = record(day=date(2020, 3, 2), label="BEAR", model_version="mr-old+000000000000")
    out = publish(tmp_path / "out", [published])
    write_history(out, [older, published])

    html = page(out, tmp_path)
    row = html.split('data-market="US_EQ"', 1)[1].split("</tr>", 1)[0]
    assert "BULL" in row, "the row is the current model version's"
    assert "BEAR" not in row
    assert html.count('class="ribbon ribbon-bear"') == 0, "an older version is not drawn"
    assert html.count('class="ribbon ribbon-bull"') == 1


def test_a_missing_publication_stops_the_run(tmp_path):
    card = write_scorecard(tmp_path / "scorecard.json")
    with pytest.raises(DataError, match="latest.json"):
        dashboard.build(tmp_path / "out", card, now=evening(date(2020, 3, 2)))


# --- the scorecard --------------------------------------------------------


def test_the_scorecard_verdict_and_failing_criteria_are_rendered(tmp_path):
    html = page(publish(tmp_path / "out", six()), tmp_path)
    assert 'id="scorecard"' in html
    assert ">FAIL<" in html
    assert "Return-expectation quality" in html
    assert "R2_OS -0.1187 on 51 month-end origins" in html, "a failing criterion keeps its reason"
    assert ">C1<" in html and ">C2<" in html


def test_a_missing_scorecard_stops_the_run(tmp_path):
    out = publish(tmp_path / "out", six())
    with pytest.raises(DataError, match="scorecard"):
        dashboard.build(out, tmp_path / "absent.json", now=evening(date(2020, 3, 2)))


def test_a_scorecard_that_is_not_json_stops_the_run(tmp_path):
    out = publish(tmp_path / "out", six())
    card = tmp_path / "scorecard.json"
    card.write_text("not json", encoding="utf-8")
    with pytest.raises(DataError, match="scorecard"):
        dashboard.build(out, card, now=evening(date(2020, 3, 2)))


def test_a_scorecard_without_a_summary_stops_the_run(tmp_path):
    out = publish(tmp_path / "out", six())
    write_scorecard(tmp_path / "scorecard.json", {"schema_version": "1.2"})
    with pytest.raises(DataError, match="scorecard"):
        dashboard.build(out, tmp_path / "scorecard.json", now=evening(date(2020, 3, 2)))


def test_the_committed_mark_4_scorecard_reads_and_renders(tmp_path):
    assert Path(dashboard.DEFAULT_SCORECARD).as_posix() == "reports/mark-4/scorecard.json"
    assert (ROOT / dashboard.DEFAULT_SCORECARD).is_file(), "the default scorecard must be committed"
    html = page(publish(tmp_path / "out", six()), tmp_path, card=ROOT / dashboard.DEFAULT_SCORECARD)
    assert "Episode alignment (gating)" in html


# --- the page itself ------------------------------------------------------


def test_the_page_escapes_text_from_the_files(tmp_path):
    out = publish(
        tmp_path / "out", six()[1:],
        withheld=[("US_EQ", "<script>alert(1)</script>")],
        notes=["<b>not markup</b>"],
    )
    html = page(out, tmp_path)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html
    assert "<b>not markup</b>" not in html


def test_the_page_has_no_external_references(tmp_path):
    """The file opens from a laptop with no network and no server."""
    html = page(publish(tmp_path / "out", [record()]), tmp_path)
    lowered = html.lower()
    assert "<script" not in lowered
    assert " src=" not in lowered
    assert "http://" not in lowered and "https://" not in lowered
    assert "<link" not in lowered


def test_the_command_writes_the_page_and_says_where(tmp_path, capsys):
    out = publish(tmp_path / "out", six())
    card = write_scorecard(tmp_path / "scorecard.json")
    code = dashboard.main(["--out-dir", str(out), "--scorecard", str(card)])
    assert code == 0
    written = Path(out / dashboard.DASHBOARD)
    assert written.is_file()
    assert written.name in capsys.readouterr().out
    assert not list(out.glob(".dashboard.html-*")), "no temporary file is left behind"


def test_the_command_stops_on_a_broken_publication(tmp_path, capsys):
    out = publish(tmp_path / "out", six())
    card = write_scorecard(tmp_path / "scorecard.json")
    (out / "latest.json").write_text("{}", encoding="utf-8")
    code = dashboard.main(["--out-dir", str(out), "--scorecard", str(card)])
    assert code == 1
    assert "latest.json" in capsys.readouterr().err


def test_the_lock_is_held_so_a_publish_cannot_tear_the_read(tmp_path):
    """The dashboard takes the publisher's lock, so it never reads a half-written pair."""
    out = publish(tmp_path / "out", six())
    card = write_scorecard(tmp_path / "scorecard.json")
    command = [
        sys.executable, "-m", "market_regime.dashboard",
        "--out-dir", str(out), "--scorecard", str(card), "--lock-timeout", "1",
    ]
    with (out / "history.lock").open("a") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=120)
        finally:
            fcntl.flock(held, fcntl.LOCK_UN)

    assert result.returncode != 0, result.stdout
    assert str(out / "history.lock") in result.stderr, result.stderr
    assert not (out / dashboard.DASHBOARD).exists()


def test_the_dashboard_renders_a_real_publication(tmp_path):
    """End to end: the real publisher writes the files, the dashboard reads them."""
    rng = np.random.default_rng(11)
    days, current, values = [], date(2000, 1, 3), []
    while len(days) < 900:
        if current.weekday() < 5:
            days.append(current)
            values.append(100 * np.exp(0.0004 * len(days) + 0.01 * rng.standard_normal()))
        current += timedelta(days=1)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    store = CsvStore(tmp_path / "data")
    stamp = datetime.now(UTC)
    store.replace(
        [Observation(Series.EQUITY, day, float(value), "test", stamp)
         for day, value in zip(days, values)]
    )
    as_of = sessions("NYSE", days[-1] - timedelta(days=10), days[-1])[-1]
    spec = MarketSpec("US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 1)
    signal.publish(
        store, tmp_path / "out", [spec], as_of=as_of, now=evening(as_of),
        config=Config(seeds=(1, 2), max_iter=10, band_paths=200), workers=1,
    )

    published = json.loads((tmp_path / "out" / "latest.json").read_text(encoding="utf-8"))
    html = page(tmp_path / "out", tmp_path, now=evening(as_of))
    assert published["as_of_date"] in html
    assert published["model_version"] in html
    assert 'data-market="US_EQ"' in html
    count = len(signal.read_history(tmp_path / "out" / "history.csv"))
    assert f"{count} sessions" in html, "the chart says how much history it drew"
