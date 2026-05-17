"""嵌入式 matplotlib 图表 widget — 用 qfluentwidgets CardWidget 包装。

    AnomalyBarChart  — 10 站降水/流量距平柱状图
    LakeLineChart    — 青海湖水位变化折线图

无数据时显示提示文本；有数据时显示 FigureCanvas。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg as FigureCanvas
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSizePolicy, QStackedWidget, QVBoxLayout, QWidget
from qfluentwidgets import CaptionLabel, CardWidget, FluentIcon, IconWidget, SubtitleLabel

from hydrology.ui import theme

if TYPE_CHECKING:
    from hydrology.core.models import AnalysisResult


__all__ = ["AnomalyBarChart", "LakeLineChart"]


class _EmptyHint(QWidget):
    """占位符：图标 + 标题 + 副标题。"""

    def __init__(self, title: str, hint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(8)
        icon = IconWidget(FluentIcon.SEARCH, self)
        icon.setFixedSize(48, 48)
        lay.addWidget(icon, alignment=Qt.AlignmentFlag.AlignCenter)
        self._title = SubtitleLabel(title, self)
        self._title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._hint = CaptionLabel(hint, self)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._title, alignment=Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._hint, alignment=Qt.AlignmentFlag.AlignCenter)


class _ChartContainer(CardWidget):
    """通用图表容器（CardWidget 内嵌 stacked）。"""

    def __init__(self, empty_title: str, empty_hint: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)

        self._stack = QStackedWidget(self)
        self._empty = _EmptyHint(empty_title, empty_hint, self)
        self._canvas: FigureCanvas | None = None
        self._stack.addWidget(self._empty)
        lay.addWidget(self._stack)

    def show_empty(self) -> None:
        self._stack.setCurrentWidget(self._empty)

    def show_canvas(self, canvas: FigureCanvas) -> None:
        if self._canvas is not None:
            self._stack.removeWidget(self._canvas)
            self._canvas.deleteLater()
        self._canvas = canvas
        self._stack.addWidget(canvas)
        self._stack.setCurrentWidget(canvas)


# ============================================================
# AnomalyBarChart
# ============================================================


class AnomalyBarChart(_ChartContainer):
    """10 站降水/流量距平柱状图。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("暂无距平数据", "执行一次查询后将自动绘制", parent)

    def update_from_result(self, result: "AnalysisResult") -> None:
        df = result.rain_flow_anomaly
        if df is None or df.is_empty():
            self.show_empty()
            return

        theme.apply_chart_font()
        names = df["站名"].to_list() if "站名" in df.columns else []
        if not names:
            self.show_empty()
            return

        p_col = next((c for c in ("降水量距平(%)", "降水量距平(mm)") if c in df.columns), None)
        q_col = next((c for c in ("流量距平(%)",) if c in df.columns), None)
        p_vals = df[p_col].to_numpy() if p_col else None
        q_vals = df[q_col].to_numpy() if q_col else None

        fig = Figure(figsize=(9, 4.5), dpi=100, layout="tight")
        fig.patch.set_alpha(0)  # 透明，融入 CardWidget
        ax = fig.add_subplot(111)
        ax.patch.set_alpha(0)

        x = np.arange(len(names))
        width = 0.4

        if p_vals is not None:
            ax.bar(
                x - width / 2,
                p_vals,
                width=width,
                color=theme.ANOMALY_POSITIVE,
                label=p_col or "降水距平",
                edgecolor="none",
            )
        if q_vals is not None:
            ax.bar(
                x + width / 2,
                q_vals,
                width=width,
                color=theme.BRAND_PRIMARY,
                label=q_col or "流量距平",
                edgecolor="none",
            )

        ax.set_xticks(x)
        ax.set_xticklabels(names, rotation=30, ha="right")
        ax.axhline(0, color="grey", linewidth=0.6)
        ax.set_ylabel("距平 (%)")
        ax.set_title(f"10 站降水/流量距平 — {result.time_range.display_label}")
        ax.grid(axis="y", alpha=0.3, linewidth=0.5)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.legend(loc="best", frameon=False)

        canvas = FigureCanvas(fig)
        canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.show_canvas(canvas)


# ============================================================
# LakeLineChart
# ============================================================


class LakeLineChart(_ChartContainer):
    """青海湖月平均水位折线图。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("无青海湖数据", '勾选"包含青海湖数据"后查询', parent)

    def update_from_result(self, result: "AnalysisResult") -> None:
        df = getattr(result, "qh_lake", None)
        if df is None or df.is_empty():
            self.show_empty()
            return

        theme.apply_chart_font()
        cols = df.columns
        # 真实列名 (来自 usp_qinghai_lake_stats result_type=1)
        date_col = "month_start" if "month_start" in cols else None
        level_col = "avg_water_level" if "avg_water_level" in cols else None
        area_col = "lake_area" if "lake_area" in cols else None
        if date_col is None or level_col is None:
            self.show_empty()
            return

        sdf = df.sort(date_col)
        xs = sdf[date_col].to_list()
        ys = sdf[level_col].to_numpy()

        fig = Figure(figsize=(9, 4.5), dpi=100, layout="tight")
        fig.patch.set_alpha(0)
        ax = fig.add_subplot(111)
        ax.patch.set_alpha(0)
        ax.plot(
            xs,
            ys,
            color=theme.BRAND_PRIMARY,
            marker="o",
            markersize=4,
            linewidth=1.5,
            label="月平均水位 (m)",
        )

        # 副轴显示面积（如有）
        if area_col is not None:
            areas = sdf[area_col].to_numpy()
            ax2 = ax.twinx()
            ax2.plot(
                xs,
                areas,
                color=theme.ANOMALY_POSITIVE,
                marker="^",
                markersize=3,
                linewidth=1.2,
                linestyle="--",
                alpha=0.7,
                label="湖区面积 (km²)",
            )
            ax2.set_ylabel("面积 (km²)", color=theme.ANOMALY_POSITIVE)
            ax2.tick_params(axis="y", labelcolor=theme.ANOMALY_POSITIVE)
            ax2.spines["top"].set_visible(False)
            # 合并图例
            lines1, labels1 = ax.get_legend_handles_labels()
            lines2, labels2 = ax2.get_legend_handles_labels()
            ax.legend(lines1 + lines2, labels1 + labels2, loc="best", frameon=False)
        else:
            ax.legend(loc="best", frameon=False)

        ax.set_xlabel("月份")
        ax.set_ylabel("水位 (m)", color=theme.BRAND_PRIMARY)
        ax.tick_params(axis="y", labelcolor=theme.BRAND_PRIMARY)
        ax.set_title(f"青海湖下社站水位变化 — {result.time_range.display_label}")
        ax.grid(True, alpha=0.3, linewidth=0.5)
        ax.spines["top"].set_visible(False)
        fig.autofmt_xdate()

        canvas = FigureCanvas(fig)
        canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.show_canvas(canvas)
