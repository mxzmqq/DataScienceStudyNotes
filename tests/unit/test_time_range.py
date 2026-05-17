"""Time-range 密封类型测试.

覆盖:
    - 字段校验 (年/月/旬越界)
    - to_query_params 输出与 SP 参数命名对齐
    - display_label / cache_key / kind_tag 稳定性
    - is_single_dekad / report_serial 边界
"""

from __future__ import annotations

from datetime import date

import pytest

from hydrology.core.enums import Dekad
from hydrology.core.exceptions import DataValidationError
from hydrology.core.time_range import (
    DateRange,
    DekadRange,
    MonthRange,
    WeekRange,
)

# ============================================================
# MonthRange
# ============================================================


def test_month_single() -> None:
    tr = MonthRange.from_raw(2021, 8, 8)
    assert tr.is_single_month
    assert tr.kind_tag == "MONTH"
    assert tr.display_label == "2021年8月"
    assert tr.month_label == "8"
    assert tr.dekad_label is None


def test_month_multi() -> None:
    tr = MonthRange.from_raw(2021, 7, 8)
    assert not tr.is_single_month
    assert tr.display_label == "2021年7-8月"
    assert tr.month_label == "7-8"


def test_month_swap_when_reversed() -> None:
    """from_raw 自动规整化倒序月份。"""
    tr = MonthRange.from_raw(2021, 8, 7)
    assert tr.start_month == 7
    assert tr.end_month == 8


@pytest.mark.parametrize(
    "year",
    [1999, 2101, 0],
)
def test_month_year_bounds(year: int) -> None:
    with pytest.raises(DataValidationError):
        MonthRange(year=year, start_month=1, end_month=1)


@pytest.mark.parametrize(
    ("sm", "em"),
    [(0, 5), (13, 13), (5, 13), (-1, 8)],
)
def test_month_month_bounds(sm: int, em: int) -> None:
    with pytest.raises(DataValidationError):
        MonthRange(year=2021, start_month=sm, end_month=em)


def test_month_to_query_params() -> None:
    tr = MonthRange.from_raw(2021, 7, 8)
    assert tr.to_query_params == {
        "mode": "MONTH",
        "year": 2021,
        "start_month": 7,
        "end_month": 8,
    }


def test_month_cache_key_is_hashable() -> None:
    tr = MonthRange.from_raw(2021, 8, 8)
    s: set[tuple[object, ...]] = {tr.cache_key}
    assert tr.cache_key in s


# ============================================================
# DekadRange
# ============================================================


def test_dekad_single_dekad() -> None:
    tr = DekadRange.from_raw(2021, 8, 8, Dekad.UPPER)
    assert tr.is_single_dekad
    assert tr.display_label == "2021年8月上旬"
    # (8-5)*3 + 1 - 2 = 8
    assert tr.report_serial == "8"


def test_dekad_report_serial_formula() -> None:
    """期号公式: (sm-5)*3 + sd - 2"""
    cases = [
        (6, Dekad.UPPER, 2),  # (6-5)*3+1-2=2
        (6, Dekad.MIDDLE, 3),  # 3
        (6, Dekad.LOWER, 4),  # 4
        (7, Dekad.UPPER, 5),
        (8, Dekad.UPPER, 8),  # (8-5)*3+1-2=8
        (8, Dekad.LOWER, 10),
        (9, Dekad.UPPER, 11),
    ]
    for sm, sd, expected in cases:
        tr = DekadRange.from_raw(2021, sm, sm, sd)
        assert tr.report_serial == str(expected), f"{sm}/{sd.name}"


def test_dekad_multi_no_report_serial() -> None:
    tr = DekadRange.from_raw(2021, 7, 8, Dekad.UPPER, Dekad.LOWER)
    assert tr.report_serial == ""  # 多旬时为空


def test_dekad_same_month_reversed_dekads_rejected() -> None:
    with pytest.raises(DataValidationError):
        DekadRange(
            year=2021,
            start_month=8,
            end_month=8,
            start_dekad=Dekad.LOWER,
            end_dekad=Dekad.UPPER,
        )


def test_dekad_query_params_with_int_dekad() -> None:
    tr = DekadRange.from_raw(2021, 8, 8, Dekad.UPPER, Dekad.LOWER)
    params = tr.to_query_params
    assert params["mode"] == "DEKAD"
    assert params["start_dekad"] == 1
    assert params["end_dekad"] == 3
    assert isinstance(params["start_dekad"], int)


# ============================================================
# WeekRange
# ============================================================


def test_week_basic() -> None:
    w = WeekRange(start_date=date(2021, 8, 9))
    assert w.kind_tag == "WEEK"
    assert w.end_date == date(2021, 8, 15)
    assert w.year == 2021
    assert w.to_query_params["mode"] == "WEEK"
    assert w.to_query_params["start_date"] == date(2021, 8, 9)


# ============================================================
# DateRange
# ============================================================


def test_date_range_basic() -> None:
    dr = DateRange(start_date=date(2021, 7, 1), end_date=date(2021, 7, 31))
    assert dr.kind_tag == "DATE_RANGE"
    assert dr.display_label.startswith("2021-07-01")


def test_date_range_reversed_rejected() -> None:
    with pytest.raises(DataValidationError):
        DateRange(start_date=date(2021, 8, 1), end_date=date(2021, 7, 1))


def test_date_range_too_long_rejected() -> None:
    with pytest.raises(DataValidationError):
        DateRange(start_date=date(2020, 1, 1), end_date=date(2024, 1, 2))


# ============================================================
# 类型完整性
# ============================================================


def test_cache_keys_are_unique_across_types() -> None:
    """同样的 (year, month) 在不同 kind 下应该有不同 cache_key。"""
    m = MonthRange.from_raw(2021, 8, 8).cache_key
    d = DekadRange.from_raw(2021, 8, 8, Dekad.UPPER).cache_key
    w = WeekRange(start_date=date(2021, 8, 1)).cache_key
    r = DateRange(start_date=date(2021, 8, 1), end_date=date(2021, 8, 31)).cache_key
    assert len({m, d, w, r}) == 4
