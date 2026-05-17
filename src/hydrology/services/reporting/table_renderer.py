"""Shared table renderers for section composers.

The legacy ``generate_report`` god class duplicated the same table-rendering
code three times (A3 monthly, A4 monthly, A4 period). This module
de-duplicates it into a single configurable ``MainDataTableRenderer``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from hydrology.services.analysis.text_generators import format_decimal
from hydrology.services.reporting.docx_helpers import (
    BORDER_NONE,
    BORDER_THIN,
    WD_ALIGN_PARAGRAPH,
    WD_ALIGN_VERTICAL,
    WD_ROW_HEIGHT,
    Cm,
    Pt,
    remove_row,
    set_cell_border,
    set_repeat_table_header,
    style_run,
)

if TYPE_CHECKING:
    import polars as pl
    from docx.document import Document
    from docx.table import Table
    from docx.table import Table as _Table

__all__ = ["MainDataTableRenderer", "render_main_table"]


# ---------- column header rewrites (legacy parity) ---------------------------
# Legacy: ``df.columns = [x.replace('降水量距平', '距平').replace('流量距平', '距平')
#                         .replace('河名', '河 名').replace('站名', '站 名')
#                         .replace('站址', '站 址') for x in df.columns]``
_HEADER_REWRITES: Final[tuple[tuple[str, str], ...]] = (
    ("降水量距平", "距平"),
    ("流量距平", "距平"),
    ("河名", "河 名"),
    ("站名", "站 名"),
    ("站址", "站 址"),
)


def _rewrite_header(name: str) -> str:
    for old, new in _HEADER_REWRITES:
        name = name.replace(old, new)
    return name


class MainDataTableRenderer:
    """Renders the *主要水文站降水量/流量实况统计表* into a docx Document.

    The table is 7 columns wide:

        col 0: 河 名
        col 1: 站 名
        col 2: 站 址
        col 3-4: 降水
        col 5-6: 流量

    Row layout:

        row 0: top header (merged 降水 / 流量 cells)
        row 1: column headers
        rows 2..N+1: data
        row at position 10 (legacy magic): possibly "备注：无降水观测"
          (when the cell value is NaN)
        row at position 29 (legacy magic): possibly removed
        row at position 22: "备注：水位站" caption
    """

    def __init__(self, *, font_name: str = "宋体", body_font_pt: float = 9) -> None:
        self._font_name = font_name
        self._body_font_pt = body_font_pt

    def render(self, doc: Document, df: pl.DataFrame) -> Table:
        """Add the rendered table to *doc* and return it."""
        from typing import cast

        cols = [_rewrite_header(c) for c in df.columns]
        n_rows, n_cols = df.height, df.width

        table: _Table = cast("_Table", doc.add_table(n_rows + 2, n_cols))
        self._apply_borders(table, n_rows + 2, n_cols)

        # Header row 0
        table.cell(0, 3).text = "降 水"
        table.cell(0, 5).text = "流 量"

        # Header row 1
        for j, name in enumerate(cols):
            table.cell(1, j).text = name

        # Data rows
        for i in range(n_rows):
            for j in range(n_cols):
                table.cell(i + 2, j).text = self._format_cell(df, i, j)

        # NaN remarks (legacy parity: hard-coded row indices)
        if n_rows >= 9 and table.cell(10, 3).text in {"nan", "NaN", ""}:
            table.cell(10, 3).text = "备注：无降水观测"
            table.cell(10, 4).text = ""

        # Remove the last optional row when missing data
        row_number = self._maybe_remove_blank_row(table, df, n_rows)

        # Top-row header merges
        self._merge_header_cells(table)

        # Final pass: precision formatting and styling
        self._format_numeric_cells(table, df, row_number)
        self._style_rows(table)
        self._set_widths(table, n_cols)

        set_repeat_table_header(table.rows[0])
        set_repeat_table_header(table.rows[1])
        return table

    # -----------------------------------------------------------------

    @staticmethod
    def _format_cell(df: pl.DataFrame, i: int, j: int) -> str:
        v = df[i, j]
        if v is None:
            return ""
        if isinstance(v, float):
            return format_decimal(v)
        return str(v)

    @staticmethod
    def _apply_borders(table: Any, n_rows: int, n_cols: int) -> None:
        for i in range(n_rows):
            for j in range(min(7, n_cols)):
                if j == 0:
                    set_cell_border(
                        table.cell(i, j),
                        top=BORDER_THIN,
                        bottom=BORDER_THIN,
                        start=BORDER_NONE,
                        end=BORDER_THIN,
                    )
                elif j == 6:
                    set_cell_border(
                        table.cell(i, j),
                        top=BORDER_THIN,
                        bottom=BORDER_THIN,
                        start=BORDER_THIN,
                        end=BORDER_NONE,
                    )
                else:
                    set_cell_border(
                        table.cell(i, j),
                        top=BORDER_THIN,
                        bottom=BORDER_THIN,
                        start=BORDER_THIN,
                        end=BORDER_THIN,
                    )

    @staticmethod
    def _maybe_remove_blank_row(table: Any, df: pl.DataFrame, n_rows: int) -> int:
        """Legacy parity: if row 29 is NaN, drop it; otherwise keep 33-row table."""
        if n_rows + 2 > 29 and table.cell(29, 3).text in {"nan", "NaN", ""}:
            remove_row(table, table.rows[29])
            return 32
        return 33 if n_rows + 2 >= 33 else n_rows + 2

    @staticmethod
    def _merge_header_cells(table: Any) -> None:
        """Merge row-0 cells [3,4] (降水) and [5,6] (流量), plus stack row-0+1 of first 3 cols."""
        row0 = table.rows[0]
        a, b, c, d = row0.cells[3:7]
        a.merge(b)
        c.merge(d)
        for j in range(3):
            col = table.columns[j]
            e, f = col.cells[:2]
            e.merge(f)

    @staticmethod
    def _format_numeric_cells(table: Any, df: pl.DataFrame, row_number: int) -> None:
        """Apply per-column number-precision formatting (legacy parity)."""
        col_count = df.width
        for i in range(row_number):
            if i < 2:
                continue
            for j in range(min(7, col_count)):
                text = table.cell(i, j).text.strip()
                if text in {"", "nan", "NaN"}:
                    continue
                try:
                    fv = float(text)
                except ValueError:
                    continue
                if j in (3, 5):  # 降水/流量 量值
                    table.cell(i, j).text = format_decimal(fv)
                elif j in (4, 6):  # 距平
                    # Anomaly column: integer rounded
                    table.cell(i, j).text = str(round(fv))

    def _style_rows(self, table: Any) -> None:
        for row_idx, row in enumerate(table.rows):
            row.height_rule = WD_ROW_HEIGHT.EXACTLY
            row.height = Pt(30 if row_idx < 2 else 20)

        for col in table.columns:
            for cell in col.cells:
                cell.text = cell.text.strip()
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                for paragraph in cell.paragraphs:
                    paragraph.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    pf = paragraph.paragraph_format
                    pf.space_before = Pt(0)
                    pf.space_after = Pt(0)
                    pf.line_spacing = 1
                    for run in paragraph.runs:
                        style_run(run, size_pt=self._body_font_pt, font_name=self._font_name)

    @staticmethod
    def _set_widths(table: Any, n_cols: int) -> None:
        for j in range(n_cols):
            table.columns[j].width = Cm(1.2)


def render_main_table(doc: Document, df: pl.DataFrame) -> Table:
    """Module-level convenience wrapper for section composers."""
    return MainDataTableRenderer().render(doc, df)
