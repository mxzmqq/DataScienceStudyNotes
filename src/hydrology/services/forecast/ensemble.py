"""EnsembleForecaster — PRR + LSTM + Climatology 加权融合.

与旧版 ensemble_predictor.py 的关键升华:

  ┌─────────────────────┬──────────────────────┬──────────────────────────┐
  │ 维度                │ 旧版                  │ 新版                      │
  ├─────────────────────┼──────────────────────┼──────────────────────────┤
  │ 实际成员            │ 只有 LSTM (其他空喊) │ Climatology + PRR + LSTM │
  │ 权重                │ 硬编码 {0.5, 0.3, 0.2}│ **NSE 自适应**          │
  │ 置信区间            │ 无                    │ 各子模型 CI 加权融合     │
  │ 各子模型可解释性    │ 无                    │ 保留 sub_method_results  │
  │ 置信度公式          │ 1 - 2*CV (无依据)    │ 基于 val NSE             │
  └─────────────────────┴──────────────────────┴──────────────────────────┘

NSE 自适应权重原理:
  - 每个子模型在 val 上有 NSE (Nash-Sutcliffe Efficiency)
  - NSE > 0.5 视为可用; 权重 ∝ max(0, NSE)
  - 不可用的模型权重归零
  - 全归零时退化为等权
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from hydrology.core.models import (
    METHOD_CLIMATOLOGY,
    METHOD_ENSEMBLE,
    ForecastMetrics,
    ForecastPoint,
    StationForecast,
)

__all__ = ["EnsembleForecaster"]


# 最低 NSE 阈值: 低于此值视为模型无效, 权重归零
_NSE_USABLE_THRESHOLD = 0.0


@dataclass(frozen=True, slots=True)
class _Weight:
    method: str
    weight: float


class EnsembleForecaster:
    """聚合多个子模型的 StationForecast 为最终 ensemble."""

    @staticmethod
    def combine(sub_forecasts: dict[str, StationForecast]) -> StationForecast:
        """加权融合.

        Args:
            sub_forecasts: 方法名 → StationForecast (e.g. {"Climatology": ..., "PRR": ...})

        Returns:
            method = METHOD_ENSEMBLE 的 StationForecast,
            其 sub_method_results 字段保留输入, 供 UI 展开查看.
        """
        if not sub_forecasts:
            raise ValueError("EnsembleForecaster.combine: no sub-forecasts provided")

        # 1. 计算 NSE 自适应权重
        weights = EnsembleForecaster._adaptive_weights(sub_forecasts)

        # 2. 取第一个 sub_forecast 的元数据 (假设都对齐)
        any_sub = next(iter(sub_forecasts.values()))

        # 3. 校验所有 sub_forecast 长度一致
        horizons = {len(sf.points) for sf in sub_forecasts.values()}
        if len(horizons) > 1:
            raise ValueError(
                f"EnsembleForecaster.combine: inconsistent horizon lengths {horizons}",
            )
        n_points = horizons.pop()

        # 4. 逐点融合
        combined_points: list[ForecastPoint] = []
        for i in range(n_points):
            preds = np.array([sub_forecasts[w.method].points[i].predicted_q for w in weights])
            ci_lows = np.array([sub_forecasts[w.method].points[i].confidence_low for w in weights])
            ci_highs = np.array(
                [sub_forecasts[w.method].points[i].confidence_high for w in weights]
            )
            w_arr = np.array([w.weight for w in weights])

            predicted = float(np.dot(preds, w_arr))
            ci_low = float(np.dot(ci_lows, w_arr))
            ci_high = float(np.dot(ci_highs, w_arr))

            # climatology 直接用第一个 sub 的 (都一样, 它是数据派生)
            clim = sub_forecasts[weights[0].method].points[i].climatology_q
            anomaly_pct = ((predicted - clim) / clim * 100.0) if clim > 0 else 0.0

            ref_point = any_sub.points[i]
            combined_points.append(
                ForecastPoint(
                    year=ref_point.year,
                    month=ref_point.month,
                    leadtime_months=ref_point.leadtime_months,
                    predicted_q=predicted,
                    climatology_q=clim,
                    anomaly_pct=anomaly_pct,
                    confidence_low=ci_low,
                    confidence_high=ci_high,
                )
            )

        # 5. ensemble metrics: 加权 RMSE / NSE (近似)
        ensemble_metrics = EnsembleForecaster._combine_metrics(sub_forecasts, weights)

        return StationForecast(
            stcd=any_sub.stcd,
            stnm=any_sub.stnm,
            river=any_sub.river,
            forecast_made_at_year=any_sub.forecast_made_at_year,
            forecast_made_at_month=any_sub.forecast_made_at_month,
            method=METHOD_ENSEMBLE,
            points=tuple(combined_points),
            metrics=ensemble_metrics,
            sub_method_results=dict(sub_forecasts),
        )

    # ---- 自适应权重 -----------------------------------------------------

    @staticmethod
    def _adaptive_weights(
        sub_forecasts: dict[str, StationForecast],
    ) -> list[_Weight]:
        """基于各子模型 val NSE 计算权重 (NSE 越高权重越大).

        规则:
          - NSE < threshold: 权重 0
          - NSE >= threshold: 权重 ∝ NSE (clamp 到 [0, 1])
          - climatology 即使 NSE 低也保留最小权重 (兜底)
          - 总权重归一化为 1
        """
        raw_weights: dict[str, float] = {}
        for method, sf in sub_forecasts.items():
            if sf.metrics is None:
                raw_weights[method] = 0.1  # 无评估时给最小权重
                continue
            nse = sf.metrics.val_nse
            if np.isnan(nse):
                raw_weights[method] = 0.1
            elif nse < _NSE_USABLE_THRESHOLD:
                # climatology 即使差也兜底
                raw_weights[method] = 0.05 if method == METHOD_CLIMATOLOGY else 0.0
            else:
                raw_weights[method] = max(0.05, min(1.0, float(nse)))

        # 归一化
        total = sum(raw_weights.values())
        if total <= 0:
            # 全为 0, 退化为等权
            n = len(sub_forecasts)
            return [_Weight(method=m, weight=1.0 / n) for m in sub_forecasts]

        return [_Weight(method=m, weight=w / total) for m, w in raw_weights.items()]

    @staticmethod
    def _combine_metrics(
        sub_forecasts: dict[str, StationForecast],
        weights: list[_Weight],
    ) -> ForecastMetrics:
        """加权各子模型 metrics 近似 ensemble 评估."""
        wmap = {w.method: w.weight for w in weights}
        train_rmse = 0.0
        val_rmse = 0.0
        val_nse = 0.0
        val_kge = 0.0
        n_train = 0
        n_val = 0
        for method, sf in sub_forecasts.items():
            w = wmap.get(method, 0.0)
            if sf.metrics is None:
                continue
            train_rmse += w * sf.metrics.train_rmse
            val_rmse += w * sf.metrics.val_rmse
            val_nse += w * sf.metrics.val_nse
            val_kge += w * sf.metrics.val_kge
            n_train = max(n_train, sf.metrics.n_train_samples)
            n_val = max(n_val, sf.metrics.n_val_samples)

        return ForecastMetrics(
            train_rmse=train_rmse,
            val_rmse=val_rmse,
            val_nse=val_nse,
            val_kge=val_kge,
            n_train_samples=n_train,
            n_val_samples=n_val,
        )

    # ---- 调试用: 暴露当前权重 -------------------------------------------

    @staticmethod
    def compute_weights(sub_forecasts: dict[str, StationForecast]) -> dict[str, float]:
        """返回当前会用的权重 (调试 / UI 显示)."""
        return {w.method: w.weight for w in EnsembleForecaster._adaptive_weights(sub_forecasts)}
