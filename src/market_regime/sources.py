import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Protocol
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo


NEW_YORK = ZoneInfo("America/New_York")


class DataError(Exception):
    """A provider or the saved data failed validation."""


# Series whose value can never be zero or negative: a stored print that is fails to load.
POSITIVE = frozenset({
    "^GSPC", "^NDX", "^RUT", "^990100-USD-STRD", "ACWI", "EEM", "^HSI", "000001.SS",
    "^KS11", "^TWII", "^BSESN", "^NSEI", "^AXJO", "^GSPTSE", "^BVSP", "^MXX",
    "^VIX", "^VIX3M", "^MOVE", "^SPGSCI", "VIX", "VIXCLS", "OVXCLS", "GVZCLS",
    "EURUSD=X", "JPY=X", "GBPUSD=X", "CHF=X", "AUDUSD=X", "CAD=X", "CNY=X", "INR=X",
    "MXN=X", "BRL=X", "SI=F", "PL=F", "HG=F", "BZ=F", "NG=F", "ZW=F", "ZC=F", "ZS=F",
    "GOLD", "GC=F", "GLD", "BAA10Y",
})


class Series(StrEnum):
    EQUITY = "^GSPC"
    YIELD = "DGS10"
    BOND_RETURN = "UST10Y_RETURN"
    USD = "DX-Y.NYB"
    GOLD = "GOLD"
    GOLD_FUTURES = "GC=F"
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
    # Raw feed library (MARK-9). The value is the provider's own ID, so a stored row
    # names the feed it came from. docs/specs/raw-feed-catalogue.md is the source of truth.
    MSCI_WORLD = "^990100-USD-STRD"
    ACWI = "ACWI"
    EEM = "EEM"
    HANG_SENG = "^HSI"
    SHANGHAI = "000001.SS"
    KOSPI = "^KS11"
    TAIEX = "^TWII"
    SENSEX = "^BSESN"
    NIFTY = "^NSEI"
    ASX_200 = "^AXJO"
    TSX = "^GSPTSE"
    IBOVESPA = "^BVSP"
    IPC = "^MXX"
    NASDAQ_100 = "^NDX"
    RUSSELL_2000 = "^RUT"
    IRX = "^IRX"
    FVX = "^FVX"
    TNX = "^TNX"
    TYX = "^TYX"
    DGS2 = "DGS2"
    FED_FUNDS = "DFF"
    T10Y2Y = "T10Y2Y"
    T10Y3M = "T10Y3M"
    DFII10 = "DFII10"
    T10YIE = "T10YIE"
    T5YIFR = "T5YIFR"
    VIX_INDEX = "^VIX"
    VIX3M = "^VIX3M"
    MOVE = "^MOVE"
    OVX = "OVXCLS"
    GVZ = "GVZCLS"
    EURUSD = "EURUSD=X"
    USDJPY = "JPY=X"
    GBPUSD = "GBPUSD=X"
    USDCHF = "CHF=X"
    AUDUSD = "AUDUSD=X"
    USDCAD = "CAD=X"
    USDCNY = "CNY=X"
    USDINR = "INR=X"
    USDMXN = "MXN=X"
    USDBRL = "BRL=X"
    SILVER = "SI=F"
    PLATINUM = "PL=F"
    COPPER = "HG=F"
    BRENT_FUTURES = "BZ=F"
    NATURAL_GAS = "NG=F"
    WHEAT = "ZW=F"
    CORN = "ZC=F"
    SOYBEAN = "ZS=F"
    # Cross-check sources: stored for validation only, never a signal input.
    VIXCLS = "VIXCLS"
    # Retired inputs. Keep existing CSVs readable; the current job does not fetch
    # these series. The three bitcoin feeds were stored by an earlier universe:
    # v1 has six labelled markets and no crypto, so they are storage vocabulary
    # only and no market may list one as a primary or a cross-check.
    GOLD_ADJUSTED = "GOLD_ADJUSTED"
    BTC = "BTC_PriceUSD"
    COINBASE = "CBBTCUSD"
    YAHOO_BTC = "BTC-USD"
    VIX = "VIX"
    # BAA10Y was retired from the labelled universe and returns with the raw feed library.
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
    except (OSError, HTTPException) as exc:
        # A truncated or reset response must fail this feed, not abort the whole run.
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
        meta_symbol: str | None = None,
        download=partial(download_text, user_agent="Mozilla/5.0"),
    ):
        self.symbol = symbol
        self.timezone = timezone
        self.adjusted = adjusted
        self.name = "yahoo:adjusted" if adjusted else "yahoo"
        self.positive = positive
        # Yahoo reports a different meta symbol for some requested symbols, such as
        # JPY=X -> USDJPY=X, and switches between the two from request to request. Both
        # forms are accepted; the timezone and interval checks stay strict.
        self.meta_symbol = meta_symbol or symbol
        self.meta_symbols = frozenset({symbol, self.meta_symbol})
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
            if meta["exchangeTimezoneName"] != str(self.timezone) or \
                    meta["dataGranularity"] != "1d" or \
                    meta["symbol"] not in self.meta_symbols:
                raise DataError(
                    f"Yahoo schema drift for {self.symbol}: got symbol {meta.get('symbol')!r}, "
                    f"timezone {meta.get('exchangeTimezoneName')!r}, "
                    f"interval {meta.get('dataGranularity')!r}"
                )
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
            reading = None if value is None else Reading(
                number(value, day, positive=self.positive), self.name,
            )
            if day in readings:
                # A provider can repeat a bar verbatim. Repeating it with a different
                # value is a real conflict and must not be resolved silently.
                if readings[day] != reading:
                    raise DataError(f"Yahoo conflicting duplicates on {day}")
                continue
            readings[day] = reading
        return readings


class TradingViewExport:
    """A daily gold series the user downloaded from a charting platform.

    The exported format stamps every bar with the open of its session, which for
    spot gold is 18:00 in New York on the previous calendar day. A bar is
    therefore stored under the session that follows its stamp, and a stamp that
    is not at that boundary is rejected rather than silently reinterpreted.
    """

    name = "tradingview-export"
    session_hour = 18
    columns = ("time", "open", "high", "low", "close")
    # The export merges the sessions around some holidays into one multi-day bar.
    # The longest run of weekdays without a bar in the 2000-2026 file is three.
    max_missing_weekdays = 3

    def __init__(self, path: Path, *, symbol: str):
        self.path = Path(path)
        self.symbol = symbol
        self.bars = self._read()
        days = sorted(self.bars)
        self.first, self.last = days[0], days[-1]
        self.rows = len(days)
        self.digest = hashlib.sha256(self.path.read_bytes()).hexdigest()

    def _read(self) -> dict[date, Reading | None]:
        try:
            payload = self.path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            raise DataError(f"gold export {self.path}: {exc.strerror}") from None
        reader = csv.DictReader(io.StringIO(payload), strict=True)
        missing = set(self.columns) - set(reader.fieldnames or ())
        if missing:
            raise DataError(f"gold export {self.path} schema drift: missing {sorted(missing)}")
        bars: dict[date, Reading | None] = {}
        previous_stamp = None
        try:
            for row in reader:
                stamp = self._session(row["time"], row.get("close"))
                if previous_stamp is not None and stamp <= previous_stamp:
                    reason = "duplicate" if stamp == previous_stamp else "out of order"
                    raise DataError(f"gold export {self.path}: {reason} session {stamp}")
                previous_stamp = stamp
                bars[stamp] = self._reading(stamp, row)
        except (csv.Error, KeyError, TypeError, ValueError, OverflowError) as exc:
            raise DataError(f"gold export {self.path} line {reader.line_num}: {exc}") from exc
        if not bars:
            raise DataError(f"gold export {self.path}: no daily bars")
        return bars

    def _session(self, raw_time, close) -> date:
        try:
            stamp = datetime.fromtimestamp(int(raw_time), UTC)
        except (TypeError, ValueError, OverflowError, OSError):
            raise DataError(f"gold export {self.path}: invalid time {raw_time!r}") from None
        local = stamp.astimezone(NEW_YORK)
        if (local.hour, local.minute) != (self.session_hour, 0):
            raise DataError(
                f"gold export {self.path}: bar stamped {local:%Y-%m-%d %H:%M} New York is not "
                f"{self.session_hour:02d}:00 New York, so it cannot be assigned to a session"
            )
        return local.date() + timedelta(days=1)

    def _reading(self, day: date, row) -> Reading | None:
        if row.get("close") in (None, ""):
            return None
        close = number(row["close"], day, positive=True)
        try:
            open_, high, low = (number(row[field], day, positive=True) for field in ("open", "high", "low"))
        except KeyError:
            return Reading(close, self._source)
        if not low <= min(open_, close) <= max(open_, close) <= high:
            raise DataError(
                f"gold export {self.path}: inconsistent prices on {day} "
                f"(open {open_}, high {high}, low {low}, close {close})"
            )
        return Reading(close, self._source)

    def _check_continuity(self, start: date, end: date) -> None:
        """Reject a truncated window; older parts of the file are monthly, not daily."""
        run: list[date] = []
        day = start
        while day <= end:
            if day.weekday() < 5:
                if day in self.bars:
                    run = []
                else:
                    run.append(day)
                    if len(run) > self.max_missing_weekdays:
                        raise DataError(
                            f"gold export {self.path}: {len(run)} consecutive weekdays without a bar, "
                            f"{run[0]} to {run[-1]}"
                        )
            day += timedelta(days=1)

    @property
    def _source(self) -> str:
        return f"{self.name}:{self.symbol}"

    def fetch(self, start: date, end: date) -> dict[date, Reading | None]:
        self._check_continuity(start, end)
        readings: dict[date, Reading | None] = {}
        day = start
        while day <= end:
            if day in self.bars:
                readings[day] = self.bars[day]
            elif day.weekday() < 5:
                readings[day] = None
            day += timedelta(days=1)
        return readings

    def describe(self) -> str:
        return (
            f"gold export {self.path} ({self.symbol}): {self.rows} daily bars, "
            f"{self.first} to {self.last}, sha256 {self.digest[:12]}"
        )


class GoldSeries:
    """Spot gold from the export, continued on a futures feed past its last session.

    The two legs are different instruments, so the continuation is rebased onto
    the exported level at the seam: the seam keeps the spot value and every later
    price carries the futures return from it, which keeps the daily series
    continuous without inventing a basis jump on the seam date.
    """

    name = "gold"

    def __init__(self, export: TradingViewExport, futures: Source):
        self.export = export
        self.futures = futures

    @property
    def seam(self) -> date:
        return self.export.last

    def fetch(self, start: date, end: date) -> dict[date, Reading | None]:
        readings = self.export.fetch(start, min(end, self.seam))
        if end <= self.seam:
            return readings
        futures = self.futures.fetch(self.seam, end)
        spot = self.export.fetch(self.seam, self.seam).get(self.seam)
        contract = futures.get(self.seam)
        if spot is None or contract is None:
            raise DataError(
                f"gold seam {self.seam}: both legs need a close on the export's last session "
                f"(export {'has' if spot else 'has no'} one, {self.futures.name} "
                f"{'has' if contract else 'has no'} one)"
            )
        ratio = spot.value / contract.value
        for day, reading in futures.items():
            if day <= self.seam:
                continue
            readings[day] = None if reading is None else Reading(
                reading.value * ratio, f"{reading.source}:rebased@{self.seam}"
            )
        return readings

    def describe(self) -> str:
        return f"{self.export.describe()}; continued on {self.futures.name} rebased at seam {self.seam}"
