import json
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from .sources import DataError, Reading, number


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


@dataclass(frozen=True)
class GoldRolls:
    start: date
    through: date
    settlements: dict[date, tuple[Decimal, Decimal]]

    @classmethod
    def load(cls, path: Path):
        try:
            doc = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
            start, through = date.fromisoformat(doc["start"]), date.fromisoformat(doc["through"])
            if start > through:
                raise ValueError("invalid coverage dates")
            settlements = {}
            for row in doc["rolls"]:
                day = date.fromisoformat(row["date"])
                if not start <= day <= through or day in settlements or not row["evidence"].strip():
                    raise ValueError(f"invalid or duplicate roll on {day}")
                settlements[day] = (
                    number(row["old_previous_close"], day, positive=True),
                    number(row["new_previous_close"], day, positive=True),
                )
            return cls(start, through, settlements)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise DataError(f"invalid gold roll evidence: {exc}") from exc


def adjusted_gold(prices: dict[date, Reading], evidence: GoldRolls) -> dict[date, Reading]:
    """Forward splice on explicitly identified rolls using prior-session settlements."""
    if not prices:
        return {}
    days = sorted(prices)
    start, end = days[0], days[-1]
    if start < evidence.start or end > evidence.through:
        raise DataError(f"gold roll evidence does not cover {start} to {end}")
    if any(day not in prices for day in evidence.settlements if start < day <= end):
        raise DataError("gold roll evidence names a session with no continuous close")
    adjusted = {}
    ratio = Decimal(1)
    previous = None
    for day in days:
        if previous is not None and day in evidence.settlements:
            old, new = evidence.settlements[day]
            if abs(prices[previous].value - old) > Decimal("0.005") * old:
                raise DataError(f"gold roll {day}: outgoing settlement disagrees with {previous} close")
            ratio *= old / new
        source = "gold-roll:contract-settlements" if day in evidence.settlements and previous else "gold-roll:continuous"
        adjusted[day] = Reading(prices[day].value * ratio, source)
        previous = day
    return adjusted
