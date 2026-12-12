from datetime import date, datetime, time, timedelta

import pandas_market_calendars as market_calendars

from .sources import NEW_YORK, Series

PUBLICATION_CUTOFF = time(19)
_NIXON_FUNERAL = date(1994, 4, 27)
# FRED's BAA10Y holiday schedule differs from SIFMA for these sessions.
# https://fred.stlouisfed.org/data/BAA10Y
_BAA10Y_HOLIDAYS = {
    date(2001, 12, 24),  # Christmas Eve federal closure
    date(2017, 11, 10),  # Veterans Day observed
    date(2021, 4, 2),    # Good Friday, SIFMA early close
    date(2021, 12, 31),  # New Year's Day observed
    date(2023, 4, 7),    # Good Friday, SIFMA early close
    date(2026, 4, 3),    # Good Friday, SIFMA early close
}


def sessions(calendar: str, start: date, end: date) -> list[date]:
    if start > end:
        return []
    return [day.date() for day in market_calendars.get_calendar(calendar).valid_days(start, end)]


def last_completed_session(now: datetime, as_of: date | None = None) -> date:
    local = now.astimezone(NEW_YORK)
    end = local.date()
    if local.time() < PUBLICATION_CUTOFF:
        end -= timedelta(days=1)
    if as_of is not None:
        end = min(end, as_of)
    return sessions("NYSE", end - timedelta(days=14), end)[-1]


def observation_dates(start: date, as_of: date) -> dict[Series, list[date]]:
    nyse = sessions("NYSE", start, as_of)
    bond = [
        day
        for day in sessions("SIFMAUS", start, as_of - timedelta(days=1))
        if day != _NIXON_FUNERAL
    ]
    return {
        Series.EQUITY: nyse,
        Series.VIX: nyse,
        Series.CREDIT: [day for day in bond if day not in _BAA10Y_HOLIDAYS],
        Series.CASH: bond,
    }
