"""Excel 导出工厂.

合并自 ``services/excel/export_factory.py``。**与 legacy 字节级一致**:
样式序列、单元格合并、行高、列宽、数字格式 全部复刻不动。

适配点
======
1. 时段 API 升级: 用 sealed ``MonthRange | DekadRange`` 替代旧 ``TimeRangeModel``;
   ``WeekRange`` / ``DateRange`` 暂不支持 Excel 模板 (旧版本就没支持; 触发时抛 ReportingError).
2. 输出路径仍由 ``services.reporting.paths.resolve_output_folder`` 解析,
   后者已用新 sealed types 重写.

⚠️ Legacy parity marker
=======================
旧版生成的 dekad 模式文件名形如 ``2021年8上旬上旬旬报.xlsx`` (上旬 出现两次).
这是 legacy 行为, 用户已经按此规则在归档系统里检索 5+ 年数据, 修复反而破坏
现有工作流。下面代码精确复刻此现象，并加 ``LEGACY_PARITY_MARKER`` 注释提醒。
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import product
from pathlib import Path
from typing import TYPE_CHECKING, Final

from loguru import logger
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side

from hydrology.core.exceptions import ReportingError
from hydrology.core.time_range import DekadRange, MonthRange

if TYPE_CHECKING:
    from hydrology.core.models import AnalysisResult


__all__ = ["ExcelExportFactory", "ExcelExportRequest"]


# --- Legacy styling constants (preserved verbatim) -------------------


_BORDER: Final = Border(
    top=Side(border_style="thin"),
    bottom=Side(border_style="thin"),
    left=Side(border_style="thin"),
    right=Side(border_style="thin"),
)
_BODY_FONT: Final = Font(
    name="宋体",
    size=9,
    italic=False,
    vertAlign=None,
    underline="none",
    strike=False,
    color="FF000000",
    outline=False,
)
_TITLE_FONT: Final = Font(
    name="宋体",
    size=18,
    italic=False,
    vertAlign=None,
    bold=True,
    underline="none",
    strike=False,
    color="FF000000",
    outline=False,
)
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


@dataclass(frozen=True, slots=True)
class ExcelExportRequest:
    result: "AnalysisResult"
    output_root: Path


class ExcelExportFactory:
    """生成"降水量, 流量实况表" Excel."""

    def export(self, req: ExcelExportRequest) -> Path:
        tr = req.result.time_range
        if not isinstance(tr, (MonthRange, DekadRange)):
            raise ReportingError(
                f"Excel 模板不支持时段类型 {type(tr).__name__}; 仅 MonthRange / DekadRange 可导出",
            )

        df = req.result.export_dataframe
        if df is None or df.is_empty():
            raise ReportingError("export_dataframe 为空; 无法生成 Excel")

        # 路径与文件名：复刻 legacy parity
        from hydrology.services.reporting.paths import resolve_output_folder

        folder = resolve_output_folder(req.output_root, tr)

        is_dekad = isinstance(tr, DekadRange)
        title_prefix = f"{tr.year}年{tr.month_label}{tr.dekad_label or ''}"

        # =================================================================
        # LEGACY_PARITY_MARKER: dekad 模式文件名 "上旬上旬旬报"。
        # 旧版逻辑: month_or_dekad = f"{dekad_label}旬报"; 然后再次拼接 dekad_label。
        # 用户依赖此规则做归档检索, 修复会破坏现有工作流。
        # =================================================================
        month_or_dekad = f"{tr.dekad_label}旬报" if is_dekad else "月报"
        filename = f"{tr.year}年{tr.month_label}{tr.dekad_label or ''}{month_or_dekad}.xlsx"
        path = folder / filename

        wb = Workbook()
        sheet = wb.active
        sheet.title = f"{title_prefix}降水量、流量"
        sheet.insert_rows(1, amount=1)

        # polars → openpyxl rows
        sheet.append(list(df.columns))
        for row_tuple in df.iter_rows():
            sheet.append(list(row_tuple))

        # 复刻 legacy 单元格修整
        sheet.move_range("A3:C3", rows=-1)
        sheet.cell(3, 6).value = sheet.cell(3, 6).value[3:]
        sheet.cell(3, 7).value = sheet.cell(3, 7).value[3:]
        sheet.cell(3, 10).value = sheet.cell(3, 10).value[2:]

        if not is_dekad:
            sheet.cell(25, 8).value = "备注：水位站"
            sheet.merge_cells("H25:J25")
        else:
            sheet.cell(24, 8).value = "备注：水位站"
            sheet.merge_cells("H24:J24")

        sheet.cell(2, 4).value = "降水"
        sheet.cell(2, 8).value = "流量"
        sheet.cell(1, 1).value = f"{title_prefix}降水量、流量实况表"

        for merge_range in ("A1:J1", "A2:A3", "B2:B3", "C2:C3", "D2:G2", "H2:J2"):
            sheet.merge_cells(merge_range)

        row_number = 36 if not is_dekad else 35
        sheet.row_dimensions[1].height = 30
        for i in range(2, row_number):
            sheet.row_dimensions[i].height = 19

        for col in ("A", "B", "C", "D", "F", "G", "H", "J"):
            sheet.column_dimensions[col].width = 11
        for col in ("E", "I"):
            sheet.column_dimensions[col].width = 15

        # 数字格式
        for col, j in product(("D", "E", "F"), range(4, row_number)):
            sheet[f"{col}{j}"].number_format = "0.0"
        for col, j in product(("G", "J"), range(4, row_number)):
            sheet[f"{col}{j}"].number_format = "0"

        remark_row = 25 if not is_dekad else 24
        for col, j in product(
            ("H", "I"),
            (j for j in range(4, row_number) if j != remark_row),
        ):
            cell = sheet[f"{col}{j}"]
            v = cell.value
            if v is None or (isinstance(v, float) and math.isnan(v)):
                continue
            try:
                fv = float(v)
            except TypeError, ValueError:
                continue
            if fv < 1:
                cell.number_format = "0.000"
            elif fv < 10:
                cell.number_format = "0.00"
            elif fv < 100:
                cell.number_format = "0.0"
            else:
                cell.number_format = "0"

        # 缺测备注
        v12 = sheet.cell(12, 4).value
        if isinstance(v12, float) and math.isnan(v12):
            sheet.cell(12, 4).value = "备注：不观测降水"
            sheet.merge_cells("D11:G11")

        v_last = sheet.cell(row_number - 4, 4).value
        if isinstance(v_last, float) and math.isnan(v_last):
            sheet.cell(row_number - 4, 4).value = "备注：汛期站，非汛期无观测数据"
            sheet.merge_cells("D32:J32")

        # 字体/边框/对齐统一刷一遍
        for row in sheet.rows:
            for cell in row:
                cell.font = _TITLE_FONT if cell.row == 1 else _BODY_FONT
                cell.alignment = _CENTER
                cell.border = _BORDER

        wb.save(path)
        logger.bind(channel="excel").info(
            "Saved Excel report: {path} (rows={rows})",
            path=path,
            rows=df.height,
        )
        return path
