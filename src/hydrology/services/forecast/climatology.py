"""Climatology — 历史同期均值预测器 (baseline).

水文学上每个预测必须报这个 baseline. 如果你的复杂模型不能稳定超过它,
那就说明模型没学到任何 climatology 之外的信息.

逻辑: 预测第 M 月的径流 = 过去 N 年第 M 月的平均径流.

  predicted_q[2026年8月] = mean(q[2014年8月], q[2015年8月], ..., q[2025年8月])
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from hydrology.core.models import (
    METHOD_CLIMATOLOGY,
    ForecastMetrics,
    ForecastPoint,
    StationForecast,
)

if TYPE_CHECKING:
    from hydrology.services.forecast.features import FeatureMatrix


__all__ = ["ClimatologyForecaster"]


class ClimatologyForecaster:
    """月份级 climatology. 训练 = 算每月均值; 预测 = 直接查表."""

    __slots__ = ("_climatology", "_residual_std")

    def __init__(self) -> None:
        self._climatology: dict[int, float] = {}  # month → mean q
        self._residual_std: dict[int, float] = {}  # month → std (for CI)

    # ---- 训练 ----------------------------------------------------------

    def fit(self, fm: FeatureMatrix) -> ForecastMetrics:
        """从 FeatureMatrix 算每月 climatology + 残差标准差.

        残差 = q_actual - climatology, 用来估计 95% 置信区间宽度.
        """
        self._climatology = dict(fm.climatology_by_month)

        # 每月残差 std (用于 CI)
        y_arr = fm.y.to_numpy()
        months_arr = fm.months.to_numpy()

        for m in range(1, 13):
            mask = months_arr == m
            if mask.sum() < 2 or m not in self._climatology:
                self._residual_std[m] = 0.0
                continue
            residuals = y_arr[mask] - self._climatology[m]
            self._residual_std[m] = float(np.std(residuals, ddof=1))

        # 在训练集上算 RMSE / NSE 评估 (用 leave-one-out: 略过, 这里直接对所有 sample)
        y_pred = np.array([self._climatology.get(int(m), float("nan")) for m in months_arr])
        rmse = _safe_rmse(y_arr, y_pred)
        nse = _safe_nse(y_arr, y_pred)
        kge = _safe_kge(y_arr, y_pred)

        return ForecastMetrics(
            train_rmse=rmse,
            val_rmse=rmse,  # climatology 不分 train/val
            val_nse=nse,
            val_kge=kge,
            n_train_samples=int(fm.n_samples),
            n_val_samples=0,
        )

    # ---- 预测 ----------------------------------------------------------

    def predict(
        self,
        *,
        stcd: str,
        stnm: str,
        river: str,
        from_year: int,
        from_month: int,
        horizon_months: int,
        metrics: ForecastMetrics,
    ) -> StationForecast:
        """从 (from_year, from_month) 之后预测 horizon_months 个月.

        例: from=(2026, 4), horizon=3 → 预测 2026年5月/6月/7月.
        """
        points: list[ForecastPoint] = []
        for lead in range(1, horizon_months + 1):
            year, month = _advance(from_year, from_month, lead)
            clim = self._climatology.get(month, float("nan"))
            std = self._residual_std.get(month, 0.0)
            predicted = clim
            anomaly_pct = 0.0  # climatology 的预测 = baseline 自己, 距平定义上为 0
            ci_half = 1.96 * std  # 95% normal-approx
            points.append(
                ForecastPoint(
                    year=year,
                    month=month,
                    leadtime_months=lead,
                    predicted_q=predicted,
                    climatology_q=clim,
                    anomaly_pct=anomaly_pct,
                    confidence_low=max(0.0, predicted - ci_half),
                    confidence_high=predicted + ci_half,
                )
            )

        return StationForecast(
            stcd=stcd,
            stnm=stnm,
            river=river,
            forecast_made_at_year=from_year,
            forecast_made_at_month=from_month,
            method=METHOD_CLIMATOLOGY,
            points=tuple(points),
            metrics=metrics,
        )


# ---- 评估指标 (供 PRR / LSTM 复用) ----------------------------------------


def _safe_rmse(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    mask = ~(np.isnan(y_true) | np.isnan(y_pred))
    if not mask.any():
        return float("nan")
    return float(np.sqrt(np.mean((y_true[mask] - y_pred[mask]) ** 2)))


def _safe_nse(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Nash-Sutcliffe Efficiency. 1 = 完美, 0 = 跟均值一样好, <0 = 比均值差."""
    mask = ~(np.isnan(y_true) | np.isnan(y_pred))
    if not mask.any():
        return float("nan")
    yt, yp = y_true[mask], y_pred[mask]
    denom = float(np.sum((yt - yt.mean()) ** 2))
    if denom == 0:
        return float("nan")
    return 1.0 - float(np.sum((yt - yp) ** 2)) / denom


def _safe_kge(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Kling-Gupta Efficiency. 1 = 完美."""
    mask = ~(np.isnan(y_true) | np.isnan(y_pred))
    if not mask.any():
        return float("nan")
    yt, yp = y_true[mask], y_pred[mask]
    if yt.std() == 0 or yp.std() == 0:
        return float("nan")
    r = float(np.corrcoef(yt, yp)[0, 1])
    alpha = float(yp.std() / yt.std())
    beta = float(yp.mean() / yt.mean()) if yt.mean() != 0 else 1.0
    return 1.0 - float(np.sqrt((r - 1) ** 2 + (alpha - 1) ** 2 + (beta - 1) ** 2))


def _advance(year: int, month: int, n: int) -> tuple[int, int]:
    """计算 (year, month) 向后推 n 个月后的 (year, month)."""
    total = year * 12 + (month - 1) + n
    return total // 12, total % 12 + 1
