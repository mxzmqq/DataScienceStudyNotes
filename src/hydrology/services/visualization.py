"""Matplotlib 图表工厂 — 离线渲染（写文件版本）.

与 ``ui/widgets/charts.py`` 区别:
    - 本文件渲染**到磁盘** (PNG), 给 docx 报告嵌入用
    - widgets/charts.py 渲染**到 QWidget**, 给主界面显示用
    - 两者共享配色 (FluentTokens) 与样式约定

字节级输出 parity 要求保持; ChartFactory 内部 rcParams + figure_size + DPI 等
来自 legacy ``get_picture.py``, 不调改。
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import matplotlib
import matplotlib.pyplot as plt
import numpy as np

from hydrology.core.exceptions import ChartRenderError
from hydrology.core.time_range import (
    AnyTimeRange,
    is_flood_season,
)

if TYPE_CHECKING:
    import polars as pl

__all__ = ["AnomalyBarChartSpec", "ChartFactory", "LakeLineChartSpec"]


# Legacy matplotlib settings — DO NOT CHANGE without re-validating snapshot diffs
_FONT_FAMILY: Final = "simsun"


def _ensure_font_config() -> None:
    matplotlib.rcParams["font.sans-serif"] = [_FONT_FAMILY]
    matplotlib.rcParams["font.serif"] = [_FONT_FAMILY]
    matplotlib.rcParams["axes.unicode_minus"] = False


@dataclass(frozen=True, slots=True)
class LakeLineChartSpec:
    """青海湖水位折线图渲染参数."""

    output_path: Path
    df: "pl.DataFrame"
    year_label_prev: int
    year_label_curr: int
    end_month: int


@dataclass(frozen=True, slots=True)
class AnomalyBarChartSpec:
    """10 站距平柱状图渲染参数."""

    output_path: Path
    df: "pl.DataFrame"
    time_range: AnyTimeRange


class ChartFactory:
    """统一图表渲染入口（离线版本，文件输出）."""

    def __init__(self, *, backend: str | None = "Agg") -> None:
        if backend is not None:
            # 已经设置过 backend 的情况下 use() 抛错；忽略即可
            with contextlib.suppress(Exception):
                matplotlib.use(backend, force=False)

    # ---- 青海湖水位折线图 ---------------------------------------------

    def render_lake_chart(self, spec: LakeLineChartSpec) -> Path:
        try:
            _ensure_font_config()
            df = spec.df
            if df.is_empty():
                raise ChartRenderError("Lake chart 数据为空")

            fig = plt.figure(figsize=(10, 5), dpi=100)
            ax = fig.add_subplot(111)

            # legacy logic: 取 month_start, avz / avg_level 列
            cols = df.columns
            date_col = next((c for c in ("month_start", "idtm") if c in cols), None)
            level_col = next((c for c in ("avg_level", "avz") if c in cols), None)
            if date_col is None or level_col is None:
                raise ChartRenderError(
                    f"Lake chart 缺关键列; 实际列={cols}",
                )

            xs = df[date_col].to_list()
            ys = df[level_col].to_numpy()
            ax.plot(xs, ys, marker="o", color="#1F4E79", linewidth=1.5)
            ax.set_xlabel("月份")
            ax.set_ylabel("水位 (m)")
            ax.set_title(
                f"青海湖月平均水位变化 ({spec.year_label_prev}-{spec.year_label_curr})",
            )
            ax.grid(True, alpha=0.3, linewidth=0.5)
            fig.autofmt_xdate()

            spec.output_path.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(spec.output_path, bbox_inches="tight", dpi=100)
            plt.close(fig)
            return spec.output_path
        except ChartRenderError:
            raise
        except Exception as exc:
            raise ChartRenderError(f"render_lake_chart 失败: {exc!r}") from exc

    # ---- 10 站距平柱状图 -----------------------------------------------

    def render_anomaly_chart(self, spec: AnomalyBarChartSpec) -> Path:
        try:
            _ensure_font_config()
            df = spec.df
            if df.is_empty():
                raise ChartRenderError("Anomaly chart 数据为空")

            flood = is_flood_season(spec.time_range)
            fig = plt.figure(figsize=(11, 6), dpi=100)
            ax = fig.add_subplot(111)

            names = df["站名"].to_list()
            p_col = "降水量距平(%)" if flood else "降水量距平(mm)"
            q_col = "流量距平(%)"
            p_vals = df[p_col].to_numpy() if p_col in df.columns else None
            q_vals = df[q_col].to_numpy() if q_col in df.columns else None

            x = np.arange(len(names))
            width = 0.4
            if p_vals is not None:
                ax.bar(x - width / 2, p_vals, width=width, color="#E45756", label=p_col)
            if q_vals is not None:
                ax.bar(x + width / 2, q_vals, width=width, color="#1F4E79", label=q_col)

            ax.set_xticks(x)
            ax.set_xticklabels(names, rotation=30, ha="right")
            ax.axhline(0, color="grey", linewidth=0.6)
            ax.legend(loc="best", frameon=False)
            ax.set_title(f"10 站降水/流量距平 — {spec.time_range.display_label}")
            ax.grid(axis="y", alpha=0.3, linewidth=0.5)

            spec.output_path.parent.mkdir(parents=True, exist_ok=True)
            fig.savefig(spec.output_path, bbox_inches="tight", dpi=100)
            plt.close(fig)
            return spec.output_path
        except ChartRenderError:
            raise
        except Exception as exc:
            raise ChartRenderError(f"render_anomaly_chart 失败: {exc!r}") from exc
