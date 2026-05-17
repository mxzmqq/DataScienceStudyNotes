"""A3 月报 (Monthly Report) section composer.

严格对齐《青海水情信息》A3 版月报模板 (横版 A3, 自上而下):

    表1 标题      宋体 14 bold, 居中
    表1           主要水文站降水量/流量实况统计表 (7 列)
    封面标题      青海水情信息            仿宋 36 bold, 居中
    期号          （{year}年第{M}期）     仿宋 14, 居中
    部门 + 日期   青海省水文水资源测报中心 ... {year}年{M}月1日
    红线表        编写 / 校核 / 审定      1×3, 红色下边线
    一、{时段}全省主要河流雨水情实况      仿宋 15 bold
      （一）降水                          仿宋 14 bold
      正文 (概况句 + 分流域)              仿宋 14
      （二）径流                          仿宋 14 bold
      正文 (逐流域)                       仿宋 14
    图1 + 图说    全省主要河流控制站降水量、平均流量距平图
    二、{时段}青海湖水位面积实况          仿宋 15 bold
      正文                                仿宋 14
    图2 + 图说    青海湖下社站月平均水位变化图
    三、湟水流域{...}流量预报             仿宋 15 bold
      正文                                仿宋 14
    表2 标题 + 表2  湟水流域主要水文站流量预报表 (7 列, 表体待填)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from docx.enum.section import WD_ORIENT
from docx.shared import Mm

from hydrology.core.time_range import MonthRange, is_flood_season
from hydrology.services.analysis import build_narrative, qh_lake_basin_lead
from hydrology.services.reporting.docx_helpers import (
    BORDER_NONE,
    BORDER_THIN,
    WD_ALIGN_PARAGRAPH,
    WD_ALIGN_VERTICAL,
    WD_ROW_HEIGHT,
    Cm,
    Inches,
    Pt,
    set_cell_border,
    style_paragraph,
    style_run,
)
from hydrology.services.reporting.paths import resolve_output_folder
from hydrology.services.reporting.sections.base import ReportSection, SectionContext
from hydrology.services.reporting.table_renderer import render_main_table

if TYPE_CHECKING:
    from pathlib import Path

    from docx.document import Document
    from docx.text.paragraph import Paragraph

__all__ = ["A3MonthlySection"]

_FONT_SONG = "宋体"
_FONT_FANGSONG = "仿宋"
_RED = (255, 0, 0)

# 预报正文占位串 (待预报功能或人工填写; 与模板一致)
_FORECAST_PLACEHOLDER = "湟水流域与历年同期相比：各站来水量XXXXXXXXXXXXXXXXXXXXXXXXXXXXX，详见表2。"
# 表2 表头 (两行合一, 含换行)
_FORECAST_HEADERS = (
    "河 名",
    "站 名",
    "平均流量\n（m³/s)",
    "距 平\n(%)",
    "最大流量\n（m³/s)",
    "最小流量\n（m³/s)",
    "备 注",
)


class A3MonthlySection(ReportSection):
    """A3 月报全篇组合器."""

    def compose(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        if not isinstance(tr, MonthRange):
            raise ValueError(
                f"A3MonthlySection requires a full-month range; got {tr.display_label}",
            )

        self._setup_page(doc)
        self._table1(doc, ctx)
        self._cover(doc, ctx)
        self._redline(doc, ctx)
        self._narrative(doc, ctx)
        self._chart1(doc, ctx)
        self._qh_lake(doc, ctx)
        self._forecast(doc, ctx)

    # ------------------------------------------------------------------
    # 页面: A3 横版, 边距 20mm
    # ------------------------------------------------------------------

    @staticmethod
    def _setup_page(doc: Document) -> None:
        section = doc.sections[0]
        section.orientation = WD_ORIENT.LANDSCAPE
        section.page_width = Mm(420)
        section.page_height = Mm(297)
        for attr in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
            setattr(section, attr, Mm(20))

    # ------------------------------------------------------------------
    # 表1: 标题 + 主数据表
    # ------------------------------------------------------------------

    def _table1(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        p = doc.add_paragraph(
            f"表1  青海省主要水文站{tr.year}年{tr.month_label}月降水量、流量实况统计表",
        )
        style_paragraph(p, alignment=WD_ALIGN_PARAGRAPH.CENTER, space_before_pt=9, space_after_pt=0)
        self._run(p, size=14, font=_FONT_SONG, bold=True)
        render_main_table(doc, ctx.result.rain_flow_for_report)

    # ------------------------------------------------------------------
    # 封面: 标题 + 期号 + 部门/日期
    # ------------------------------------------------------------------

    def _cover(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        issue = tr.start_month + 1  # 月报期号 = 月份 + 1

        title = doc.add_paragraph("青海水情信息")
        style_paragraph(title, alignment=WD_ALIGN_PARAGRAPH.CENTER, space_before_pt=50)
        self._run(title, size=36, font=_FONT_FANGSONG, bold=True)

        issue_p = doc.add_paragraph(f"（{tr.year}年第{issue}期）")
        style_paragraph(issue_p, alignment=WD_ALIGN_PARAGRAPH.CENTER)
        self._run(issue_p, size=14, font=_FONT_FANGSONG)

        dept = doc.add_paragraph(
            f"青海省水文水资源测报中心                       {tr.year}年{issue}月1日",
        )
        style_paragraph(dept, alignment=WD_ALIGN_PARAGRAPH.JUSTIFY, space_after_pt=0)
        self._run(dept, size=14, font=_FONT_FANGSONG)

    # ------------------------------------------------------------------
    # 红线表: 编写 / 校核 / 审定
    # ------------------------------------------------------------------

    def _redline(self, doc: Document, ctx: SectionContext) -> None:
        labels = ("编写", "校核", "审定")
        table = doc.add_table(1, 3)
        for j, (label, name) in enumerate(zip(labels, ctx.authors, strict=True)):
            cell = table.cell(0, j)
            cell.text = f"{label}：{name}"
            cell.width = Cm(8) if j < 2 else Cm(0.5)
            for paragraph in cell.paragraphs:
                style_paragraph(
                    paragraph,
                    alignment=WD_ALIGN_PARAGRAPH.LEFT,
                    space_before_pt=0,
                    space_after_pt=0,
                    line_spacing=1,
                )
                self._run(paragraph, size=14, font=_FONT_FANGSONG)
            set_cell_border(
                cell,
                top={"val": "none"},
                start={"val": "none"},
                end={"val": "none"},
                bottom={"sz": 23, "val": "single", "color": "#FF0000"},
            )

    # ------------------------------------------------------------------
    # 一、雨水情实况 (一/二级标题 + 正文, 取自 build_narrative)
    # ------------------------------------------------------------------

    def _narrative(self, doc: Document, ctx: SectionContext) -> None:
        text = build_narrative(
            ctx.result.rain_flow_raw,
            flood_season=is_flood_season(ctx.result.time_range),
            tr=ctx.result.time_range,
        )
        for line in text.splitlines():
            stripped = line.strip()
            if not stripped:
                continue
            if stripped.startswith(("一、", "二、", "三、")):
                self._heading1(doc, stripped)
            elif stripped.startswith(("（一）", "（二）", "（三）")):
                self._heading2(doc, stripped)
            elif stripped.startswith("详见"):
                continue  # "详见表1、图1。" 已并入末段
            else:
                self._body(doc, line.rstrip())

    # ------------------------------------------------------------------
    # 图1: 全省主要河流控制站降水量、平均流量距平图
    # ------------------------------------------------------------------

    def _chart1(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        anomaly = ctx.result.rain_flow_anomaly
        path = (
            resolve_output_folder(ctx.output_root, tr)
            / f"{tr.year}年{tr.month_label}月距平柱状图.png"
        )
        rendered = False
        if anomaly is not None and not anomaly.is_empty():
            try:
                from hydrology.services.visualization import (
                    AnomalyBarChartSpec,
                    ChartFactory,
                )

                ChartFactory().render_anomaly_chart(
                    AnomalyBarChartSpec(output_path=path, df=anomaly, time_range=tr),
                )
                rendered = True
            except Exception as exc:  # 图表失败不应中断报告
                from loguru import logger

                logger.warning("图1 距平柱状图渲染失败: {e}", e=exc)

        if rendered and path.is_file():
            doc.add_picture(str(path), width=Inches(9.0))
            last = doc.paragraphs[-1]
            last.alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption = doc.add_paragraph(
            f"图1  全省主要河流控制站{tr.month_label}月降水量、平均流量距平图",
        )
        style_paragraph(caption, alignment=WD_ALIGN_PARAGRAPH.CENTER, space_after_pt=9)
        self._run(caption, size=14, font=_FONT_SONG)

    # ------------------------------------------------------------------
    # 二、青海湖水位面积实况
    # ------------------------------------------------------------------

    def _qh_lake(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        self._heading1(doc, f"二、{tr.month_label}月青海湖水位面积实况")

        paragraph = self._qh_lake_paragraph(ctx)
        if paragraph:
            self._body(doc, f"    {paragraph}")

        # 图2: 青海湖下社站月平均水位变化图
        path = resolve_output_folder(ctx.output_root, tr) / f"{tr.year}年青海湖水位折线图.png"
        rendered = self._render_lake_chart(ctx, path)
        if rendered and path.is_file():
            doc.add_picture(str(path), width=Inches(9.0))
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
        caption = doc.add_paragraph(
            f"图2  {tr.year - 1}～{tr.year}年青海湖下社站月平均水位变化图",
        )
        style_paragraph(caption, alignment=WD_ALIGN_PARAGRAPH.CENTER, space_after_pt=9)
        self._run(caption, size=14, font=_FONT_SONG)

    def _qh_lake_paragraph(self, ctx: SectionContext) -> str:
        """二、节正文 = 青海湖流域降水/径流引导句 + 下社站水位面积句。"""
        lead = qh_lake_basin_lead(
            ctx.result.rain_flow_raw,
            flood_season=is_flood_season(ctx.result.time_range),
        )
        level = self._lake_level_sentence(ctx)
        return "；".join(p for p in (lead, level) if p)

    @staticmethod
    def _lake_level_sentence(ctx: SectionContext) -> str:
        """下社站本月平均水位 / 面积 / 较上月涨跌句 (取自 qh_lake result_type=1)。"""
        lake = ctx.result.qh_lake
        if lake is None or lake.is_empty() or "avg_water_level" not in lake.columns:
            return ""
        import polars as pl

        tr = ctx.result.time_range
        df = lake.sort("month_start").with_row_index("_i")
        match = df.filter(
            (pl.col("month_start").dt.year() == tr.year)
            & (pl.col("month_start").dt.month() == tr.start_month),
        )
        if match.is_empty():
            return ""
        idx = int(match.row(0, named=True)["_i"])
        cur = df.row(idx, named=True)
        prev = df.row(idx - 1, named=True) if idx >= 1 else None

        level = cur.get("avg_water_level")
        if level is None:
            return ""
        area = cur.get("lake_area")
        sentence = f"下社站{tr.month_label}月平均水位为{float(level):.2f}m"
        prev_level = prev.get("avg_water_level") if prev else None
        if prev_level is not None:
            delta = float(level) - float(prev_level)
            verb = "上涨" if delta >= 0 else "下降"
            sentence += f"，较上月水位{verb}{abs(delta):.2f}m"
        if area is not None:
            sentence += f"，湖区水面面积为{float(area):.2f}km²"
        sentence += "。"
        prev_area = prev.get("lake_area") if prev else None
        if area is not None and prev_area is not None:
            d_area = float(area) - float(prev_area)
            verb = "增加" if d_area >= 0 else "减少"
            sentence += f"湖区水面面积较上月{verb}{abs(d_area):.2f}km²。"
        return sentence

    @staticmethod
    def _render_lake_chart(ctx: SectionContext, path: Path) -> bool:
        lake = ctx.result.qh_lake
        if lake is None or lake.is_empty() or "avg_water_level" not in lake.columns:
            return False
        try:
            from datetime import date

            import polars as pl

            from hydrology.services.visualization import (
                ChartFactory,
                LakeLineChartSpec,
            )

            tr = ctx.result.time_range
            # 折线图截止到报告月 (qh_lake 含报告月之后的数据时不应画出)。
            cutoff = date(tr.year, tr.start_month, 1)
            windowed = lake.filter(pl.col("month_start") <= cutoff).sort("month_start")
            if windowed.is_empty():
                return False
            df = windowed.select(
                pl.col("month_start").alias("idtm"),
                pl.col("avg_water_level").cast(pl.Float64).alias("avz"),
                pl.col("month_start").dt.month().alias("month"),
            )
            ChartFactory().render_lake_chart(
                LakeLineChartSpec(
                    output_path=path,
                    df=df,
                    year_label_prev=tr.year - 1,
                    year_label_curr=tr.year,
                    end_month=tr.start_month,
                ),
            )
        except Exception as exc:  # 图表失败不应中断报告
            from loguru import logger

            logger.warning("图2 青海湖水位图渲染失败: {e}", e=exc)
            return False
        return True

    # ------------------------------------------------------------------
    # 三、流量预报 + 表2
    # ------------------------------------------------------------------

    def _forecast(self, doc: Document, ctx: SectionContext) -> None:
        tr = ctx.result.time_range
        next_month = tr.start_month + 1
        self._heading1(doc, f"三、湟水流域{tr.year}年{next_month}月流量预报")

        body = doc.add_paragraph(_FORECAST_PLACEHOLDER)
        style_paragraph(
            body,
            alignment=WD_ALIGN_PARAGRAPH.JUSTIFY,
            space_before_pt=0,
            space_after_pt=9,
            line_spacing_pt=26,
            first_line_indent_pt=2,
        )
        self._run(body, size=14, font=_FONT_FANGSONG)

        title = doc.add_paragraph(
            f"表2   青海省湟水流域主要水文站{next_month}月流量预报表",
        )
        style_paragraph(
            title, alignment=WD_ALIGN_PARAGRAPH.CENTER, space_before_pt=12, space_after_pt=0
        )
        self._run(title, size=14, font=_FONT_SONG, bold=True)
        self._forecast_table(doc)

    def _forecast_table(self, doc: Document) -> None:
        """表2: 1 行表头 + 4 行空白待填。"""
        rows = 5
        table = doc.add_table(rows, 7)
        for j, header in enumerate(_FORECAST_HEADERS):
            table.cell(0, j).text = header
        for i in range(rows):
            for j in range(7):
                cell = table.cell(i, j)
                if j == 0:
                    border = {
                        "top": BORDER_THIN,
                        "bottom": BORDER_THIN,
                        "start": BORDER_NONE,
                        "end": BORDER_THIN,
                    }
                elif j == 6:
                    border = {
                        "top": BORDER_THIN,
                        "bottom": BORDER_THIN,
                        "start": BORDER_THIN,
                        "end": BORDER_NONE,
                    }
                else:
                    border = {
                        "top": BORDER_THIN,
                        "bottom": BORDER_THIN,
                        "start": BORDER_THIN,
                        "end": BORDER_THIN,
                    }
                set_cell_border(cell, **border)
                cell.width = Cm(3.0)
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                for paragraph in cell.paragraphs:
                    style_paragraph(
                        paragraph,
                        alignment=WD_ALIGN_PARAGRAPH.CENTER,
                        space_before_pt=0,
                        space_after_pt=0,
                        line_spacing=1,
                    )
                    self._run(paragraph, size=9, font=_FONT_SONG)
        for i, row in enumerate(table.rows):
            row.height_rule = WD_ROW_HEIGHT.EXACTLY
            row.height = Pt(45 if i == 0 else 20)

    # ------------------------------------------------------------------
    # 段落样式 helpers
    # ------------------------------------------------------------------

    def _heading1(self, doc: Document, text: str) -> Paragraph:
        p = doc.add_paragraph(text)
        style_paragraph(
            p,
            space_before_pt=15,
            space_after_pt=9,
            left_indent_pt=20,
            line_spacing=1,
        )
        self._run(p, size=15, font=_FONT_FANGSONG, bold=True)
        return p

    def _heading2(self, doc: Document, text: str) -> Paragraph:
        p = doc.add_paragraph(text)
        style_paragraph(p, space_before_pt=0, space_after_pt=0, left_indent_pt=20)
        self._run(p, size=14, font=_FONT_FANGSONG, bold=True)
        return p

    def _body(self, doc: Document, text: str) -> Paragraph:
        p = doc.add_paragraph(text)
        style_paragraph(
            p,
            alignment=WD_ALIGN_PARAGRAPH.JUSTIFY,
            space_before_pt=0,
            space_after_pt=0,
            line_spacing_pt=26,
            first_line_indent_pt=2,
        )
        self._run(p, size=14, font=_FONT_FANGSONG)
        return p

    @staticmethod
    def _run(
        paragraph: Paragraph,
        *,
        size: float,
        font: str,
        bold: bool = False,
        color: tuple[int, int, int] | None = None,
    ) -> None:
        """给段落所有 run 套字体 (段落由 add_paragraph(text) 生成, 通常 1 个 run)。"""
        for run in paragraph.runs:
            style_run(run, size_pt=size, font_name=font, bold=bold, color=color)
