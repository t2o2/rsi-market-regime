"""Unit tests for the walk-forward taxonomy.

The prices here are synthetic and exist only to exercise the label machinery.
They never fit a shipped model and never touch the hold-out (see AGENTS.md).

The load-bearing test is ``test_labels_are_look_ahead_free``: labelling a
truncated series must reproduce every record of the longer run exactly.
"""

from datetime import UTC, date, datetime, timedelta

import numpy as np
import pytest

from market_regime import calendars, regime
from market_regime.features import Metric, Observations, observations
from market_regime.regime import (
    BULL,
    BEAR,
    LABELS,
    TURBULENT,
    Config,
    MarketSpec,
    add_years,
    published_labels,
    refit_plan,
    summary,
)
from market_regime.sources import DataError, Series
from market_regime.storage import CsvStore, Observation

FAST = Config(seeds=(1, 2), max_iter=15, band_paths=400)


def business_days(count, start=date(2000, 1, 3)):
    days, current = [], start
    while len(days) < count:
        if current.weekday() < 5:
            days.append(current)
        current += timedelta(days=1)
    return tuple(days)


def regime_series(count=1300, seed=5):
    """A three-regime price path: calm up, calm down, and a volatile slump."""
    rng = np.random.default_rng(seed)
    days = business_days(count)
    drift, volatility = [], []
    for index in range(count):
        position = index / count
        if position < 0.4:
            drift.append(0.0006), volatility.append(0.008)
        elif position < 0.7:
            drift.append(-0.0004), volatility.append(0.010)
        else:
            drift.append(-0.0025), volatility.append(0.030)
    returns = np.array(drift) + np.array(volatility) * rng.standard_normal(count)
    prices = 100 * np.exp(np.cumsum(returns))
    return days, prices


TEST_SPEC = MarketSpec(
    market="US_EQ",
    series=Series.EQUITY,
    calendar_series=Series.EQUITY,
    metric=Metric.PRICE,
    window=21,
    annualisation=252.0,
    horizon=21,
    minimum_history_years=1,
)


@pytest.fixture(scope="module")
def labelled():
    days, prices = regime_series()
    built = observations(days, prices, metric=Metric.PRICE, window=21, annualisation=252.0)
    closes = dict(zip(days, prices))
    return days, prices, regime.label_market(TEST_SPEC, built, closes, config=FAST)


def probabilities(*rows):
    return np.array(rows, dtype=float)


def row(bull, bear, turbulent):
    return [bull, bear, turbulent]


# --- refit plan -----------------------------------------------------------


def test_refits_start_once_the_minimum_history_exists():
    days = business_days(1300)
    ready_at = add_years(days[0], 1)
    plan = refit_plan(days, minimum_history_years=1)
    assert plan, "a year of history should allow a first fit"
    assert days[plan[0]] >= ready_at
    # No earlier session in the series could have supported a fit.
    assert days[plan[0] - 1] < ready_at


def test_refits_take_the_first_session_of_each_month():
    days = business_days(800)
    plan = refit_plan(days, minimum_history_years=1)
    months = [(days[index].year, days[index].month) for index in plan]
    assert len(months) == len(set(months)), "one refit per month"
    # The first refit lands on the day the history requirement is met, which can
    # be mid-month; every later one is that month's first session.
    for index in plan[1:]:
        earlier_same_month = [
            day for day in days[:index] if (day.year, day.month) == (days[index].year, days[index].month)
        ]
        assert not earlier_same_month


def test_insufficient_history_yields_no_refits():
    assert refit_plan(business_days(100), minimum_history_years=5) == []


def test_add_years_folds_a_leap_day():
    assert add_years(date(2020, 2, 29), 1) == date(2021, 2, 28)
    assert add_years(date(2020, 2, 29), 4) == date(2024, 2, 29)


# --- persistence rule -----------------------------------------------------


def test_first_label_is_the_argmax():
    labels = published_labels(
        probabilities(row(0.1, 0.2, 0.7)), entry_probability=0.6, confirm_closes=3
    )
    assert labels == [TURBULENT]


def test_entering_turbulent_is_immediate():
    labels = published_labels(
        probabilities(row(0.9, 0.05, 0.05), row(0.2, 0.2, 0.6)),
        entry_probability=0.6,
        confirm_closes=3,
    )
    assert labels == [BULL, TURBULENT]


def test_other_switches_need_three_consecutive_closes():
    calm = row(1.0, 0.0, 0.0)
    almost = row(0.3, 0.7, 0.0)
    labels = published_labels(
        probabilities(calm, almost, almost, almost), entry_probability=0.6, confirm_closes=3
    )
    # Support appears on days 1-3, so the switch lands on the third one.
    assert labels == [BULL, BULL, BULL, BEAR]


def test_two_consecutive_closes_are_not_enough():
    calm = row(1.0, 0.0, 0.0)
    almost = row(0.3, 0.7, 0.0)
    labels = published_labels(
        probabilities(calm, almost, almost, calm), entry_probability=0.6, confirm_closes=3
    )
    assert labels == [BULL, BULL, BULL, BULL]


def test_a_broken_streak_restarts_the_count():
    calm = row(1.0, 0.0, 0.0)
    almost = row(0.3, 0.7, 0.0)
    faint = row(0.5, 0.4, 0.1)
    labels = published_labels(
        probabilities(calm, almost, almost, faint, almost, almost, almost),
        entry_probability=0.6,
        confirm_closes=3,
    )
    assert labels == [BULL, BULL, BULL, BULL, BULL, BULL, BEAR]


def test_a_sub_threshold_turbulent_does_not_accumulate_a_streak():
    """TURBULENT is only ever entered through the fast rule, which needs 0.6."""
    calm = row(1.0, 0.0, 0.0)
    high = row(0.4, 0.05, 0.55)
    labels = published_labels(
        probabilities(calm, high, high, high), entry_probability=0.6, confirm_closes=3
    )
    assert labels == [BULL, BULL, BULL, BULL]


def test_leaving_turbulent_needs_three_closes():
    stressed = row(0.05, 0.05, 0.9)
    recovery = row(0.7, 0.2, 0.1)
    labels = published_labels(
        probabilities(stressed, recovery, recovery, recovery),
        entry_probability=0.6,
        confirm_closes=3,
    )
    assert labels == [TURBULENT, TURBULENT, TURBULENT, BULL]


# --- expectations ---------------------------------------------------------


def test_forward_return_covers_the_next_horizon_sessions():
    returns = np.array([0.01, 0.02, 0.03, 0.04, 0.05])
    forward = regime._forward_returns(returns, 2)
    assert forward[0] == pytest.approx(0.02 + 0.03)
    assert forward[1] == pytest.approx(0.03 + 0.04)
    assert np.isnan(forward[3]), "the last window has not elapsed yet"


def test_historical_expectation_counts_only_elapsed_windows():
    returns = np.array([0.01, 0.02, 0.03, 0.04, 0.05, 0.06])
    forward = regime._forward_returns(returns, 2)
    labels = [BULL, BULL, BULL, BULL, BULL, BULL]
    historical = regime._historical_by_regime(labels, forward, 2)
    # The window starting on day 0 ends on day 2, so it counts from day 2 on.
    assert historical.count[1] == 0
    assert historical.count[2] == 1
    assert historical.mean[2] == pytest.approx(0.02 + 0.03)
    assert historical.count[3] == 2
    assert historical.mean[3] == pytest.approx((0.05 + 0.07) / 2)


def test_historical_expectation_separates_labels():
    returns = np.array([0.01, -0.05, 0.02, 0.03, 0.04, 0.05])
    forward = regime._forward_returns(returns, 1)
    labels = [BEAR, BEAR, BULL, BULL, BEAR, BEAR]
    historical = regime._historical_by_regime(labels, forward, 1)
    # `count` and `mean` always describe the record's own label, so a BULL day
    # reads the BULL history even when a BEAR window matured on it.
    assert (historical.mean[1], historical.count[1]) == (pytest.approx(-0.05), 1)
    # Day 2 is the first BULL day and no BULL window has matured, so its
    # estimate is absent rather than borrowed from the BEAR history.
    assert (historical.mean[2], historical.count[2]) == (None, 0)
    assert (historical.mean[3], historical.count[3]) == (pytest.approx(0.03), 1)
    # Day 4 is BEAR again. A BULL window matured on day 4, but contributions are
    # attributed to the label at the window's start, so BEAR is unchanged.
    assert (historical.mean[4], historical.count[4]) == (pytest.approx((-0.05 + 0.02) / 2), 2)


def test_label_history_tracks_days_and_the_previous_label():
    days, previous = regime._label_history([BULL, BULL, TURBULENT, TURBULENT, BEAR])
    assert days == [1, 2, 1, 2, 1]
    assert previous == [None, None, "BULL", "BULL", "TURBULENT"]


# --- the whole thing ------------------------------------------------------


def test_labels_are_look_ahead_free(labelled):
    """Truncating the input reproduces every earlier record exactly."""
    days, prices, full = labelled
    cut = len(prices) - 260
    shortened = observations(
        days[:cut], prices[:cut], metric=Metric.PRICE, window=21, annualisation=252.0
    )
    partial = regime.label_market(
        TEST_SPEC, shortened, dict(zip(days, prices)), config=FAST
    )
    last = partial.records[-1].as_of_date
    shared = [record for record in full.records if record.as_of_date <= last]
    assert len(shared) == len(partial.records)
    for earlier, later in zip(shared, partial.records):
        assert earlier == later, earlier.as_of_date


def test_every_record_carries_a_coherent_state(labelled):
    _, _, labels = labelled
    for record in labels.records:
        assert record.label in LABELS
        assert 0.0 <= record.confidence <= 1.0
        assert record.p_bull + record.p_bear + record.p_turbulent == pytest.approx(1.0)
        assert record.ret_1m_p10 <= record.ret_1m_p90
        assert record.horizon_days == 21
        assert record.hist_n_label >= 0
        if record.hist_n_label == 0:
            assert record.hist_ret_1m_label is None
        assert record.ambiguous == (record.confidence < 0.5)
        published = {"BULL": record.p_bull, "BEAR": record.p_bear, "TURBULENT": record.p_turbulent}
        assert record.confidence == pytest.approx(published[record.label])


def test_confidence_is_the_published_label_probability(labelled):
    _, _, labels = labelled
    for record in labels.records[:200]:
        values = {BULL: record.p_bull, BEAR: record.p_bear, TURBULENT: record.p_turbulent}
        state = LABELS.index(record.label)
        assert record.confidence == pytest.approx(values[state])


def test_summary_reports_turnover_and_regime_lengths(labelled):
    _, _, labels = labelled
    stats = summary(labels)
    assert sum(stats.counts.values()) == len(labels)
    assert stats.regimes >= 1
    assert stats.changes == stats.regimes - 1
    assert stats.changes_per_year > 0
    assert 0 <= stats.short_regime_share <= 1
    assert stats.median_regime_days >= 1


def test_model_version_tracks_the_thresholds():
    assert Config().model_version != Config(entry_probability=0.5).model_version
    assert Config().model_version == Config().model_version
    assert Config().model_version.startswith("mr-v")


def test_band_seed_is_stable_and_distinct():
    first = regime._band_seed("US_EQ", date(2020, 3, 2))
    assert first == regime._band_seed("US_EQ", date(2020, 3, 2))
    assert first != regime._band_seed("US_EQ", date(2020, 3, 3))
    assert first != regime._band_seed("GOLD", date(2020, 3, 2))


def test_a_market_without_history_fails_loudly():
    built = Observations(dates=business_days(60)[21:], values=np.zeros((39, 2)))
    with pytest.raises(DataError, match="not enough for a"):
        regime.label_market(TEST_SPEC, built, None, config=FAST)


# --- the model cache ------------------------------------------------------


def test_prefix_digest_follows_the_values():
    first = np.array([[0.1, 0.2], [0.3, 0.4]])
    same = first.copy()
    changed = first.copy()
    changed[0, 1] = 0.25
    assert regime.prefix_digest(first) == regime.prefix_digest(same)
    assert regime.prefix_digest(first) != regime.prefix_digest(changed)


def test_saving_new_months_keeps_the_ones_already_cached(tmp_path):
    """A worker writes one market's file; saving must not drop earlier months."""
    _, prices = regime_series(count=400)
    values = observations(
        business_days(400), prices, metric=Metric.PRICE, window=21, annualisation=252.0
    ).values
    first = regime.hmm.canonical(regime.hmm.fit(values, seeds=(1, 2), max_iter=8))
    cache = regime.ModelCache(tmp_path / "models")
    cache.save("US_EQ", {date(2001, 1, 2): ("a", first)})
    cache.save("US_EQ", {date(2001, 2, 1): ("b", first)})
    assert set(cache.load("US_EQ")) == {date(2001, 1, 2), date(2001, 2, 1)}


def test_the_model_cache_round_trips_every_parameter(tmp_path):
    _, prices = regime_series(count=400)
    values = observations(
        business_days(400), prices, metric=Metric.PRICE, window=21, annualisation=252.0
    ).values
    model = regime.hmm.canonical(regime.hmm.fit(values, seeds=(1, 2), max_iter=8))
    cache = regime.ModelCache(tmp_path / "models")
    day = date(2001, 1, 2)
    cache.save("US_EQ", {day: ("deadbeef", model)})
    loaded = cache.load("US_EQ")
    assert loaded[day][0] == "deadbeef"
    for name in ("weights", "transition", "means", "covariances"):
        assert np.array_equal(getattr(loaded[day][1], name), getattr(model, name)), name
    assert loaded[day][1].log_likelihood == model.log_likelihood
    assert cache.load("USD") == {}, "a market without a cache is empty, not an error"
    assert list((tmp_path / "models").iterdir()) == [tmp_path / "models" / "US_EQ.npz"]


# --- coverage -------------------------------------------------------------


def store_with(tmp_path, series, days, values):
    store = CsvStore(tmp_path)
    stamp = datetime.now(UTC)
    store.replace(
        [
            Observation(series, day, float(value), "test", stamp)
            for day, value in zip(days, values)
        ]
    )
    return store


def test_a_hole_in_a_dense_series_fails_loudly(tmp_path):
    days = business_days(120)
    values = 100 + np.arange(120, dtype=float)
    # One session in the middle has no row.
    kept = [(day, value) for day, value in zip(days, values) if day != days[60]]
    store = store_with(tmp_path, Series.EQUITY, [day for day, _ in kept], [value for _, value in kept])
    spec = MarketSpec("US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 1)
    with pytest.raises(DataError, match="missing session"):
        regime.load_observations(store, spec, days[-1])


def test_a_stale_series_fails_loudly(tmp_path):
    days = business_days(120)
    values = 100 + np.arange(120, dtype=float)
    store = store_with(tmp_path, Series.EQUITY, days[:100], values[:100])
    spec = MarketSpec("US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 1)
    with pytest.raises(DataError, match="stale"):
        regime.load_observations(store, spec, days[-1])


def test_a_sparse_series_may_skip_sessions_and_says_so(tmp_path):
    days = business_days(120)
    values = 100 + np.arange(120, dtype=float)
    keep = [index for index in range(120) if index % 17]
    store = store_with(tmp_path, Series.GOLD, [days[i] for i in keep], values[keep])
    spec = MarketSpec("GOLD", Series.GOLD, Series.GOLD, Metric.PRICE, 21, 252.0, 21, 1)
    _, _, notes = regime.load_observations(store, spec, days[-1])
    assert any("no print" in note for note in notes)


def test_a_missing_market_fails_loudly(tmp_path):
    store = CsvStore(tmp_path)
    store.replace([])
    spec = MarketSpec("US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 1)
    with pytest.raises(DataError, match="no observations"):
        regime.load_observations(store, spec, date(2020, 1, 2))


def test_published_close_is_the_close_on_the_record_date(tmp_path):
    """The loader and the labeller must agree on which close belongs to which date.

    ``observations`` drops the warm-up rows, so indexing the stored values by the
    record's position published the close from a full window earlier. This goes
    through the real loader rather than a hand-aligned array, which is why the
    other tests could not see it.
    """
    days = calendars.sessions("NYSE", date(2000, 1, 3), date(2002, 7, 1))
    values = 100 * np.exp(np.cumsum(np.linspace(0.0005, -0.0002, len(days))))
    stamp = datetime.now(UTC)
    store = CsvStore(tmp_path)
    store.replace(
        [
            Observation(Series.EQUITY, day, float(value), "test", stamp)
            for day, value in zip(days, values)
        ]
    )
    spec = MarketSpec("US_EQ", Series.EQUITY, Series.EQUITY, Metric.PRICE, 21, 252.0, 21, 1)
    built, closes, _ = regime.load_observations(store, spec, days[-1])
    labelled = regime.label_market(spec, built, closes, config=FAST)
    by_date = dict(zip(days, values))
    assert labelled.records
    for record in labelled.records:
        assert record.close == pytest.approx(float(by_date[record.as_of_date])), record.as_of_date
    # A close from the warm-up tail would be 21 sessions early, so make sure the
    # first record is not simply reading the series start either.
    assert labelled.records[0].close != pytest.approx(float(values[0]))


def test_the_universe_is_the_six_daily_markets_of_spec_one():
    """MARK-16 settled six markets with no crypto and one daily parameter set.

    The window and horizon are 21 sessions, annualisation is 252 and the first
    fit needs 5 years. This fails if a per-market or crypto branch comes back.
    """
    assert [spec.market for spec in regime.MARKETS] == list(regime.MARKET_BY_NAME)
    assert {spec.window for spec in regime.MARKETS} == {21}
    assert {spec.annualisation for spec in regime.MARKETS} == {252.0}
    assert {spec.horizon for spec in regime.MARKETS} == {21}
    assert {spec.minimum_history_years for spec in regime.MARKETS} == {5}
    assert not hasattr(regime, "BTC")
