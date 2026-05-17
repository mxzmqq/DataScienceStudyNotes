"""预测模块的数据源抽象。

模型层 (PRR / LSTM / Climatology / Ensemble) 通过 ``MonthlySeriesProvider``
Protocol 拿数据，不直接 import infra 层。这是 Clean Architecture 的依赖倒置：

  services/forecast (高层策略)
        │
        │  依赖
        ▼
  core.protocols.MonthlySeriesProvider  ◀──  实现于 infra/repositories
  (Protocol, 抽象)                            (具体, 调 SP 或 SELECT 表)

好处:
  - 模型可以单元测试 (用内存假实现注入)
  - SP / 表结构后期变化不波及模型层
  - 替换数据源 (csv / parquet / 远程 API) 一行不动模型代码

``MonthlySeriesProvider`` 的权威定义在 ``hydrology.core.protocols``；本模块
仅做 re-export，让 forecast 子包内部 import 路径更短，并避免协议双实现漂移。
"""

from __future__ import annotations

from hydrology.core.protocols import MonthlySeriesProvider

__all__ = ["MonthlySeriesProvider"]
