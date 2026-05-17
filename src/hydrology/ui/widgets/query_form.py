"""QueryForm — 紧凑横向参数面板，用 qfluentwidgets 实现。

设计要点
========
1. **紧凑**：所有参数挤在一张 CardWidget 内，不超过 220px 高度
2. **横向**：模式 SegmentedWidget 一行 + 参数一行 + 选项一行 + 按钮一行
3. **Fluent v2 原生**：用 qfluentwidgets 内置的 BodyLabel / ComboBox / PrimaryPushButton / CheckBox

信号契约
========
    requested(QueryRequest)
    cancel_requested()
    export_excel_requested(QueryRequest)
    export_report_requested(QueryRequest)
    export_comparison_requested(QueryRequest)
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Final

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import (
    QHBoxLayout,
    QSizePolicy,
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
    DateEdit,
    InfoBar,
    InfoBarPosition,
    PrimaryPushButton,
    PushButton,
    SegmentedWidget,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)

from hydrology.core.enums import DataForm, Dekad
from hydrology.core.exceptions import DataValidationError
from hydrology.core.models import QueryRequest
from hydrology.core.time_range import (
    AnyTimeRange,
    DateRange,
    DekadRange,
    MonthRange,
    WeekRange,
)

__all__ = ["QueryForm"]


# ---- 常量 -------------------------------------------------------------

_DEKAD_LABELS: Final = (("上旬", Dekad.UPPER), ("中旬", Dekad.MIDDLE), ("下旬", Dekad.LOWER))
_MODES: Final = (("按月", "month"), ("按旬", "dekad"), ("按周", "week"), ("按日期", "date"))


# ============================================================
# 子表单 — 每个对应一个 sealed TimeRange 类型
# ============================================================


class _BaseSubForm(QWidget):
    """基类：负责暴露 build_time_range()。"""

    def build_time_range(self) -> AnyTimeRange:
        raise NotImplementedError


def _year_combo(default: int | None = None) -> ComboBox:
    cb = ComboBox()
    current = datetime.now().year
    for y in range(2000, current + 1):
        cb.addItem(f"{y} 年", userData=y)
    cb.setCurrentText(f"{default or current} 年")
    return cb


def _month_combo(default: int = 1) -> ComboBox:
    cb = ComboBox()
    for m in range(1, 13):
        cb.addItem(f"{m} 月", userData=m)
    cb.setCurrentIndex(default - 1)
    return cb


def _dekad_combo() -> ComboBox:
    cb = ComboBox()
    for label, val in _DEKAD_LABELS:
        cb.addItem(label, userData=val)
    return cb


# ---- 按月 ---------------------------------------------------------------


class MonthSubForm(_BaseSubForm):
    def __init__(self) -> None:
        super().__init__()
        now = datetime.now()
        self._year = _year_combo()
        self._sm = _month_combo(now.month)
        self._em = _month_combo(now.month)
        self._multi = CheckBox("多月")
        self._em.setEnabled(False)
        self._multi.toggled.connect(self._on_multi)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(BodyLabel("年份"))
        lay.addWidget(self._year)
        lay.addSpacing(12)
        lay.addWidget(BodyLabel("起始月"))
        lay.addWidget(self._sm)
        lay.addSpacing(8)
        lay.addWidget(self._multi)
        lay.addWidget(BodyLabel("至"))
        lay.addWidget(self._em)
        lay.addStretch(1)

    def _on_multi(self, on: bool) -> None:
        self._em.setEnabled(on)
        if not on:
            self._em.setCurrentIndex(self._sm.currentIndex())

    def build_time_range(self) -> MonthRange:
        y = self._year.currentData()
        sm = self._sm.currentData()
        em = self._em.currentData() if self._multi.isChecked() else sm
        return MonthRange.from_raw(y, sm, em)


# ---- 按旬 ---------------------------------------------------------------


class DekadSubForm(_BaseSubForm):
    def __init__(self) -> None:
        super().__init__()
        now = datetime.now()
        self._year = _year_combo()
        self._sm = _month_combo(now.month)
        self._em = _month_combo(now.month)
        self._sd = _dekad_combo()
        self._ed = _dekad_combo()
        self._multi_m = CheckBox("多月")
        self._multi_d = CheckBox("多旬")
        self._em.setEnabled(False)
        self._ed.setEnabled(False)
        self._multi_m.toggled.connect(self._em.setEnabled)
        self._multi_d.toggled.connect(self._ed.setEnabled)

        row1 = QHBoxLayout()
        row1.setSpacing(8)
        row1.addWidget(BodyLabel("年份"))
        row1.addWidget(self._year)
        row1.addSpacing(12)
        row1.addWidget(BodyLabel("月"))
        row1.addWidget(self._sm)
        row1.addWidget(self._multi_m)
        row1.addWidget(BodyLabel("至"))
        row1.addWidget(self._em)
        row1.addStretch(1)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(BodyLabel("旬"))
        row2.addWidget(self._sd)
        row2.addWidget(self._multi_d)
        row2.addWidget(BodyLabel("至"))
        row2.addWidget(self._ed)
        row2.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        lay.addLayout(row1)
        lay.addLayout(row2)

    def build_time_range(self) -> DekadRange:
        y = self._year.currentData()
        sm = self._sm.currentData()
        em = self._em.currentData() if self._multi_m.isChecked() else sm
        sd = self._sd.currentData()
        ed = self._ed.currentData() if self._multi_d.isChecked() else sd
        return DekadRange.from_raw(y, sm, em, sd, ed)


# ---- 按周 ---------------------------------------------------------------


class WeekSubForm(_BaseSubForm):
    def __init__(self) -> None:
        super().__init__()
        today = QDate.currentDate()
        delta = today.dayOfWeek() - 1
        self._start = DateEdit()
        self._start.setDate(today.addDays(-delta))
        self._start.setMinimumDate(QDate(2000, 1, 1))
        self._start.setMaximumDate(today)
        self._start.setDisplayFormat("yyyy-MM-dd")

        self._hint = CaptionLabel()
        self._start.dateChanged.connect(self._update_hint)
        self._update_hint()

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(BodyLabel("起始日期"))
        lay.addWidget(self._start)
        lay.addSpacing(12)
        lay.addWidget(self._hint)
        lay.addStretch(1)

    def _update_hint(self) -> None:
        end = self._start.date().addDays(6)
        self._hint.setText(f"→ 至 {end.toString('yyyy-MM-dd')} （共 7 天）")

    def build_time_range(self) -> WeekRange:
        py = self._start.date().toPython()
        if not isinstance(py, date):
            raise DataValidationError(f"起始日期非法: {py!r}")
        return WeekRange(start_date=py)


# ---- 按日期 -------------------------------------------------------------


class DateSubForm(_BaseSubForm):
    def __init__(self) -> None:
        super().__init__()
        today = QDate.currentDate()
        self._start = DateEdit()
        self._start.setDisplayFormat("yyyy-MM-dd")
        self._start.setMinimumDate(QDate(2000, 1, 1))
        self._start.setMaximumDate(today)
        self._start.setDate(today.addMonths(-1))

        self._end = DateEdit()
        self._end.setDisplayFormat("yyyy-MM-dd")
        self._end.setMinimumDate(QDate(2000, 1, 1))
        self._end.setMaximumDate(today)
        self._end.setDate(today)

        self._span = CaptionLabel()
        self._start.dateChanged.connect(self._update_span)
        self._end.dateChanged.connect(self._update_span)
        self._update_span()

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)
        lay.addWidget(BodyLabel("起"))
        lay.addWidget(self._start)
        lay.addSpacing(8)
        lay.addWidget(BodyLabel("止"))
        lay.addWidget(self._end)
        lay.addSpacing(12)
        lay.addWidget(self._span)
        lay.addStretch(1)

    def _update_span(self) -> None:
        s, e = self._start.date(), self._end.date()
        days = s.daysTo(e) + 1
        warn = " ⚠ 超 2 年" if days > 366 * 2 else ""
        self._span.setText(f"共 {days} 天{warn}")

    def build_time_range(self) -> DateRange:
        s = self._start.date().toPython()
        e = self._end.date().toPython()
        if not isinstance(s, date) or not isinstance(e, date):
            raise DataValidationError(f"日期非法: {s!r} {e!r}")
        return DateRange(start_date=s, end_date=e)


# ============================================================
# QueryForm 主面板
# ============================================================


class QueryForm(CardWidget):
    """紧凑横向参数面板。

    布局（约 200px 高度）::

        ┌─CardWidget─────────────────────────────────────┐
        │ [按月] [按旬] [按周] [按日期]    SegmentedWidget │
        │ 年份 [2021▼] 起始月 [7▼] □多月 至 [_]            │
        │ □ 包含青海湖数据                                │
        │              [🔍 查询] [Excel] [报告] [对比]    │
        └────────────────────────────────────────────────┘
    """

    requested = Signal(object)
    cancel_requested = Signal()
    export_excel_requested = Signal(object)
    export_report_requested = Signal(object)
    export_comparison_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)

        # 子表单
        self._stack = QStackedWidget(self)
        self._month = MonthSubForm()
        self._dekad = DekadSubForm()
        self._week = WeekSubForm()
        self._date = DateSubForm()
        for w in (self._month, self._dekad, self._week, self._date):
            self._stack.addWidget(w)

        # 模式 SegmentedWidget — 用 currentItemChanged(str) 信号, 不用 onClick
        # (onClick 接 itemClicked(bool), 0 参 lambda 会因签名不符被 Qt 静默吃掉)
        self._segmented = SegmentedWidget(self)
        for label, key in _MODES:
            self._segmented.addItem(routeKey=key, text=label)
        self._segmented.setCurrentItem("month")
        self._segmented.currentItemChanged.connect(self._switch)

        # 选项 + 按钮
        self._qh_lake = CheckBox("包含青海湖数据", self)

        self._btn_query = PrimaryPushButton(FIF.SEARCH, "查询", self)
        self._btn_cancel = PushButton(FIF.CANCEL, "取消", self)
        self._btn_cancel.setVisible(False)
        self._btn_excel = PushButton(FIF.DOCUMENT, "Excel", self)
        self._btn_report = PushButton(FIF.SAVE, "报告", self)
        self._btn_compare = PushButton(FIF.ALIGNMENT, "对比", self)

        self._btn_query.clicked.connect(self._emit_request)
        self._btn_cancel.clicked.connect(self.cancel_requested.emit)
        self._btn_excel.clicked.connect(self._emit_excel)
        self._btn_report.clicked.connect(self._emit_report)
        self._btn_compare.clicked.connect(self._emit_compare)

        # 主布局
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 12, 16, 12)
        outer.setSpacing(8)

        outer.addWidget(self._segmented)
        outer.addWidget(self._stack)

        row_opts = QHBoxLayout()
        row_opts.setSpacing(8)
        row_opts.addWidget(self._qh_lake)
        row_opts.addStretch(1)
        row_opts.addWidget(self._btn_query)
        row_opts.addWidget(self._btn_cancel)
        row_opts.addWidget(self._btn_excel)
        row_opts.addWidget(self._btn_report)
        row_opts.addWidget(self._btn_compare)
        outer.addLayout(row_opts)

        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    # ---- 模式切换 -----------------------------------------------------

    def _switch(self, route_key: str) -> None:
        idx = {"month": 0, "dekad": 1, "week": 2, "date": 3}.get(route_key)
        if idx is not None:
            self._stack.setCurrentIndex(idx)

    # ---- 信号 ---------------------------------------------------------

    def _build_request(self) -> QueryRequest | None:
        try:
            current = self._stack.currentWidget()
            assert isinstance(current, _BaseSubForm)
            tr = current.build_time_range()
        except DataValidationError as exc:
            InfoBar.error(
                title="参数错误",
                content=str(exc),
                isClosable=True,
                position=InfoBarPosition.TOP,
                duration=4000,
                parent=self.window() or self,
            )
            return None
        return QueryRequest(
            time_range=tr,
            data_form=DataForm.FOR_REPORT,
            include_qh_lake=self._qh_lake.isChecked(),
        )

    def _emit_request(self) -> None:
        req = self._build_request()
        if req is not None:
            self.requested.emit(req)

    def _emit_excel(self) -> None:
        req = self._build_request()
        if req is not None:
            self.export_excel_requested.emit(req.replace_data_form(DataForm.EXPORT_TO_EXCEL))

    def _emit_report(self) -> None:
        req = self._build_request()
        if req is not None:
            self.export_report_requested.emit(req)

    def _emit_compare(self) -> None:
        req = self._build_request()
        if req is not None:
            self.export_comparison_requested.emit(req)

    # ---- MainWindow 控制 ---------------------------------------------

    def set_busy(self, busy: bool) -> None:
        for b in (self._btn_query, self._btn_excel, self._btn_report, self._btn_compare):
            b.setEnabled(not busy)
        self._btn_cancel.setVisible(busy)
