from datetime import date
from decimal import Decimal

from .sources import DataError, Reading


def treasury_returns(yields: dict[date, Reading]) -> dict[date, Reading]:
    """Daily simple return of a 10-year semiannual par bond, from percent yields."""
    returns = {}
    days = sorted(yields)
    for previous, day in zip(days, days[1:]):
        y = yields[previous].value / 100
        change = yields[day].value / 100 - y
        discount = 1 + y / 2
        if discount <= 0:
            raise DataError(f"invalid par bond discount factor on {previous}")
        cashflows = [(i, y / 2 + (i == 20)) for i in range(1, 21)]
        duration = sum(i * cf / (2 * discount ** (i + 1)) for i, cf in cashflows)
        convexity = sum(i * (i + 1) * cf / (4 * discount ** (i + 2)) for i, cf in cashflows)
        result = y / 252 - duration * change + convexity * change**2 / 2
        if result <= -1:
            raise DataError(f"invalid par bond return on {day}")
        returns[day] = Reading(result, "fred:DGS10:par-bond")
    return returns
