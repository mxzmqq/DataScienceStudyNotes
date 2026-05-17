"""A4 旬报 (Dekad Report) section composer.

Composes the A4 旬报 docx layout from a :class:`RainFlowAnalysis` and a
:class:`AnalysisResult`. Mirrors the structure of legacy
``generate_report.save_period_report_A4_version``::

    标题 (red, 仿宋 36pt):     青 海 省 水 情 旬 报
    期号副标题:                {year}年第{N}期
    分隔表行:                  机构 / 日期 (red bottom border)
    一级标题:                  一、{month}月{period_name}全省主要河流雨水情实况
        二级标题:              （一）降水
        段落:                  分析总体段落 + 详细段落
        二级标题:              （二）径流
        段落:                  分析径流总体段落 + 4 流域明细段落
    插图:                      10 站距平柱状图 (PNG, 6.5 inch wide)
    图说:                      图1  全省主要河流控制站{...}降水量、平均流量距平图
    表标题:                    表1  青海省主要水文站{...}降水量、流量实况统计表
    表:                        MainDataTableRenderer 输出
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from hydrology.services.reporting.docx_helpers import (
    WD_ALIGN_PARAGRAPH,
    Cm,
    Inches,
    set_cell_border,
    style_paragraph,
    style_run,
)
from hydrology.services.reporting.sections.base import ReportSection, SectionContext
from hydrology.services.reporting.table_renderer import render_main_table

if TYPE_CHECKING:
    from docx.document import Document
    from docx.text.paragraph import Paragraph

__all__ = ["A4DekadSection"]


_FONT_SONG: str = "宋体"
_FONT_FANGSONG: str = "仿宋"


class A4DekadSection(ReportSection):
    """A4 旬报 全篇组合器."""

    def compose(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        if tr.start_dekad is None:
            raise ValueError(
                f"A4DekadSection requires a dekad; got {tr.display_label}",
            )

        self._title_block(doc, ctx)
        self._header_separator_table(doc, ctx)
        self._section_one_heading(doc, ctx)
        self._rain_subsection(doc, ctx)
        self._flow_subsection(doc, ctx)
        self._chart_block(doc, ctx)
        self._table_block(doc, ctx)

    # ---- title block ------------------------------------------------------

    def _title_block(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        p1 = doc.add_paragraph("青 海 省 水 情 旬 报")
        style_paragraph(
            p1,
            alignment=WD_ALIGN_PARAGRAPH.CENTER,
            space_before_pt=50,
        )
        for run in p1.runs:
            style_run(run, size_pt=36, font_name=_FONT_FANGSONG, bold=True, color=(255, 0, 0))

        serial = tr.report_serial
        p2 = doc.add_paragraph(f"{tr.year}年第{serial}期")
        style_paragraph(
            p2,
            alignment=WD_ALIGN_PARAGRAPH.CENTER,
            space_after_pt=8,
        )
        for run in p2.runs:
            style_run(run, size_pt=14, font_name=_FONT_FANGSONG)

    # ---- agency / date red-line separator --------------------------------

    def _header_separator_table(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        dekad_int = int(tr.start_dekad) if tr.start_dekad is not None else 1
        # Legacy: 下旬→次月1日; 中旬→当月21日; 上旬→当月11日.
        if dekad_int == 3:
            date_month = tr.start_month + 1
            date_day = 1
        elif dekad_int == 2:
            date_month = tr.start_month
            date_day = 21
        else:
            date_month = tr.start_month
            date_day = 11

        table_line = doc.add_table(1, 2)
        table_line.cell(0, 0).text = "青海省水文水资源测报中心"
        table_line.cell(0, 1).text = f"{tr.year}年{date_month}月{date_day}日"

        for i in range(2):
            col = table_line.columns[i]
            for cell in col.cells:
                cell.width = Cm(8)
                for paragraph in cell.paragraphs:
                    style_paragraph(
                        paragraph,
                        alignment=(WD_ALIGN_PARAGRAPH.LEFT if i == 0 else WD_ALIGN_PARAGRAPH.RIGHT),
                        space_before_pt=0,
                        space_after_pt=0,
                        line_spacing=1,
                    )
                    for run in paragraph.runs:
                        style_run(run, size_pt=14, font_name=_FONT_FANGSONG)
            set_cell_border(
                table_line.cell(0, i),
                top={"sz": 6, "val": "none"},
                bottom={"sz": 23, "val": "single", "color": "#FF0000"},
                start={"sz": 6, "val": "none"},
                end={"sz": 6, "val": "none"},
            )

    # ---- section 1 heading -----------------------------------------------

    def _section_one_heading(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        p = doc.add_paragraph(
            f"一、{tr.start_month}月{tr.dekad_label}全省主要河流雨水情实况",
        )
        style_paragraph(
            p,
            space_before_pt=15,
            space_after_pt=9,
            left_indent_pt=20,
            line_spacing=1,
        )
        for run in p.runs:
            style_run(run, size_pt=15, font_name=_FONT_FANGSONG, bold=True)

    # ---- rain subsection -------------------------------------------------

    def _rain_subsection(self, doc: Document, ctx: SectionContext) -> None:
        self._add_subsection_heading(doc, "（一）降水")
        # Overall rain paragraph
        overall = ctx.analysis.overall_rain_description
        if overall:
            self._add_body_paragraph(doc, f"    {ctx.result.time_range.display_label}{overall}。")
        # Per-basin rain detail
        for basin in ctx.analysis.basins:
            if basin.rain_description:
                self._add_body_paragraph(doc, f"    {basin.to_paragraph()}")

    # ---- flow subsection -------------------------------------------------

    def _flow_subsection(self, doc: Document, ctx: SectionContext) -> None:
        self._add_subsection_heading(doc, "（二）径流")
        overall = ctx.analysis.overall_flow_description
        if overall:
            self._add_body_paragraph(
                doc,
                f"    {ctx.result.time_range.display_label}全省各水文站来水量整体{overall}。",
            )
        # Per-basin flow detail; the last basin gets "详见图1、表1。" appended.
        basins_with_flow = [b for b in ctx.analysis.basins if b.flow_description]
        last_idx = len(basins_with_flow) - 1
        for i, basin in enumerate(basins_with_flow):
            text = f"{basin.name}：径流量{basin.flow_description}"
            if i == last_idx:
                text += "。详见图1、表1。"
            else:
                text += "；"
            self._add_body_paragraph(doc, f"    {text}")

    # ---- chart + caption -------------------------------------------------

    def _chart_block(self, doc: Document, ctx: SectionContext) -> None:
        """Insert the 10-station anomaly bar chart.

        The chart PNG must have been pre-rendered by ``ChartFactory`` and
        placed in the report folder by the orchestrator (NativeReportBuilder).
        If the file is missing, render a placeholder paragraph and continue —
        the test/binary diff layer will flag this.
        """
        from hydrology.services.reporting.paths import resolve_output_folder

        tr = ctx.result.time_range
        folder = resolve_output_folder(ctx.output_root, tr)
        chart_path = folder / (
            f"{tr.year}年{tr.month_label}月{tr.dekad_label or ''}降水流量距平柱状图.png"
        )
        if chart_path.is_file():
            doc.add_picture(str(chart_path), width=Inches(6.5))
        else:
            ph = doc.add_paragraph(f"[chart missing: {chart_path.name}]")
            style_paragraph(ph, alignment=WD_ALIGN_PARAGRAPH.CENTER)

        caption = doc.add_paragraph(
            f"图1  全省主要河流控制站{tr.month_label}月{tr.dekad_label}降水量、平均流量距平图",
        )
        style_paragraph(
            caption,
            alignment=WD_ALIGN_PARAGRAPH.CENTER,
            space_before_pt=0,
            space_after_pt=9,
        )
        for run in caption.runs:
            style_run(run, size_pt=14, font_name=_FONT_SONG, bold=True)

    # ---- main table ------------------------------------------------------

    def _table_block(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        title = doc.add_paragraph(
            f"表1  青海省主要水文站{tr.year}年{tr.month_label}月{tr.dekad_label}降水量、流量实况统计表",
        )
        style_paragraph(
            title,
            alignment=WD_ALIGN_PARAGRAPH.CENTER,
            space_before_pt=12,
            space_after_pt=0,
        )
        for run in title.runs:
            style_run(run, size_pt=14, font_name=_FONT_SONG, bold=True)
        render_main_table(doc, ctx.result.rain_flow_for_report)

    # ---- helpers ---------------------------------------------------------

    def _add_subsection_heading(self, doc: Document, text: str) -> Paragraph:
        p = doc.add_paragraph(text)
        style_paragraph(
            p,
            space_before_pt=0,
            space_after_pt=0,
            left_indent_pt=20,
        )
        for run in p.runs:
            style_run(run, size_pt=14, font_name=_FONT_FANGSONG, bold=True)
        return p

    def _add_body_paragraph(self, doc: Document, text: str) -> Paragraph:
        p = doc.add_paragraph(text)
        style_paragraph(
            p,
            alignment=WD_ALIGN_PARAGRAPH.JUSTIFY,
            space_before_pt=0,
            space_after_pt=0,
            line_spacing_pt=26,
            first_line_indent_pt=2,
        )
        for run in p.runs:
            style_run(run, size_pt=14, font_name=_FONT_FANGSONG)
        return p
