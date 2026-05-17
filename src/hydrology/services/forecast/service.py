"""ForecastService — 月径流预测的顶层编排.

调用流程 (单站):

    settings ──► ForecastService
                       │
                       │ 1. 取站点 10 年月序列 (q + p)
                       ▼
                MonthlySeriesProvider.fetch_monthly_series()
                       │
                       │ 2. 特征工程
                       ▼
                build_feature_matrix() ──► FeatureMatrix
                       │
                       │ 3. 训练 3 个子模型 (并行)
                       ▼
        ┌──────────────┼──────────────┐
        ▼              ▼              ▼
  Climatology       PRR            LSTM (可选)
   .fit()         .fit()           .fit()  ← torch 不可用就跳
        │              │              │
        │ 4. 各自 predict()           │
        ▼              ▼              ▼
        StationForecast(method=*)
                       │
                       │ 5. 集成
                       ▼
                EnsembleForecaster.combine()
                       │
                       ▼
        StationForecast(method="Ensemble", sub_method_results={...})

多站时 forecast_batch() 并发跑.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from loguru import logger

from hydrology.core.exceptions import AnalysisError
from hydrology.core.models import (
    METHOD_CLIMATOLOGY,
    METHOD_LSTM,
    METHOD_PRR,
    ForecastBatchResult,
    StationForecast,
)
from hydrology.services.forecast.climatology import ClimatologyForecaster
from hydrology.services.forecast.ensemble import EnsembleForecaster
from hydrology.services.forecast.features import build_feature_matrix
from hydrology.services.forecast.lstm import LSTMForecaster
from hydrology.services.forecast.prr import PRRForecaster

if TYPE_CHECKING:
    from hydrology.services.forecast.data_source import MonthlySeriesProvider
    from hydrology.services.forecast.features import FeatureMatrix


__all__ = ["ForecastRequest", "ForecastService"]


# 默认训练数据回看年数
_DEFAULT_LOOKBACK_YEARS = 12


@dataclass(frozen=True, slots=True)
class ForecastRequest:
    """单批预测请求."""

    stations: tuple[tuple[str, str, str], ...]  # ((stcd, stnm, river), ...)
    from_year: int
    from_month: int
    horizon_months: int  # 1, 3, 6 or 12
    method: str  # "Ensemble" / "PRR" / "LSTM" / "Climatology"
    lookback_years: int = _DEFAULT_LOOKBACK_YEARS

    def __post_init__(self) -> None:
        if self.horizon_months not in (1, 3, 6, 12):
            raise ValueError(
                f"horizon_months must be 1/3/6/12, got {self.horizon_months}",
            )
        if self.method not in {
            "Ensemble",
            METHOD_CLIMATOLOGY,
            METHOD_PRR,
            METHOD_LSTM,
        }:
            raise ValueError(f"unknown method: {self.method}")


# Progress callback signature: (current_station_index, total, station_name)
type ProgressCallback = Callable[[int, int, str], None]
# Cooperative-cancellation probe: returns True once the caller wants to stop.
type CancelCheck = Callable[[], bool]


class ForecastService:
    """顶层预测服务. 注入 MonthlySeriesProvider 之后即可工作."""

    __slots__ = ("_data_source", "_use_threading")

    def __init__(
        self,
        data_source: MonthlySeriesProvider,
        *,
        use_threading: bool = True,
    ) -> None:
        self._data_source = data_source
        self._use_threading = use_threading

    # ---- 主入口: 批量预测 ----------------------------------------------

    def forecast_batch(
        self,
        req: ForecastRequest,
        progress: ProgressCallback | None = None,
        should_cancel: CancelCheck | None = None,
    ) -> ForecastBatchResult:
        """对 req.stations 里每个站做预测.

        失败的站收进 failed_stations 列表, 不阻塞其他站.

        ``should_cancel`` 是协作式取消探针: 批量预测在**站与站之间**检查它,
        一旦返回 True 就停止派发剩余站点并返回**已完成的部分结果**. 已经在跑
        的单站任务无法中断 (单站内是不可分割的训练过程), 但未启动的会被跳过.
        """
        logger.info(
            "ForecastService.forecast_batch: method={m} horizon={h} n_stations={n}",
            m=req.method,
            h=req.horizon_months,
            n=len(req.stations),
        )

        results: list[StationForecast] = []
        failures: list[tuple[str, str]] = []
        total = len(req.stations)
        cancelled = False

        if self._use_threading and total > 1:
            # 并发: 各站 IO + CPU 独立, 用 ThreadPool
            with ThreadPoolExecutor(max_workers=min(4, total)) as ex:
                futures = {
                    ex.submit(self._forecast_one, stcd, stnm, river, req): (stcd, stnm)
                    for stcd, stnm, river in req.stations
                }
                for idx, future in enumerate(as_completed(futures), start=1):
                    if should_cancel is not None and should_cancel():
                        cancelled = True
                        for pending in futures:
                            pending.cancel()  # 未启动的取消; 在跑的跑完
                        break
                    stcd, stnm = futures[future]
                    if progress:
                        progress(idx, total, stnm)
                    try:
                        results.append(future.result())
                    except Exception as exc:
                        logger.exception(
                            "ForecastService: station {s} failed",
                            s=stnm,
                        )
                        failures.append((stcd, f"{type(exc).__name__}: {exc}"))
        else:
            for idx, (stcd, stnm, river) in enumerate(req.stations, start=1):
                if should_cancel is not None and should_cancel():
                    cancelled = True
                    break
                if progress:
                    progress(idx, total, stnm)
                try:
                    results.append(self._forecast_one(stcd, stnm, river, req))
                except Exception as exc:
                    logger.exception(
                        "ForecastService: station {s} failed",
                        s=stnm,
                    )
                    failures.append((stcd, f"{type(exc).__name__}: {exc}"))

        if cancelled:
            logger.info(
                "ForecastService.forecast_batch: cancelled — {d}/{t} stations done",
                d=len(results),
                t=total,
            )

        # 按原 stations 顺序排序结果
        order = {stcd: i for i, (stcd, _, _) in enumerate(req.stations)}
        results.sort(key=lambda sf: order.get(sf.stcd, 999))

        return ForecastBatchResult(
            forecasts=tuple(results),
            horizon_months=req.horizon_months,
            failed_stations=tuple(failures),
        )

    # ---- 单站: 取数 → 训练 → 预测 → (集成) ------------------------------

    def _forecast_one(
        self,
        stcd: str,
        stnm: str,
        river: str,
        req: ForecastRequest,
    ) -> StationForecast:
        """单站的完整管线."""
        # 1. 取数据 —— 按站名寻址 (站码在月统计表里格式不一, 见 data_source)
        end_year = req.from_year
        start_year = end_year - req.lookback_years
        df = self._data_source.fetch_monthly_series(stnm, start_year, end_year)

        if df.height < 24:
            raise AnalysisError(
                f"station {stnm} ({stcd}): only {df.height} months of data, "
                f"need at least 24 for forecasting",
            )

        # 2. 特征工程
        fm = build_feature_matrix(df)

        # 3. 根据 method 决定走哪条路
        if req.method == METHOD_CLIMATOLOGY:
            return self._fit_predict_climatology(
                fm,
                stcd,
                stnm,
                river,
                req,
            )
        if req.method == METHOD_PRR:
            return self._fit_predict_prr(fm, stcd, stnm, river, req)
        if req.method == METHOD_LSTM:
            return self._fit_predict_lstm(fm, stcd, stnm, river, req)
        # Ensemble
        return self._fit_predict_ensemble(fm, stcd, stnm, river, req)

    # ---- 各方法的 fit + predict 一站式 ---------------------------------

    @staticmethod
    def _fit_predict_climatology(
        fm: FeatureMatrix,
        stcd: str,
        stnm: str,
        river: str,
        req: ForecastRequest,
    ) -> StationForecast:
        m = ClimatologyForecaster()
        metrics = m.fit(fm)
        return m.predict(
            stcd=stcd,
            stnm=stnm,
            river=river,
            from_year=req.from_year,
            from_month=req.from_month,
            horizon_months=req.horizon_months,
            metrics=metrics,
        )

    @staticmethod
    def _fit_predict_prr(
        fm: FeatureMatrix,
        stcd: str,
        stnm: str,
        river: str,
        req: ForecastRequest,
    ) -> StationForecast:
        m = PRRForecaster()
        metrics = m.fit(fm)
        return m.predict(
            stcd=stcd,
            stnm=stnm,
            river=river,
            from_year=req.from_year,
            from_month=req.from_month,
            horizon_months=req.horizon_months,
            metrics=metrics,
        )

    @staticmethod
    def _fit_predict_lstm(
        fm: FeatureMatrix,
        stcd: str,
        stnm: str,
        river: str,
        req: ForecastRequest,
    ) -> StationForecast:
        if not LSTMForecaster.is_available():
            raise AnalysisError(
                "LSTM forecaster requires PyTorch but it is not installed",
            )
        m = LSTMForecaster()
        metrics = m.fit(fm)
        return m.predict(
            stcd=stcd,
            stnm=stnm,
            river=river,
            from_year=req.from_year,
            from_month=req.from_month,
            horizon_months=req.horizon_months,
            metrics=metrics,
        )

    @staticmethod
    def _fit_predict_ensemble(
        fm: FeatureMatrix,
        stcd: str,
        stnm: str,
        river: str,
        req: ForecastRequest,
    ) -> StationForecast:
        """跑所有可用子模型, 然后融合."""
        sub_results: dict[str, StationForecast] = {}

        # Climatology (无依赖)
        clim = ClimatologyForecaster()
        clim_metrics = clim.fit(fm)
        sub_results[METHOD_CLIMATOLOGY] = clim.predict(
            stcd=stcd,
            stnm=stnm,
            river=river,
            from_year=req.from_year,
            from_month=req.from_month,
            horizon_months=req.horizon_months,
            metrics=clim_metrics,
        )

        # PRR (sklearn, 必有)
        prr = PRRForecaster()
        prr_metrics = prr.fit(fm)
        sub_results[METHOD_PRR] = prr.predict(
            stcd=stcd,
            stnm=stnm,
            river=river,
            from_year=req.from_year,
            from_month=req.from_month,
            horizon_months=req.horizon_months,
            metrics=prr_metrics,
        )

        # LSTM (torch, 可选)
        if LSTMForecaster.is_available():
            try:
                lstm = LSTMForecaster()
                lstm_metrics = lstm.fit(fm)
                sub_results[METHOD_LSTM] = lstm.predict(
                    stcd=stcd,
                    stnm=stnm,
                    river=river,
                    from_year=req.from_year,
                    from_month=req.from_month,
                    horizon_months=req.horizon_months,
                    metrics=lstm_metrics,
                )
            except Exception as exc:
                logger.warning(
                    "Ensemble: LSTM sub-model failed for {s}: {e}; "
                    "falling back to PRR + Climatology only",
                    s=stnm,
                    e=exc,
                )

        return EnsembleForecaster.combine(sub_results)

    # ---- 当前起报年月 (默认: 现在) -------------------------------------

    @staticmethod
    def default_from_year_month() -> tuple[int, int]:
        """默认起报点 = 当前年月. UI 用作默认值."""
        now = datetime.now()
        return now.year, now.month
