"""降水量与流量分析服务.

Consumes ``AnalysisResult`` (a bundle of polars DataFrames) and produces a
structured ``RainFlowAnalysis`` value object that report templates can render
without duplicating computation.

This replaces the analysis-heavy methods of legacy ``analysis_data.py``:
    - get_basin_analysis (mean precipitation per basin)
    - get_lake_basin_analysis (青海湖流域 single-basin analysis)
    - get_station_extremes (top-N stations by anomaly)
    - text-generation glue across the report templates
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

import polars as pl

from hydrology.core.constants import (
    BASIN_DOMINANCE_RATIO,
    MAIN_BASINS,
    QH_LAKE_BASIN,
)
from hydrology.services.analysis.text_generators import (
    generate_flow_description,
    generate_rain_description,
)

if TYPE_CHECKING:
    from hydrology.core.models import AnalysisResult
    from hydrology.core.time_range import AnyTimeRange

__all__ = ["BasinSummary", "RainFlowAnalysis", "RainFlowAnalyzer"]

# English column names — match the FOR_ANALYSIS projection (the raw SP schema).
# Updated for usp_hydro_data_query (2026-05-13):
#   p_percen2 -> p_anom_pct (legacy name dropped)
#   q_percen  -> q_anom_pct
#   rvnm      -> river (basin column name unchanged)
_BASIN_COL: Final = "basin"
_STATION_COL: Final = "stnm"
_RAIN_DEV_COL: Final = "p_anom_pct"
_FLOW_DEV_COL: Final = "q_anom_pct"


@dataclass(frozen=True, slots=True)
class BasinSummary:
    """单个流域的雨情/水情概览."""

    name: str
    rain_description: str
    flow_description: str
    dominant_trend: str
    station_count: int

    def to_paragraph(self) -> str:
        """组合为 docx 段落文本."""
        parts = [f"{self.name}：降水量{self.rain_description}"]
        if self.flow_description:
            parts.append(f"，径流量{self.flow_description}")
        if self.dominant_trend:
            parts.append(f"，总体{self.dominant_trend}")
        return "".join(parts) + "。"


@dataclass(frozen=True, slots=True)
class RainFlowAnalysis:
    """完整的水情/雨情分析结果, 供 ReportBuilder 直接消费."""

    time_range: AnyTimeRange
    overall_rain_description: str
    overall_flow_description: str
    basins: tuple[BasinSummary, ...]
    qh_lake_summary: BasinSummary | None
    station_count_total: int
    extra: dict[str, object] = field(default_factory=dict)

    def basin(self, name: str) -> BasinSummary | None:
        for b in self.basins:
            if b.name == name:
                return b
        return None


class RainFlowAnalyzer:
    """从 AnalysisResult 中提炼结构化的分析对象."""

    def __init__(self, *, basin_dominance_ratio: float = BASIN_DOMINANCE_RATIO) -> None:
        self._dominance_ratio = basin_dominance_ratio

    def analyze(self, result: AnalysisResult) -> RainFlowAnalysis:
        df = result.analysis_dataframe
        tr = result.time_range

        overall_rain = self._rain_text(df, tr)
        overall_flow = self._flow_text(df)

        basins: list[BasinSummary] = []
        for name in MAIN_BASINS:
            sub = df.filter(pl.col(_BASIN_COL) == name)
            if sub.is_empty():
                continue
            basins.append(self._summarise_basin(name, sub, tr))

        qh_lake = None
        sub = df.filter(pl.col(_BASIN_COL) == QH_LAKE_BASIN)
        if not sub.is_empty():
            qh_lake = self._summarise_basin(QH_LAKE_BASIN, sub, tr)

        return RainFlowAnalysis(
            time_range=tr,
            overall_rain_description=overall_rain,
            overall_flow_description=overall_flow,
            basins=tuple(basins),
            qh_lake_summary=qh_lake,
            station_count_total=df.height,
        )

    # -------- helpers -----------------------------------------------------

    def _rain_text(self, df: pl.DataFrame, tr: AnyTimeRange) -> str:
        if _RAIN_DEV_COL not in df.columns or df.is_empty():
            return ""
        series = df.get_column(_RAIN_DEV_COL).drop_nulls()
        if series.is_empty():
            return ""
        return generate_rain_description(
            series.to_list(),
            tr.start_month,
            tr.end_month,
            tr.start_dekad,
        )

    def _flow_text(self, df: pl.DataFrame) -> str:
        if _FLOW_DEV_COL not in df.columns or df.is_empty():
            return ""
        series = df.get_column(_FLOW_DEV_COL).drop_nulls()
        if series.is_empty():
            return ""
        return generate_flow_description(series.to_list())

    def _summarise_basin(
        self,
        name: str,
        sub: pl.DataFrame,
        tr: AnyTimeRange,
    ) -> BasinSummary:
        rain_text = self._rain_text(sub, tr)
        flow_text = self._flow_text(sub)
        trend = self._dominant_trend(sub)
        return BasinSummary(
            name=name,
            rain_description=rain_text,
            flow_description=flow_text,
            dominant_trend=trend,
            station_count=sub.height,
        )

    def _dominant_trend(self, sub: pl.DataFrame) -> str:
        """大于 60% 站点同方向时给出整体趋势文案."""
        if _RAIN_DEV_COL not in sub.columns or sub.height == 0:
            return ""
        col = sub.get_column(_RAIN_DEV_COL).drop_nulls()
        if col.is_empty():
            return ""
        positive = int((col > 0).sum() or 0)
        negative = int((col < 0).sum() or 0)
        n = col.len()
        if n == 0:
            return ""
        if positive / n >= self._dominance_ratio:
            return "以偏多为主"
        if negative / n >= self._dominance_ratio:
            return "以偏少为主"
        return ""
