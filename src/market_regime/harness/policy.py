"""The pinned evaluation policy.

One frozen object holds every choice the harness makes: segment boundaries, the
cutoff that seals future outcomes, the scored universe and its horizons, the
classifier settings, thresholds, costs, seeds and bootstrap settings. Its digest
is recorded in the scorecard, so a scorecard can never be compared against a
report produced under different rules (spec §2.1).

Two rules are enforced rather than documented:

- **The sealed block is unreadable.** ``require_readable`` refuses any date after
  ``cutoff``. The loader calls it on every observation it reads, so a scorecard
  run cannot see 2021+ outcomes even by accident.
- **The judgment window is complete, the sealed block is not.** ``holdout``
  runs from 2015-01-01 to the cutoff, which is exactly scope spec v0.6 §4's
  judgment window. The sealed block begins the next session and is never read.

The defaults are the v1 scope spec (§4) and the evaluation-loop spec (§2.1-§2.4),
with the two documented deviations in ``notes``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from datetime import date
from types import MappingProxyType
from typing import Mapping

from .. import hmm
from ..features import Metric
from ..regime import DEFAULT_CONFIG, MARKET_BY_NAME, Config, MarketSpec
from ..sources import DataError, Series

# Bumped when the harness's own scoring definitions change, so old scorecards
# can be told apart from new ones even under the same policy digest.
HARNESS_RELEASE = "mr-harness-v1.0"

# v1 labels six markets and no crypto (scope v0.6 §1, MARK-16), and the
# classifier no longer defines a `BTC` spec, so the scored universe is
# `MARKET_BY_NAME` alone. The retired specification stays here only so a policy
# or scorecard that still names `BTC` — the published MARK-4 scorecard's
# `costs_bps` block does — remains readable, and so `Policy.as_dict()` keeps the
# digest the committed artifacts were produced under.
RETIRED_BTC = MarketSpec(
    market="BTC",
    series=Series.BTC,
    calendar_series=Series.BTC,
    metric=Metric.PRICE,
    window=30,
    annualisation=365.0,
    horizon=30,
    minimum_history_years=3,
)

SPECS: dict[str, MarketSpec] = {**MARKET_BY_NAME, RETIRED_BTC.market: RETIRED_BTC}


@dataclass(frozen=True)
class Segment:
    """A named, inclusive date range."""

    name: str
    start: date
    end: date

    def as_dict(self) -> dict:
        return {"name": self.name, "start": self.start.isoformat(), "end": self.end.isoformat()}


@dataclass(frozen=True)
class Thresholds:
    """Every pass/fail threshold, in one place (scope spec §4, eval loop §1.2)."""

    # A: episode alignment
    episode_share: float = 0.70
    covid_share: float = 0.80
    calm_share: float = 0.80
    # B: stability
    changes_per_year: float = 12.0
    worst_year_changes: int = 24
    median_regime_days: float = 15.0
    short_regime_share: float = 0.10
    seed_agreement: float = 0.95
    # C: return expectation quality
    c1_markets: int = 4
    coverage_low: float = 0.70
    coverage_high: float = 0.90
    volatility_ratio: float = 1.50
    sharpe_margin: float = 0.05
    drawdown_cut: float = 0.20
    # D and shared machinery
    lookahead_pairs: int = 50
    minimum_benchmark_windows: int = 20

    def as_dict(self) -> dict:
        return {name: getattr(self, name) for name in self.__dataclass_fields__}


@dataclass(frozen=True)
class ModelSettings:
    """The classifier settings the harness replays (spec §2)."""

    states: int = 3
    seeds: tuple[int, ...] = hmm.DEFAULT_SEEDS
    max_iter: int = hmm.DEFAULT_MAX_ITER
    tol: float = hmm.DEFAULT_TOL
    entry_probability: float = 0.6
    confirm_closes: int = 3
    ambiguous_below: float = 0.5
    band_paths: int = hmm.BAND_PATHS

    def as_dict(self) -> dict:
        return {
            "states": self.states,
            "seeds": list(self.seeds),
            "max_iter": self.max_iter,
            "tol": self.tol,
            "entry_probability": self.entry_probability,
            "confirm_closes": self.confirm_closes,
            "ambiguous_below": self.ambiguous_below,
            "band_paths": self.band_paths,
        }


@dataclass(frozen=True)
class Policy:
    """Frozen scoring policy. Change it in a reviewable commit, not at run time."""

    identifier: str = "v1-epoch0"
    version: str = "1.0"

    # --- dates -----------------------------------------------------------
    # Last observation date the research role may read (eval loop §2.1).
    cutoff: date = date(2020, 12, 31)
    # First date of the sealed verification block (eval loop §2.5).
    sealed_start: date = date(2021, 1, 4)
    verification_end: date = date(2026, 12, 11)
    # Full scoring window start (scope §1 "Evaluation from"). The first
    # published label is 2005-02-02, so a mask that starts here still begins on
    # the first label.
    evaluation_from: date = date(2005, 1, 1)
    # Eval loop §2.1: training (development) is the first label through
    # 2014-12-31; test is the judgment window, 2015-01-02 through the cutoff.
    training_start: date = date(2005, 1, 1)
    training_end: date = date(2014, 12, 31)
    test_start: date = date(2015, 1, 2)
    holdout_start: date = date(2015, 1, 2)
    selection_end: date = date(2014, 12, 31)

    # --- universe --------------------------------------------------------
    markets: tuple[str, ...] = ("US_EQ", "UST10Y", "USD", "GOLD", "OIL", "COMMOD")
    # Horizon overrides; anything absent uses the classifier's own spec.
    horizons: Mapping[str, int] = field(default_factory=dict)

    # --- model -----------------------------------------------------------
    model_release: str = DEFAULT_CONFIG.model_version.split("+")[0]
    model: ModelSettings = field(default_factory=ModelSettings)
    robustness_seeds: tuple[int, ...] = (11, 12, 13, 14, 15, 16, 17, 18, 19, 20)

    # --- scoring ---------------------------------------------------------
    # Scope spec v0.6 §4: the target runs from the origin's next close through
    # the close 22 sessions after it, so a scored window is lag + horizon long.
    target_lag: int = 1
    thresholds: Thresholds = field(default_factory=Thresholds)
    headline_candidates: tuple[str, ...] = ("exp_ret_1m", "hist_ret_1m_label")
    # Estimators are chosen by training RFS and frozen before any test scoring
    # (eval loop §3 epoch 0, scope v0.6 Q9). There is no test-window rule: it
    # would select on the data the verdict is measured against.
    headline_selection: str = "pre_2015"
    cost_bps: float = 5.0
    btc_cost_bps: float = 20.0
    bootstrap_paths: int = 10_000
    # Monthly origins are three sessions' worth of overlap at a 63-session block.
    bootstrap_mean_block: int = 3
    bootstrap_seed: int = 20_260_101
    lookahead_seed: int = 4_242
    # D3's evidence is normally the truncation replay, which relabels every
    # market in full in a separate worker. These settings are the fallback for a
    # run with --lookahead-pairs 0: repeat one market, because a full six-market
    # repeat would double the scorecard for no extra information.
    determinism_repeats: int = 1
    determinism_markets: tuple[str, ...] = ("US_EQ",)

    notes: tuple[str, ...] = (
        "Segments follow eval loop §2.1 and scope spec v0.6 §4: training "
        "(development) is the first label through 2014-12-31, test is the "
        "judgment window 2015-01-02 through 2020-12-31, and 2021-01-04 onward "
        "is sealed verification.",
        "Headline estimators are selected by RFS on the development segment and "
        "frozen (scope §3, answered in v0.6 Q9); evaluating the alternative by "
        "judgment-window RFS is reported as a diagnostic but does not set the "
        "headline.",
        "Warm-up (each input's first observation in 2000 to the first five-year "
        "fit) is unscored; the first label is 2005-02-02 for all six markets.",
        "A scorecard run refuses any store holding observations after the "
        "cutoff; a separately provisioned pre-cutoff snapshot is required.",
    )

    def __post_init__(self) -> None:
        horizons = dict(self.horizons)
        for market, horizon in horizons.items():
            if market not in SPECS:
                raise DataError(f"{market}: unknown market in the horizon overrides")
            if not isinstance(horizon, int) or horizon < 1:
                raise DataError(f"{market}: horizon must be a positive integer")
        object.__setattr__(self, "horizons", MappingProxyType(horizons))
        if self.cutoff >= self.sealed_start:
            raise DataError("the policy cutoff must fall before the sealed block starts")
        if self.training_end >= self.test_start:
            raise DataError("the training segment must end before the test segment starts")
        if self.selection_end >= self.holdout_start:
            raise DataError("estimator selection must end before the hold-out starts")
        if self.headline_selection != "pre_2015":
            raise DataError(
                "the only headline selection rule is 'pre_2015': choosing on the "
                "test window would select on the judgment data"
            )
        if len(self.robustness_seeds) < 2:
            raise DataError("the robustness seed set needs at least two seeds")
        if self.target_lag < 0:
            raise DataError("the target lag cannot be negative")
        if set(self.robustness_seeds) & set(self.model.seeds):
            raise DataError("the robustness seed set must differ from the primary seeds")

    # A frozen policy holds one mapping proxy, which cannot be pickled; process
    # pool workers receive the policy as an argument, so restore it on unpack.
    def __getstate__(self) -> dict:
        state = dict(self.__dict__)
        state["horizons"] = dict(self.horizons)
        return state

    def __setstate__(self, state: dict) -> None:
        state["horizons"] = MappingProxyType(state["horizons"])
        self.__dict__.update(state)

    # --- segments --------------------------------------------------------
    @property
    def training(self) -> Segment:
        return Segment("training", self.training_start, self.training_end)

    @property
    def test(self) -> Segment:
        return Segment("test", self.test_start, self.cutoff)

    @property
    def holdout(self) -> Segment:
        return Segment("holdout", self.holdout_start, self.cutoff)

    @property
    def selection(self) -> Segment:
        return Segment("selection", self.evaluation_from, self.selection_end)

    @property
    def full(self) -> Segment:
        return Segment("full", self.evaluation_from, self.cutoff)

    # --- universe --------------------------------------------------------
    def horizon(self, market: str) -> int:
        spec = SPECS.get(market)
        if spec is None:
            raise DataError(f"{market}: unknown market")
        return self.horizons.get(market, spec.horizon)

    def market_spec(self, market: str) -> MarketSpec:
        spec = SPECS.get(market)
        if spec is None:
            raise DataError(f"{market}: unknown market")
        return replace(spec, horizon=self.horizon(market))

    def cost_bps_for(self, market: str) -> float:
        if market == "BTC":
            return self.btc_cost_bps
        if market not in SPECS:
            raise DataError(f"{market}: unknown market")
        return self.cost_bps

    def classifier_config(self, *, seeds: tuple[int, ...] | None = None) -> Config:
        """The classifier's frozen config, with the policy's seeds unless overridden."""
        return Config(
            states=self.model.states,
            seeds=tuple(seeds) if seeds is not None else self.model.seeds,
            max_iter=self.model.max_iter,
            tol=self.model.tol,
            entry_probability=self.model.entry_probability,
            confirm_closes=self.model.confirm_closes,
            ambiguous_below=self.model.ambiguous_below,
            band_paths=self.model.band_paths,
        )

    # --- the seal --------------------------------------------------------
    def is_sealed(self, day: date) -> bool:
        return self.sealed_start <= day <= self.verification_end

    def require_readable(self, days) -> None:
        """Refuse to read a sealed date, whatever the caller intended."""
        late = [day for day in days if day > self.cutoff]
        if late:
            raise DataError(
                f"{len(late)} observation(s) later than the {self.cutoff} cutoff, "
                f"first {min(late)}: the sealed verification block "
                f"({self.sealed_start} to {self.verification_end}) is not readable by "
                f"the research harness. Provision a pre-cutoff snapshot with "
                f"`market-regime-harness provision`."
            )

    # --- identity --------------------------------------------------------
    def as_dict(self) -> dict:
        return {
            "identifier": self.identifier,
            "version": self.version,
            "cutoff": self.cutoff.isoformat(),
            "sealed_start": self.sealed_start.isoformat(),
            "verification_end": self.verification_end.isoformat(),
            "evaluation_from": self.evaluation_from.isoformat(),
            "selection_end": self.selection_end.isoformat(),
            "segments": {
                "training": self.training.as_dict(),
                "test": self.test.as_dict(),
                "holdout": self.holdout.as_dict(),
                "selection": self.selection.as_dict(),
            },
            "markets": list(self.markets),
            "horizons": {market: self.horizon(market) for market in self.markets},
            "model": self.model.as_dict(),
            "model_release": self.model_release,
            "robustness_seeds": list(self.robustness_seeds),
            "thresholds": self.thresholds.as_dict(),
            "target_lag": self.target_lag,
            "headline_candidates": list(self.headline_candidates),
            "headline_selection": self.headline_selection,
            "costs_bps": {
                "default": self.cost_bps,
                "BTC": self.btc_cost_bps,
                "per_market": {market: self.cost_bps_for(market) for market in self.markets},
            },
            "bootstrap": {
                "paths": self.bootstrap_paths,
                "mean_block": self.bootstrap_mean_block,
                "seed": self.bootstrap_seed,
            },
            "lookahead_seed": self.lookahead_seed,
            "determinism_repeats": self.determinism_repeats,
            "determinism_markets": list(self.determinism_markets),
            "notes": list(self.notes),
        }

    def canonical_json(self) -> str:
        return json.dumps(self.as_dict(), sort_keys=True, separators=(",", ":"))

    def digest(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()

    @property
    def policy_hash(self) -> str:
        return self.digest()

    @property
    def model_version(self) -> str:
        return f"{self.model_release}+{self.digest()[:12]}"


DEFAULT_POLICY = Policy()
