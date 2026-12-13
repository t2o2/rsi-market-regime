"""The raw feed library from `docs/specs/raw-feed-catalogue.md`.

Every feed here is an input, not a labelled market: nothing in this module produces a
regime label or a return expectation. The library is stored point-in-time in the same
store as the labelled inputs, and it never shortens their shared window.

The module holds three things the rest of the job needs:

* the registry of catalogue feeds, their calendars, publication times and staleness limits;
* an as-of reader that answers "what did I know at 19:00 New York on run date t", so
  Asia-Pacific closes on t qualify for the same NYSE run;
* per-feed cross-checks, including the published MOVE prints the catalogue calls for.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from functools import cache
from typing import Collection, Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

from .calendars import PUBLICATION_CUTOFF, business_days_between, next_business_day, sessions
from .markets import BACKFILL_START, Market
from .sources import Fred, Series, Yahoo
from .storage import Observation, latest_observations

NEW_YORK = ZoneInfo("America/New_York")
# FRED publishes a daily value about a day after the observation date, so the reader
# models that delay instead of letting a run date t claim FRED's value for t.
FRED_RELEASE = time(8, 15)
# The catalogue's limit for a daily feed. A no-print is not forward filled: the record
# keeps its own observation date and counts against this limit.
STALENESS_DAYS = 3
# Largest interior hole a feed may show before the coverage check fails it: well above a
# normal holiday run and tight enough to catch a truncated feed. A verified provider gap is
# excused by name, and a feed whose early history is genuinely coarse declares the period it
# covers, so the check reports new breakage instead of re-litigating known history. MARK-2
# records its own gaps as date-specific exceptions for the same reason.
MAX_HOLE_BDAYS = 10


@dataclass(frozen=True)
class LibraryFeed:
    """A catalogue feed plus the publication facts the as-of reader needs."""

    group: str
    market: Market
    source: str
    timezone: ZoneInfo
    close: time | None
    release_lag_days: int = 0
    staleness_days: int = STALENESS_DAYS
    # Exchange calendar used to count expected sessions for the coverage check. None means
    # business days, for feeds with no single exchange (FRED, FX).
    calendar: str | None = None
    # Verified gaps, as (last print before, first print after). Anything else wider than
    # MAX_HOLE_BDAYS is new breakage.
    hole_exceptions: tuple[tuple[date, date], ...] = ()
    # A feed whose free history is genuinely coarser before this date gets MAX_HOLE_BDAYS
    # raised to coarse_hole_bdays for holes that end on or before it.
    coarse_until: date | None = None
    coarse_hole_bdays: int = MAX_HOLE_BDAYS
    role: str = "library"
    note: str = ""

    @property
    def series(self) -> Series:
        return self.market.series

    @property
    def start(self) -> date:
        return self.market.start


def _yahoo(
    group: str,
    series: Series,
    symbol: str,
    *,
    timezone: ZoneInfo,
    close: time,
    start: date = BACKFILL_START,
    role: str = "library",
    note: str = "",
    meta_symbol: str | None = None,
    positive: bool = True,
    calendar: str | None = None,
    hole_exceptions: tuple[tuple[date, date], ...] = (),
    coarse_until: date | None = None,
    coarse_hole_bdays: int = MAX_HOLE_BDAYS,
) -> LibraryFeed:
    market = Market(
        series,
        Yahoo(symbol, timezone=timezone, meta_symbol=meta_symbol, positive=positive),
        # Every calendar date: a valid weekend print is kept, and Yahoo's null weekend stubs
        # fall out because a no-print is never stored. Freshness is the business-day age.
        calendar="ALL",
        start=start,
        sparse=True,
        staleness_bdays=STALENESS_DAYS,
        tolerate_no_prints=True,
    )
    return LibraryFeed(
        group, market, f"Yahoo {symbol}", timezone, close, role=role, note=note,
        calendar=calendar, hole_exceptions=hole_exceptions, coarse_until=coarse_until,
        coarse_hole_bdays=coarse_hole_bdays,
    )


def _fred(
    group: str,
    series: Series,
    symbol: str,
    *,
    start: date = BACKFILL_START,
    positive: bool = False,
    role: str = "library",
    note: str = "",
) -> LibraryFeed:
    market = Market(
        series,
        Fred(symbol, positive=positive),
        # FRED's daily series print weekends and holidays too; keep every observation and
        # measure freshness in business days instead of dropping non-business dates.
        calendar="ALL",
        start=start,
        lag=1,
        sparse=True,
        staleness_bdays=STALENESS_DAYS,
        tolerate_no_prints=True,
    )
    return LibraryFeed(
        group, market, f"FRED {symbol}", NEW_YORK, None, release_lag_days=1, role=role, note=note,
    )


@cache
def library_feeds() -> tuple[LibraryFeed, ...]:
    """Every feed in the catalogue, with v0.2's removals already applied."""

    return (
        # A. Equities, in local currency. The Asia-Pacific entries close hours before
        # the 19:00 New York run, so their session date t qualifies for NYSE run t.
        _yahoo("A. Equities / global", Series.MSCI_WORLD, "^990100-USD-STRD", calendar="XNYS",
               timezone=NEW_YORK, close=time(16),
               note="USD price index; Yahoo repeats a null Sunday stub each week"),
        _yahoo("A. Equities / global", Series.ACWI, "ACWI", calendar="XNYS",
               timezone=NEW_YORK, close=time(16), start=date(2008, 3, 28),
               note="USD ETF, so an adjusted-free price series"),
        _yahoo("A. Equities / emerging", Series.EEM, "EEM", calendar="XNYS",
               timezone=NEW_YORK, close=time(16), start=date(2003, 4, 14),
               note="USD ETF; the MSCI EM index symbol prints only one day"),
        _yahoo("A. Equities / Asia-Pacific", Series.HANG_SENG, "^HSI", calendar="XHKG",
               timezone=ZoneInfo("Asia/Hong_Kong"), close=time(16, 10)),
        _yahoo("A. Equities / Asia-Pacific", Series.SHANGHAI, "000001.SS", calendar="XSHG",
               timezone=ZoneInfo("Asia/Shanghai"), close=time(15)),
        _yahoo("A. Equities / Asia-Pacific", Series.KOSPI, "^KS11", calendar="XKRX",
               timezone=ZoneInfo("Asia/Seoul"), close=time(15, 30)),
        _yahoo("A. Equities / Asia-Pacific", Series.TAIEX, "^TWII", calendar="XTAI",
               timezone=ZoneInfo("Asia/Taipei"), close=time(13, 30)),
        _yahoo("A. Equities / Asia-Pacific", Series.SENSEX, "^BSESN", calendar="XBOM",
               timezone=ZoneInfo("Asia/Kolkata"), close=time(15, 30)),
        _yahoo("A. Equities / Asia-Pacific", Series.NIFTY, "^NSEI", calendar="XNSE",
               timezone=ZoneInfo("Asia/Kolkata"), close=time(15, 30), start=date(2007, 9, 17)),
        _yahoo("A. Equities / Asia-Pacific", Series.ASX_200, "^AXJO", calendar="XASX",
               timezone=ZoneInfo("Australia/Sydney"), close=time(16, 10)),
        _yahoo("A. Equities / Americas", Series.TSX, "^GSPTSE", calendar="XTSE",
               timezone=ZoneInfo("America/Toronto"), close=time(16)),
        _yahoo("A. Equities / Americas", Series.IBOVESPA, "^BVSP", calendar="BVMF",
               timezone=ZoneInfo("America/Sao_Paulo"), close=time(17)),
        _yahoo("A. Equities / Americas", Series.IPC, "^MXX", calendar="XMEX",
               timezone=ZoneInfo("America/Mexico_City"), close=time(15)),
        _yahoo("A. Equities / US internals", Series.NASDAQ_100, "^NDX", calendar="XNYS",
               timezone=NEW_YORK, close=time(16)),
        _yahoo("A. Equities / US internals", Series.RUSSELL_2000, "^RUT", calendar="XNYS",
               timezone=NEW_YORK, close=time(16)),
        # B. Rates and curves. Yahoo's yield indices close with the cash market; FRED
        # constant-maturity series arrive a day later, which the `lag` handles.
        _yahoo("B. Rates / US curve", Series.IRX, "^IRX", calendar="SIFMAUS",
               timezone=ZoneInfo("America/Chicago"), close=time(15, 15), positive=False),
        _yahoo("B. Rates / US curve", Series.FVX, "^FVX", calendar="SIFMAUS",
               timezone=ZoneInfo("America/Chicago"), close=time(15, 15), positive=False),
        _yahoo("B. Rates / US curve", Series.TNX, "^TNX", calendar="SIFMAUS",
               timezone=ZoneInfo("America/Chicago"), close=time(15, 15), positive=False),
        _yahoo("B. Rates / US curve", Series.TYX, "^TYX", calendar="SIFMAUS",
               timezone=ZoneInfo("America/Chicago"), close=time(15, 15), positive=False),
        _fred("B. Rates / US curve", Series.DGS2, "DGS2"),
        _fred("B. Rates / US policy and spreads", Series.FED_FUNDS, "DFF"),
        _fred("B. Rates / US policy and spreads", Series.T10Y2Y, "T10Y2Y"),
        _fred("B. Rates / US policy and spreads", Series.T10Y3M, "T10Y3M"),
        _fred("B. Rates / real yields and breakevens", Series.DFII10, "DFII10",
              start=date(2003, 1, 2)),
        _fred("B. Rates / real yields and breakevens", Series.T10YIE, "T10YIE",
              start=date(2003, 1, 2)),
        _fred("B. Rates / real yields and breakevens", Series.T5YIFR, "T5YIFR",
              start=date(2003, 1, 2)),
        _fred("B. Rates / US credit", Series.CREDIT, "BAA10Y", positive=True),
        # C. Volatility. Yahoo shows the wrong name for ^MOVE; `cross_checks` pins the
        # values against published MOVE prints instead of trusting the label.
        _yahoo("C. Volatility", Series.VIX_INDEX, "^VIX", calendar="XNYS",
               timezone=ZoneInfo("America/Chicago"), close=time(15, 15)),
        _yahoo("C. Volatility", Series.VIX3M, "^VIX3M", calendar="XNYS",
               timezone=NEW_YORK, close=time(16, 15), start=date(2006, 7, 17)),
        _yahoo("C. Volatility", Series.MOVE, "^MOVE", calendar="XNYS",
               timezone=NEW_YORK, close=time(16), start=date(2002, 11, 12),
               note="Yahoo names this Northern Trust iBoxx, not MOVE; values cross-check"),
        _fred("C. Volatility", Series.OVX, "OVXCLS", start=date(2007, 5, 10), positive=True),
        _fred("C. Volatility", Series.GVZ, "GVZCLS", start=date(2008, 6, 3), positive=True),
        _fred("C. Volatility", Series.VIXCLS, "VIXCLS", positive=True, role="cross-check",
              note="second source for ^VIX, stored for the cross-check only"),
        # D. FX, in the quote currency as published. The H.10 DEX series is dropped: its
        # last print was a week stale. Yahoo reports the meta symbol for JPY=X and CHF=X
        # as USDJPY=X and USDCHF=X, so the adapter pins the alias.
        _yahoo("D. FX / majors", Series.EURUSD, "EURUSD=X", meta_symbol="EURUSD=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2003, 12, 1),
               hole_exceptions=((date(2008, 8, 8), date(2008, 8, 26)),),
               note="Yahoo has no print from 2008-08-08 to 2008-08-26"),
        _yahoo("D. FX / majors", Series.USDJPY, "JPY=X", meta_symbol="USDJPY=X",
               timezone=ZoneInfo("Europe/London"), close=time(16),
               hole_exceptions=((date(2008, 8, 8), date(2008, 8, 26)),),
               note="Yahoo has no print from 2008-08-08 to 2008-08-26"),
        _yahoo("D. FX / majors", Series.GBPUSD, "GBPUSD=X", meta_symbol="GBPUSD=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2003, 12, 1)),
        _yahoo("D. FX / majors", Series.USDCHF, "CHF=X", meta_symbol="USDCHF=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2003, 9, 17)),
        _yahoo("D. FX / majors", Series.AUDUSD, "AUDUSD=X", meta_symbol="AUDUSD=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2006, 5, 16)),
        _yahoo("D. FX / majors", Series.USDCAD, "CAD=X", meta_symbol="USDCAD=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2003, 9, 17)),
        _yahoo("D. FX / EM", Series.USDCNY, "CNY=X", meta_symbol="USDCNY=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2001, 6, 25),
               hole_exceptions=((date(2003, 4, 29), date(2003, 12, 1)),),
               note="Yahoo has no print from 2003-04-29 to 2003-12-01"),
        _yahoo("D. FX / EM", Series.USDINR, "INR=X", meta_symbol="USDINR=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2003, 12, 1),
               hole_exceptions=((date(2008, 7, 31), date(2008, 8, 26)),),
               note="Yahoo has no print from 2008-07-31 to 2008-08-26"),
        _yahoo("D. FX / EM", Series.USDMXN, "MXN=X", meta_symbol="USDMXN=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2003, 12, 1)),
        _yahoo("D. FX / EM", Series.USDBRL, "BRL=X", meta_symbol="USDBRL=X",
               timezone=ZoneInfo("Europe/London"), close=time(16), start=date(2003, 12, 1),
               hole_exceptions=((date(2004, 8, 26), date(2006, 3, 24)),
                                (date(2008, 7, 31), date(2008, 8, 26))),
               note="Yahoo has no print from 2004-08-26 to 2006-03-24, and 17 business days "
                    "around 2008-08"),
        # E. Commodities, front-month futures. Every one carries the catalogue's roll
        # caveat: store raw, use only as a ratio or with roll dates excluded. They settle
        # on CME's 17:00 New York session end, still inside the 19:00 run cutoff.
        _yahoo("E. Commodities", Series.SILVER, "SI=F", calendar="CMES",
               timezone=NEW_YORK, close=time(17), start=date(2000, 8, 30),
               note="roll caveat: no raw-level returns"),
        _yahoo("E. Commodities", Series.PLATINUM, "PL=F", calendar="CMES",
               timezone=NEW_YORK, close=time(17), coarse_until=date(2010, 12, 31),
               coarse_hole_bdays=60,
               note="roll caveat: no raw-level returns; Yahoo prints platinum monthly "
                    "until 2010, at most 55 business days apart"),
        _yahoo("E. Commodities", Series.COPPER, "HG=F", calendar="CMES",
               timezone=NEW_YORK, close=time(17), start=date(2000, 8, 30),
               note="roll caveat: copper/gold ratio only"),
        _yahoo("E. Commodities", Series.BRENT_FUTURES, "BZ=F", calendar="CMES",
               timezone=NEW_YORK, close=time(17), start=date(2007, 7, 30),
               hole_exceptions=((date(2009, 4, 14), date(2009, 5, 1)),),
               note="roll caveat: no raw-level returns; Yahoo has no print from "
                    "2009-04-14 to 2009-05-01"),
        _yahoo("E. Commodities", Series.NATURAL_GAS, "NG=F", calendar="CMES",
               timezone=NEW_YORK, close=time(17), start=date(2000, 8, 30),
               note="roll caveat: no raw-level returns"),
        _yahoo("E. Commodities", Series.WHEAT, "ZW=F", calendar="CMES",
               timezone=NEW_YORK, close=time(17), start=date(2000, 7, 17),
               note="roll caveat: no raw-level returns"),
        _yahoo("E. Commodities", Series.CORN, "ZC=F", calendar="CMES",
               timezone=NEW_YORK, close=time(17), start=date(2000, 7, 17),
               note="roll caveat: no raw-level returns"),
        _yahoo("E. Commodities", Series.SOYBEAN, "ZS=F", calendar="CMES",
               timezone=NEW_YORK, close=time(17), start=date(2000, 9, 15),
               note="roll caveat: no raw-level returns"),
    )


def library_universe() -> tuple[Market, ...]:
    return tuple(feed.market for feed in library_feeds())


def released_at(feed: LibraryFeed, day: date) -> datetime:
    """When the observation for `day` was available to a New York run."""
    if feed.close is not None:
        return datetime.combine(day, feed.close, tzinfo=feed.timezone).astimezone(UTC)
    released = next_business_day(day + timedelta(days=feed.release_lag_days))
    return datetime.combine(released, FRED_RELEASE, tzinfo=NEW_YORK).astimezone(UTC)


def release_day(feed: LibraryFeed, day: date) -> date:
    return released_at(feed, day).astimezone(NEW_YORK).date()


def staleness_days(feed: LibraryFeed, observation_day: date, run_date: date) -> int:
    """Business-day age of a print, measured from the day it was released."""
    return business_days_between(release_day(feed, observation_day), run_date)


@dataclass(frozen=True)
class Snapshot:
    values: Mapping[Series, Observation]
    withheld: Mapping[Series, str]
    # Feeds whose value comes from a print first downloaded after the run cutoff: a live
    # run passes `known_at` and is never marked, a backfilled store is.
    reconstructed: frozenset[Series] = frozenset()


def cutoff_at(run_date: date) -> datetime:
    return datetime.combine(run_date, PUBLICATION_CUTOFF, tzinfo=NEW_YORK)


def held_versions(
    observations: Iterable[Observation],
    run_date: date,
    *,
    known_at: datetime | None = None,
) -> dict[Series, dict[date, Observation]]:
    """The version of each stored print to use for a run on `run_date`.

    With `known_at` (a live run passes the instant it retrieved its data), every version
    stored by then is eligible and the newest wins: that is exactly what the run itself
    fetched, so its own prints for `run_date` are visible. A live run stamps its rows just
    after the 19:00 cutoff, so gating on the cutoff alone would throw them away.

    Without `known_at` (a replay), each print is taken at the version the store first saw.
    A later vendor correction is therefore never replayed into an earlier run. A print that
    was first downloaded after the cutoff is still returned, but the feed is reported as
    `reconstructed`, because a backfilled store cannot prove what was on screen at 19:00.
    """
    if known_at is not None:
        return latest_observations(observations, run_date, known_at=known_at)
    first: dict[Series, dict[date, Observation]] = {}
    for row in observations:
        if row.date > run_date:
            continue
        cell = first.setdefault(row.series, {})
        current = cell.get(row.date)
        if current is None or row.retrieved_at < current.retrieved_at:
            cell[row.date] = row
    return first


def _released_snapshot(
    held: Mapping[Series, Mapping[date, Observation]],
    run_date: date,
    feeds: Sequence[LibraryFeed] | None,
) -> tuple[dict[Series, Observation], dict[Series, str]]:
    cutoff = cutoff_at(run_date)
    values: dict[Series, Observation] = {}
    withheld: dict[Series, str] = {}
    for feed in library_feeds() if feeds is None else feeds:
        candidates = []
        for day, observation in held.get(feed.series, {}).items():
            released = released_at(feed, day)
            if released < cutoff:
                candidates.append((released, day, observation))
        if not candidates:
            if run_date < feed.start:
                withheld[feed.series] = f"starts after the run date ({feed.start})"
            else:
                withheld[feed.series] = f"nothing released before {cutoff:%Y-%m-%d %H:%M} New York"
            continue
        _, day, observation = max(candidates, key=lambda item: (item[0], item[1]))
        age = staleness_days(feed, day, run_date)
        if age > feed.staleness_days:
            withheld[feed.series] = (
                f"stale: {day} is {age} business days old (limit {feed.staleness_days})"
            )
            continue
        values[feed.series] = observation
    return values, withheld


# A run withholds a feed whose recent prints disagree with their cross-check. Older
# disagreements are a backfill finding for the report, not a reason to withhold today's
# value forever.
REPLAY_WINDOW = timedelta(days=14)


def as_of_snapshot(
    observations: Iterable[Observation],
    run_date: date,
    *,
    feeds: Sequence[LibraryFeed] | None = None,
    verify: bool = True,
    window_start: date | None = None,
    expected: Collection[Series] | None = frozenset(),
    failures: Mapping[Series, str] | None = None,
    known_at: datetime | None = None,
) -> Snapshot:
    """What a 19:00 New York run on `run_date` knew, per feed.

    Each print is taken at the version the run knew (see `held_versions`), gated by each
    feed's publication time. A feed past its staleness limit, or whose recent prints fail
    their cross-check, is withheld with the reason instead of being returned forward-filled.
    """
    held = held_versions(observations, run_date, known_at=known_at)
    values, withheld = _released_snapshot(held, run_date, feeds)
    reconstructed = frozenset(
        series for series, observation in values.items()
        if known_at is None and observation.retrieved_at >= cutoff_at(run_date)
    )
    if verify:
        for check in consistency_checks(
            held, run_date, feeds=feeds, since=run_date - REPLAY_WINDOW,
            window_start=window_start, expected=expected,
        ):
            if check.failures and check.series in values:
                withheld[check.series] = f"failed {check.label}: {check.failures[0]}"
                del values[check.series]
    for series, reason in (failures or {}).items():
        # A feed that failed this run is withheld even when it has no fresh value at all,
        # so its status names the failure instead of an unrelated reason.
        values.pop(series, None)
        withheld[series] = f"failed this run: {reason}"
        reconstructed = reconstructed - {series}
    return Snapshot(values, withheld, reconstructed)


# --- Cross-checks -------------------------------------------------------------------
#
# Each check compares stored series, so a provider outage on one feed fails that feed's
# check without turning into an ingestion failure for the other. The tolerances are set
# from the history of each pair; the comment records the worst disagreement observed
# through 2020, so a tightened threshold has to be argued against real data.


@dataclass(frozen=True)
class IdentityCheck:
    """`series` must equal `minuend - subtrahend` on every common date."""

    label: str
    series: Series
    minuend: Series
    subtrahend: Series
    tolerance: Decimal


@dataclass(frozen=True)
class LevelCheck:
    """`series` and `reference` quote the same quantity from different providers."""

    label: str
    series: Series
    reference: Series
    tolerance: Decimal


IDENTITY_CHECKS = (
    # FRED computes T10Y2Y from DGS10 and DGS2; the identity held to the last digit on
    # all 5,253 common dates from 2000 through 2020.
    IdentityCheck("T10Y2Y = DGS10 - DGS2", Series.T10Y2Y, Series.YIELD, Series.DGS2,
                  Decimal("0.01")),
    # T10Y3M uses the 3-month secondary-market bill rate; the worst gap was 0.33 points
    # in May 2000, when the bill market was dislocated.
    IdentityCheck("T10Y3M = DGS10 - DTB3", Series.T10Y3M, Series.YIELD, Series.CASH,
                  Decimal("0.35")),
)

LEVEL_CHECKS = (
    # Yahoo's ^TNX against FRED's 10y constant-maturity yield: 0.109 points at worst
    # (2000-02-09).
    LevelCheck("^TNX vs DGS10", Series.TNX, Series.YIELD, Decimal("0.15")),
    # ^IRX is the 13-week discount rate, DTB3 the 3-month secondary rate: 0.51 points
    # apart at the 2008 bill dislocation.
    LevelCheck("^IRX vs DTB3", Series.IRX, Series.CASH, Decimal("0.60")),
    # Both are the CBOE VIX close, but vendors disagree on single dates (0.98 points on
    # 2014-10-15). The threshold leaves headroom for a vendor revision but is still too
    # tight for a different instrument.
    LevelCheck("^VIX vs VIXCLS", Series.VIX_INDEX, Series.VIXCLS, Decimal("3.5")),
)


@dataclass(frozen=True)
class PublishedPrint:
    day: date
    value: Decimal
    source: str


# Published MOVE closes used to confirm that Yahoo's ^MOVE really is the ICE BofA MOVE
# index, despite the misleading instrument name it serves for the symbol. Each print is
# a level a third party published; SIFMA gives its two without a calendar date, so those
# are dated by the session on which Yahoo shows the level. Yahoo matches all four exactly.
# Yahoo's history is not identical to ICE's on every date, so the check asks whether the
# symbol is MOVE, not whether every historical print matches the vendor of record. All
# prints predate 2021, so the check never reads the sealed verification window.
MOVE_PRINTS = (
    PublishedPrint(date(2008, 10, 10), Decimal("264.60"),
                   "TradingView TVC:MOVE, October 2008 peak"),
    PublishedPrint(date(2020, 1, 2), Decimal("57.20"),
                   "SIFMA COVID-19 market turmoil recap part II, start of 2020"),
    PublishedPrint(date(2020, 3, 9), Decimal("163.70"),
                   "SIFMA COVID-19 market turmoil recap part II, 2020 peak"),
    PublishedPrint(date(2020, 9, 29), Decimal("36.62"),
                   "TradingView TVC:MOVE; date of the then record low per SentimenTrader"),
)
MOVE_PRINT_TOLERANCE = Decimal("0.10")


@dataclass(frozen=True)
class CheckResult:
    label: str
    series: Series
    failures: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    skipped: bool = False
    # Every series the check reads, so a caller can tell whether it was answerable at all.
    requires: frozenset[Series] = frozenset()

    @property
    def passed(self) -> bool:
        return not self.failures and not self.skipped


def _values(
    rows: Mapping[Series, Mapping[date, Observation]],
    series: Series,
    as_of: date,
    since: date | None = None,
) -> dict[date, Decimal]:
    return {
        day: row.value for day, row in rows.get(series, {}).items()
        if day <= as_of and (since is None or day >= since)
    }


def _worst_days(bad: list[tuple[Decimal, date]], limit: int = 3) -> str:
    return ", ".join(
        f"{day} ({difference:.3f})" for difference, day in sorted(bad, reverse=True)[:limit]
    )


def _absent(
    label: str,
    series: Series,
    missing: list[Series],
    expected: Collection[Series] | None,
    requires: frozenset[Series],
) -> CheckResult:
    required = [name for name in missing if expected is None or name in expected]
    if required:
        return CheckResult(
            label, series, requires=requires,
            failures=(
                "cannot check: "
                + ", ".join(map(str, required))
                + " is not stored although this run ingests it",
            ),
        )
    return CheckResult(
        label, series, skipped=True, requires=requires,
        notes=("skipped: " + ", ".join(map(str, missing)) + " is not in this store",),
    )


def _identity_check(
    check: IdentityCheck,
    rows: Mapping[Series, Mapping[date, Observation]],
    as_of: date,
    *,
    since: date | None,
    expected: Collection[Series] | None,
) -> CheckResult:
    left = _values(rows, check.series, as_of, since)
    minuend = _values(rows, check.minuend, as_of, since)
    subtrahend = _values(rows, check.subtrahend, as_of, since)
    requires = frozenset({check.series, check.minuend, check.subtrahend})
    if not left:
        return CheckResult(check.label, check.series, skipped=True, requires=requires,
                           notes=(f"skipped: {check.series} is not stored",))
    absent = [
        series for series, values in ((check.minuend, minuend), (check.subtrahend, subtrahend))
        if not values
    ]
    if absent:
        return _absent(check.label, check.series, absent, expected, requires)
    common = sorted(set(left) & set(minuend) & set(subtrahend))
    if not common:
        return CheckResult(
            check.label, check.series, requires=requires,
            failures=(
                f"no date has {check.series}, {check.minuend} and {check.subtrahend} together "
                f"in {since or 'the'} window ({check.series} {min(left)}..{max(left)})",
            ),
        )
    bad = [
        (abs(left[day] - (minuend[day] - subtrahend[day])), day)
        for day in common
        if abs(left[day] - (minuend[day] - subtrahend[day])) > check.tolerance
    ]
    if bad:
        return CheckResult(
            check.label, check.series, requires=requires,
            failures=(
                f"{len(bad)} of {len(common)} dates disagree by more than {check.tolerance}; "
                f"worst {_worst_days(bad)}",
            ),
        )
    return CheckResult(check.label, check.series, requires=requires,
                       notes=(f"{len(common)} common dates agree",))


def _level_check(
    check: LevelCheck,
    rows: Mapping[Series, Mapping[date, Observation]],
    as_of: date,
    *,
    since: date | None,
    expected: Collection[Series] | None,
) -> CheckResult:
    requires = frozenset({check.series, check.reference})
    series = _values(rows, check.series, as_of, since)
    reference = _values(rows, check.reference, as_of, since)
    if not series:
        return CheckResult(check.label, check.series, skipped=True, requires=requires,
                           notes=(f"skipped: {check.series} is not stored",))
    if not reference:
        return _absent(check.label, check.series, [check.reference], expected, requires)
    common = sorted(set(series) & set(reference))
    if not common:
        return CheckResult(
            check.label, check.series, requires=requires,
            failures=(
                f"no common dates with {check.reference} in the window "
                f"({check.series} {min(series)}..{max(series)})",
            ),
        )
    bad = [
        (abs(series[day] - reference[day]), day)
        for day in common
        if abs(series[day] - reference[day]) > check.tolerance
    ]
    if bad:
        return CheckResult(
            check.label, check.series, requires=requires,
            failures=(
                f"{len(bad)} of {len(common)} dates differ from {check.reference} by more than "
                f"{check.tolerance}; worst {_worst_days(bad)}",
            ),
        )
    return CheckResult(check.label, check.series, requires=requires,
                       notes=(f"{len(common)} common dates agree",))


def _move_check(
    rows: Mapping[Series, Mapping[date, Observation]],
    as_of: date,
    *,
    feeds: Sequence[LibraryFeed] | None,
    window_start: date | None,
) -> CheckResult:
    registry = library_feeds() if feeds is None else feeds
    feed = next((entry for entry in registry if entry.series is Series.MOVE), None)
    requires = frozenset({Series.MOVE})
    if feed is None:
        return CheckResult("^MOVE vs published prints", Series.MOVE, skipped=True,
                           requires=requires,
                           notes=("skipped: ^MOVE is not in this run's universe",))
    stored = _values(rows, Series.MOVE, as_of)
    expected = [
        published for published in MOVE_PRINTS
        if published.day <= as_of and (window_start is None or published.day >= window_start)
    ]
    if not expected:
        return CheckResult("^MOVE vs published prints", Series.MOVE, skipped=True,
                           requires=requires,
                           notes=(f"skipped: no published print inside the window through {as_of}",))
    if not stored:
        if as_of < feed.start:
            return CheckResult("^MOVE vs published prints", Series.MOVE, skipped=True,
                               requires=requires,
                               notes=(f"skipped: no ^MOVE observations by {as_of}",))
        return CheckResult("^MOVE vs published prints", Series.MOVE, requires=requires,
                           failures=(f"no stored ^MOVE observation by {as_of}",))
    missing = [published for published in expected if published.day not in stored]
    bad = [
        (abs(stored[published.day] - published.value), published.day)
        for published in expected if published.day in stored
        and abs(stored[published.day] - published.value) > MOVE_PRINT_TOLERANCE
    ]
    matched = len(expected) - len(missing) - len(bad)
    notes = [f"{matched} of {len(expected)} published print(s) matched"]
    if missing:
        notes.append("not stored yet: " + ", ".join(str(published.day) for published in missing))
    if bad:
        return CheckResult(
            "^MOVE vs published prints", Series.MOVE, requires=requires,
            failures=(f"{len(bad)} print(s) disagree with the published level: {_worst_days(bad)}",),
            notes=tuple(notes),
        )
    if missing:
        return CheckResult(
            "^MOVE vs published prints", Series.MOVE, requires=requires,
            failures=(
                f"{len(missing)} published print(s) are not stored: "
                + ", ".join(str(published.day) for published in missing),
            ),
            notes=tuple(notes),
        )
    return CheckResult("^MOVE vs published prints", Series.MOVE, requires=requires,
                       notes=tuple(notes))


def holes(days: Iterable[date], calendar: str | None = None) -> list[tuple[int, date, date]]:
    """Every run of expected sessions without a print between two prints.

    With an exchange `calendar`, a local holiday is not a hole; without one, business days
    are the unit. Either way a provider gap counts.
    """
    ordered = sorted(set(days))
    if len(ordered) < 2:
        return []
    if calendar is None:
        return [
            (business_days_between(previous, day - timedelta(days=1)), previous, day)
            for previous, day in zip(ordered, ordered[1:])
        ]
    # One calendar pass for the whole span, then a count per gap: asking the calendar for
    # every adjacent pair costs minutes across fifty feeds.
    expected = sessions(calendar, ordered[0], ordered[-1])
    found = []
    for previous, day in zip(ordered, ordered[1:]):
        left = bisect_right(expected, previous)
        right = bisect_left(expected, day)
        found.append((max(0, right - left), previous, day))
    return found


def interior_hole(
    days: Iterable[date], calendar: str | None = None
) -> tuple[int, tuple[date, date] | None]:
    """Longest run of expected sessions without a print between two prints."""
    found = holes(days, calendar)
    if not found:
        return 0, None
    size, previous, day = max(found)
    return size, (previous, day)


def _hole_limit(feed: LibraryFeed, hole_end: date) -> int:
    if feed.coarse_until is not None and hole_end <= feed.coarse_until:
        return feed.coarse_hole_bdays
    return MAX_HOLE_BDAYS


def coverage_checks(
    rows: Mapping[Series, Mapping[date, Observation]],
    as_of: date,
    *,
    feeds: Sequence[LibraryFeed] | None = None,
) -> list[CheckResult]:
    results = []
    for feed in library_feeds() if feeds is None else feeds:
        stored = [day for day in rows.get(feed.series, {}) if day <= as_of]
        if len(stored) < 2:
            continue
        over = [
            hole for hole in holes(stored, feed.calendar)
            if hole[0] > _hole_limit(feed, hole[2])
            and (hole[1], hole[2]) not in feed.hole_exceptions
        ]
        if over:
            hole, previous, day = max(over)
            results.append(CheckResult(
                f"coverage of {feed.series}", feed.series,
                failures=(
                    f"{hole} business days without a print between {previous} and {day} "
                    f"(limit {_hole_limit(feed, day)})",
                ),
            ))
    return results


def consistency_checks(
    rows: Mapping[Series, Mapping[date, Observation]],
    as_of: date,
    *,
    feeds: Sequence[LibraryFeed] | None = None,
    since: date | None = None,
    window_start: date | None = None,
    expected: Collection[Series] | None = None,
) -> list[CheckResult]:
    """Every consistency check. `expected` names the series this run ingests: a missing
    counterpart fails the check when it is expected, and is skipped when it is not."""
    results = [
        _identity_check(check, rows, as_of, since=since, expected=expected)
        for check in IDENTITY_CHECKS
    ]
    results += [
        _level_check(check, rows, as_of, since=since, expected=expected)
        for check in LEVEL_CHECKS
    ]
    results.append(_move_check(rows, as_of, feeds=feeds, window_start=window_start))
    return results


def cross_checks(
    rows: Mapping[Series, Mapping[date, Observation]],
    as_of: date,
    *,
    feeds: Sequence[LibraryFeed] | None = None,
    window_start: date | None = None,
    expected: Collection[Series] | None = None,
) -> list[CheckResult]:
    return consistency_checks(
        rows, as_of, feeds=feeds, window_start=window_start, expected=expected,
    ) + coverage_checks(rows, as_of, feeds=feeds)


# --- Report -------------------------------------------------------------------------


@dataclass(frozen=True)
class FeedSummary:
    scope: str
    group: str
    series: Series
    source: str
    rows: int
    first: date | None
    last: date | None
    value: Decimal | None
    age: int | None
    hole: int
    status: str


def summarise(
    observations: Iterable[Observation],
    as_of: date,
    *,
    feeds: Sequence[LibraryFeed] | None = None,
    verify: bool = True,
    window_start: date | None = None,
    expected: Collection[Series] | None = frozenset(),
    failures: Mapping[Series, str] | None = None,
) -> list[FeedSummary]:
    # A retrospective coverage view, not a replay: it uses every download, including ones
    # made after the as-of cutoff, and the report says so. `as_of_snapshot` is the strict
    # point-in-time reader and is deliberately not used here for values.
    rows = latest_observations(observations, as_of)
    failures = failures or {}
    withheld: dict[Series, str] = {}
    if verify:
        for check in consistency_checks(
            rows, as_of, feeds=feeds, window_start=window_start, expected=expected,
        ):
            if check.failures:
                withheld[check.series] = f"failed {check.label}: {check.failures[0]}"
    summaries = []
    for feed in library_feeds() if feeds is None else feeds:
        stored = sorted(rows.get(feed.series, {}))
        latest = rows.get(feed.series, {}).get(stored[-1]) if stored else None
        reason = failures.get(feed.series) and f"failed this run: {failures[feed.series]}"
        reason = reason or withheld.get(feed.series)
        if reason is None and latest is not None:
            age = staleness_days(feed, latest.date, as_of)
            reason = (
                f"stale: {latest.date} is {age} business days old (limit {feed.staleness_days})"
                if age > feed.staleness_days else None
            )
        summaries.append(FeedSummary(
            scope=feed.role,
            group=feed.group,
            series=feed.series,
            source=feed.source,
            rows=len(stored),
            first=stored[0] if stored else None,
            last=stored[-1] if stored else None,
            value=latest.value if latest else None,
            age=staleness_days(feed, latest.date, as_of) if latest else None,
            hole=interior_hole(stored, feed.calendar)[0] if stored else 0,
            status=reason or ("ok" if latest else "not stored"),
        ))
    return summaries


def render_report(
    summaries: Sequence[FeedSummary],
    checks: Sequence[CheckResult],
    *,
    as_of: date,
    store_path: str,
    command: str,
    labelled: Sequence[FeedSummary] = (),
    failures: Mapping[Series, str] | None = None,
    sleeves: Sequence = (),
) -> str:
    library = [row for row in summaries if row.scope == "library"]
    crosscheck = [row for row in summaries if row.scope != "library"]
    failed = [check for check in checks if check.failures]
    skipped = [check for check in checks if check.skipped]
    passed = [check for check in checks if check.passed]
    lines = [
        "# Raw feed library — ingestion summary",
        "",
        f"- As-of session: **{as_of}**",
        f"- Store: `{store_path}`",
        f"- Command: `{command}`",
        f"- Library feeds: {len(library)}; cross-check sources: {len(crosscheck)}; "
        f"sleeves: {len(sleeves)}; "
        f"checks: {len(passed)} passed, {len(failed)} failed, {len(skipped)} skipped",
        "",
        "This is a **retrospective coverage view**: it uses every download in the store,",
        "including ones made after the as-of cutoff. `market_regime.library.as_of_snapshot`",
        "is the strict replay reader; a store first populated after the cutoff replays empty,",
        "which is what a backfilled store can honestly say. Filling that gap needs vintages.",
        "",
        "Feeds are stored in their quote currency as published. A feed whose latest print",
        "is more than three business days old, or whose prints fail their cross-check, is",
        "marked here; the `Max hole` column counts expected sessions per the feed's",
        "exchange calendar, and the coverage check allows at most "
        f"{MAX_HOLE_BDAYS} unless the feed records a verified provider gap.",
        "",
        "## Raw feed library",
        "",
        "| Group | Series | Source | Rows | First | Last | As-of | Age (bd) | Max hole (bd) | Status |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in summaries:
        if row.scope == "library":
            lines.append(_row(row))
    if crosscheck:
        lines += [
            "",
            "## Cross-check sources",
            "",
            "| Group | Series | Source | Rows | First | Last | As-of | Age (bd) | Max hole (bd) | Status |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in crosscheck:
            lines.append(_row(row))
    if labelled:
        lines += [
            "",
            "## Labelled inputs (ingested by MARK-2, unchanged)",
            "",
            "| Group | Series | Source | Rows | First | Last | Max hole (bd) |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in labelled:
            lines.append(
                f"| {row.group} | `{row.series}` | {row.source} | {row.rows} | {row.first} "
                f"| {row.last} | {row.hole} |"
            )
    if sleeves:
        lines += [
            "",
            "## US equity sleeves and the SPY benchmark (MARK-12)",
            "",
            "Each ticker stores its raw close and its adjusted close; the actions behind the",
            "adjustment are reconciled against the issuer's own distributions. `PRE_INCEPTION`",
            "and `INACTIVE` are lifecycle states, not failures.",
            "",
            "| Group | Sleeve | Name | Rows | First | Last | Age (bd) | Status |",
            "| --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in sleeves:
            age = "" if row.age is None else str(row.age)
            status = row.status if not row.reason else f"{row.status}: {row.reason}"
            lines.append(
                f"| {row.group} | `{row.series}` | {row.name} | {row.rows} | {row.first} "
                f"| {row.last} | {age} | {status} |"
            )
    if failures:
        lines += ["", "## Ingestion failures", ""]
        for series, reason in failures.items():
            lines.append(f"- `{series}`: {reason}")
    lines += ["", "## Cross-checks", ""]
    for check in checks:
        if check.failures:
            state = "FAIL"
        elif check.skipped:
            state = "skip"
        else:
            state = "pass"
        detail = "; ".join(check.failures or check.notes)
        lines.append(f"- **{state}** {check.label}: {detail}")
    return "\n".join(lines) + "\n"


def _row(row: FeedSummary) -> str:
    value = "" if row.value is None else format(row.value, ".6g")
    age = "" if row.age is None else str(row.age)
    return (
        f"| {row.group} | `{row.series}` | {row.source} | {row.rows} | {row.first} "
        f"| {row.last} | {value} | {age} | {row.hole} | {row.status} |"
    )


def labelled_summaries(
    rows: Mapping[Series, Mapping[date, Observation]],
    series: Sequence[tuple[str, Series, str]],
    as_of: date,
) -> list[FeedSummary]:
    """Row counts for the labelled inputs and their references, for the same report."""
    summaries = []
    for group, key, source in series:
        stored = sorted(day for day in rows.get(key, {}) if day <= as_of)
        summaries.append(FeedSummary(
            scope="labelled",
            group=group,
            series=key,
            source=source,
            rows=len(stored),
            first=stored[0] if stored else None,
            last=stored[-1] if stored else None,
            value=None,
            age=None,
            hole=interior_hole(stored)[0] if stored else 0,
            status="ok" if stored else "not stored",
        ))
    return summaries
