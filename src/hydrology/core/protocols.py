"""Protocols — 依赖倒置抽象。

``services`` 通过这些 Protocol 依赖 ``infra``；运行时由 ``app.py`` 注入具体
实现。SP 合并后只剩两个仓储接口：

    HydroRepository         — usp_hydro_data_query + usp_qinghai_lake_stats
    MonthlySeriesProvider   — 月统计表裸 SELECT，供 ForecastService 使用
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol, runtime_checkable

if TYPE_CHECKING:
    from datetime import date
    from pathlib import Path

    import polars as pl

    from hydrology.core.enums import HydroQueryMode

# 进度回调：0..100 inclusive；None 表示不报告
type ProgressCallback = Callable[[int], None]


__all__ = [
    "ChartRendererProtocol",
    "HydroRepository",
    "MonthlySeriesProvider",
    "ProgressCallback",
]


@runtime_checkable
class HydroRepository(Protocol):
    """统一水文仓储（基于 2 个合并后的 SP）。"""

    def fetch_hydro_data(
        self,
        mode: HydroQueryMode,
        *,
        year: int | None = None,
        start_month: int | None = None,
        end_month: int | None = None,
        start_dekad: int | None = None,
        end_dekad: int | None = None,
        start_date: "date | None" = None,
        end_date: "date | None" = None,
        progress: ProgressCallback | None = None,
    ) -> "pl.DataFrame":
        """调 ``usp_hydro_data_query``。

        各 mode 所需参数：
            MONTH       : year, start_month, end_month
            DEKAD       : year, start_month, end_month, start_dekad, end_dekad
            WEEK        : start_date
            DATE_RANGE  : start_date, end_date

        SP 自己也校验参数；客户端预校验只是为了更好的错误消息。
        """
        ...

    def fetch_qh_lake_stats(
        self,
        query_month_start: "date",
        result_type: int,
    ) -> "pl.DataFrame":
        """调 ``usp_qinghai_lake_stats``。``result_type`` 取值见 ``QHLakeResultType``。"""
        ...


@runtime_checkable
class MonthlySeriesProvider(Protocol):
    """月时间序列提供者 — 给 ForecastService 用。

    返回 schema = ``{year: i32, month: i32, q_m3s: f64, p_mm: f64}``，
    按 ``(year, month)`` 升序，缺测用 None。
    """

    def fetch_monthly_series(
        self,
        station: str,
        start_year: int,
        end_year: int,
    ) -> "pl.DataFrame": ...


@runtime_checkable
class ChartRendererProtocol(Protocol):
    """图表渲染抽象。"""

    def render(self, df: "pl.DataFrame", save_to: "Path") -> "Path": ...
