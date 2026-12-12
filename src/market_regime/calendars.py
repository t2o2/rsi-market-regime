from datetime import date, datetime, time, timedelta

import pandas_market_calendars as market_calendars

from .sources import NEW_YORK

PUBLICATION_CUTOFF = time(19)


def sessions(calendar: str, start: date, end: date) -> list[date]:
    if start > end:
        return []
    if calendar == "UTC":
        return [start + timedelta(days=i) for i in range((end - start).days + 1)]
    return [day.date() for day in market_calendars.get_calendar(calendar).valid_days(start, end)]


def last_completed_session(now: datetime, as_of: date | None = None) -> date:
    local = now.astimezone(NEW_YORK)
    end = local.date()
    if local.time() < PUBLICATION_CUTOFF:
        end -= timedelta(days=1)
    if as_of is not None:
        end = min(end, as_of)
    return sessions("NYSE", end - timedelta(days=14), end)[-1]
