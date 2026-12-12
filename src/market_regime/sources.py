import csv
import io
import json
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from functools import partial
from typing import Protocol
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


NEW_YORK = ZoneInfo("America/New_York")


class DataError(Exception):
    """A provider or the saved data failed validation."""


class Series(StrEnum):
    EQUITY = "^GSPC"
    YIELD = "DGS10"
    BOND_RETURN = "UST10Y_RETURN"
    USD = "DX-Y.NYB"
    GOLD = "GC=F"
    OIL = "DCOILBRENTEU"
    COMMOD = "^SPGSCI"
    CASH = "DTB3"
    SP500 = "SP500"
    IEF = "IEF"
    BROAD_USD = "DTWEXBGS"
    GLD = "GLD"
    WTI = "DCOILWTICO"
    WTI_FUTURES = "CL=F"
    GSG = "GSG"
    # Retired inputs. Keep existing CSVs readable; the current job does not fetch or derive these.
    GOLD_ADJUSTED = "GOLD_ADJUSTED"
    BTC = "BTC_PriceUSD"
    COINBASE = "CBBTCUSD"
    YAHOO_BTC = "BTC-USD"
    VIX = "VIX"
    CREDIT = "BAA10Y"


@dataclass(frozen=True)
class Reading:
    value: Decimal
    source: str


class Source(Protocol):
    name: str

    def fetch(self, start: date, end: date) -> dict[date, Reading | None]: ...


def download_bytes(url: str, *, user_agent: str | None = None) -> bytes:
    headers = {"Accept": "*/*"}
    if user_agent:
        headers["User-Agent"] = user_agent
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=40) as response:
            return response.read()
    except HTTPError as exc:
        raise DataError(f"download failed (HTTP {exc.code})") from None
    except OSError as exc:
        raise DataError(f"download failed ({exc.reason if hasattr(exc, 'reason') else exc})") from None


def download_text(url: str, *, user_agent: str | None = None) -> str:
    try:
        return download_bytes(url, user_agent=user_agent).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DataError("schema drift: response is not UTF-8 text") from None


def number(value, day, *, positive):
    if isinstance(value, bool):
        raise DataError(f"invalid value on {day}: {value!r}")
    try:
        result = Decimal(value)
        if result.is_finite() and (not positive or result > 0):
            return result
    except (InvalidOperation, TypeError, ValueError):
        pass
    raise DataError(f"invalid value on {day}: {value!r}")


class Fred:
    name = "fred"

    def __init__(self, symbol: str, *, positive=True, download=download_text):
        self.symbol = symbol
        self.positive = positive
        self.download = download

    def fetch(self, start, end):
        query = urlencode({"id": self.symbol})
        payload = self.download(f"https://fred.stlouisfed.org/graph/fredgraph.csv?{query}")
        reader = csv.reader(io.StringIO(payload), strict=True)
        try:
            if next(reader, []) != ["observation_date", self.symbol]:
                raise DataError(f"FRED schema drift: expected observation_date,{self.symbol}")
            readings = {}
            for raw_day, value in reader:
                day = date.fromisoformat(raw_day)
                if not start <= day <= end:
                    continue
                if day in readings:
                    raise DataError(f"FRED duplicate date {day}")
                readings[day] = (
                    None if value in ("", ".")
                    else Reading(number(value, day, positive=self.positive), self.name)
                )
            return readings
        except (csv.Error, ValueError) as exc:
            raise DataError(f"FRED schema drift on line {reader.line_num}") from exc


class Yahoo:
    name = "yahoo"

    def __init__(
        self, symbol: str, *, timezone=NEW_YORK, adjusted=False, positive=True,
        download=partial(download_text, user_agent="Mozilla/5.0"),
    ):
        self.symbol = symbol
        self.timezone = timezone
        self.adjusted = adjusted
        self.name = "yahoo:adjusted" if adjusted else "yahoo"
        self.positive = positive
        self.download = download

    def fetch(self, start, end):
        query = urlencode({
            "period1": int(datetime.combine(start, time.min, self.timezone).timestamp()),
            "period2": int(datetime.combine(end + timedelta(days=1), time.min, self.timezone).timestamp()),
            "interval": "1d",
        })
        symbol = quote(self.symbol, safe="")
        payload = self.download(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?{query}")
        try:
            chart = json.loads(payload, parse_float=Decimal)["chart"]
            if chart["error"] is not None:
                raise DataError(f"Yahoo reported a chart error for {self.symbol}")
            result, = chart["result"]
            meta = result["meta"]
            if (meta["symbol"], meta["exchangeTimezoneName"], meta["dataGranularity"]) != (
                self.symbol, str(self.timezone), "1d",
            ):
                raise DataError("Yahoo schema drift: unexpected symbol, timezone or interval")
            group, field = ("adjclose", "adjclose") if self.adjusted else ("quote", "close")
            quotes, = result["indicators"][group]
            if any(type(stamp) is not int for stamp in result["timestamp"]):
                raise DataError("Yahoo schema drift: expected integer timestamps")
            days = [datetime.fromtimestamp(stamp, self.timezone).date() for stamp in result["timestamp"]]
            pairs = list(zip(days, quotes[field], strict=True))
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
            raise DataError("Yahoo schema drift: expected daily timestamp/close arrays") from exc
        readings = {}
        for day, value in pairs:
            if not start <= day <= end:
                continue
            if day in readings:
                raise DataError(f"Yahoo duplicate date {day}")
            readings[day] = None if value is None else Reading(
                number(value, day, positive=self.positive), self.name,
            )
        return readings
