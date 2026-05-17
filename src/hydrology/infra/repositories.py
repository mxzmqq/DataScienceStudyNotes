"""仓储实现 — 取代旧 ``infra/db/repositories/{base,hydro_repo}.py``。

拆分思路（解决之前列出的问题 #6 + #4）：

  HydroRepository      — 只调 SP（usp_hydro_data_query + usp_qinghai_lake_stats）
  MonthlyPanelRepository — 给 ForecastService 用的月统计表裸 SELECT + TTL 缓存

两者实现各自的 Protocol（``core.protocols.HydroRepository`` /
``core.protocols.MonthlySeriesProvider``），不在同一个 god class 里。
"""

from __future__ import annotations

import threading
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
from cachetools import TTLCache
from loguru import logger

from hydrology.core.enums import HydroQueryMode
from hydrology.core.exceptions import DataValidationError
from hydrology.core.observability import current_trace_id
from hydrology.infra.db import (
    ConnectionRegistry,
    DatabaseName,
    StoredProcedure,
    assert_schema,
    build_dynamic_query,
    exec_proc,
    run_sql,
)

if TYPE_CHECKING:
    from hydrology.core.protocols import ProgressCallback


__all__ = ["HydroRepository", "MonthlyPanelRepository"]


# ============================================================
# Expected schemas — 用于 SP 输出 schema 漂移检测
# ============================================================


_HYDRO_QUERY_EXPECTED_COLS: tuple[str, ...] = (
    "stcd",
    "stnm",
    "river",
    "basin",
    "address",
    "p",
    "avp",
    "p_anom",
    "p_anom_pct",
    "p_rank",
    "q",
    "avq",
    "q_anom_pct",
    "q_rank",
    "stat_mode",
    "start_month",
    "end_month",
    "start_dekad",
    "end_dekad",
    "start_date",
    "end_date",
)

_MONTHLY_FLOW_SCHEMA: dict[str, type[pl.DataType]] = {
    "stnm": pl.Utf8,
    "year": pl.Int32,
    "month": pl.Int32,
    "q_m3s": pl.Float64,
}
_MONTHLY_RAIN_SCHEMA: dict[str, type[pl.DataType]] = {
    "stnm": pl.Utf8,
    "year": pl.Int32,
    "month": pl.Int32,
    "p_mm": pl.Float64,
}


# ============================================================
# HydroRepository — SP 调用层
# ============================================================


class HydroRepository:
    """``HydroRepository`` Protocol 的生产实现。

    只调 2 个合并后的 SP；不掺裸 SELECT。月度面板查询由 ``MonthlyPanelRepository``
    单独处理（依赖倒置：``ForecastService`` 注入它）。
    """

    __slots__ = ("_db_name", "_registry")

    def __init__(
        self,
        registry: ConnectionRegistry,
        *,
        db_name: DatabaseName = DatabaseName.REALTIME,
    ) -> None:
        self._registry = registry
        self._db_name = db_name

    # ---- 主查询 ----------------------------------------------------------

    def fetch_hydro_data(
        self,
        mode: HydroQueryMode,
        *,
        year: int | None = None,
        start_month: int | None = None,
        end_month: int | None = None,
        start_dekad: int | None = None,
        end_dekad: int | None = None,
        start_date: date | None = None,
        end_date: date | None = None,
        progress: "ProgressCallback | None" = None,
    ) -> pl.DataFrame:
        """``usp_hydro_data_query`` 调用。

        客户端预校验 + SP 内部校验**双重防护**。
        """
        self._validate(
            mode,
            year,
            start_month,
            end_month,
            start_dekad,
            end_dekad,
            start_date,
            end_date,
        )

        params: dict[str, object] = {
            "mode": mode.value,
            "year": year,
            "start_month": start_month,
            "end_month": end_month,
            "start_dekad": start_dekad,
            "end_dekad": end_dekad,
            "start_date": start_date,
            "end_date": end_date,
        }
        # SP 的默认值需要 None 字段不传
        params = {k: v for k, v in params.items() if v is not None}

        url = self._registry.get_url(self._db_name)
        df = exec_proc(
            url=url,
            proc=StoredProcedure.HYDRO_DATA_QUERY,
            params=params,
        )
        assert_schema(df, _HYDRO_QUERY_EXPECTED_COLS, context="usp_hydro_data_query")
        if progress is not None:
            progress(100)
        return df

    # ---- 青海湖统计 ------------------------------------------------------

    def fetch_qh_lake_stats(
        self,
        query_month_start: date,
        result_type: int,
    ) -> pl.DataFrame:
        """``usp_qinghai_lake_stats`` 调用。"""
        if not 1 <= result_type <= 6:
            raise DataValidationError(
                f"result_type 必须 ∈ [1..6]（见 QHLakeResultType），得到 {result_type}",
            )
        url = self._registry.get_url(self._db_name)
        return exec_proc(
            url=url,
            proc=StoredProcedure.QINGHAI_LAKE_STATS,
            params={
                "query_month_start": query_month_start,
                "result_type": int(result_type),
            },
        )

    # ---- 客户端 shape 校验 ----------------------------------------------

    @staticmethod
    def _validate(
        mode: HydroQueryMode,
        year: int | None,
        start_month: int | None,
        end_month: int | None,
        start_dekad: int | None,
        end_dekad: int | None,
        start_date: date | None,
        end_date: date | None,
    ) -> None:
        if mode in (HydroQueryMode.MONTH, HydroQueryMode.DEKAD):
            if year is None:
                raise DataValidationError(f"{mode.value} 模式必须提供 year")
            if start_month is None or not 1 <= start_month <= 12:
                raise DataValidationError("start_month 必须 ∈ [1..12]")
            if end_month is not None and not start_month <= end_month <= 12:
                raise DataValidationError(
                    f"end_month 必须 ∈ [{start_month}..12]，得到 {end_month}",
                )
        if mode is HydroQueryMode.DEKAD:
            if start_dekad is None or start_dekad not in (1, 2, 3):
                raise DataValidationError("start_dekad 必须 ∈ {1,2,3}")
            if end_dekad is not None and end_dekad not in (1, 2, 3):
                raise DataValidationError("end_dekad 必须 ∈ {1,2,3}")
        if mode is HydroQueryMode.WEEK and start_date is None:
            raise DataValidationError("WEEK 模式必须提供 start_date")
        if mode is HydroQueryMode.DATE_RANGE and (start_date is None or end_date is None):
            raise DataValidationError("DATE_RANGE 模式必须同时提供 start_date 与 end_date")


# ============================================================
# MonthlyPanelRepository — Forecast 专用
# ============================================================


class MonthlyPanelRepository:
    """月统计表（``hy_mtq_e`` / ``hy_mtp_e``）查询 + TTL 缓存。

    解决问题 #4：旧 ``HydroRepoImpl._monthly_cache`` 无 TTL，长跑应用内存只增。
    这里用 ``cachetools.TTLCache(maxsize=4, ttl=30min)`` 限制。
    """

    __slots__ = ("_cache", "_db_name", "_lock", "_registry")

    def __init__(
        self,
        registry: ConnectionRegistry,
        *,
        db_name: DatabaseName = DatabaseName.REALTIME,
        cache_maxsize: int = 4,
        cache_ttl_seconds: float = 1800.0,
    ) -> None:
        self._registry = registry
        self._db_name = db_name
        self._cache: TTLCache[
            tuple[int, int],
            tuple[pl.DataFrame, pl.DataFrame],
        ] = TTLCache(maxsize=cache_maxsize, ttl=cache_ttl_seconds)
        self._lock = threading.RLock()

    def fetch_monthly_series(
        self,
        station: str,
        start_year: int,
        end_year: int,
    ) -> pl.DataFrame:
        """取单站月序列（q + p）。复用区间面板缓存。"""
        if start_year > end_year:
            raise DataValidationError(
                f"start_year ({start_year}) > end_year ({end_year})",
            )
        if end_year - start_year > 30:
            raise DataValidationError(
                f"年份跨度过大 ({end_year - start_year + 1} 年)；最大 30",
            )

        flow, rain = self._monthly_panel(start_year, end_year)
        name = station.strip()

        f = flow.filter(pl.col("stnm") == name).select("year", "month", "q_m3s")
        if f.is_empty():
            raise DataValidationError(
                f"站点 {station!r} 在 hy_mtq_e {start_year}-{end_year} 区间无月流量",
            )
        p = rain.filter(pl.col("stnm") == name).select("year", "month", "p_mm")

        return (
            f.join(p, on=["year", "month"], how="left")
            .with_columns(
                pl.col("year").cast(pl.Int32),
                pl.col("month").cast(pl.Int32),
                pl.col("q_m3s").cast(pl.Float64),
                pl.col("p_mm").cast(pl.Float64).fill_null(0.0),
            )
            .unique(subset=["year", "month"], keep="first")
            .sort(["year", "month"])
        )

    def _monthly_panel(
        self,
        start_year: int,
        end_year: int,
    ) -> tuple[pl.DataFrame, pl.DataFrame]:
        """取区间内全站月流量 + 月降水面板，TTL 缓存。"""
        key = (int(start_year), int(end_year))
        with self._lock:
            cached = self._cache.get(key)
            if cached is not None:
                logger.bind(channel="sql", trace=current_trace_id()).debug(
                    "MonthlyPanelRepository cache HIT key={k}",
                    k=key,
                )
                return cached

            url = self._registry.get_url(self._db_name)

            # 流量面板 — 用 sp_executesql 参数化（修问题 #：现在所有 SQL 都参数化）
            flow_sql = build_dynamic_query(
                query_text=(
                    "SELECT LTRIM(RTRIM(s.stnm)) AS stnm, "
                    "h.yr AS year, h.mth AS month, "
                    "CAST(h.avq AS FLOAT) AS q_m3s "
                    "FROM [basic].[dbo].hy_mtq_e h "
                    "INNER JOIN dbo.st_info s "
                    "ON LTRIM(RTRIM(h.stcd)) = LTRIM(RTRIM(s.stcd)) "
                    "WHERE h.yr BETWEEN @lo AND @hi AND h.avq > 0"
                ),
                params_decl="@lo INT, @hi INT",
                params={"lo": key[0], "hi": key[1]},
            )
            rain_sql = build_dynamic_query(
                query_text=(
                    "SELECT LTRIM(RTRIM(s.stnm)) AS stnm, "
                    "h.yr AS year, h.mth AS month, "
                    "CAST(h.p AS FLOAT) AS p_mm "
                    "FROM [basic].[dbo].hy_mtp_e h "
                    "INNER JOIN dbo.st_info s "
                    "ON LTRIM(RTRIM(h.stcd)) = LTRIM(RTRIM("
                    "ISNULL(NULLIF(s.stcd_p, ''), s.stcd))) "
                    "WHERE h.yr BETWEEN @lo AND @hi"
                ),
                params_decl="@lo INT, @hi INT",
                params={"lo": key[0], "hi": key[1]},
            )

            flow = run_sql(url=url, sql=flow_sql, label="hy_mtq_e").cast(
                _MONTHLY_FLOW_SCHEMA,  # type: ignore[arg-type]
            )
            try:
                rain = run_sql(url=url, sql=rain_sql, label="hy_mtp_e").cast(
                    _MONTHLY_RAIN_SCHEMA,  # type: ignore[arg-type]
                )
            except Exception as exc:
                # 降水缺失只降级，不阻断预测（流量自回归仍可工作）
                logger.bind(channel="sql", trace=current_trace_id()).warning(
                    "MonthlyPanelRepository: rain query failed, falling back to empty: {e}",
                    e=exc,
                )
                rain = pl.DataFrame(schema=_MONTHLY_RAIN_SCHEMA)

            self._cache[key] = (flow, rain)
            return flow, rain
