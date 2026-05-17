"""时段子领域 — 密封类层级 + 唯一的汛期规则实现。

设计意图
========
1. 旧 ``TimeRangeModel`` 一个 dataclass 塞下校验/派生/格式化/派发/汛期规则
   五种职责。本模块拆为 4 个密封子类型 + 一个 Protocol + 一个纯函数。
2. SP 已支持 WEEK / DATE_RANGE 但 UI 无入口；这里把它们正式建模，参数面板
   只要增加新表单即可接入。
3. ``is_flood_season`` 是唯一权威实现；旧版有两份（``business_rules.py``
   独立函数 + ``TimeRangeModel.is_flood_season`` 实例属性），双实现风险消除。

类型层级
========
    AnyTimeRange = MonthRange | DekadRange | WeekRange | DateRange

调度方式
========
    时段对象 → ``.to_query_params`` → kwargs → ``HydroRepository.fetch_hydro_data``
    时段对象 → ``.kind_tag`` ("MONTH"/"DEKAD"/"WEEK"/"DATE_RANGE")
    时段对象 → ``.display_label`` ("2021年8月上旬" 等)
    时段对象 → ``.cache_key`` 用于 LRU 键
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Protocol, Self, runtime_checkable

from hydrology.core.constants import FLOOD_SEASON_MONTHS
from hydrology.core.enums import Dekad
from hydrology.core.exceptions import DataValidationError

__all__ = [
    "AnyTimeRange",
    "DateRange",
    "DekadRange",
    "MonthRange",
    "TimeRange",
    "WeekRange",
    "_is_flood_season_raw",
    "is_flood_season",
]


# ============================================================
# Protocol
# ============================================================


@runtime_checkable
class TimeRange(Protocol):
    """密封类层级的共同协议。所有 4 个具体类型都实现这个 Protocol。"""

    year: int

    @property
    def to_query_params(self) -> dict[str, object]: ...

    @property
    def kind_tag(self) -> str: ...

    @property
    def display_label(self) -> str: ...

    @property
    def cache_key(self) -> tuple[object, ...]: ...


# ============================================================
# 全月查询
# ============================================================


@dataclass(frozen=True, slots=True)
class MonthRange:
    """全月查询 — 单月或多月，无旬。"""

    year: int
    start_month: int
    end_month: int

    def __post_init__(self) -> None:
        if not 2000 <= self.year <= 2100:
            raise DataValidationError(f"year={self.year} 越界 [2000..2100]")
        for m in (self.start_month, self.end_month):
            if not 1 <= m <= 12:
                raise DataValidationError(f"month {m} 不在 [1..12]")
        if self.start_month > self.end_month:
            raise DataValidationError(
                f"start_month({self.start_month}) > end_month({self.end_month})；"
                "请用 .from_raw() 自动规整化",
            )

    @classmethod
    def from_raw(cls, year: int, start_month: int, end_month: int) -> Self:
        if start_month > end_month:
            start_month, end_month = end_month, start_month
        return cls(year=year, start_month=start_month, end_month=end_month)

    @property
    def is_single_month(self) -> bool:
        return self.start_month == self.end_month

    @property
    def to_query_params(self) -> dict[str, object]:
        return {
            "mode": "MONTH",
            "year": self.year,
            "start_month": self.start_month,
            "end_month": self.end_month,
        }

    @property
    def kind_tag(self) -> str:
        return "MONTH"

    @property
    def display_label(self) -> str:
        return (
            f"{self.year}年{self.start_month}月"
            if self.is_single_month
            else f"{self.year}年{self.start_month}-{self.end_month}月"
        )

    @property
    def month_label(self) -> str:
        """报告文件名 / 标题用。单月返回数字，多月返回 "7-8"。"""
        return (
            str(self.start_month)
            if self.is_single_month
            else f"{self.start_month}-{self.end_month}"
        )

    @property
    def dekad_label(self) -> str | None:
        """与旧 ``TimeRangeModel`` 兼容；MonthRange 永远返回 None。"""
        return None

    # ---- Legacy compat shims（让 migrated parity 代码免修改）----
    # 旧 ``TimeRangeModel`` 是 god class，把 start_dekad/end_dekad/report_serial
    # 也放在了 MonthRange 语境下用 None / "" 表示。下游 narrative / a3_monthly
    # 等模块大量写了 ``if tr.start_dekad is None`` 这种判断；为了不动 700+ LOC
    # 的 parity 体代码，这里保留这些属性以 None / "" 提供。

    @property
    def start_dekad(self) -> None:
        """MonthRange 永远无旬，返回 None（旧 god class 兼容）。"""
        return None

    @property
    def end_dekad(self) -> None:
        return None

    @property
    def report_serial(self) -> str:
        """MonthRange 没有期号概念；返回空串保持 migrated 代码可用。"""
        return ""

    @property
    def cache_key(self) -> tuple[object, ...]:
        return ("MONTH", self.year, self.start_month, self.end_month)


# ============================================================
# 旬查询（合并旧 3 个 *_DEKAD kind）
# ============================================================


@dataclass(frozen=True, slots=True)
class DekadRange:
    """旬粒度查询 — 覆盖单月单旬/单月多旬/多月单旬/多月多旬 4 种组合。

    新 SP 一次调用搞定所有组合，旧版 4 个 Strategy 的派发被这一个类完全替代。
    """

    year: int
    start_month: int
    end_month: int
    start_dekad: Dekad
    end_dekad: Dekad

    def __post_init__(self) -> None:
        if not 2000 <= self.year <= 2100:
            raise DataValidationError(f"year={self.year} 越界")
        for m in (self.start_month, self.end_month):
            if not 1 <= m <= 12:
                raise DataValidationError(f"month {m} 不在 [1..12]")
        if self.start_month > self.end_month:
            raise DataValidationError(
                f"start_month({self.start_month}) > end_month({self.end_month})",
            )
        if self.start_month == self.end_month and self.end_dekad < self.start_dekad:
            raise DataValidationError("同月内 end_dekad < start_dekad")

    @classmethod
    def from_raw(
        cls,
        year: int,
        start_month: int,
        end_month: int,
        start_dekad: Dekad,
        end_dekad: Dekad | None = None,
    ) -> Self:
        if start_month > end_month:
            start_month, end_month = end_month, start_month
        return cls(
            year=year,
            start_month=start_month,
            end_month=end_month,
            start_dekad=start_dekad,
            end_dekad=end_dekad if end_dekad is not None else start_dekad,
        )

    @property
    def is_single_month(self) -> bool:
        return self.start_month == self.end_month

    @property
    def is_single_dekad(self) -> bool:
        return self.is_single_month and self.start_dekad == self.end_dekad

    @property
    def to_query_params(self) -> dict[str, object]:
        return {
            "mode": "DEKAD",
            "year": self.year,
            "start_month": self.start_month,
            "end_month": self.end_month,
            "start_dekad": int(self.start_dekad),
            "end_dekad": int(self.end_dekad),
        }

    @property
    def kind_tag(self) -> str:
        return "DEKAD"

    @property
    def display_label(self) -> str:
        if self.is_single_dekad:
            return f"{self.year}年{self.start_month}月{self.start_dekad.label}"
        if self.is_single_month:
            return (
                f"{self.year}年{self.start_month}月{self.start_dekad.label}-{self.end_dekad.label}"
            )
        return (
            f"{self.year}年{self.start_month}月{self.start_dekad.label}-"
            f"{self.end_month}月{self.end_dekad.label}"
        )

    @property
    def month_label(self) -> str:
        return (
            str(self.start_month)
            if self.is_single_month
            else f"{self.start_month}-{self.end_month}"
        )

    @property
    def dekad_label(self) -> str:
        return self.start_dekad.label

    @property
    def report_serial(self) -> str:
        """旬报第 N 期编号（旧 ``TimeRangeModel.report_serial`` 公式的唯一实现）。

        公式: (start_month - 5) * 3 + start_dekad - 2
        仅 ``is_single_dekad`` 时有意义；其他情况返回空串。
        """
        if not self.is_single_dekad:
            return ""
        return str((self.start_month - 5) * 3 + int(self.start_dekad) - 2)

    @property
    def cache_key(self) -> tuple[object, ...]:
        return (
            "DEKAD",
            self.year,
            self.start_month,
            self.end_month,
            int(self.start_dekad),
            int(self.end_dekad),
        )


# ============================================================
# 周查询（SP 已支持，UI 第一次接入）
# ============================================================


@dataclass(frozen=True, slots=True)
class WeekRange:
    """SP ``WEEK`` 模式：``start_date`` 起连续 7 天。SP 自动算 end_date。"""

    start_date: date

    def __post_init__(self) -> None:
        if not 2000 <= self.start_date.year <= 2100:
            raise DataValidationError(f"start_date 年份越界: {self.start_date}")

    @property
    def end_date(self) -> date:
        return self.start_date + timedelta(days=6)

    @property
    def year(self) -> int:
        return self.start_date.year

    @property
    def to_query_params(self) -> dict[str, object]:
        return {"mode": "WEEK", "start_date": self.start_date}

    @property
    def kind_tag(self) -> str:
        return "WEEK"

    @property
    def display_label(self) -> str:
        return f"{self.start_date.isoformat()} 起一周（至 {self.end_date.isoformat()}）"

    @property
    def cache_key(self) -> tuple[object, ...]:
        return ("WEEK", self.start_date.toordinal())


# ============================================================
# 任意日期范围
# ============================================================


@dataclass(frozen=True, slots=True)
class DateRange:
    """SP ``DATE_RANGE`` 模式。客户端硬上限 2 年防止误用。"""

    start_date: date
    end_date: date

    def __post_init__(self) -> None:
        if self.start_date > self.end_date:
            raise DataValidationError(
                f"start_date({self.start_date}) > end_date({self.end_date})",
            )
        for d in (self.start_date, self.end_date):
            if not 2000 <= d.year <= 2100:
                raise DataValidationError(f"日期年份越界: {d}")
        days = (self.end_date - self.start_date).days
        if days > 366 * 2:
            raise DataValidationError(
                f"DATE_RANGE 跨度 {days} 天过大；建议用 MONTH 模式或分批",
            )

    @property
    def year(self) -> int:
        """跨年时返回 ``start_date`` 所属年（仅用于占位）。"""
        return self.start_date.year

    @property
    def to_query_params(self) -> dict[str, object]:
        return {
            "mode": "DATE_RANGE",
            "start_date": self.start_date,
            "end_date": self.end_date,
        }

    @property
    def kind_tag(self) -> str:
        return "DATE_RANGE"

    @property
    def display_label(self) -> str:
        return f"{self.start_date.isoformat()} 至 {self.end_date.isoformat()}"

    @property
    def cache_key(self) -> tuple[object, ...]:
        return (
            "DATE_RANGE",
            self.start_date.toordinal(),
            self.end_date.toordinal(),
        )


# Python 3.14 PEP 695 sealed union — 静态检查器会拒绝其他子类型
type AnyTimeRange = MonthRange | DekadRange | WeekRange | DateRange


# ============================================================
# 唯一权威：汛期规则
# ============================================================


def is_flood_season(tr: AnyTimeRange) -> bool:
    """判定时段是否落在汛期内。

    **这是 ``is_flood_season`` 在全代码库的唯一对外实现**（旧版有两处独立实现）。
    内部委托给 :func:`_is_flood_season_raw` ，后者保留 legacy 3-arg 接口供
    parity-locked 代码（如 ``text_generators.generate_rain_description``）使用。

    规则:
        - WeekRange / DateRange：以 start_date.month 判断
        - MonthRange / DekadRange 单月：m ∈ {6,7,8,9}
        - MonthRange 多月（无旬）→ _is_flood_season_raw(sm, em, None)
        - DekadRange 含旬 → _is_flood_season_raw(sm, sm, int(start_dekad))
    """
    if isinstance(tr, (WeekRange, DateRange)):
        return tr.start_date.month in FLOOD_SEASON_MONTHS
    if isinstance(tr, DekadRange):
        return _is_flood_season_raw(tr.start_month, tr.start_month, int(tr.start_dekad))
    # MonthRange
    return _is_flood_season_raw(tr.start_month, tr.end_month, None)


def _is_flood_season_raw(
    start_month: int,
    end_month: int,
    dekad: int | None,
) -> bool:
    """汛期判定的核心规则（接受 raw int 参数）。

    供 legacy parity 代码 ``text_generators.generate_rain_description`` 等
    没有 TimeRange 实例但只有原始字段的场景调用。**不要在新代码里用此函数**，
    新代码请用 :func:`is_flood_season` 接收 sealed type。

    规则（完全复刻 legacy ``function.is_flood_season`` 5 个分支）:
        - dekad is not None  → start_month ∈ {6,7,8,9}
        - 单月 (sm == em)    → sm ∈ {6,7,8,9}
        - 多月 (em > sm):
            * em - sm > 3                                         → True
            * sm ∈ {6,7,8,9} 且 em ∈ {6,7,8,9}                     → True
            * (sm == 5 且 em ∈ {7,8})                             → True
            * (sm == 4 且 em ∈ {6,7})                             → True
            * 否则                                                  → False
    """
    if dekad is not None:
        return start_month in FLOOD_SEASON_MONTHS

    if start_month == end_month:
        return start_month in FLOOD_SEASON_MONTHS

    if end_month > start_month:
        if end_month - start_month > 3:
            return True
        if start_month in FLOOD_SEASON_MONTHS and end_month in FLOOD_SEASON_MONTHS:
            return True
        if start_month == 5 and end_month in {7, 8}:
            return True
        return bool(start_month == 4 and end_month in {6, 7})

    return False
