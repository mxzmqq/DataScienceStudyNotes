"""ComparisonExportFactory — Excel writer for ``ComparisonResult``.

Renders the wide side-by-side dataframe produced by
:class:`ComparisonService.compare` into an .xlsx workbook with a single sheet
and basic styling (border + centre + 宋体). Filename pattern mirrors the
legacy sample ``2021年8月上_中旬数据对比.xlsx``.

Layout:

  ┌─────────────────────────────────────────────────────────────┐
  │  Row 1 (merged):  {year}年{month}月 日 / 旬 / 月 对比 (target {date})│
  │  Row 2: column headers (raw polars schema)                  │
  │  Row 3..N: data rows                                        │
  └─────────────────────────────────────────────────────────────┘

The wide schema contains stcd, stnm, river, basin, address, then nine
{p,p_anom_pct,q,q_anom_pct}_{day,dekad,month} columns. Numeric columns get
decimal-place hints based on magnitude. This is intentionally a "good enough"
starting point — swap in a verbatim port of the legacy openpyxl layout when
the business team confirms the final cell-level styling.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from loguru import logger
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, Side
from openpyxl.utils import get_column_letter

from hydrology.core.exceptions import ReportingError

if TYPE_CHECKING:
    from pathlib import Path

    from hydrology.services.comparison.service import ComparisonResult


__all__ = ["ComparisonExportFactory", "ComparisonExportRequest"]


# Reuse same visual vocabulary as the main rain/flow Excel for consistency.
_BORDER: Final = Border(
    top=Side(border_style="thin"),
    bottom=Side(border_style="thin"),
    left=Side(border_style="thin"),
    right=Side(border_style="thin"),
)
_BODY_FONT: Final = Font(name="宋体", size=10, color="FF000000")
_HEADER_FONT: Final = Font(name="宋体", size=11, bold=True, color="FF000000")
_TITLE_FONT: Final = Font(name="宋体", size=16, bold=True, color="FF000000")
_CENTER = Alignment(horizontal="center", vertical="center", wrap_text=True)


@dataclass(frozen=True, slots=True)
class ComparisonExportRequest:
    """对比 Excel 导出请求。"""

    result: ComparisonResult
    output_root: Path
    subdir: str = "水情信息对比"


class ComparisonExportFactory:
    """生成 *日/旬/月数据对比* Excel 文件."""

    def export(self, req: ComparisonExportRequest) -> Path:
        df = req.result.wide
        if df.is_empty():
            raise ReportingError("comparison wide dataframe is empty; cannot save excel")

        target = req.result.target_date
        folder = req.output_root / req.subdir / f"{target.year}年"
        folder.mkdir(parents=True, exist_ok=True)
        filename = f"{target.year}年{target.month}月{target.day}日_日_旬_月对比.xlsx"
        path = folder / filename

        wb = Workbook()
        sheet = wb.active
        sheet.title = f"{target.year}年{target.month}月对比"

        ncols = len(df.columns)
        # Row 1: title spanning all columns.
        title_cell = sheet.cell(1, 1)
        title_cell.value = f"{target.year}年{target.month}月{target.day}日 日 / 旬 / 月 数据对比"
        if ncols > 1:
            sheet.merge_cells(f"A1:{get_column_letter(ncols)}1")
        title_cell.font = _TITLE_FONT
        title_cell.alignment = _CENTER
        sheet.row_dimensions[1].height = 28

        # Row 2: column headers (Polars schema).
        for col_idx, col_name in enumerate(df.columns, start=1):
            cell = sheet.cell(2, col_idx)
            cell.value = col_name
            cell.font = _HEADER_FONT
            cell.alignment = _CENTER
            cell.border = _BORDER
        sheet.row_dimensions[2].height = 22

        # Rows 3..N: data.
        for r_idx, row in enumerate(df.iter_rows(), start=3):
            for c_idx, val in enumerate(row, start=1):
                cell = sheet.cell(r_idx, c_idx)
                cell.value = val
                cell.font = _BODY_FONT
                cell.alignment = _CENTER
                cell.border = _BORDER
                if isinstance(val, float):
                    abs_v = abs(val)
                    if abs_v == 0:
                        cell.number_format = "0"
                    elif abs_v < 1:
                        cell.number_format = "0.000"
                    elif abs_v < 10:
                        cell.number_format = "0.00"
                    elif abs_v < 100:
                        cell.number_format = "0.0"
                    else:
                        cell.number_format = "0"
            sheet.row_dimensions[r_idx].height = 18

        # Column widths — simple heuristic from header length.
        for col_idx, col_name in enumerate(df.columns, start=1):
            letter = get_column_letter(col_idx)
            sheet.column_dimensions[letter].width = max(10, min(20, len(str(col_name)) + 4))

        wb.save(path)
        logger.bind(channel="excel").info(
            "Saved comparison Excel: {path} (rows={rows}, cols={cols})",
            path=path,
            rows=df.height,
            cols=len(df.columns),
        )
        return path
