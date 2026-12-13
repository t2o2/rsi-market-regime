import hashlib
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest

from market_regime.calendars import sessions
from market_regime.sources import DataError, GoldSeries, Reading, TradingViewExport

FIXTURES = Path(__file__).parent / "fixtures"
SYMBOL = "FX_IDC:XAUUSD"
FIRST, LAST = date(2020, 1, 7), date(2020, 1, 16)
# 18:00 New York on the previous calendar day, exactly as the platform exports it.
STAMP = {
    date(2020, 1, 7): 1578351600, date(2020, 1, 8): 1578438000, date(2020, 1, 9): 1578524400,
    date(2020, 1, 10): 1578610800, date(2020, 1, 13): 1578870000, date(2020, 1, 14): 1578956400,
    date(2020, 1, 15): 1579042800, date(2020, 1, 16): 1579129200,
}


def export(path=None, symbol=SYMBOL):
    return TradingViewExport(path or FIXTURES / "gold-export.csv", symbol=symbol)


def write_csv(path, rows, header="time,open,high,low,close,MA,RSI,Volume"):
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def bar(day, close, *, open_=None, high=None, low=None, stamp=None):
    open_ = close if open_ is None else open_
    return "{},{},{},{},{}".format(
        STAMP[day] if stamp is None else stamp,
        open_, high if high is not None else max(open_, close) + 1,
        low if low is not None else min(open_, close) - 1, close,
    )


def test_each_bar_is_the_session_after_its_new_york_stamp():
    rows = export().fetch(FIRST, LAST)
    assert {day for day, value in rows.items() if value is not None} == set(sessions("NYSE", FIRST, LAST))
    assert rows[FIRST].value == Decimal("1552.5")
    assert rows[LAST].value == Decimal("1575.5")
    assert rows[FIRST].source == f"tradingview-export:{SYMBOL}"


def test_indicator_columns_are_ignored_and_can_vary():
    source = export()
    assert source.rows == 8
    assert source.fetch(FIRST, LAST)[LAST].value == Decimal("1575.5")


def test_provenance_is_recorded():
    path = FIXTURES / "gold-export.csv"
    source = export()
    expected = hashlib.sha256(path.read_bytes()).hexdigest()
    assert (source.path, source.symbol, source.digest) == (path, SYMBOL, expected)
    assert (source.first, source.last) == (FIRST, LAST)
    described = source.describe()
    assert str(path) in described and SYMBOL in described and expected[:12] in described


def test_a_weekday_without_a_bar_is_an_explicit_no_print(tmp_path):
    rows = [bar(day, 2000 + index) for index, day in enumerate(sorted(STAMP)) if day != date(2020, 1, 9)]
    source = export(write_csv(tmp_path / "gap.csv", rows))
    prices = source.fetch(FIRST, LAST)
    assert prices[date(2020, 1, 9)] is None
    assert prices[date(2020, 1, 10)].value == Decimal("2003")


def test_dates_after_the_requested_end_are_withheld():
    prices = export().fetch(FIRST, date(2020, 1, 9))
    assert max(day for day, value in prices.items() if value is not None) == date(2020, 1, 9)


def test_unexpected_stamp_time_fails_loudly(tmp_path):
    # 21:00 UTC is 16:00 in New York, not the 18:00 boundary this format uses.
    rows = [bar(day, 2000, stamp=STAMP[day] - 7200) for day in sorted(STAMP)]
    with pytest.raises(DataError, match="18:00 New York"):
        export(write_csv(tmp_path / "misaligned.csv", rows)).fetch(FIRST, LAST)


def test_schema_drift_fails_loudly(tmp_path):
    path = write_csv(tmp_path / "drift.csv", ["1,2,3"], header="time,close")
    with pytest.raises(DataError, match="schema"):
        export(path).fetch(FIRST, LAST)


def test_duplicate_session_fails_loudly(tmp_path):
    rows = [bar(day, 2000) for day in sorted(STAMP)]
    rows.append(bar(LAST, 2001))
    with pytest.raises(DataError, match="duplicate"):
        export(write_csv(tmp_path / "duplicate.csv", rows)).fetch(FIRST, LAST)


def test_out_of_order_bars_fail_loudly(tmp_path):
    rows = [bar(day, 2000) for day in sorted(STAMP)]
    rows[-1], rows[-2] = rows[-2], rows[-1]
    with pytest.raises(DataError, match="out of order"):
        export(write_csv(tmp_path / "shuffled.csv", rows)).fetch(FIRST, LAST)


def test_non_positive_close_fails_loudly(tmp_path):
    rows = [bar(day, 2000) for day in sorted(STAMP)]
    rows[-1] = ",".join([str(STAMP[LAST]), "2000", "2001", "1999", "0"])
    with pytest.raises(DataError, match="invalid value"):
        export(write_csv(tmp_path / "zero.csv", rows)).fetch(FIRST, LAST)


def test_inconsistent_high_low_fails_loudly(tmp_path):
    rows = [bar(day, 2000) for day in sorted(STAMP)]
    rows[-1] = bar(LAST, 2000, high=1900, low=1800)
    with pytest.raises(DataError, match="inconsistent"):
        export(write_csv(tmp_path / "ohlc.csv", rows)).fetch(FIRST, LAST)


def test_a_long_run_without_a_bar_fails_loudly(tmp_path):
    missing = {date(2020, 1, 10), date(2020, 1, 13), date(2020, 1, 14), date(2020, 1, 15)}
    rows = [bar(day, 2000) for day in sorted(STAMP) if day not in missing]
    with pytest.raises(DataError, match="consecutive"):
        export(write_csv(tmp_path / "truncated.csv", rows)).fetch(FIRST, LAST)


class Recorded:
    name = "yahoo"

    def __init__(self, data, *, fail=False):
        self.data = {
            day: None if value is None else Reading(Decimal(value), "yahoo") for day, value in data.items()
        }
        self.fail = fail

    def fetch(self, start, end):
        if self.fail:
            raise AssertionError("the futures leg must not be read before the seam")
        return {day: value for day, value in self.data.items() if start <= day <= end}


def gold(export_end=LAST, futures=None):
    return GoldSeries(export(), futures or Recorded({}))


def test_gold_continues_on_futures_rebased_at_the_seam():
    futures = Recorded({
        LAST: Decimal("1600"), date(2020, 1, 17): Decimal("1608"), date(2020, 1, 21): Decimal("1595"),
    })
    continue_from = gold(futures=futures)
    prices = continue_from.fetch(FIRST, date(2020, 1, 21))
    assert prices[LAST].value == Decimal("1575.5")
    assert prices[LAST].source == f"tradingview-export:{SYMBOL}"
    # The seam keeps the exported spot level, and the tail is the futures return from there.
    ratio = Decimal("1575.5") / Decimal("1600")
    assert prices[date(2020, 1, 17)].value == Decimal("1608") * ratio
    assert prices[date(2020, 1, 17)].source == f"yahoo:rebased@{LAST}"
    assert prices[date(2020, 1, 17)].value / prices[LAST].value == Decimal("1608") / Decimal("1600")


def test_gold_does_not_read_futures_for_a_window_inside_the_export():
    source = GoldSeries(export(), Recorded({}, fail=True))
    prices = source.fetch(FIRST, LAST)
    assert prices[LAST].value == Decimal("1575.5")


def test_gold_requires_the_seam_session_in_the_futures_leg():
    futures = Recorded({date(2020, 1, 17): Decimal("1608")})
    with pytest.raises(DataError, match="seam"):
        gold(futures=futures).fetch(FIRST, date(2020, 1, 21))


def test_gold_reports_both_legs():
    described = gold(futures=Recorded({})).describe()
    assert str(FIXTURES / "gold-export.csv") in described and f"seam {LAST}" in described


def test_gold_market_reads_the_export_as_its_primary():
    from market_regime.markets import GOLD_EXPORT, markets

    universe = markets(date(2020, 12, 31), gold_export=FIXTURES / "gold-export.csv")
    market = next(entry for entry in universe if entry.series.value == "GOLD")
    assert isinstance(market.primary, GoldSeries)
    assert market.start == date(2000, 1, 1)
    assert GOLD_EXPORT.name.endswith(".csv")
    assert [ref.series.value for ref in market.references] == ["GLD", "GC=F"]
    assert all(ref.mode == "return" for ref in market.references)
