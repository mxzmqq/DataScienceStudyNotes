"""``is_flood_season`` 全分支测试 — pin 旧 legacy 多分支条件树.

Issue #8 (final review): 旧逻辑有 5 个偏门分支(``s in {6,7,8,9} and e in
{6,7,8,9}``、``s==5 e in {7,8}``、``s==4 e in {6,7}`` 等), 之前没有 parametrized
测试覆盖。本文件按表格穷举，重构后任何分支偏移立即失败。
"""

from __future__ import annotations

from datetime import date

import pytest

from hydrology.core.enums import Dekad
from hydrology.core.time_range import (
    DateRange,
    DekadRange,
    MonthRange,
    WeekRange,
    is_flood_season,
)

# ----------------------------------------------------------------- MonthRange


@pytest.mark.parametrize(
    ("sm", "em", "expected"),
    [
        # 单月
        (6, 6, True),
        (7, 7, True),
        (8, 8, True),
        (9, 9, True),
        (5, 5, False),
        (4, 4, False),
        (10, 10, False),
        # 多月：跨度 > 3
        (3, 8, True),
        (1, 7, True),
        # 多月：起止均在汛期
        (6, 7, True),
        (6, 8, True),
        (7, 9, True),
        # 多月：s==5 且 e in {7,8}
        (5, 7, True),
        (5, 8, True),
        (5, 6, False),
        (5, 9, True),  # 跨度=4>3，落入第一个分支
        # 多月：s==4 且 e in {6,7}
        (4, 6, True),
        (4, 7, True),
        (4, 5, False),
        (4, 8, True),  # 跨度=4>3
        # 其他非汛期组合
        (1, 3, False),
        (10, 12, False),
        (2, 4, False),
    ],
)
def test_month_range_flood(sm: int, em: int, expected: bool) -> None:
    tr = MonthRange.from_raw(2021, sm, em)
    assert is_flood_season(tr) is expected


# ----------------------------------------------------------------- DekadRange


@pytest.mark.parametrize(
    ("sm", "em", "sd", "ed", "expected"),
    [
        # 含旬时只看 start_month
        (6, 6, Dekad.UPPER, Dekad.UPPER, True),
        (8, 8, Dekad.LOWER, Dekad.LOWER, True),
        (5, 5, Dekad.UPPER, Dekad.LOWER, False),
        (10, 10, Dekad.UPPER, Dekad.UPPER, False),
        # 多月多旬：仍只看 start_month
        (6, 9, Dekad.UPPER, Dekad.LOWER, True),
        (3, 5, Dekad.UPPER, Dekad.UPPER, False),
        (5, 7, Dekad.MIDDLE, Dekad.LOWER, False),  # start_month=5 不在 {6..9}
    ],
)
def test_dekad_range_flood(
    sm: int,
    em: int,
    sd: Dekad,
    ed: Dekad,
    expected: bool,
) -> None:
    tr = DekadRange.from_raw(2021, sm, em, sd, ed)
    assert is_flood_season(tr) is expected


# ----------------------------------------------------------------- Week / DateRange


@pytest.mark.parametrize(
    ("start", "expected"),
    [
        (date(2021, 6, 5), True),
        (date(2021, 7, 1), True),
        (date(2021, 8, 31), True),
        (date(2021, 9, 30), True),
        (date(2021, 5, 31), False),
        (date(2021, 10, 1), False),
    ],
)
def test_week_range_flood(start: date, expected: bool) -> None:
    assert is_flood_season(WeekRange(start_date=start)) is expected


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (date(2021, 6, 1), date(2021, 6, 30), True),
        (date(2021, 5, 1), date(2021, 7, 31), False),  # start_month=5
        (date(2021, 11, 1), date(2021, 11, 30), False),
    ],
)
def test_date_range_flood(start: date, end: date, expected: bool) -> None:
    assert is_flood_season(DateRange(start_date=start, end_date=end)) is expected
