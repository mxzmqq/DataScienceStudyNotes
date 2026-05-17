"""ForecastForm — 月径流预测面板。"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Final

import polars as pl
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    ComboBox,
    PrimaryPushButton,
    PushButton,
    StrongBodyLabel,
    SubtitleLabel,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)

from hydrology.core.constants import ANOMALY_TARGET_STATIONS
from hydrology.core.models import (
    METHOD_CLIMATOLOGY,
    METHOD_ENSEMBLE,
    METHOD_LSTM,
    METHOD_PRR,
)
from hydrology.ui.widgets.result_table import ResultTable

if TYPE_CHECKING:
    from hydrology.core.models import ForecastBatchResult


__all__ = ["ForecastForm"]


_HORIZONS: Final = (
    ("提前 1 个月", 1),
    ("提前 3 个月", 3),
    ("提前 6 个月", 6),
    ("提前 12 个月", 12),
)

_METHODS: Final = (
    ("集成预测", METHOD_ENSEMBLE),
    ("PRR 多元回归", METHOD_PRR),
    ("LSTM 深度学习", METHOD_LSTM),
    ("历史同期均值", METHOD_CLIMATOLOGY),
)


class ForecastForm(QWidget):
    """月径流预测主面板。"""

    forecast_requested = Signal(object)
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        outer.addWidget(SubtitleLabel("月径流预测", self))

        # ---- 参数卡 ----
        params = CardWidget(self)
        params_lay = QVBoxLayout(params)
        params_lay.setContentsMargins(16, 12, 16, 12)
        params_lay.setSpacing(8)

        now = datetime.now()
        self._year = ComboBox()
        for y in range(2010, now.year + 2):
            self._year.addItem(f"{y} 年", userData=y)
        self._year.setCurrentText(f"{now.year} 年")

        self._month = ComboBox()
        for m in range(1, 13):
            self._month.addItem(f"{m} 月", userData=m)
        self._month.setCurrentIndex(now.month - 1)

        self._method = ComboBox()
        for label, val in _METHODS:
            self._method.addItem(label, userData=val)

        self._horizon = ComboBox()
        for label, val in _HORIZONS:
            self._horizon.addItem(label, userData=val)

        # 参数行
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(BodyLabel("起报年份"))
        row.addWidget(self._year)
        row.addSpacing(8)
        row.addWidget(BodyLabel("起报月份"))
        row.addWidget(self._month)
        row.addSpacing(8)
        row.addWidget(BodyLabel("预报模型"))
        row.addWidget(self._method)
        row.addSpacing(8)
        row.addWidget(BodyLabel("预报期"))
        row.addWidget(self._horizon)
        row.addStretch(1)
        params_lay.addLayout(row)

        # 站点多选
        params_lay.addWidget(StrongBodyLabel("目标站点（默认 10 站）", params))
        stations_grid = QGridLayout()
        stations_grid.setSpacing(8)
        self._station_checks: list[CheckBox] = []
        cols = 5
        for idx, name in enumerate(ANOMALY_TARGET_STATIONS):
            cb = CheckBox(name)
            cb.setChecked(True)
            r, c = divmod(idx, cols)
            stations_grid.addWidget(cb, r, c)
            self._station_checks.append(cb)
        params_lay.addLayout(stations_grid)

        # 操作行
        actions = QHBoxLayout()
        actions.setSpacing(8)
        btn_all = PushButton("全选", parent=params)
        btn_none = PushButton("清空", parent=params)
        btn_all.clicked.connect(lambda: [c.setChecked(True) for c in self._station_checks])
        btn_none.clicked.connect(lambda: [c.setChecked(False) for c in self._station_checks])
        actions.addWidget(btn_all)
        actions.addWidget(btn_none)
        actions.addStretch(1)

        self._btn_run = PrimaryPushButton(FIF.PLAY, "开始预测", params)
        self._btn_cancel = PushButton(FIF.CANCEL, "取消", params)
        self._btn_cancel.setVisible(False)
        self._btn_run.clicked.connect(self._emit_request)
        self._btn_cancel.clicked.connect(self.cancel_requested.emit)
        actions.addWidget(self._btn_run)
        actions.addWidget(self._btn_cancel)
        params_lay.addLayout(actions)

        outer.addWidget(params)

        # ---- 结果区 ----
        self._stack = QStackedWidget(self)
        self._empty_hint = CardWidget(self)
        hint_lay = QVBoxLayout(self._empty_hint)
        hint_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint_lay.addWidget(SubtitleLabel("暂无预测结果"), alignment=Qt.AlignmentFlag.AlignCenter)
        hint_lay.addWidget(
            CaptionLabel('选择参数后点"开始预测"'), alignment=Qt.AlignmentFlag.AlignCenter
        )
        self._table = ResultTable(self)
        self._stack.addWidget(self._empty_hint)
        self._stack.addWidget(self._table)
        outer.addWidget(self._stack, stretch=1)

    # ---- 信号 -------------------------------------------------------

    def _emit_request(self) -> None:
        from hydrology.services.forecast.service import ForecastRequest

        selected = [
            (str(i), cb.text(), "") for i, cb in enumerate(self._station_checks) if cb.isChecked()
        ]
        if not selected:
            return
        req = ForecastRequest(
            from_year=int(self._year.currentData()),
            from_month=int(self._month.currentData()),
            method=str(self._method.currentData()),
            horizon_months=int(self._horizon.currentData()),
            stations=tuple(selected),
            lookback_years=10,
        )
        self.forecast_requested.emit(req)

    def set_busy(self, busy: bool) -> None:
        self._btn_run.setEnabled(not busy)
        self._btn_cancel.setVisible(busy)

    def update_from_result(self, result: "ForecastBatchResult") -> None:
        rows: list[dict[str, object]] = []
        for sf in result.forecasts:
            row: dict[str, object] = {
                "站名": sf.stnm,
                "河流": sf.river,
                "模型": sf.method,
                "NSE": (sf.metrics.val_nse if sf.metrics else None),
            }
            for pt in sf.points:
                row[f"+{pt.leadtime_months}月 ({pt.year}-{pt.month:02d})"] = round(
                    pt.predicted_q, 1
                )
                row[f"+{pt.leadtime_months}月 距平%"] = round(pt.anomaly_pct, 1)
            rows.append(row)
        if not rows:
            self._stack.setCurrentWidget(self._empty_hint)
            return
        df = pl.DataFrame(rows)
        self._table.polars_model.swap_data(df)
        self._stack.setCurrentWidget(self._table)
