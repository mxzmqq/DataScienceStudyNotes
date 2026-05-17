"""ResultTable — 基于 qfluentwidgets TableView + PolarsTableModel."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QWidget
from qfluentwidgets import TableView

from hydrology.ui.table_model import AnomalyBackgroundPolicy, PolarsTableModel

__all__ = ["ResultTable"]


class ResultTable(TableView):
    """Polars-backed 表，继承 qfluentwidgets TableView 享受 Fluent 样式。"""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        anomaly_policy: AnomalyBackgroundPolicy | None = None,
    ) -> None:
        super().__init__(parent)
        self._pl_model = PolarsTableModel(self, anomaly_policy=anomaly_policy)
        self.setModel(self._pl_model)

        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setAlternatingRowColors(True)

        h = self.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        h.setHighlightSections(False)
        h.setDefaultAlignment(Qt.AlignmentFlag.AlignCenter)
        self.verticalHeader().setVisible(False)

        # qfluentwidgets TableView 默认开启自定义样式，不需要 setShowGrid 等

    @property
    def polars_model(self) -> PolarsTableModel:
        return self._pl_model
