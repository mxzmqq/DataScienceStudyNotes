"""Domain DTOs — QueryRequest / AnalysisResult / ForecastResult.

合并自 ``core/models/`` 4 个单文件。设计点：

- ``QueryRequest`` 用 pydantic v2 frozen（跨 UI/Service 边界，需要可哈希、
  可校验、可 JSON 序列化）。
- ``AnalysisResult`` / ``ForecastBatchResult`` 等用 ``@dataclass(frozen,
  slots)``（进程内热路径，pydantic 开销不值得）。
- ``AnalysisResult.__repr__`` 抑制 polars DataFrame 内容打印（旧版打印整张
  表，日志噪音大）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final, Self

from pydantic import BaseModel, ConfigDict, Field

from hydrology.core.constants import EXCLUDED_STATION_CODES
from hydrology.core.enums import DataForm
from hydrology.core.time_range import AnyTimeRange

if TYPE_CHECKING:
    import polars as pl

__all__ = [
    "METHOD_CLIMATOLOGY",
    "METHOD_ENSEMBLE",
    "METHOD_LSTM",
    "METHOD_PRR",
    "AnalysisResult",
    "ForecastBatchResult",
    "ForecastMetrics",
    "ForecastPoint",
    "QueryRequest",
    "StationForecast",
]


# ============================================================
# QueryRequest — UI ↔ Service 边界 DTO
# ============================================================


class QueryRequest(BaseModel):
    """业务层查询请求。

    ``time_range`` 用 sealed union（``AnyTimeRange``）；pydantic v2 通过
    discriminator 自动选择正确的子类。
    """

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    time_range: AnyTimeRange
    data_form: DataForm = DataForm.FOR_REPORT
    include_qh_lake: bool = False
    excluded_stations: frozenset[str] = Field(default=EXCLUDED_STATION_CODES)

    def replace_data_form(self, form: DataForm) -> Self:
        """从一次原始 fetch 派生多种视图。"""
        return self.model_copy(update={"data_form": form})

    @property
    def cache_key(self) -> tuple[object, ...]:
        """所有字段联合的稳定键；``time_range.cache_key`` 已带 kind_tag。"""
        return (
            *self.time_range.cache_key,
            str(self.data_form),
            self.include_qh_lake,
        )


# ============================================================
# AnalysisResult — Service → UI 返回
# ============================================================


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    """一次查询的全部输出。"""

    time_range: AnyTimeRange
    rain_flow_for_report: "pl.DataFrame"
    rain_flow_raw: "pl.DataFrame"
    export_dataframe: "pl.DataFrame | None" = None
    rain_flow_anomaly: "pl.DataFrame | None" = None
    qh_lake: "pl.DataFrame | None" = None
    qh_lake_discharge: "pl.DataFrame | None" = None

    @property
    def analysis_dataframe(self) -> "pl.DataFrame":
        """Analyzer 消费视图 — ``rain_flow_raw`` 的别名。"""
        return self.rain_flow_raw

    def __repr__(self) -> str:
        """抑制 DataFrame 内容打印，只显示形状摘要。"""

        def _shape(df: "pl.DataFrame | None") -> str:
            return f"{df.height}×{df.width}" if df is not None else "-"

        return (
            f"AnalysisResult(time_range={self.time_range.display_label!r}, "
            f"report={_shape(self.rain_flow_for_report)}, "
            f"raw={_shape(self.rain_flow_raw)}, "
            f"excel={_shape(self.export_dataframe)}, "
            f"anomaly={_shape(self.rain_flow_anomaly)}, "
            f"qh_lake={_shape(self.qh_lake)})"
        )


# ============================================================
# ForecastResult 家族
# ============================================================


METHOD_CLIMATOLOGY: Final[str] = "Climatology"
METHOD_PRR: Final[str] = "PRR"
METHOD_LSTM: Final[str] = "LSTM"
METHOD_ENSEMBLE: Final[str] = "Ensemble"


@dataclass(frozen=True, slots=True)
class ForecastPoint:
    """单个 (年, 月, leadtime) 预测点。"""

    year: int
    month: int
    leadtime_months: int
    predicted_q: float
    climatology_q: float
    anomaly_pct: float
    confidence_low: float
    confidence_high: float


@dataclass(frozen=True, slots=True)
class ForecastMetrics:
    """模型评估指标。``is_usable`` = NSE > 0.5。"""

    train_rmse: float
    val_rmse: float
    val_nse: float
    val_kge: float
    n_train_samples: int
    n_val_samples: int

    @property
    def is_usable(self) -> bool:
        return self.val_nse > 0.5


@dataclass(frozen=True, slots=True)
class StationForecast:
    """单站完整预测结果。"""

    stcd: str
    stnm: str
    river: str
    forecast_made_at_year: int
    forecast_made_at_month: int
    method: str
    points: tuple[ForecastPoint, ...]
    metrics: ForecastMetrics | None = None
    sub_method_results: dict[str, "StationForecast"] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ForecastBatchResult:
    """批量预测的结果包。"""

    forecasts: tuple[StationForecast, ...]
    horizon_months: int
    failed_stations: tuple[tuple[str, str], ...]

    @property
    def success_count(self) -> int:
        return len(self.forecasts)

    @property
    def total_count(self) -> int:
        return len(self.forecasts) + len(self.failed_stations)
