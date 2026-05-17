"""报告输出路径解析器.

重构要点（v2）
================
旧版 ``resolve_output_folder`` 与 ``TimeRangeModel.report_serial`` 各自独立实现
公式 ``(start_month-5)*3+start_dekad-2`` — 两份逻辑独立漂移风险.

新版改为**单一权威**:
    DekadRange.report_serial  —  唯一公式实现, 见 core/time_range.py
    paths.py                  —  消费此属性, 不再重复计算

Folder layout (preserved verbatim from legacy for parity):

    {root}/水情信息旬报/{year}年第{N}期/        单旬旬报 (DekadRange, is_single_dekad)
    {root}/水情信息月报/{year}年第{M}期/        单月月报 (MonthRange, is_single_month)
                                                M = start_month + 1
    {root}/水情信息月报/{year}年/多月月报/{m}月多月统计/  多月月报
    其他时段类型 (WeekRange, DateRange) → {root}/水情信息其他/{年份}/{标签}/
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from hydrology.core.time_range import (
    AnyTimeRange,
    DateRange,
    DekadRange,
    MonthRange,
    WeekRange,
)

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["build_report_filename", "resolve_output_folder"]


def resolve_output_folder(root: "Path", tr: AnyTimeRange) -> "Path":
    """根据时段类型返回报告输出目录（若不存在则创建）。"""
    if isinstance(tr, DekadRange) and tr.is_single_dekad:
        # 旬报: 公式由 sealed type 的 .report_serial 提供（唯一实现）
        folder = root / "水情信息旬报" / f"{tr.year}年第{tr.report_serial}期"
    elif isinstance(tr, DekadRange):
        # 多旬 / 多月旬: 沿用月报路径，按起始月命名
        folder = (
            root
            / "水情信息月报"
            / f"{tr.year}年"
            / "多旬统计"
            / f"{tr.start_month}月{tr.start_dekad.label}起"
        )
    elif isinstance(tr, MonthRange) and tr.is_single_month:
        # 单月月报（legacy: M = start_month + 1）
        folder = root / "水情信息月报" / f"{tr.year}年第{tr.start_month + 1}期"
    elif isinstance(tr, MonthRange):
        # 多月月报（legacy: 文件夹名用 start_month）
        folder = root / "水情信息月报" / f"{tr.year}年" / "多月月报" / f"{tr.start_month}月多月统计"
    elif isinstance(tr, WeekRange):
        # SP 支持但 legacy 无对应报告模板 — 路径预留
        folder = (
            root / "水情信息其他" / f"{tr.year}年" / "周报" / f"{tr.start_date.isoformat()}起一周"
        )
    elif isinstance(tr, DateRange):
        folder = (
            root
            / "水情信息其他"
            / f"{tr.year}年"
            / "自定义"
            / f"{tr.start_date.isoformat()}_{tr.end_date.isoformat()}"
        )
    else:  # pragma: no cover — sealed union 已穷尽
        raise TypeError(f"未知时段类型: {type(tr).__name__}")

    folder.mkdir(parents=True, exist_ok=True)
    return folder


def build_report_filename(tr: AnyTimeRange, suffix: str, *, ext: str) -> str:
    """统一报告文件名前缀。

    Examples (legacy parity):
        - MonthRange(2021, 8, 8), suffix="水情信息_A3版", ext="docx"
            → "2021年8月水情信息_A3版.docx"
        - DekadRange(2021, 8, 8, MIDDLE), suffix="水情信息旬报", ext="docx"
            → "2021年8月中旬水情信息旬报.docx"
        - MonthRange(2021, 7, 8), suffix="水情信息_A3版", ext="docx"
            → "2021年7-8月水情信息_A3版.docx"
    """
    if isinstance(tr, (MonthRange, DekadRange)):
        month_label = tr.month_label
        dekad_label = tr.dekad_label or ""
        return f"{tr.year}年{month_label}月{dekad_label}{suffix}.{ext}"
    if isinstance(tr, WeekRange):
        return f"{tr.year}年{tr.start_date.isoformat()}周{suffix}.{ext}"
    if isinstance(tr, DateRange):
        return f"{tr.year}年{tr.start_date}至{tr.end_date}{suffix}.{ext}"
    raise TypeError(f"未知时段类型: {type(tr).__name__}")
