"""Domain enumerations — consolidated.

Replaces ``core/enums/{dekad,data_form,hydro_query_mode,qh_lake_result_type,time_range_kind}.py``
(5 single-class files) with a single module.  ``TimeRangeKind`` is removed
entirely — its job is now done by sealed types in ``core/time_range.py``.
"""

from __future__ import annotations

from enum import IntEnum, StrEnum
from typing import Self

__all__ = ["DataForm", "Dekad", "HydroQueryMode", "QHLakeResultType"]


class Dekad(IntEnum):
    """旬枚举。值与 SP ``@period`` 参数完全一致。"""

    UPPER = 1
    MIDDLE = 2
    LOWER = 3

    @property
    def label(self) -> str:
        return _DEKAD_LABELS[self]

    @classmethod
    def from_label(cls, label: str | None) -> Self | None:
        """旧 UI combobox 文本 → Dekad；``None`` / ``"全月"`` → ``None``。"""
        if label is None or label == "全月":
            return None
        return _DEKAD_FROM_LABEL.get(label)


_DEKAD_LABELS: dict[Dekad, str] = {
    Dekad.UPPER: "上旬",
    Dekad.MIDDLE: "中旬",
    Dekad.LOWER: "下旬",
}
_DEKAD_FROM_LABEL: dict[str, Dekad] = {v: k for k, v in _DEKAD_LABELS.items()}


class DataForm(StrEnum):
    """数据形态 — 决定 ``project()`` 产出哪种视图。"""

    FOR_ANALYSIS = "for_analysis"
    FOR_REPORT = "for_report"
    EXPORT_TO_EXCEL = "export_to_excel"
    ANOMALY_DATA = "anomaly_data"


class HydroQueryMode(StrEnum):
    """``usp_hydro_data_query`` 的 ``@mode`` 参数值。

    必须与 SP 内 ``IF @normalized_mode IN (...)`` 一一对应。
    """

    MONTH = "MONTH"
    DEKAD = "DEKAD"
    WEEK = "WEEK"
    DATE_RANGE = "DATE_RANGE"


class QHLakeResultType(IntEnum):
    """``usp_qinghai_lake_stats`` 的 ``@result_type`` 参数取值。"""

    MONTHLY_LEVEL_AREA = 1  # 月平均水位 + 月平均面积（折线图主数据）
    YEARLY_MAX = 2  # 历史水位最大值
    YEARLY_MIN = 3  # 与 4 相对的最大值；命名延续旧 SP 习惯
    HISTORICAL_MIN = 4  # 历史水位最小值
    AREA_SERIES = 5  # 面积序列（按月）
    AREA_STATS = 6  # 面积均值/最大/最小
