from calendar import monthrange
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from .calendars import sessions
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


def markets(today: date | None = None, *, gold_export: Path | None = None) -> tuple[Market, ...]:
    today = today or datetime.now(UTC).date()
    sp_year = today.year - 10
    sp_start = today.replace(year=sp_year, day=min(today.day, monthrange(sp_year, today.month)[1]))
    gold = GoldSeries(
        TradingViewExport(gold_export or GOLD_EXPORT, symbol=GOLD_EXPORT_SYMBOL), GOLD_FUTURES,
    )
    return (
        Market(Series.EQUITY, Yahoo("^GSPC"), references=(
            Reference(Series.SP500, Fred("SP500"), sp_start, "level", Decimal("0.0015"), lag=1),
        )),
        Market(Series.YIELD, Fred("DGS10", positive=False), calendar="SIFMAUS", lag=1, references=(
            Reference(Series.IEF, Yahoo("IEF", adjusted=True), date(2002, 7, 30), "return", Decimal("0.025")),
        )),
        Market(Series.USD, Yahoo("DX-Y.NYB"), holidays=_YAHOO_HOLIDAYS_2016, references=(
            Reference(Series.BROAD_USD, Fred("DTWEXBGS"), date(2006, 1, 2), "return",
                      Decimal("0.04"), "SIFMAUS", sparse=True, weekly=True),
        )),
        Market(Series.GOLD, gold, sparse=True, references=(
            Reference(Series.GLD, Yahoo("GLD", adjusted=True), date(2004, 11, 18),
                      "return", Decimal("0.08")),
            Reference(Series.GOLD_FUTURES, GOLD_FUTURES, date(2000, 8, 30),
                      "return", Decimal("0.12"), sparse=True, holidays=_YAHOO_HOLIDAYS_2016),
        )),
        Market(Series.OIL, Fred("DCOILBRENTEU"), session_lag=3, sparse=True, references=(
            Reference(Series.WTI, Fred("DCOILWTICO", positive=False), BACKFILL_START,
                      "oil", Decimal("0.45"), sparse=True),
            Reference(Series.WTI_FUTURES, Yahoo("CL=F", positive=False), date(2000, 8, 23),
                      "oil", Decimal("0.45"), sparse=True),
        )),
        Market(Series.COMMOD, Yahoo("^SPGSCI"), references=(
            Reference(Series.GSG, Yahoo("GSG", adjusted=True), date(2006, 7, 21), "return", Decimal("0.09")),
        )),
        Market(Series.CASH, Fred("DTB3", positive=False), calendar="SIFMAUS", lag=1),
    )


def window_start(universe: tuple[Market, ...] | list[Market]) -> date:
    """First date every input in the universe can cover, so the shortest shared window."""
    return max(market.start for market in universe)


def expected_dates(market: Market, start: date, as_of: date) -> list[date]:
    end = as_of - timedelta(days=market.lag)
    if market.session_lag:
        end = sessions("NYSE", end - timedelta(days=20), end)[-1 - market.session_lag]
    return [
        day for day in sessions(market.calendar, max(start, market.start), end)
        if day not in market.holidays
    ]


def reference_dates(ref: Reference, start: date, end: date) -> list[date]:
    if ref.weekly:
        monday = end - timedelta(days=end.weekday())
        release = sessions("SIFMAUS", monday, monday + timedelta(days=4))[0]
        end = monday - timedelta(days=3 if end >= release else 10)
    return [
        day for day in sessions(ref.calendar, max(start, ref.start), end - timedelta(days=ref.lag))
        if day not in ref.holidays
    ]


def validated_prices(label, dates, rows, *, sparse=False, max_no_prints=2) -> dict[date, Reading]:
    if not dates:
        return {}
    prices = {day: rows[day] for day in dates if rows.get(day) is not None}
    last = max(prices, default=date.min)
    if last == date.min:
        raise DataError(f"{label}: stale, no observations through {dates[-1]}")
    missing = [day for day in dates if day not in prices and (not sparse or day not in rows)]
    if missing:
        reason = "stale" if missing[-1] > last else "gap"
        raise DataError(f"{label}: {reason}, {len(missing)} missing session(s), first {missing[0]}, last {missing[-1]}")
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
