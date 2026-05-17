"""MainWindow —— 基于 qfluentwidgets ``FluentWindow``.

布局
====

    ┌──[FluentWindow 自带 titlebar]─────────────────────────────┐
    │  🏔️ 青海水情桌面系统           [☀️] [_] [□] [×]            │
    ├──┬────────────────────────────────────────────────────────┤
    │🏠│  分析 — 参数面板 + 结果表                              │
    │📊│  图表 — 距平柱状图 + 青海湖水位                          │
    │📁│  报告 — 报告导出状态                                    │
    │🔄│  对比 — 对比配置                                        │
    │📈│  预测 — ForecastForm                                    │
    │  │                                                         │
    │⚙ │                                                         │
    └──┴────────────────────────────────────────────────────────┘

每个 sub-interface 是一个独立 QWidget，挂到 NavigationInterface 上。
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from loguru import logger
from PySide6.QtCore import QDate, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    DateEdit,
    FluentWindow,
    InfoBar,
    InfoBarPosition,
    Pivot,
    PrimaryPushButton,
    PushButton,
    SubtitleLabel,
)
from qfluentwidgets import (
    FluentIcon as FIF,
)

from hydrology.core.observability import current_trace_id
from hydrology.ui.error_handler import ErrorHandler
from hydrology.ui.widgets import (
    AnomalyBarChart,
    ForecastForm,
    LakeLineChart,
    QueryForm,
    ResultTable,
)

if TYPE_CHECKING:
    from hydrology.app import AppContext
    from hydrology.core.models import AnalysisResult, ForecastBatchResult


__all__ = ["MainWindow"]


# ============================================================
# 各 sub-interface
# ============================================================


class AnalysisInterface(QWidget):
    """分析视图：参数面板 + Pivot（表格/图表）+ 结果区。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("analysis_interface")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(16)

        # 页面标题
        lay.addWidget(SubtitleLabel("分析视图", self))

        # 参数面板
        self.query_form = QueryForm(self)
        lay.addWidget(self.query_form)

        # 结果 Pivot（表格 / 图表）— 用 currentItemChanged(str) 信号
        self.pivot = Pivot(self)
        self.pivot.addItem(routeKey="table", text="数据表")
        self.pivot.addItem(routeKey="anomaly", text="距平柱状图")
        self.pivot.addItem(routeKey="lake", text="青海湖水位")
        self.pivot.setCurrentItem("table")
        self.pivot.currentItemChanged.connect(self._switch_view)
        lay.addWidget(self.pivot)

        # 结果 Stacked
        self.result_stack = QStackedWidget(self)

        # 空状态卡片
        empty_card = CardWidget(self)
        empty_lay = QVBoxLayout(empty_card)
        empty_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_lay.setSpacing(8)
        empty_lay.addWidget(SubtitleLabel("暂无数据"), alignment=Qt.AlignmentFlag.AlignCenter)
        empty_lay.addWidget(
            BodyLabel("选择参数后点击「查询」按钮"), alignment=Qt.AlignmentFlag.AlignCenter
        )
        self._empty_card = empty_card

        # 表格+图表的 stack
        self._content_stack = QStackedWidget(self)
        self.result_table = ResultTable(self)
        self.anomaly_chart = AnomalyBarChart(self)
        self.lake_chart = LakeLineChart(self)
        self._content_stack.addWidget(self.result_table)
        self._content_stack.addWidget(self.anomaly_chart)
        self._content_stack.addWidget(self.lake_chart)

        self.result_stack.addWidget(self._empty_card)
        self.result_stack.addWidget(self._content_stack)
        self.result_stack.setCurrentWidget(self._empty_card)
        lay.addWidget(self.result_stack, stretch=1)

    def _switch_view(self, route_key: str) -> None:
        idx = {"table": 0, "anomaly": 1, "lake": 2}.get(route_key)
        if idx is not None:
            self._content_stack.setCurrentIndex(idx)

    def update_from_result(self, result: "AnalysisResult") -> None:
        df = result.rain_flow_for_report
        if df is not None and not df.is_empty():
            self.result_table.polars_model.swap_data(df)
        self.anomaly_chart.update_from_result(result)
        self.lake_chart.update_from_result(result)
        self.result_stack.setCurrentWidget(self._content_stack)


class ReportInterface(QWidget):
    """报告视图：占位提示。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("report_interface")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(16)
        lay.addWidget(SubtitleLabel("报告生成", self))

        card = CardWidget(self)
        card_lay = QVBoxLayout(card)
        card_lay.setContentsMargins(24, 24, 24, 24)
        card_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        card_lay.setSpacing(12)
        card_lay.addWidget(
            SubtitleLabel("使用左侧「分析」页的「报告」按钮生成 DOCX 报告", card),
            alignment=Qt.AlignmentFlag.AlignCenter,
        )
        card_lay.addWidget(
            BodyLabel("报告会保存在 settings.toml 中配置的 output_dir", card),
            alignment=Qt.AlignmentFlag.AlignCenter,
        )
        lay.addWidget(card)
        lay.addStretch(1)


class ComparisonInterface(QWidget):
    """对比分析视图: 用户选 target_day → 调 ComparisonService.compare() → 表 + 导出."""

    # 信号: 上游 (MainWindow) 监听这些信号并派发
    compare_requested = Signal(object)  # target_day: date
    export_requested = Signal(object)  # ComparisonResult

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("comparison_interface")
        self._last_result: object | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(12)
        lay.addWidget(SubtitleLabel("对比分析", self))

        # 参数卡
        params = CardWidget(self)
        params_lay = QHBoxLayout(params)
        params_lay.setContentsMargins(16, 12, 16, 12)
        params_lay.setSpacing(8)

        today = QDate.currentDate()
        self._date_edit = DateEdit()
        self._date_edit.setDisplayFormat("yyyy-MM-dd")
        self._date_edit.setMinimumDate(QDate(2000, 1, 1))
        self._date_edit.setMaximumDate(today)
        self._date_edit.setDate(today)

        params_lay.addWidget(BodyLabel("对比日期"))
        params_lay.addWidget(self._date_edit)
        params_lay.addSpacing(12)
        params_lay.addWidget(CaptionLabel("将对比该日所在的：当日 / 当旬 / 当月", self))
        params_lay.addStretch(1)

        self._btn_run = PrimaryPushButton(FIF.SEARCH, "执行对比", params)
        self._btn_export = PushButton(FIF.SAVE, "导出 Excel", params)
        self._btn_export.setEnabled(False)
        self._btn_run.clicked.connect(self._emit_compare)
        self._btn_export.clicked.connect(self._emit_export)
        params_lay.addWidget(self._btn_run)
        params_lay.addWidget(self._btn_export)

        lay.addWidget(params)

        # 结果区
        self._stack = QStackedWidget(self)
        empty = CardWidget(self)
        empty_lay = QVBoxLayout(empty)
        empty_lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_lay.addWidget(SubtitleLabel("暂无对比结果"), alignment=Qt.AlignmentFlag.AlignCenter)
        empty_lay.addWidget(
            BodyLabel("选择日期后点击「执行对比」"), alignment=Qt.AlignmentFlag.AlignCenter
        )
        self._empty = empty
        self._table = ResultTable(self)
        self._stack.addWidget(self._empty)
        self._stack.addWidget(self._table)
        self._stack.setCurrentWidget(self._empty)
        lay.addWidget(self._stack, stretch=1)

    def _emit_compare(self) -> None:
        py = self._date_edit.date().toPython()
        self.compare_requested.emit(py)

    def _emit_export(self) -> None:
        if self._last_result is not None:
            self.export_requested.emit(self._last_result)

    def update_from_result(self, result: object) -> None:
        """ComparisonResult 进来 → 显示 wide DataFrame."""
        self._last_result = result
        try:
            wide = result.wide  # type: ignore[attr-defined]
        except AttributeError:
            return
        if wide is None or wide.is_empty():
            self._stack.setCurrentWidget(self._empty)
            self._btn_export.setEnabled(False)
            return
        self._table.polars_model.swap_data(wide)
        self._stack.setCurrentWidget(self._table)
        self._btn_export.setEnabled(True)

    def set_busy(self, busy: bool) -> None:
        self._btn_run.setEnabled(not busy)

    def preset_date(self, py_date: object) -> None:
        """从 QueryForm 跳过来时, 预设目标日期."""
        from datetime import date as _date

        if isinstance(py_date, _date):
            self._date_edit.setDate(QDate(py_date.year, py_date.month, py_date.day))


class ForecastInterface(QWidget):
    """预测视图：内嵌 ForecastForm。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("forecast_interface")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.forecast_form = ForecastForm(self)
        lay.addWidget(self.forecast_form)


# ============================================================
# MainWindow
# ============================================================


class MainWindow(FluentWindow):
    """主窗体（继承 qfluentwidgets FluentWindow）。

    自带：
        - frameless 窗体 + 自定义 titlebar
        - 左侧 NavigationInterface
        - Mica/Acrylic 背景（Win11 22H2+）
        - 浅色/深色主题切换（跟随系统）
    """

    def __init__(self) -> None:
        super().__init__()
        self._ctx: "AppContext | None" = None
        self._last_result: "AnalysisResult | None" = None
        self._last_request: object | None = None

        self.setWindowTitle("青海水情桌面系统")
        self.resize(1280, 800)
        self.setMinimumSize(1024, 640)

        self._build_navigation()

    # ---- 装配 ---------------------------------------------------------

    def bind(self, ctx: "AppContext") -> None:
        self._ctx = ctx
        self._connect_signals()
        logger.info("MainWindow bound; trace={t}", t=current_trace_id())

    # ---- 导航构建 ----------------------------------------------------

    def _build_navigation(self) -> None:
        self.analysis_view = AnalysisInterface(self)
        self.report_view = ReportInterface(self)
        self.comparison_view = ComparisonInterface(self)
        self.forecast_view = ForecastInterface(self)

        self.addSubInterface(self.analysis_view, FIF.HOME, "分析")
        self.addSubInterface(self.report_view, FIF.DOCUMENT, "报告")
        self.addSubInterface(self.comparison_view, FIF.ALIGNMENT, "对比")
        self.addSubInterface(self.forecast_view, FIF.MARKET, "预测")

        # 底部
        self.navigationInterface.addSeparator()

    # ---- 信号接线 ----------------------------------------------------

    def _connect_signals(self) -> None:
        assert self._ctx is not None

        # QueryForm
        qf = self.analysis_view.query_form
        qf.requested.connect(self._on_query)
        qf.cancel_requested.connect(self._ctx.query_vm.cancel)
        qf.export_excel_requested.connect(self._on_export_excel)
        qf.export_report_requested.connect(self._on_export_report)
        qf.export_comparison_requested.connect(self._on_jump_to_comparison)

        # ComparisonInterface (新的真实交互)
        cv = self.comparison_view
        cv.compare_requested.connect(self._on_compare)
        cv.export_requested.connect(self._on_export_comparison)

        # ForecastForm
        ff = self.forecast_view.forecast_form
        ff.forecast_requested.connect(self._on_forecast)
        ff.cancel_requested.connect(self._ctx.forecast_vm.cancel)

        # QueryViewModel
        qvm = self._ctx.query_vm
        qvm.started.connect(self._on_query_started)
        qvm.succeeded.connect(self._on_query_succeeded)
        qvm.failed.connect(self._on_query_failed)
        qvm.cancelled.connect(lambda: self._info("已取消", "查询已取消"))

        # ForecastViewModel
        fvm = self._ctx.forecast_vm
        fvm.succeeded.connect(self._on_forecast_succeeded)
        fvm.failed.connect(self._on_query_failed)

        # ExportDispatcher
        ed = self._ctx.export_dispatcher
        ed.export_started.connect(lambda act: self._info("导出中", f"正在导出 {act}…"))
        ed.export_succeeded.connect(self._on_export_succeeded)
        ed.export_failed.connect(self._on_export_failed)

    # ---- 槽 ----------------------------------------------------------

    def _on_query(self, req: object) -> None:
        assert self._ctx is not None
        self._last_request = req
        self.analysis_view.query_form.set_busy(True)
        self._ctx.query_vm.dispatch(req)  # type: ignore[arg-type]

    def _on_forecast(self, req: object) -> None:
        assert self._ctx is not None
        self.forecast_view.forecast_form.set_busy(True)
        self._ctx.forecast_vm.dispatch(req)
        # 切到预测视图
        self.stackedWidget.setCurrentWidget(self.forecast_view)

    def _on_export_excel(self, req: object) -> None:
        assert self._ctx is not None
        if self._last_result is None:
            self._warn("请先执行一次查询", "导出 Excel 前需要先有数据")
            return
        # 弹保存对话框
        default_name = self._suggest_filename(self._last_result, "xlsx")
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "保存 Excel 文件",
            str(self._default_save_dir() / default_name),
            "Excel 文件 (*.xlsx);;所有文件 (*)",
        )
        if not path_str:
            return  # 用户取消
        self._ctx.export_dispatcher.export_excel(self._last_result, save_path=Path(path_str))

    def _on_export_report(self, req: object) -> None:
        assert self._ctx is not None
        if self._last_result is None:
            self._warn("请先执行一次查询", "导出报告前需要先有数据")
            return
        default_name = self._suggest_filename(self._last_result, "docx")
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "保存 Word 报告",
            str(self._default_save_dir() / default_name),
            "Word 文档 (*.docx);;所有文件 (*)",
        )
        if not path_str:
            return
        self._ctx.export_dispatcher.export_report(self._last_result, save_path=Path(path_str))

    def _on_jump_to_comparison(self, req: object) -> None:
        """从分析页「对比」按钮跳到对比视图. 把当前查询的代表日期预设过去."""
        # 切到对比页
        self.stackedWidget.setCurrentWidget(self.comparison_view)
        # 预设日期: 用当前请求的代表日 (time_range 的 start_date 或月首)
        try:
            tr = req.time_range  # type: ignore[attr-defined]
            from datetime import date

            if hasattr(tr, "start_date") and isinstance(tr.start_date, date):
                self.comparison_view.preset_date(tr.start_date)
            elif hasattr(tr, "year") and hasattr(tr, "start_month"):
                self.comparison_view.preset_date(date(tr.year, tr.start_month, 1))
        except AttributeError, TypeError:
            pass

    def _on_compare(self, target_day: object) -> None:
        """ComparisonInterface 触发 — 异步调 ComparisonService.compare(date)."""
        assert self._ctx is not None
        self.comparison_view.set_busy(True)

        from hydrology.core.observability import new_trace_id
        from hydrology.ui.workers import ComparisonWorker

        ctx = self._ctx
        tid = new_trace_id()

        def factory(seq: int, should_cancel) -> ComparisonWorker:  # type: ignore[no-untyped-def]
            worker = ComparisonWorker(
                seq,
                should_cancel,
                trace_id=tid,
                service=ctx.comparison_service,
                target_day=target_day,
            )
            worker.signals.finished.connect(self._on_compare_succeeded)
            worker.signals.error.connect(self._on_compare_failed)
            return worker

        ctx.orchestrator.submit(factory)

    def _on_compare_succeeded(self, _seq: int, result: object) -> None:
        self.comparison_view.set_busy(False)
        self.comparison_view.update_from_result(result)
        self._success("对比完成", "请点击「导出 Excel」保存结果")

    def _on_compare_failed(self, _seq: int, exc: object) -> None:
        self.comparison_view.set_busy(False)
        if isinstance(exc, BaseException):
            ErrorHandler.show(self, exc)

    def _on_export_comparison(self, result: object) -> None:
        """对比导出 — 用户在 ComparisonInterface 点「导出 Excel」, 弹保存对话框."""
        assert self._ctx is not None
        # 建议文件名: 用 result.target_date
        try:
            td = result.target_date  # type: ignore[attr-defined]
            default_name = f"{td.year}年{td.month}月{td.day}日_日_旬_月对比.xlsx"
        except AttributeError:
            default_name = "对比分析.xlsx"
        path_str, _ = QFileDialog.getSaveFileName(
            self,
            "保存对比分析",
            str(self._default_save_dir() / default_name),
            "Excel 文件 (*.xlsx);;所有文件 (*)",
        )
        if not path_str:
            return
        self._ctx.export_dispatcher.export_comparison(result, save_path=Path(path_str))

    # ---- 文件名/路径辅助 ---------------------------------------------

    def _default_save_dir(self) -> Path:
        """返回默认保存目录（settings 配置的 output_dir 或用户家目录）。"""
        if self._ctx is not None:
            try:
                d = Path(self._ctx.settings.paths.output_dir)
                d.mkdir(parents=True, exist_ok=True)
                return d
            except Exception:
                pass
        return Path.home()

    def _suggest_filename(
        self,
        result: "AnalysisResult",
        ext: str,
        *,
        prefix: str = "",
    ) -> str:
        """根据时段生成建议文件名：2021年7月水情报告.xlsx 等。"""
        tr = result.time_range
        label = tr.display_label.replace(" ", "_").replace("/", "-")
        return f"{prefix}{label}水情分析.{ext}"

    def _on_query_started(self, trace_id: str) -> None:
        self._info("查询中", f"trace={trace_id[:8]}…", duration=2000)

    def _on_query_succeeded(self, payload: object) -> None:
        result: "AnalysisResult" = payload  # type: ignore[assignment]
        self._last_result = result
        self.analysis_view.query_form.set_busy(False)
        self.analysis_view.update_from_result(result)
        rows = result.rain_flow_raw.height if result.rain_flow_raw is not None else 0
        self._success("查询完成", f"{result.time_range.display_label}（{rows} 条）")

    def _on_query_failed(self, exc: object) -> None:
        self.analysis_view.query_form.set_busy(False)
        self.forecast_view.forecast_form.set_busy(False)
        if isinstance(exc, BaseException):
            retry = None
            if self._last_request is not None and self._ctx is not None:
                req = self._last_request
                ctx = self._ctx

                def retry() -> None:  # type: ignore[no-redef]
                    ctx.query_vm.dispatch(req)  # type: ignore[arg-type]

            ErrorHandler.show(self, exc, retry=retry)

    def _on_forecast_succeeded(self, payload: object) -> None:
        result: "ForecastBatchResult" = payload  # type: ignore[assignment]
        self.forecast_view.forecast_form.set_busy(False)
        self.forecast_view.forecast_form.update_from_result(result)
        self._success("预测完成", f"成功 {result.success_count}/{result.total_count}")

    def _on_export_succeeded(self, action: str, payload: object) -> None:
        self._success(f"{action} 导出成功", str(payload))

    def _on_export_failed(self, action: str, exc: object) -> None:
        if isinstance(exc, BaseException):
            ErrorHandler.show(self, exc)

    # ---- InfoBar 辅助 -----------------------------------------------

    def _info(self, title: str, content: str, *, duration: int = 3000) -> None:
        InfoBar.info(
            title=title,
            content=content,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=duration,
            parent=self,
        )

    def _success(self, title: str, content: str, *, duration: int = 3000) -> None:
        InfoBar.success(
            title=title,
            content=content,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=duration,
            parent=self,
        )

    def _warn(self, title: str, content: str, *, duration: int = 3000) -> None:
        InfoBar.warning(
            title=title,
            content=content,
            isClosable=True,
            position=InfoBarPosition.TOP_RIGHT,
            duration=duration,
            parent=self,
        )

    # ---- 生命周期 ----------------------------------------------------

    def closeEvent(self, event) -> None:
        if self._ctx is not None:
            self._ctx.shutdown()
        super().closeEvent(event)
