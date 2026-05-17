"""月径流预测服务 - 多模型集成 (Climatology + PRR + LSTM).

公共入口:
    ForecastService — 顶层编排, app.py 实例化
    ForecastRequest — UI → Service 的请求 DTO

子模型 (一般不直接用, 由 Service 内部调度):
    ClimatologyForecaster
    PRRForecaster
    LSTMForecaster (torch 可选)
    EnsembleForecaster
"""

from __future__ import annotations

from hydrology.services.forecast.climatology import ClimatologyForecaster
from hydrology.services.forecast.data_source import MonthlySeriesProvider
from hydrology.services.forecast.ensemble import EnsembleForecaster
from hydrology.services.forecast.features import FEATURE_COLS, FeatureMatrix, build_feature_matrix
from hydrology.services.forecast.lstm import LSTMForecaster
from hydrology.services.forecast.prr import PRRForecaster
from hydrology.services.forecast.service import ForecastRequest, ForecastService

__all__ = [
    "FEATURE_COLS",
    "ClimatologyForecaster",
    "EnsembleForecaster",
    "FeatureMatrix",
    "ForecastRequest",
    "ForecastService",
    "LSTMForecaster",
    "MonthlySeriesProvider",
    "PRRForecaster",
    "build_feature_matrix",
]
