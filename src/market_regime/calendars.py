from datetime import date, datetime, time, timedelta

import pandas_market_calendars as market_calendars

from .sources import NEW_YORK

PUBLICATION_CUTOFF = time(19)


def sessions(calendar: str, start: date, end: date) -> list[date]:
    if start > end:
        return []
    if calendar == "UTC":
        return [start + timedelta(days=i) for i in range((end - start).days + 1)]
    if calendar == "ALL":
        # Every calendar date. FRED's daily series such as DFF print weekends and holidays
        # too, so dropping them would lose real observations; freshness is measured in
        # business days separately.
        return [start + timedelta(days=i) for i in range((end - start).days + 1)]
    if calendar == "BDAYS":
        # Business days only. The raw feed library uses this: the catalogue's staleness
        # limit is stated in business days, and a local exchange holiday is a no-print
        # that counts against the limit rather than a reason to expect a record.
        return [
            start + timedelta(days=i) for i in range((end - start).days + 1)
            if (start + timedelta(days=i)).weekday() < 5
        ]
    return [day.date() for day in market_calendars.get_calendar(calendar).valid_days(start, end)]


def next_business_day(day: date) -> date:
    while day.weekday() >= 5:
        day += timedelta(days=1)
    return day


def business_days_between(after: date, through: date) -> int:
    """Weekdays in (after, through]. Zero when through is on or before after."""
    count = 0
    day = after + timedelta(days=1)
    while day <= through:
        if day.weekday() < 5:
            count += 1
        day += timedelta(days=1)
    return count


def last_completed_session(now: datetime, as_of: date | None = None) -> date:
    local = now.astimezone(NEW_YORK)
    end = local.date()
    if local.time() < PUBLICATION_CUTOFF:
        end -= timedelta(days=1)
    if as_of is not None:
        end = min(end, as_of)
    return sessions("NYSE", end - timedelta(days=14), end)[-1]
