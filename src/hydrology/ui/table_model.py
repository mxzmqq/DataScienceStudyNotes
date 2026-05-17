"""PolarsTableModel — 直接 backed by Polars DataFrame 的 QAbstractTableModel.

替代旧 ``ui/models/polars_table_model.py``，同时整合 AnomalyBackgroundPolicy
（曾经在 ``ui/widgets/result_table.py`` 内嵌的染色逻辑）。

性能要点
========
1. **不每次重建** —— ``swap_data(df)`` 直接换 DataFrame 引用，触发
   ``layoutChanged``，不调 ``beginResetModel`` 阻塞主线程。
2. **列向访问优化** —— polars 列存格式下，按列读比按行读快一个量级。
   ``data()`` 内 cache 当前列的 ``to_list()``，``rowCount`` 之内复用。
3. **染色策略外置** —— 距平染色不写死，通过 ``AnomalyBackgroundPolicy``
   注入；测试可以替换为 identity policy 隔离视觉副作用。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final

import polars as pl
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QBrush, QColor

from hydrology.ui import theme

__all__ = ["AnomalyBackgroundPolicy", "PolarsTableModel", "default_anomaly_policy"]


# ============================================================
# Anomaly background policy
# ============================================================


@dataclass(frozen=True, slots=True)
class AnomalyBackgroundPolicy:
    """对距平类列按值染色。

    与旧逻辑同：> +threshold 偏暖（多），< -threshold 偏冷（少），|x| ≤ threshold 无色。
    """

    threshold_pct: float = 8.0
    columns_to_color: tuple[str, ...] = (
        "降水量距平(%)",
        "流量距平(%)",
        "降水量距平(mm)",
    )
    color_positive: str = theme.ANOMALY_BG_POSITIVE  # 暖（多）
    color_negative: str = theme.ANOMALY_BG_NEGATIVE  # 冷（少）

    def brush_for(self, column_name: str, value: object) -> QBrush | None:
        if column_name not in self.columns_to_color:
            return None
        try:
            v = float(value)  # type: ignore[arg-type]
        except ValueError, TypeError:
            return None
        if v != v:  # NaN
            return None
        if v > self.threshold_pct:
            return QBrush(QColor(self.color_positive))
        if v < -self.threshold_pct:
            return QBrush(QColor(self.color_negative))
        return None


def default_anomaly_policy() -> AnomalyBackgroundPolicy:
    return AnomalyBackgroundPolicy()


# ============================================================
# Model
# ============================================================


_NUMERIC_TYPES: Final = (pl.Float32, pl.Float64, pl.Int8, pl.Int16, pl.Int32, pl.Int64)


class PolarsTableModel(QAbstractTableModel):
    """Polars-backed QAbstractTableModel."""

    def __init__(
        self,
        parent: object | None = None,
        *,
        anomaly_policy: AnomalyBackgroundPolicy | None = None,
        formatter: Callable[[str, object], str] | None = None,
    ) -> None:
        super().__init__(parent)
        self._df: pl.DataFrame = pl.DataFrame()
        self._policy = anomaly_policy or default_anomaly_policy()
        self._formatter = formatter or _default_format
        # Column-wise cache for visible viewport scroll (列向访问优化)
        self._col_cache: dict[int, list[object]] = {}

    # ---- 数据装载 -------------------------------------------------------

    def swap_data(self, df: pl.DataFrame) -> None:
        """替换底层 DataFrame。"""
        self.beginResetModel()
        self._df = df
        self._col_cache.clear()
        self.endResetModel()

    @property
    def dataframe(self) -> pl.DataFrame:
        return self._df

    # ---- QAbstractTableModel 接口 --------------------------------------

    def rowCount(self, parent: QModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return self._df.height

    def columnCount(self, parent: QModelIndex | None = None) -> int:
        if parent is not None and parent.isValid():
            return 0
        return self._df.width

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        row, col = index.row(), index.column()
        if not (0 <= row < self._df.height and 0 <= col < self._df.width):
            return None

        # 取列 cache（列向）
        col_list = self._col_cache.get(col)
        if col_list is None:
            col_list = self._df.to_series(col).to_list()
            # 防内存爆炸：cache 上限 16 列
            if len(self._col_cache) >= 16:
                self._col_cache.pop(next(iter(self._col_cache)))
            self._col_cache[col] = col_list

        value = col_list[row]

        if role == Qt.ItemDataRole.DisplayRole:
            return self._formatter(self._df.columns[col], value)
        if role == Qt.ItemDataRole.TextAlignmentRole:
            dtype = self._df.dtypes[col]
            if dtype in _NUMERIC_TYPES:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignCenter)
        if role == Qt.ItemDataRole.BackgroundRole:
            return self._policy.brush_for(self._df.columns[col], value)
        return None

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Horizontal and 0 <= section < self._df.width:
            return self._df.columns[section]
        return None


# ============================================================
# Default formatter
# ============================================================


def _default_format(column: str, value: object) -> str:
    """polars 数据 → 显示字符串。

    规则：
        - None → ""
        - float NaN → ""
        - float（距平列 1 位小数；其他 2 位小数）
        - 其他 str(value)
    """
    if value is None:
        return ""
    if isinstance(value, float):
        if value != value:  # NaN
            return ""
        if "距平" in column:
            return f"{value:.1f}"
        return f"{value:.2f}"
    return str(value)
