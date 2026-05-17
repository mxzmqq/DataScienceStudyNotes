"""Domain core — pure business types & rules.

只依赖 Python 标准库 + pydantic。任何对 PySide6 / connectorx / polars 之外
依赖的引入都需要在 PR 审查中讨论。

公开 API：
    - 时段：MonthRange, DekadRange, WeekRange, DateRange, AnyTimeRange
    - 枚举：Dekad, DataForm, HydroQueryMode, QHLakeResultType
    - 模型：QueryRequest, AnalysisResult, ForecastBatchResult, StationForecast, …
    - 协议：HydroRepository, MonthlySeriesProvider, ProgressCallback
    - 异常：HydrologyError 树
    - 可观测：trace_id, MetricsRegistry, trace_block
    - 常量：MAIN_BASINS, EXCLUDED_STATION_CODES, FLOOD_SEASON_MONTHS, …
    - 业务规则：is_flood_season
"""

from __future__ import annotations

from hydrology.core.constants import (
    ANOMALY_TARGET_STATIONS,
    ANOMALY_THRESHOLD_FLOOD,
    ANOMALY_THRESHOLD_NORMAL,
    BASIN_DOMINANCE_RATIO,
    EXCLUDED_STATION_CODES,
    FLOOD_DEVIATION_THRESHOLD,
    FLOOD_SEASON_MONTHS,
    FLOW_ANOMALY_THRESHOLD,
    HUANGSHUI_MAIN_STATIONS,
    INLAND_BASIN_GROUP,
    M3_PER_S,
    MAIN_BASINS,
    QH_LAKE_BASIN,
)
from hydrology.core.enums import (
    DataForm,
    Dekad,
    HydroQueryMode,
    QHLakeResultType,
)
from hydrology.core.exceptions import (
    AnalysisError,
    ChartRenderError,
    ConfigurationError,
    ConnectionError_,
    DatabaseError,
    DataValidationError,
    ErrorSeverity,
    HydrologyError,
    ReportingError,
    SchemaDriftError,
    StoredProcedureError,
)
from hydrology.core.models import (
    AnalysisResult,
    ForecastBatchResult,
    ForecastMetrics,
    ForecastPoint,
    QueryRequest,
    StationForecast,
)
from hydrology.core.observability import (
    MetricsRegistry,
    current_trace_id,
    global_metrics,
    new_trace_id,
    trace_block,
    with_trace,
)
from hydrology.core.protocols import (
    ChartRendererProtocol,
    HydroRepository,
    MonthlySeriesProvider,
    ProgressCallback,
)
from hydrology.core.result import Err, Ok, Result
from hydrology.core.time_range import (
    AnyTimeRange,
    DateRange,
    DekadRange,
    MonthRange,
    TimeRange,
    WeekRange,
    is_flood_season,
)

__all__ = [  # noqa: RUF022 — 按层级分组（constants/enums/…）而非字母序，便于查阅
    # constants
    "ANOMALY_TARGET_STATIONS",
    "ANOMALY_THRESHOLD_FLOOD",
    "ANOMALY_THRESHOLD_NORMAL",
    "BASIN_DOMINANCE_RATIO",
    "EXCLUDED_STATION_CODES",
    "FLOOD_DEVIATION_THRESHOLD",
    "FLOOD_SEASON_MONTHS",
    "FLOW_ANOMALY_THRESHOLD",
    "HUANGSHUI_MAIN_STATIONS",
    "INLAND_BASIN_GROUP",
    "M3_PER_S",
    "MAIN_BASINS",
    "QH_LAKE_BASIN",
    # enums
    "DataForm",
    "Dekad",
    "HydroQueryMode",
    "QHLakeResultType",
    # exceptions
    "AnalysisError",
    "ChartRenderError",
    "ConfigurationError",
    "ConnectionError_",
    "DataValidationError",
    "DatabaseError",
    "ErrorSeverity",
    "HydrologyError",
    "ReportingError",
    "SchemaDriftError",
    "StoredProcedureError",
    # models
    "AnalysisResult",
    "ForecastBatchResult",
    "ForecastMetrics",
    "ForecastPoint",
    "QueryRequest",
    "StationForecast",
    # observability
    "MetricsRegistry",
    "current_trace_id",
    "global_metrics",
    "new_trace_id",
    "trace_block",
    "with_trace",
    # protocols
    "ChartRendererProtocol",
    "HydroRepository",
    "MonthlySeriesProvider",
    "ProgressCallback",
    # result
    "Err",
    "Ok",
    "Result",
    # time
    "AnyTimeRange",
    "DateRange",
    "DekadRange",
    "MonthRange",
    "TimeRange",
    "WeekRange",
    "is_flood_season",
]
