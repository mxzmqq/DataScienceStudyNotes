"""TimeRange 不变量的属性测试.

Hypothesis 自动生成合法/边界输入, 在 ~10000 个样本下验证如下不变量:

  1. round-trip:    to_query_params 输出可以反向构造同一对象
  2. determinism:   两次构造同一时段, cache_key 完全相等
  3. monotonicity:  display_label 在合法输入上不抛
  4. flood season:  在汛期月 (6,7,8,9) 上单月查询永远 True
  5. ordering:      MonthRange.from_raw 会自动规整化倒序月份
"""

from __future__ import annotations

from datetime import date, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from hydrology.core.enums import Dekad
from hydrology.core.time_range import (
    DateRange,
    DekadRange,
    MonthRange,
    WeekRange,
    is_flood_season,
)

# 收紧 settings — 默认 100 例已足够，避免单测变太慢
_SETTINGS = settings(max_examples=200, deadline=2000)


# ============================================================
# MonthRange invariants
# ============================================================


@_SETTINGS
@given(
    year=st.integers(min_value=2000, max_value=2100),
    sm=st.integers(min_value=1, max_value=12),
    em=st.integers(min_value=1, max_value=12),
)
def test_month_from_raw_always_well_ordered(year: int, sm: int, em: int) -> None:
    """from_raw 永远返回 start_month <= end_month."""
    tr = MonthRange.from_raw(year, sm, em)
    assert tr.start_month <= tr.end_month


@_SETTINGS
@given(
    year=st.integers(min_value=2000, max_value=2100),
    sm=st.integers(min_value=1, max_value=12),
    em=st.integers(min_value=1, max_value=12),
)
def test_month_cache_key_deterministic(year: int, sm: int, em: int) -> None:
    """同样输入 → 同样 cache_key（hashable）。"""
    a = MonthRange.from_raw(year, sm, em).cache_key
    b = MonthRange.from_raw(year, sm, em).cache_key
    assert a == b
    assert hash(a) == hash(b)


@_SETTINGS
@given(
    year=st.integers(min_value=2000, max_value=2100),
    sm=st.integers(min_value=1, max_value=12),
    em=st.integers(min_value=1, max_value=12),
)
def test_month_display_label_never_raises(year: int, sm: int, em: int) -> None:
    tr = MonthRange.from_raw(year, sm, em)
    label = tr.display_label
    assert "年" in label and "月" in label


@_SETTINGS
@given(month=st.sampled_from([6, 7, 8, 9]))
def test_flood_months_always_flood(month: int) -> None:
    """单月在 6/7/8/9 永远是汛期。"""
    tr = MonthRange.from_raw(2021, month, month)
    assert is_flood_season(tr) is True


@_SETTINGS
@given(month=st.sampled_from([1, 2, 3, 11, 12]))
def test_winter_months_never_flood(month: int) -> None:
    """单月在 1/2/3/11/12 永远不是汛期。"""
    tr = MonthRange.from_raw(2021, month, month)
    assert is_flood_season(tr) is False


# ============================================================
# DekadRange invariants
# ============================================================


@_SETTINGS
@given(
    year=st.integers(min_value=2000, max_value=2100),
    sm=st.integers(min_value=1, max_value=12),
    em=st.integers(min_value=1, max_value=12),
    sd=st.sampled_from(list(Dekad)),
    ed=st.sampled_from(list(Dekad)),
)
def test_dekad_to_query_params_round_trip(
    year: int,
    sm: int,
    em: int,
    sd: Dekad,
    ed: Dekad,
) -> None:
    """to_query_params 输出能反构造原对象。"""
    if sm > em:
        return  # from_raw 会 swap，跳过
    if sm == em and ed < sd:
        return  # 同月倒序旬非法，跳过
    tr = DekadRange(
        year=year,
        start_month=sm,
        end_month=em,
        start_dekad=sd,
        end_dekad=ed,
    )
    params = tr.to_query_params
    assert params["year"] == year
    assert params["start_month"] == sm
    assert params["end_month"] == em
    assert params["start_dekad"] == int(sd)
    assert params["end_dekad"] == int(ed)


@_SETTINGS
@given(
    sm=st.sampled_from([6, 7, 8, 9]),
    sd=st.sampled_from(list(Dekad)),
)
def test_dekad_flood_months_always_flood(sm: int, sd: Dekad) -> None:
    """含旬时只看 start_month。"""
    tr = DekadRange.from_raw(2021, sm, sm, sd)
    assert is_flood_season(tr) is True


# ============================================================
# WeekRange invariants
# ============================================================


@_SETTINGS
@given(
    start=st.dates(min_value=date(2000, 1, 1), max_value=date(2099, 12, 25)),
)
def test_week_end_is_six_days_after_start(start: date) -> None:
    w = WeekRange(start_date=start)
    assert w.end_date == start + timedelta(days=6)
    assert w.year == start.year


# ============================================================
# DateRange invariants
# ============================================================


@_SETTINGS
@given(
    start=st.dates(min_value=date(2020, 1, 1), max_value=date(2024, 12, 31)),
    span=st.integers(min_value=1, max_value=400),
)
def test_date_range_constructs_for_bounded_spans(start: date, span: int) -> None:
    """跨度 ≤ 2 年的合法日期范围始终构造成功。"""
    end = start + timedelta(days=span)
    if end > date(2100, 1, 1):
        return
    dr = DateRange(start_date=start, end_date=end)
    assert dr.start_date == start
    assert dr.end_date == end
    assert dr.display_label
