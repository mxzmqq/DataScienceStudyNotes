"""Fluent v2 视觉 token —— 集中管理品牌色、距平语义色与图表样式。

改造背景
========
此前 ``charts.py`` / ``controllers.py`` / ``table_model.py`` 各自硬编码
十六进制色值（``#0078D4`` / ``#C42B1C`` / ``#FDE7DE`` …），同一语义色散落
多处、漂移风险高。本模块把它们收敛为**单一来源**，UI 各处统一引用。

token 命名约定
==============
    BRAND_*            品牌色（Windows 11 Fluent 默认蓝）
    ANOMALY_*          距平语义色：偏多=暖、偏少=冷
    ANOMALY_BG_*       表格单元格距平背景（浅色，低饱和）
    CHART_*            matplotlib 图表样式
"""

from __future__ import annotations

from typing import Final

__all__ = [
    "ANOMALY_BG_NEGATIVE",
    "ANOMALY_BG_POSITIVE",
    "ANOMALY_NEGATIVE",
    "ANOMALY_POSITIVE",
    "BRAND_PRIMARY",
    "CHART_FONT_FAMILY",
    "CHART_GRID_ALPHA",
    "apply_chart_font",
]


# ---- 品牌主色（Windows 11 Fluent 默认蓝）---------------------------------
BRAND_PRIMARY: Final[str] = "#0078D4"


# ---- 距平语义色 ----------------------------------------------------------
# 偏多 → 暖红；偏少 → 冷蓝。柱状图描边色用这两个。
ANOMALY_POSITIVE: Final[str] = "#C42B1C"
ANOMALY_NEGATIVE: Final[str] = BRAND_PRIMARY


# ---- 表格距平背景（浅色，低饱和，避免压过文字）---------------------------
ANOMALY_BG_POSITIVE: Final[str] = "#FDE7DE"
ANOMALY_BG_NEGATIVE: Final[str] = "#DCE9F7"


# ---- 图表样式 ------------------------------------------------------------
# 中文字体回退链 —— 第一个可用即采用。
CHART_FONT_FAMILY: Final[tuple[str, ...]] = ("SimSun", "Microsoft YaHei", "sans-serif")
CHART_GRID_ALPHA: Final[float] = 0.3


def apply_chart_font() -> None:
    """统一设置 matplotlib 的中文字体与负号显示。

    嵌入式图表 widget 在每次渲染前调一次即可（rcParams 是进程级全局状态）。
    """
    import matplotlib

    matplotlib.rcParams["font.sans-serif"] = list(CHART_FONT_FAMILY)
    matplotlib.rcParams["axes.unicode_minus"] = False
