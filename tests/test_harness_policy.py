"""Unit tests for the pinned evaluation policy."""

import json
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from market_regime.harness import policy as policy_module
from market_regime.harness.policy import Policy, Segment, Thresholds
from market_regime.sources import DataError


def test_default_policy_pins_the_specs_dates():
    policy = Policy()
    assert policy.cutoff == date(2020, 12, 31)
    assert policy.sealed_start == date(2021, 1, 4)
    assert policy.verification_end == date(2026, 12, 11)
    assert policy.evaluation_from == date(2005, 1, 1)
    # Eval loop §2.1: training is the first label through 2014-12-31 and test is
    # the judgment window, whose first eligible NYSE session is 2015-01-02.
    assert policy.training.start == date(2005, 1, 1)
    assert policy.training.end == date(2014, 12, 31)
    assert policy.test.start == date(2015, 1, 2)
    assert policy.test.end == date(2020, 12, 31)
    assert policy.selection_end == date(2014, 12, 31)
    assert policy.holdout_start == date(2015, 1, 2)
    assert policy.cutoff < policy.sealed_start


def test_default_policy_covers_the_ingested_universe():
    policy = Policy()
    assert policy.markets == ("US_EQ", "UST10Y", "USD", "GOLD", "OIL", "COMMOD")
    assert "BTC" not in policy.markets
    assert policy.horizon("US_EQ") == 21
    assert policy.horizon("BTC") == 30
    assert policy.cost_bps_for("US_EQ") == 5.0
    assert policy.cost_bps_for("BTC") == 20.0


def test_the_committed_mark_4_scorecard_was_scored_under_this_policy():
    """The published artifact must not drift from the code that ships.

    ``scorecard.json`` records the policy digest it was produced under. If a
    merge or a later edit changes the policy's definitions — as dropping the
    retired `BTC` specification without care would — this fails instead of
    leaving a committed report that no run of this harness could reproduce.
    """
    root = Path(__file__).resolve().parents[1]
    stored = json.loads((root / "reports" / "mark-4" / "scorecard.json").read_text(encoding="utf-8"))
    assert stored["policy_hash"] == Policy().digest()


def test_default_thresholds_match_the_scope_spec():
    thresholds = Thresholds()
    assert thresholds.episode_share == 0.70
    assert thresholds.covid_share == 0.80
    assert thresholds.calm_share == 0.80
    assert thresholds.changes_per_year == 12.0
    assert thresholds.worst_year_changes == 24
    assert thresholds.median_regime_days == 15.0
    assert thresholds.short_regime_share == 0.10
    assert thresholds.seed_agreement == 0.95
    assert thresholds.c1_markets == 4
    assert (thresholds.coverage_low, thresholds.coverage_high) == (0.70, 0.90)
    assert thresholds.volatility_ratio == 1.5
    assert thresholds.sharpe_margin == 0.05
    assert thresholds.drawdown_cut == 0.20
    assert thresholds.lookahead_pairs == 50


def test_policy_reports_its_digest_and_serialises_cleanly():
    policy = Policy()
    assert policy.digest()
    assert len(policy.model_version.split("+")[1]) == 12
    payload = policy.as_dict()
    assert payload["cutoff"] == "2020-12-31"
    assert payload["segments"]["test"]["start"] == "2015-01-02"
    assert payload["segments"]["training"]["start"] == "2005-01-01"
    assert payload["thresholds"]["c1_markets"] == 4
    assert payload["markets"][0] == "US_EQ"


def test_changing_one_field_changes_the_digest():
    policy = Policy()
    tighter = replace(policy, thresholds=replace(policy.thresholds, c1_markets=5))
    assert tighter.digest() != policy.digest()


def test_a_digest_does_not_depend_on_dict_ordering():
    first = Policy()
    second = Policy(markets=tuple(first.markets))
    assert first.digest() == second.digest()


def test_policy_refuses_to_read_inside_the_sealed_block():
    policy = Policy()
    policy.require_readable([date(2020, 12, 31)])
    with pytest.raises(DataError) as error:
        policy.require_readable([date(2021, 1, 4)])
    assert "sealed verification block" in str(error.value)
    assert "provision" in str(error.value)


def test_policy_identifies_a_sealed_date():
    policy = Policy()
    assert not policy.is_sealed(date(2020, 12, 31))
    assert policy.is_sealed(date(2021, 1, 4))
    assert policy.is_sealed(date(2026, 12, 11))
    assert not policy.is_sealed(date(2026, 12, 12))


def test_policy_rejects_an_unknown_market():
    with pytest.raises(DataError):
        Policy().horizon("COPPER")


def test_policy_derives_the_classifier_config():
    policy = Policy()
    config = policy.classifier_config()
    assert config.seeds == policy.model.seeds
    assert config.entry_probability == 0.6
    assert config.confirm_closes == 3
    assert config.model_version.startswith(policy.model_release)


def test_policy_applies_the_horizon_override_to_the_market_spec():
    policy = replace(Policy(), horizons={"US_EQ": 10})
    spec = policy.market_spec("US_EQ")
    assert spec.horizon == 10
    assert spec.minimum_history_years == 5
    assert policy.market_spec("GOLD").horizon == 21


def test_policy_windows_and_segments_are_internally_consistent():
    policy = Policy()
    assert policy.training.end < policy.test.start
    assert policy.test.end == policy.cutoff
    assert policy.selection.end == policy.selection_end
    assert policy.holdout.start == policy.holdout_start
    assert policy.holdout.end == policy.cutoff
    # The judgment window and the test segment are the same dates in v1.
    assert policy.holdout.start == policy.test.start
    assert policy.holdout.end == policy.test.end
    # Selection happens inside training, never on the judgment window.
    assert policy.selection.start == policy.training.start
    assert policy.selection.end == policy.training.end
    for segment in (policy.training, policy.test, policy.holdout, policy.selection):
        assert isinstance(segment, Segment)
        assert segment.start <= segment.end


def test_policy_has_a_robustness_seed_set_that_differs_from_the_primary_one():
    policy = Policy()
    assert len(policy.robustness_seeds) == 10
    assert set(policy.robustness_seeds).isdisjoint(policy.model.seeds)


def test_default_policy_file_is_the_same_policy():
    # The module must expose one pinned policy, not a config file that can drift.
    assert isinstance(policy_module.DEFAULT_POLICY, Policy)
    assert policy_module.DEFAULT_POLICY.digest() == Policy().digest()
