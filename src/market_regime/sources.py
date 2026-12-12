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
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

import xlrd

NEW_YORK = ZoneInfo("America/New_York")


class DataError(Exception):
    """A provider or the saved data failed validation."""


class Series(StrEnum):
    EQUITY = "^GSPC"
    VIX = "VIX"
    CREDIT = "BAA10Y"
    CASH = "DTB3"


@dataclass(frozen=True)
class Reading:
    value: Decimal
    source: str


class Source(Protocol):
    name: str

    def fetch(self, start: date, end: date) -> dict[date, Reading]: ...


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


def csv_readings(
    text, header, date_format, value_index, start, end, source, *, allows_missing=False
):
    reader = csv.reader(io.StringIO(text), strict=True)
    try:
        actual_header = next(reader, [])
        if tuple(actual_header) != header:
            raise DataError(f"{source} schema drift: expected CSV columns {', '.join(header)}")
        readings = {}
        seen = set()
        for row in reader:
            if len(row) != len(header):
                raise DataError(f"{source} schema drift on CSV line {reader.line_num}")
            try:
                day = datetime.strptime(row[0], date_format).date()
            except ValueError as exc:
                raise DataError(f"{source} invalid date on CSV line {reader.line_num}") from exc
            if not start <= day <= end:
                continue
            if day in seen:
                raise DataError(f"{source} duplicate date {day}")
            seen.add(day)
            value = row[value_index]
            if allows_missing and value in ("", "."):
                continue
            readings[day] = Reading(number(value, day, positive=not allows_missing), source)
        return readings
    except csv.Error as exc:
        raise DataError(f"{source} invalid CSV: {exc}") from exc


class Stooq:
    name = "stooq"

    def __init__(self, key: str, download=download_text):
        if not key:
            raise DataError("Stooq requires STOOQ_API_KEY from its historical data page")
        self.key = key
        self.download = download

    def fetch(self, start, end):
        query = urlencode({
            "s": "^spx", "i": "d", "d1": start.strftime("%Y%m%d"),
            "d2": end.strftime("%Y%m%d"), "apikey": self.key,
        })
        payload = self.download(f"https://stooq.com/q/d/l/?{query}")
        return csv_readings(
            payload, ("Date", "Open", "High", "Low", "Close", "Volume"), "%Y-%m-%d",
            4, start, end, self.name,
        )


class Yahoo:
    name = "yahoo"

    def __init__(self, download=partial(download_text, user_agent="Mozilla/5.0")):
        self.download = download

    def fetch(self, start, end):
        query = urlencode({
            "period1": int(datetime.combine(start, time.min, NEW_YORK).timestamp()),
            "period2": int(datetime.combine(end + timedelta(days=1), time.min, NEW_YORK).timestamp()),
            "interval": "1d",
        })
        payload = self.download(f"https://query1.finance.yahoo.com/v8/finance/chart/%5EGSPC?{query}")
        try:
            chart = json.loads(payload, parse_float=Decimal)["chart"]
            if chart["error"] is not None:
                raise DataError("Yahoo reported a chart error for ^GSPC")
            result, = chart["result"]
            meta = result["meta"]
            if (meta["symbol"], meta["exchangeTimezoneName"], meta["dataGranularity"]) != (
                "^GSPC", NEW_YORK.key, "1d",
            ):
                raise DataError("Yahoo schema drift: unexpected symbol, timezone or interval")
            quotes, = result["indicators"]["quote"]
            days = [datetime.fromtimestamp(stamp, NEW_YORK).date() for stamp in result["timestamp"]]
            pairs = list(zip(days, quotes["close"], strict=True))
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
            raise DataError("Yahoo schema drift: expected daily timestamp/close arrays") from exc
        readings = {}
        for day, value in pairs:
            if not start <= day <= end:
                continue
            if day in readings:
                raise DataError(f"Yahoo duplicate date {day}")
            readings[day] = Reading(number(value, day, positive=True), self.name)
        return readings


class Cboe:
    name = "cboe"
    archive_end = date(2003, 12, 31)

    def __init__(self, download=download_text, download_archive=download_bytes):
        self.download = download
        self.download_archive = download_archive

    def fetch(self, start, end):
        payload = self.download("https://cdn-api.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv")
        readings = csv_readings(
            payload, ("DATE", "OPEN", "HIGH", "LOW", "CLOSE"), "%m/%d/%Y",
            4, start, end, self.name,
        )
        if start <= self.archive_end:
            for day, reading in self.archive(start, min(end, self.archive_end)).items():
                readings.setdefault(day, reading)
        return readings

    def archive(self, start, end):
        payload = self.download_archive("https://cdn.cboe.com/resources/us/indices/vixarchive.xls")
        try:
            book = xlrd.open_workbook(file_contents=payload)
            sheet = book.sheet_by_name("OHLC")
            header = ["Date", "VIX Open", "VIX High", "VIX Low", "VIX Close"]
            if sheet.row_values(1) != header:
                raise DataError("Cboe archive schema drift: unexpected OHLC columns")
            readings = {}
            seen = set()
            for row in range(2, sheet.nrows):
                if sheet.cell_type(row, 0) != xlrd.XL_CELL_DATE:
                    raise DataError(f"Cboe archive invalid date on row {row + 1}")
                day = xlrd.xldate_as_datetime(sheet.cell_value(row, 0), book.datemode).date()
                if not start <= day <= end:
                    continue
                if day in seen:
                    raise DataError(f"Cboe archive duplicate date {day}")
                seen.add(day)
                value = sheet.cell_value(row, 4)
                if value not in ("", "n/a"):
                    readings[day] = Reading(number(str(value), day, positive=True), "cboe-archive")
            return readings
        except (xlrd.XLRDError, IndexError, ValueError) as exc:
            raise DataError("Cboe archive schema drift: expected the OHLC workbook") from exc


class Fred:
    name = "fred"

    def __init__(self, series: Series, download=download_text):
        self.series = series
        self.download = download

    def fetch(self, start, end):
        query = urlencode({"id": self.series})
        payload = self.download(f"https://fred.stlouisfed.org/graph/fredgraph.csv?{query}")
        return csv_readings(
            payload, ("observation_date", self.series.value), "%Y-%m-%d",
            1, start, end, self.name, allows_missing=True,
        )
