"""LSTM — 多变量循环神经网络径流预测器.

相对旧版 (mysoftware20260419/src/ai/predictors/lstm_predictor.py) 的升华:

  ┌─────────────────┬──────────────────────┬───────────────────────────┐
  │ 维度            │ 旧版                  │ 新版                       │
  ├─────────────────┼──────────────────────┼───────────────────────────┤
  │ 输入特征        │ 单变量 (q 自身)      │ **多变量** 9 特征 (含降水) │
  │ 数据源          │ hash(站名) 随机数    │ 真实数据库 (Protocol 注入)│
  │ train/val split │ 无                    │ 时间顺序 80/20            │
  │ early stopping  │ 无                    │ 有 (patience=15)          │
  │ 评估指标        │ 只看 loss            │ RMSE + NSE + KGE          │
  │ 置信区间        │ 无                    │ 残差 std + 95% normal CI  │
  │ torch 强依赖    │ 是                    │ **可选** (degrade to skip)│
  │ 模型保存        │ 单 .pt 文件          │ joblib 包 (含 scaler+meta)│
  └─────────────────┴──────────────────────┴───────────────────────────┘

torch 不强制. 没装 torch 时 ``LSTMForecaster.is_available()`` 返回 False,
EnsembleForecaster 会自动把它的权重重分配给 PRR + Climatology.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np

from hydrology.core.models import (
    METHOD_LSTM,
    ForecastMetrics,
    ForecastPoint,
    StationForecast,
)
from hydrology.services.forecast.climatology import _advance, _safe_kge, _safe_nse, _safe_rmse

if TYPE_CHECKING:
    from hydrology.services.forecast.features import FeatureMatrix


__all__ = ["LSTMForecaster"]


# ---- Lazy torch import (优雅降级) ----------------------------------------

_TORCH_AVAILABLE: bool | None = None  # 缓存检查结果


def _torch_available() -> bool:
    """惰性检查 torch 是否可用. 不抛异常."""
    global _TORCH_AVAILABLE
    if _TORCH_AVAILABLE is None:
        try:
            import torch  # noqa: F401

            _TORCH_AVAILABLE = True
        except ImportError:
            _TORCH_AVAILABLE = False
    return _TORCH_AVAILABLE


# ---- 模型 (torch 模块, 仅在 _torch_available() 后才能 import) -----------


def _make_lstm_module(input_size: int, hidden_size: int = 32, num_layers: int = 2) -> Any:
    """构造 PyTorch LSTM 模型. 只在 torch 可用时调用."""
    from torch import nn

    class LSTMRegressor(nn.Module):
        def __init__(self) -> None:
            super().__init__()
            self.lstm = nn.LSTM(
                input_size=input_size,
                hidden_size=hidden_size,
                num_layers=num_layers,
                batch_first=True,
                dropout=0.2 if num_layers > 1 else 0.0,
            )
            self.head = nn.Linear(hidden_size, 1)

        def forward(self, x: Any) -> Any:
            # x shape: (batch, seq_len, input_size)
            out, _ = self.lstm(x)
            return self.head(out[:, -1, :])  # 取最后一步

    return LSTMRegressor()


# ---- 主类 --------------------------------------------------------------


_SEQ_LEN = 12  # 用过去 12 个月预测下个月
_BATCH_SIZE = 16
_EPOCHS = 100
_PATIENCE = 15  # early stopping
_LR = 1e-3


class LSTMForecaster:
    """多变量 LSTM. 退化策略: torch 不可用时 fit/predict 都直接抛."""

    __slots__ = (
        "_climatology_by_month",
        "_model",
        "_recent_features",
        "_residual_std",
        "_x_mean",
        "_x_std",
        "_y_mean",
        "_y_std",
    )

    def __init__(self) -> None:
        self._model: Any = None  # torch.nn.Module
        self._x_mean: np.ndarray | None = None
        self._x_std: np.ndarray | None = None
        self._y_mean: float = 0.0
        self._y_std: float = 1.0
        self._residual_std: float = 0.0
        self._climatology_by_month: dict[int, float] = {}
        self._recent_features: np.ndarray | None = None  # shape (SEQ_LEN, n_features)

    # ---- 可用性 --------------------------------------------------------

    @staticmethod
    def is_available() -> bool:
        """torch 是否已装. EnsembleForecaster 看这个决定是否纳入."""
        return _torch_available()

    # ---- 训练 ----------------------------------------------------------

    def fit(self, fm: FeatureMatrix) -> ForecastMetrics:
        if not _torch_available():
            raise RuntimeError(
                "LSTMForecaster requires PyTorch but it is not installed. "
                "Install with: pip install torch",
            )
        import torch

        X_arr = fm.X.to_numpy().astype(np.float32)
        y_arr = fm.y.to_numpy().astype(np.float32)

        n = len(y_arr)
        if n < _SEQ_LEN + 6:
            raise ValueError(
                f"LSTM needs at least {_SEQ_LEN + 6} months of data, got {n}",
            )

        # 标准化
        self._x_mean = X_arr.mean(axis=0)
        self._x_std = X_arr.std(axis=0) + 1e-8
        X_norm = (X_arr - self._x_mean) / self._x_std

        self._y_mean = float(y_arr.mean())
        self._y_std = float(y_arr.std() + 1e-8)
        y_norm = (y_arr - self._y_mean) / self._y_std

        # 构造序列: 每个样本 = 过去 SEQ_LEN 个月的特征向量 → 第 SEQ_LEN+1 个月的 y
        X_seq: list[np.ndarray] = []
        y_seq: list[float] = []
        for i in range(n - _SEQ_LEN):
            X_seq.append(X_norm[i : i + _SEQ_LEN])
            y_seq.append(y_norm[i + _SEQ_LEN])
        X_t = np.stack(X_seq).astype(np.float32)  # (N, SEQ_LEN, n_features)
        y_t = np.array(y_seq, dtype=np.float32)

        # 时间顺序分割 (后 20% 作 val)
        n_samples = len(y_t)
        split = max(int(n_samples * 0.8), n_samples - 12)
        X_tr, X_va = X_t[:split], X_t[split:]
        y_tr, y_va = y_t[:split], y_t[split:]

        # 训练
        self._model = _make_lstm_module(input_size=X_arr.shape[1])
        criterion = torch.nn.MSELoss()
        optimizer = torch.optim.Adam(self._model.parameters(), lr=_LR)

        X_tr_t = torch.from_numpy(X_tr)
        y_tr_t = torch.from_numpy(y_tr).unsqueeze(-1)
        X_va_t = torch.from_numpy(X_va) if len(X_va) else None
        y_va_t = torch.from_numpy(y_va).unsqueeze(-1) if len(y_va) else None

        best_val_loss = float("inf")
        no_improve = 0
        for _epoch in range(_EPOCHS):
            self._model.train()
            # mini-batch
            perm = np.random.permutation(len(X_tr_t))
            for start in range(0, len(perm), _BATCH_SIZE):
                idx = perm[start : start + _BATCH_SIZE]
                Xb = X_tr_t[idx]
                yb = y_tr_t[idx]
                optimizer.zero_grad()
                pred = self._model(Xb)
                loss = criterion(pred, yb)
                loss.backward()
                optimizer.step()

            # validation
            if X_va_t is not None:
                self._model.eval()
                with torch.no_grad():
                    val_pred = self._model(X_va_t)
                    val_loss = criterion(val_pred, y_va_t).item()
                if val_loss < best_val_loss - 1e-6:
                    best_val_loss = val_loss
                    no_improve = 0
                else:
                    no_improve += 1
                if no_improve >= _PATIENCE:
                    break

        # 评估 (反标准化到原尺度)
        self._model.eval()
        with torch.no_grad():
            y_tr_pred_norm = self._model(X_tr_t).squeeze(-1).numpy()
        y_tr_pred = y_tr_pred_norm * self._y_std + self._y_mean
        y_tr_orig = y_tr * self._y_std + self._y_mean
        train_rmse = _safe_rmse(y_tr_orig, y_tr_pred)

        if X_va_t is not None and len(y_va) > 0:
            with torch.no_grad():
                y_va_pred_norm = self._model(X_va_t).squeeze(-1).numpy()
            y_va_pred = y_va_pred_norm * self._y_std + self._y_mean
            y_va_orig = y_va * self._y_std + self._y_mean
            val_rmse = _safe_rmse(y_va_orig, y_va_pred)
            val_nse = _safe_nse(y_va_orig, y_va_pred)
            val_kge = _safe_kge(y_va_orig, y_va_pred)
            self._residual_std = (
                float(np.std(y_va_orig - y_va_pred, ddof=1)) if len(y_va_orig) > 1 else 0.0
            )
        else:
            val_rmse = train_rmse
            val_nse = _safe_nse(y_tr_orig, y_tr_pred)
            val_kge = _safe_kge(y_tr_orig, y_tr_pred)
            self._residual_std = (
                float(np.std(y_tr_orig - y_tr_pred, ddof=1)) if len(y_tr_orig) > 1 else 0.0
            )

        self._climatology_by_month = dict(fm.climatology_by_month)
        # 保存最后 SEQ_LEN 个月的特征 (标准化后), 预测时滚动用
        self._recent_features = X_norm[-_SEQ_LEN:].copy()

        return ForecastMetrics(
            train_rmse=train_rmse,
            val_rmse=val_rmse,
            val_nse=val_nse,
            val_kge=val_kge,
            n_train_samples=int(split),
            n_val_samples=int(n_samples - split),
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
        future_features: list[np.ndarray] | None = None,
    ) -> StationForecast:
        """从 (from_year, from_month) 滚动预测.

        每步预测会把"预测出的 q + 假设的未来 p"塞回序列, 形成下一步的输入.
        如果 future_features 提供 (N 个 9-D 向量), 则用它替代滚动假设.
        """
        if not _torch_available():
            raise RuntimeError("LSTMForecaster: torch not available")
        if self._model is None or self._recent_features is None:
            raise RuntimeError("LSTMForecaster: fit() must be called before predict()")
        import torch

        current_seq = self._recent_features.copy()  # (SEQ_LEN, n_features), normalized

        points: list[ForecastPoint] = []
        for lead in range(1, horizon_months + 1):
            target_year, target_month = _advance(from_year, from_month, lead)

            # 推一次
            x_input = torch.from_numpy(current_seq[None, :, :].astype(np.float32))
            self._model.eval()
            with torch.no_grad():
                pred_norm = float(self._model(x_input).item())
            pred = pred_norm * self._y_std + self._y_mean
            pred = max(0.0, pred)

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

            # 滚动: 构造下一步的特征向量 (用 climatology 估计未来降水)
            if future_features and lead - 1 < len(future_features):
                next_feat = future_features[lead - 1]
            else:
                # 从 climatology 构造 (简化版 - 各特征用各月历史均值)
                next_feat_raw = self._recent_features[-1].copy()  # fallback: 用上月
                # 把 lag_q_1 更新成刚预测的值 (已标准化空间)
                # FEATURE_COLS[0] = "lag_q_1"
                next_feat_raw[0] = pred_norm
                next_feat = next_feat_raw

            current_seq = np.concatenate([current_seq[1:], next_feat[None, :]], axis=0)

        return StationForecast(
            stcd=stcd,
            stnm=stnm,
            river=river,
            forecast_made_at_year=from_year,
            forecast_made_at_month=from_month,
            method=METHOD_LSTM,
            points=tuple(points),
            metrics=metrics,
        )
