"""Query 服务 — 合并 ``service`` + ``cached_service`` + ``projections`` + ``dispatch``。

设计点
======
1. **零 Strategy 类** —— SP 合并后 4 个 Strategy 已退化为 thin adapter；
   现用 ``AnyTimeRange.to_query_params`` 直接拼参数后 ``repo.fetch_hydro_data``，
   一行调度，无 ABC 开销。
2. **投影策略外置** —— 汛期/非汛期的列裁剪由 ``_FloodSeasonViewPolicy`` 决定，
   不再硬编码在 ``project()`` 内。
3. **并发青海湖统计** —— 主查询 + 青海湖月度 + 青海湖面积 三路并发，复用进程级
   线程池（由 app.py 注入，不在每次查询新建）。
4. **trace_block 全覆盖** —— ``execute()`` 入口起一个 trace_id，所有下游
   日志自动带上。
"""

from __future__ import annotations

import threading
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import date
from typing import TYPE_CHECKING

import polars as pl
from cachetools import TTLCache
from loguru import logger

from hydrology.core.constants import ANOMALY_TARGET_STATIONS, EXCLUDED_STATION_CODES, M3_PER_S
from hydrology.core.enums import DataForm, HydroQueryMode, QHLakeResultType
from hydrology.core.exceptions import AnalysisError
from hydrology.core.models import AnalysisResult, QueryRequest
from hydrology.core.observability import (
    current_trace_id,
    global_metrics,
    new_trace_id,
    trace_block,
)
from hydrology.core.time_range import is_flood_season

if TYPE_CHECKING:
    from hydrology.core.protocols import HydroRepository, ProgressCallback


__all__ = ["CachedQueryService", "QueryService"]


# ============================================================
# Column projection (取代旧 services/query/projections.py)
# ============================================================


_STATION_NAME_REGEX = r"[(（].*[)）]"


_CN_RENAME: dict[str, str] = {
    "river": "河名",
    "stnm": "站名",
    "address": "站址",
    "p": "降水量(mm)",
    "avp": "多年平均降水量(mm)",
    "p_anom": "降水量距平(mm)",
    "p_anom_pct": "降水量距平(%)",
    "q": f"流量({M3_PER_S})",
    "avq": f"多年平均流量({M3_PER_S})",
    "q_anom_pct": "流量距平(%)",
}

_PARAM_ECHO_COLS: tuple[str, ...] = (
    "stat_mode",
    "start_month",
    "end_month",
    "start_dekad",
    "end_dekad",
    "start_date",
    "end_date",
    "p_rank",
    "q_rank",
)

_LEAD_COLS_CN: tuple[str, ...] = ("河名", "站名", "站址")


def _post_process(
    df: pl.DataFrame,
    *,
    excluded_stations: frozenset[str] = EXCLUDED_STATION_CODES,
) -> pl.DataFrame:
    """SP 返回后的统一后处理：清洗站名 + 排除黑名单。"""
    out = df
    if "stnm" in out.columns:
        out = out.with_columns(
            pl.col("stnm").str.replace_all(_STATION_NAME_REGEX, ""),
        )
    if "stcd" in out.columns and excluded_stations:
        out = out.filter(~pl.col("stcd").is_in(list(excluded_stations)))
    return out


def _project_to_chinese(df: pl.DataFrame) -> pl.DataFrame:
    """通用：去 stcd/basin + 重命名 + 重排前导列。"""
    keep = [c for c in df.columns if c not in {"stcd", "basin", *_PARAM_ECHO_COLS}]
    out = df.select(keep).rename({k: v for k, v in _CN_RENAME.items() if k in keep})
    lead = [c for c in _LEAD_COLS_CN if c in out.columns]
    if lead:
        out = out.select([*lead, *(c for c in out.columns if c not in lead)])
    return out


def _drop_flood_season_columns(df: pl.DataFrame, *, flood: bool) -> pl.DataFrame:
    """汛期/非汛期列裁剪策略。"""
    if flood:
        to_drop = (
            "多年平均降水量(mm)",
            "降水量距平(mm)",
            f"多年平均流量({M3_PER_S})",
        )
    else:
        to_drop = (
            "多年平均降水量(mm)",
            "降水量距平(%)",
            f"多年平均流量({M3_PER_S})",
        )
    return df.drop([c for c in to_drop if c in df.columns])


def project(df: pl.DataFrame, form: DataForm, *, flood: bool) -> pl.DataFrame:
    """投影到 4 种视图之一。"""
    if form == DataForm.FOR_ANALYSIS:
        return df

    out = _project_to_chinese(df)

    if form == DataForm.EXPORT_TO_EXCEL:
        return out

    # FOR_REPORT / ANOMALY_DATA：汛期裁剪
    out = _drop_flood_season_columns(out, flood=flood)

    if form == DataForm.ANOMALY_DATA:
        out = out.drop(
            [c for c in ("站址", "降水量(mm)", f"流量({M3_PER_S})") if c in out.columns],
        )
        out = out.filter(pl.col("站名").is_in(list(ANOMALY_TARGET_STATIONS)))
    return out


# ============================================================
# QueryService — 编排主入口
# ============================================================


class QueryService:
    """UI 层的单点入口：``execute(req)`` → ``AnalysisResult``。"""

    __slots__ = ("_pool", "_repo")

    def __init__(
        self,
        *,
        repo: "HydroRepository",
        pool: ThreadPoolExecutor | None = None,
    ) -> None:
        self._repo = repo
        # 进程级线程池；外部注入则共用，否则懒建 3 worker
        self._pool = pool or ThreadPoolExecutor(max_workers=3, thread_name_prefix="qsvc")

    def execute(
        self,
        req: QueryRequest,
        *,
        progress: "ProgressCallback | None" = None,
    ) -> AnalysisResult:
        # 每次查询开新 trace_id
        new_trace_id()
        logger.bind(trace=current_trace_id()).info(
            "QueryService.execute: {label}",
            label=req.time_range.display_label,
        )

        with trace_block("hydro.query.total_ms", tags={"kind": req.time_range.kind_tag}):
            raw, qh_lake, qh_disc = self._fetch_all(req, progress)

        cleaned = _post_process(raw, excluded_stations=req.excluded_stations)
        if cleaned.is_empty():
            raise AnalysisError(
                f"empty result for {req.time_range.display_label}",
            )

        flood = is_flood_season(req.time_range)

        return AnalysisResult(
            time_range=req.time_range,
            rain_flow_raw=project(cleaned, DataForm.FOR_ANALYSIS, flood=flood),
            rain_flow_for_report=project(cleaned, DataForm.FOR_REPORT, flood=flood),
            export_dataframe=project(cleaned, DataForm.EXPORT_TO_EXCEL, flood=flood),
            rain_flow_anomaly=project(cleaned, DataForm.ANOMALY_DATA, flood=flood),
            qh_lake=qh_lake,
            qh_lake_discharge=qh_disc,
        )

    # ---- 主查询 + 青海湖 3 路并发 -------------------------------------

    def _fetch_all(
        self,
        req: QueryRequest,
        progress: "ProgressCallback | None",
    ) -> tuple[pl.DataFrame, pl.DataFrame | None, pl.DataFrame | None]:
        params = req.time_range.to_query_params
        mode = HydroQueryMode(str(params["mode"]))
        # 拼调用 kwargs：去掉 mode（独立位置参数）
        call_kwargs = {k: v for k, v in params.items() if k != "mode"}

        if not req.include_qh_lake:
            df = self._repo.fetch_hydro_data(mode, progress=progress, **call_kwargs)  # type: ignore[arg-type]
            return df, None, None

        # 三路并发
        lake_start = date(req.time_range.year - 1, 1, 1)
        main_f = self._pool.submit(
            self._repo.fetch_hydro_data,
            mode,
            progress=progress,
            **call_kwargs,  # type: ignore[arg-type]
        )
        lake_f = self._pool.submit(
            self._repo.fetch_qh_lake_stats,
            lake_start,
            int(QHLakeResultType.MONTHLY_LEVEL_AREA),
        )
        disc_f = self._pool.submit(
            self._repo.fetch_qh_lake_stats,
            lake_start,
            int(QHLakeResultType.AREA_SERIES),
        )

        df = main_f.result()
        qh_lake = _optional(lake_f, "qh_lake_monthly")
        qh_disc = _optional(disc_f, "qh_lake_area_series")
        return df, qh_lake, qh_disc


def _optional(
    future: "Future[pl.DataFrame]",
    label: str,
) -> pl.DataFrame | None:
    """辅助：青海湖统计失败只降级不阻断主查询。"""
    try:
        return future.result()
    except Exception as exc:
        logger.bind(trace=current_trace_id()).warning(
            "{label} fetch failed (degraded): {e!r}",
            label=label,
            e=exc,
        )
        return None


# ============================================================
# CachedQueryService — TTL 包装
# ============================================================


class CachedQueryService:
    """TTL-bounded thread-safe wrapper around :class:`QueryService`。"""

    __slots__ = ("_cache", "_inner", "_lock")

    def __init__(
        self,
        inner: QueryService,
        *,
        maxsize: int = 32,
        ttl_seconds: float = 300.0,
    ) -> None:
        self._inner = inner
        self._cache: TTLCache[tuple[object, ...], AnalysisResult] = TTLCache(
            maxsize=maxsize,
            ttl=ttl_seconds,
        )
        self._lock = threading.RLock()

    def execute(
        self,
        req: QueryRequest,
        *,
        progress: "ProgressCallback | None" = None,
    ) -> AnalysisResult:
        key: Sequence[object] = req.cache_key
        with self._lock:
            cached = self._cache.get(tuple(key))
            if cached is not None:
                logger.bind(trace=current_trace_id()).debug("cache HIT key={k}", k=key)
                if progress is not None:
                    progress(100)
                global_metrics().counter("hydro.cache.hit", tags={"layer": "query"})
                return cached

        result = self._inner.execute(req, progress=progress)
        with self._lock:
            self._cache[tuple(key)] = result
        global_metrics().counter("hydro.cache.miss", tags={"layer": "query"})
        return result

    def invalidate_all(self) -> None:
        """SP 重新部署或 schema 改动后调一次。"""
        with self._lock:
            self._cache.clear()

    @property
    def info(self) -> dict[str, int]:
        with self._lock:
            return {"size": len(self._cache), "maxsize": int(self._cache.maxsize)}
