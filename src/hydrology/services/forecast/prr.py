"""PRR — Precipitation-Runoff Regression. 月径流预测的水文学标准方法.

Ridge 回归 (L2 正则化的多元线性回归) 在 9 个物理意义清楚的特征上.

为什么不用普通 OLS (最小二乘) 而用 Ridge?
  - 特征间有共线性 (lag_q_1 vs lag_q_3_avg, p_current vs lag_p_3_sum)
  - OLS 在共线性下系数会爆炸; Ridge 通过 L2 收缩稳定系数
  - alpha (正则强度) 用 RidgeCV 自动选 - 不用手调

为什么不用 Lasso?
  - 特征只有 9 个, 不需要稀疏化
  - L1 在小样本上变量选择不稳定

为什么不用 RandomForest / XGBoost?
  - 月数据每站 ~120 样本; 树模型在这种规模上经常过拟合, NSE 比 Ridge 差
  - 它们没有明确的 anomaly 距平解释

训练 = sklearn 1 行调用, 几毫秒. 预测 = 矩阵乘法, 几微秒.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np
from sklearn.linear_model import RidgeCV  # type: ignore[import-untyped]
from sklearn.preprocessing import StandardScaler  # type: ignore[import-untyped]

from hydrology.core.models import (
    METHOD_PRR,
    ForecastMetrics,
    ForecastPoint,
    StationForecast,
)
from hydrology.services.forecast.climatology import _advance, _safe_kge, _safe_nse, _safe_rmse
from hydrology.services.forecast.features import FEATURE_COLS

if TYPE_CHECKING:
    from hydrology.services.forecast.features import FeatureMatrix


__all__ = ["PRRForecaster"]


# Ridge 正则强度搜索空间 - RidgeCV 用 LOOCV 自动选最优
_ALPHA_GRID = (0.01, 0.1, 1.0, 10.0, 100.0)

# 训练 / 验证分割: 用最后 20% 时间窗口作 val
_VAL_FRACTION = 0.2


class PRRForecaster:
    """Ridge 回归 PRR. 训练 → 预测 + 评估."""

    __slots__ = ("_climatology_by_month", "_model", "_recent_history", "_residual_std", "_scaler")

    def __init__(self) -> None:
        self._model: RidgeCV | None = None
        self._scaler: StandardScaler | None = None
        self._residual_std: float = 0.0
        self._climatology_by_month: dict[int, float] = {}
        # 最近的 N 个月数据, 预测时滚动用 (key = (year, month), val = q)
        self._recent_history: dict[tuple[int, int], dict[str, float]] = {}

    # ---- 训练 ----------------------------------------------------------

    def fit(self, fm: FeatureMatrix) -> ForecastMetrics:
        """训练 Ridge + 评估. 返回 metrics 以供 UI / 集成加权使用."""
        X_arr = fm.X.to_numpy().astype(np.float64)
        y_arr = fm.y.to_numpy().astype(np.float64)

        # 时间顺序分割 (后 20% 作 val)
        n = len(y_arr)
        split = max(int(n * (1 - _VAL_FRACTION)), n - 24)  # 至少留 24 个月 val
        split = min(split, n - 6)  # 至少留 6 个月 val
        if split < 12:
            # 样本太少, 全用训练, val = train (退化)
            split = n

        X_tr, X_va = X_arr[:split], X_arr[split:]
        y_tr, y_va = y_arr[:split], y_arr[split:]

        # 标准化 (Ridge 对 feature scale 敏感)
        self._scaler = StandardScaler()
        X_tr_scaled = self._scaler.fit_transform(X_tr)

        self._model = RidgeCV(alphas=_ALPHA_GRID)
        self._model.fit(X_tr_scaled, y_tr)

        y_tr_pred = self._model.predict(X_tr_scaled)
        train_rmse = _safe_rmse(y_tr, y_tr_pred)

        if len(y_va) > 0:
            X_va_scaled = self._scaler.transform(X_va)
            y_va_pred = self._model.predict(X_va_scaled)
            val_rmse = _safe_rmse(y_va, y_va_pred)
            val_nse = _safe_nse(y_va, y_va_pred)
            val_kge = _safe_kge(y_va, y_va_pred)
            self._residual_std = float(np.std(y_va - y_va_pred, ddof=1)) if len(y_va) > 1 else 0.0
        else:
            val_rmse = train_rmse
            val_nse = _safe_nse(y_tr, y_tr_pred)
            val_kge = _safe_kge(y_tr, y_tr_pred)
            self._residual_std = float(np.std(y_tr - y_tr_pred, ddof=1)) if len(y_tr) > 1 else 0.0

        self._climatology_by_month = dict(fm.climatology_by_month)

        # 缓存最近 12 个月的 (q, p), 预测时滚动用
        # 注: 因 features.py drop_nulls 后 fm.years/months/X/y 是对齐的
        recent_n = min(12, fm.n_samples)
        years_arr = fm.years.to_numpy()[-recent_n:]
        months_arr = fm.months.to_numpy()[-recent_n:]
        # 还原 q 和 p (从特征里恢复 - p_current 在特征里, q 在 y 里)
        p_arr = fm.X.get_column("p_current").to_numpy()[-recent_n:]
        q_arr = y_arr[-recent_n:]
        for y_, m_, q_, p_ in zip(years_arr, months_arr, q_arr, p_arr, strict=True):
            self._recent_history[(int(y_), int(m_))] = {"q": float(q_), "p": float(p_)}

        return ForecastMetrics(
            train_rmse=train_rmse,
            val_rmse=val_rmse,
            val_nse=val_nse,
            val_kge=val_kge,
            n_train_samples=int(split),
            n_val_samples=int(n - split),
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
        future_precipitation: dict[tuple[int, int], float] | None = None,
    ) -> StationForecast:
        """从 (from_year, from_month) 后滚动预测 horizon_months 个月.

        Args:
            future_precipitation: 可选, 未来月份的降水 (e.g. 气象局预报值).
                如果不提供, 用历史同月降水均值作 climatology 估计.
        """
        if self._model is None or self._scaler is None:
            raise RuntimeError("PRRForecaster: fit() must be called before predict()")

        future_precipitation = future_precipitation or {}

        # 降水的月均值 climatology (作为默认未来降水估计)
        p_climatology = self._compute_p_climatology()

        points: list[ForecastPoint] = []

        # 滚动: 每预测一个月, 把它加入 history, 用于下一步 lag_q_1 等
        history = dict(self._recent_history)

        for lead in range(1, horizon_months + 1):
            target_year, target_month = _advance(from_year, from_month, lead)

            # 构造特征向量
            x_vec = self._build_feature_vector(
                target_year=target_year,
                target_month=target_month,
                history=history,
                future_precipitation=future_precipitation,
                p_climatology=p_climatology,
            )

            x_scaled = self._scaler.transform(x_vec.reshape(1, -1))
            pred = float(self._model.predict(x_scaled)[0])
            pred = max(0.0, pred)  # 流量 ≥ 0 (物理约束)

            clim = self._climatology_by_month.get(target_month, pred)
            anomaly_pct = ((pred - clim) / clim * 100.0) if clim > 0 else 0.0
            ci_half = 1.96 * self._residual_std

            points.append(
                ForecastPoint(
                    year=target_year,
                    month=target_month,
                    leadtime_months=lead,
                    predicted_q=pred,
                    climatology_q=clim,
                    anomaly_pct=anomaly_pct,
                    confidence_low=max(0.0, pred - ci_half),
                    confidence_high=pred + ci_half,
                )
            )

            # 把这个预测点喂回 history (滚动预测)
            p_used = future_precipitation.get(
                (target_year, target_month),
                p_climatology.get(target_month, 0.0),
            )
            history[(target_year, target_month)] = {"q": pred, "p": p_used}

        return StationForecast(
            stcd=stcd,
            stnm=stnm,
            river=river,
            forecast_made_at_year=from_year,
            forecast_made_at_month=from_month,
            method=METHOD_PRR,
            points=tuple(points),
            metrics=metrics,
        )

    # ---- internals ------------------------------------------------------

    def _compute_p_climatology(self) -> dict[int, float]:
        """计算每月的降水 climatology (从 _recent_history)."""
        by_month: dict[int, list[float]] = {m: [] for m in range(1, 13)}
        for (_, m), rec in self._recent_history.items():
            by_month[m].append(rec["p"])
        return {m: float(np.mean(v)) if v else 0.0 for m, v in by_month.items()}

    def _build_feature_vector(
        self,
        *,
        target_year: int,
        target_month: int,
        history: dict[tuple[int, int], dict[str, float]],
        future_precipitation: dict[tuple[int, int], float],
        p_climatology: dict[int, float],
    ) -> np.ndarray:
        """为 (target_year, target_month) 构造一个特征向量 (顺序与 FEATURE_COLS 一致)."""
        # 滞后 1 个月
        prev_year, prev_month = _advance(target_year, target_month, -1)
        rec_1 = history.get((prev_year, prev_month), {"q": 0.0, "p": 0.0})
        lag_q_1 = rec_1["q"]
        lag_p_1 = rec_1["p"]

        # 前 3 个月 (target-3, target-2, target-1)
        q_3, p_3 = [], []
        for offset in (-3, -2, -1):
            y_, m_ = _advance(target_year, target_month, offset)
            rec = history.get((y_, m_))
            if rec is not None:
                q_3.append(rec["q"])
                p_3.append(rec["p"])
        lag_q_3_avg = float(np.mean(q_3)) if q_3 else 0.0
        lag_p_3_sum = float(np.sum(p_3)) if p_3 else 0.0

        # 当月降水: 优先用 future_precipitation, 否则用 p_climatology
        p_current = future_precipitation.get(
            (target_year, target_month),
            p_climatology.get(target_month, 0.0),
        )

        # 季节性
        month_sin = math.sin((target_month - 1) * 2 * math.pi / 12)
        month_cos = math.cos((target_month - 1) * 2 * math.pi / 12)
        is_flood = 1.0 if target_month in {6, 7, 8, 9} else 0.0

        # climatology
        clim_q = self._climatology_by_month.get(target_month, 0.0)

        # 按 FEATURE_COLS 顺序组装
        feature_dict = {
            "lag_q_1": lag_q_1,
            "lag_q_3_avg": lag_q_3_avg,
            "p_current": p_current,
            "lag_p_1": lag_p_1,
            "lag_p_3_sum": lag_p_3_sum,
            "month_sin": month_sin,
            "month_cos": month_cos,
            "is_flood": is_flood,
            "climatology_q": clim_q,
        }
        return np.array([feature_dict[col] for col in FEATURE_COLS], dtype=np.float64)
