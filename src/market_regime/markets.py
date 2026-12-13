from calendar import monthrange
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from .calendars import business_days_between, sessions
from .sources import DataError, Fred, GoldSeries, Reading, Series, Source, TradingViewExport, Yahoo

# The universe is read over one shared window. Every input can cover it from the
# start of 2000, gold included: its exported spot history reaches back to 1970.
BACKFILL_START = date(2000, 1, 1)
# Daily gold closes downloaded by hand from the charting platform, then continued
# on the free futures feed past the export's last session.
GOLD_EXPORT = Path("data/FX_IDC_XAUUSD, 1D.csv")
GOLD_EXPORT_SYMBOL = "FX_IDC:XAUUSD"
GOLD_FUTURES = Yahoo("GC=F")
# Verified absences in Yahoo's 2016 holiday history. Later years have prints.
_YAHOO_HOLIDAYS_2016 = frozenset((date(2016, 10, 10), date(2016, 11, 11)))


@dataclass(frozen=True)
class Reference:
    series: Series
    source: Source
    start: date
    mode: str
    tolerance: Decimal
    calendar: str = "NYSE"
    lag: int = 0
    sparse: bool = False
    advisory: bool = False
    weekly: bool = False
    holidays: frozenset[date] = frozenset()


@dataclass(frozen=True)
class Market:
    series: Series
    primary: Source
    start: date = BACKFILL_START
    calendar: str = "NYSE"
    lag: int = 0
    session_lag: int = 0
    sparse: bool = False
    holidays: frozenset[date] = frozenset()
    references: tuple[Reference, ...] = ()
    # Sessions without a print tolerated after the last one. The catalogue's staleness
    # limit is stated in business days for the raw feed library, where four sessions
    # without a print is the first age that exceeds a three-business-day limit.
    max_no_prints: int = 2
    # When set, freshness is the business-day age of the last print inside the requested
    # window, not a count of trailing sessions. Feeds stored on every calendar date need it.
    staleness_bdays: int | None = None
    # A library feed is a raw input, not a coverage-guaranteed series: its provider holes
    # and local holidays are no-prints, counted and reported instead of failing the feed.
    # Freshness stays enforced through max_no_prints, and the library coverage check
    # fails a feed whose interior hole outgrows the documented allowance.
    tolerate_no_prints: bool = False


@dataclass(frozen=True)
class SessionRule:
    """Which sessions a series is expected to print on, and how late it can be.

    This is the one place the expectations live: the ingestion job validates
    downloads against it, and anything that consumes the store checks coverage
    against it too, so the two cannot drift apart.
    """

    calendar: str = "NYSE"
    start: date = BACKFILL_START
    lag: int = 0
    session_lag: int = 0
    sparse: bool = False
    holidays: frozenset[date] = frozenset()


SESSION_RULES: dict[Series, SessionRule] = {
    Series.EQUITY: SessionRule(),
    Series.YIELD: SessionRule(calendar="SIFMAUS", lag=1),
    Series.BOND_RETURN: SessionRule(calendar="SIFMAUS", lag=1),
    Series.USD: SessionRule(holidays=_YAHOO_HOLIDAYS_2016),
    Series.GOLD: SessionRule(sparse=True),
    Series.OIL: SessionRule(session_lag=3, sparse=True),
    Series.COMMOD: SessionRule(),
    Series.CASH: SessionRule(calendar="SIFMAUS", lag=1),
}


def markets(today: date | None = None, *, gold_export: Path | None = None) -> tuple[Market, ...]:
    today = today or datetime.now(UTC).date()
    sp_year = today.year - 10
    sp_start = today.replace(year=sp_year, day=min(today.day, monthrange(sp_year, today.month)[1]))
    gold = GoldSeries(
        TradingViewExport(gold_export or GOLD_EXPORT, symbol=GOLD_EXPORT_SYMBOL), GOLD_FUTURES,
    )
    return (
        Market(Series.EQUITY, Yahoo("^GSPC"), **session(Series.EQUITY), references=(
            Reference(Series.SP500, Fred("SP500"), sp_start, "level", Decimal("0.0015"), lag=1),
        )),
        Market(Series.YIELD, Fred("DGS10", positive=False), **session(Series.YIELD), references=(
            Reference(Series.IEF, Yahoo("IEF", adjusted=True), date(2002, 7, 30), "return", Decimal("0.025")),
        )),
        Market(Series.USD, Yahoo("DX-Y.NYB"), **session(Series.USD), references=(
            Reference(Series.BROAD_USD, Fred("DTWEXBGS"), date(2006, 1, 2), "return",
                      Decimal("0.04"), "SIFMAUS", sparse=True, weekly=True),
        )),
        Market(Series.GOLD, gold, **session(Series.GOLD), references=(
            Reference(Series.GLD, Yahoo("GLD", adjusted=True), date(2004, 11, 18),
                      "return", Decimal("0.08")),
            Reference(Series.GOLD_FUTURES, GOLD_FUTURES, date(2000, 8, 30),
                      "return", Decimal("0.12"), sparse=True, holidays=_YAHOO_HOLIDAYS_2016),
        )),
        Market(Series.OIL, Fred("DCOILBRENTEU"), **session(Series.OIL), references=(
            Reference(Series.WTI, Fred("DCOILWTICO", positive=False), BACKFILL_START,
                      "oil", Decimal("0.45"), sparse=True),
            Reference(Series.WTI_FUTURES, Yahoo("CL=F", positive=False), date(2000, 8, 23),
                      "oil", Decimal("0.45"), sparse=True),
        )),
        Market(Series.COMMOD, Yahoo("^SPGSCI"), **session(Series.COMMOD), references=(
            Reference(Series.GSG, Yahoo("GSG", adjusted=True), date(2006, 7, 21), "return", Decimal("0.09")),
        )),
        Market(Series.CASH, Fred("DTB3", positive=False), **session(Series.CASH)),
    )


def window_start(universe: tuple[Market, ...] | list[Market]) -> date:
    """First date every input in the universe can cover, so the shortest shared window."""
    return max(market.start for market in universe)


def session(series: Series, *, start: date | None = None) -> dict:
    """Keyword arguments carrying a series' session rule."""
    rule = SESSION_RULES[series]
    if start is not None:
        rule = replace(rule, start=start)
    return {
        "calendar": rule.calendar,
        "start": rule.start,
        "lag": rule.lag,
        "session_lag": rule.session_lag,
        "sparse": rule.sparse,
        "holidays": rule.holidays,
    }


def expected_sessions(rule: SessionRule, start: date, as_of: date) -> list[date]:
    """Every session the rule expects a print on, from ``start`` through ``as_of``."""
    end = as_of - timedelta(days=rule.lag)
    if rule.session_lag:
        end = sessions("NYSE", end - timedelta(days=20), end)[-1 - rule.session_lag]
    return [
        day for day in sessions(rule.calendar, max(start, rule.start), end)
        if day not in rule.holidays
    ]


def expected_dates(market: Market, start: date, as_of: date) -> list[date]:
    rule = SessionRule(
        calendar=market.calendar,
        start=market.start,
        lag=market.lag,
        session_lag=market.session_lag,
        sparse=market.sparse,
        holidays=market.holidays,
    )
    return expected_sessions(rule, start, as_of)


def reference_dates(ref: Reference, start: date, end: date) -> list[date]:
    if ref.weekly:
        monday = end - timedelta(days=end.weekday())
        release = sessions("SIFMAUS", monday, monday + timedelta(days=4))[0]
        end = monday - timedelta(days=3 if end >= release else 10)
    return [
        day for day in sessions(ref.calendar, max(start, ref.start), end - timedelta(days=ref.lag))
        if day not in ref.holidays
    ]


def validated_prices(
    label, dates, rows, *, sparse=False, max_no_prints=2, tolerate_no_prints=False,
    staleness_bdays=None,
) -> dict[date, Reading]:
    if not dates:
        return {}
    prices = {day: rows[day] for day in dates if rows.get(day) is not None}
    last = max(prices, default=date.min)
    if last == date.min:
        raise DataError(f"{label}: stale, no observations through {dates[-1]}")
    if not tolerate_no_prints:
        missing = [day for day in dates if day not in prices and (not sparse or day not in rows)]
        if missing:
            reason = "stale" if missing[-1] > last else "gap"
            raise DataError(
                f"{label}: {reason}, {len(missing)} missing session(s), "
                f"first {missing[0]}, last {missing[-1]}"
            )
    if staleness_bdays is not None:
        age = business_days_between(last, dates[-1])
        if age > staleness_bdays:
            raise DataError(
                f"{label}: stale, last print {last} is {age} business days old "
                f"(limit {staleness_bdays}) through {dates[-1]}"
            )
        return prices
    trailing = sum(day > last for day in dates)
    if trailing > max_no_prints:
        raise DataError(f"{label}: stale, {trailing} consecutive sessions without a print through {dates[-1]}")
    return prices


def check_reference(ref: Reference, primary, reference, *, other_oil=None) -> list[str]:
    days = sorted(primary.keys() & reference.keys())
    if not days:
        raise DataError(f"{ref.series} cross-check has no overlapping observations")
    if ref.mode == "return" and len(days) < 6:
        return [f"{ref.series} cross-check needs six common prices; found {len(days)}"]
    notes = []
    for index, day in enumerate(days):
        a, b = primary[day].value, reference[day].value
        if ref.mode == "return":
            if index < 5:
                continue
            previous = days[index - 5]
            difference = abs(a / primary[previous].value - b / reference[previous].value)
        elif ref.mode == "oil":
            if b <= 0:
                second = (other_oil or {}).get(day)
                if second is None or second.value >= 0 or abs(b - second.value) > 2:
                    raise DataError(f"{ref.series} cross-check {day}: unconfirmed negative WTI price {b}")
                notes.append(f"{day}: negative WTI confirmed by spot and futures; Brent remains the input")
                continue
            difference = abs(a - b) / a
        else:
            difference = abs(a - b) / b
        if difference > ref.tolerance:
            notes.append(
                f"{ref.series} cross-check {day}: divergence {difference:.2%} exceeds {ref.tolerance:.2%}"
            )
    divergences = [note for note in notes if "cross-check" in note]
    if divergences and not ref.advisory:
        raise DataError(f"{len(divergences)} mismatch(es); {divergences[0]}")
    return notes
