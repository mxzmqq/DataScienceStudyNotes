"""UI 控制器 — 三个职责分离的服务对象。

    ThemeController      — qfluentwidgets 主题切换（极简，1 行 setTheme）
    WorkerOrchestrator   — QThreadPool 提交 / 取消 / seq 守卫 / 信号路由
    ExportDispatcher     — Excel / DOCX / 对比 导出统一入口

依赖 qfluentwidgets 提供的 setTheme(Theme.AUTO/LIGHT/DARK)，不再
自建 QSS / token 系统。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Literal

from loguru import logger
from PySide6.QtCore import QObject, QThreadPool, Signal
from qfluentwidgets import Theme, setTheme, setThemeColor

from hydrology.core.observability import current_trace_id
from hydrology.ui import theme

if TYPE_CHECKING:
    from pathlib import Path

    from PySide6.QtCore import QRunnable
    from PySide6.QtWidgets import QMainWindow

    from hydrology.core.models import AnalysisResult


__all__ = ["ExportDispatcher", "ThemeController", "ThemeMode", "WorkerOrchestrator"]


ThemeMode = Literal["auto", "light", "dark"]


# ============================================================
# ThemeController — qfluentwidgets 包装
# ============================================================


class ThemeController(QObject):
    """主题切换。

    qfluentwidgets 自带 Theme.AUTO 跟随系统、Mica/Acrylic（FluentWindow 内置）、
    light/dark 控件样式自动切换。所以这里几乎不做事。
    """

    theme_changed = Signal(str)

    def __init__(self, window: "QMainWindow", *, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._window = window
        self._mode: ThemeMode = "auto"

    def apply_initial(self) -> None:
        """启动时调一次：跟随系统主题 + 设品牌色。"""
        setTheme(Theme.AUTO)
        # 品牌色 Windows 11 默认蓝。lazy=False 立即重绘
        setThemeColor(theme.BRAND_PRIMARY, save=False, lazy=False)
        logger.bind(trace=current_trace_id()).info("theme initialized: AUTO")

    def force_mode(self, mode: ThemeMode) -> None:
        """UI 手动切换主题。"""
        self._mode = mode
        qt_theme = {"auto": Theme.AUTO, "light": Theme.LIGHT, "dark": Theme.DARK}[mode]
        setTheme(qt_theme)
        logger.bind(trace=current_trace_id()).info("theme set: {m}", m=mode)
        self.theme_changed.emit(mode)


# ============================================================
# WorkerOrchestrator — QThreadPool 派发
# ============================================================


class WorkerOrchestrator(QObject):
    """统一管理 QRunnable 提交、取消、seq 守卫。

    设计：
        - 每次 submit 返回 seq；后续信号必须 is_current(seq) 才生效
        - 避免旧请求结果污染新请求的 UI
        - 提供 cancel_all() 用户主动取消
    """

    def __init__(
        self,
        *,
        max_threads: int = 4,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max_threads)
        self._seq = 0
        self._active: set[int] = set()
        self._cancelled: set[int] = set()
        self._lock = threading.Lock()

    def submit(self, factory: "Callable[[int, Callable[[], bool]], QRunnable]") -> int:
        with self._lock:
            self._seq += 1
            seq = self._seq
            self._active.add(seq)

        def _cancel_check() -> bool:
            with self._lock:
                return seq in self._cancelled

        runnable = factory(seq, _cancel_check)
        self._pool.start(runnable)
        logger.bind(trace=current_trace_id()).debug("submitted seq={s}", s=seq)
        return seq

    def is_current(self, seq: int) -> bool:
        with self._lock:
            return seq == self._seq

    def cancel_all(self) -> None:
        with self._lock:
            self._cancelled.update(self._active)

    def mark_done(self, seq: int) -> None:
        with self._lock:
            self._active.discard(seq)
            self._cancelled.discard(seq)

    def wait_all(self, timeout_ms: int = 5000) -> bool:
        return self._pool.waitForDone(timeout_ms)


# ============================================================
# ExportDispatcher — Excel / DOCX / 对比 派发
# ============================================================


class ExportDispatcher(QObject):
    """导出统一入口 — Excel / DOCX / 对比.

    上游 (MainWindow) 用法::

        dispatcher.export_excel(last_result)
        dispatcher.export_succeeded.connect(lambda act, p: ...)
        dispatcher.export_failed.connect(lambda act, exc: ...)
    """

    export_started = Signal(str)
    export_succeeded = Signal(str, object)
    export_failed = Signal(str, object)

    def __init__(
        self,
        *,
        excel_factory: "object",
        report_builder: "object",
        comparison_export_factory: "object",
        output_root: "Path",
        orchestrator: WorkerOrchestrator,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._excel = excel_factory
        self._report = report_builder
        self._comparison_export = comparison_export_factory
        self._root = output_root
        self._orchestrator = orchestrator

    # ---- Excel -----------------------------------------------------------

    def export_excel(
        self,
        result: "AnalysisResult",
        *,
        save_path: "Path | None" = None,
    ) -> int:
        """Excel 导出.

        Args:
            result: 上次查询的结果.
            save_path: 用户指定的完整保存路径; None 时回落到 output_root + 自动文件名.
        """
        from hydrology.core.observability import new_trace_id
        from hydrology.infra.logging import audit
        from hydrology.ui.workers import ExcelWorker

        tid = new_trace_id()
        self.export_started.emit("excel")
        audit(
            "export_excel",
            params={
                "time_range": result.time_range.display_label,
                "save_path": str(save_path) if save_path else "(default)",
            },
        )

        def factory(seq: int, should_cancel) -> ExcelWorker:  # type: ignore[no-untyped-def]
            worker = ExcelWorker(
                seq,
                should_cancel,
                trace_id=tid,
                factory=self._excel,
                result=result,
                output_root=self._root,
                save_path=save_path,
            )
            self._connect_signals(worker.signals, "excel")
            return worker

        return self._orchestrator.submit(factory)

    # ---- DOCX 报告 -------------------------------------------------------

    def export_report(
        self,
        result: "AnalysisResult",
        *,
        save_path: "Path | None" = None,
    ) -> int:
        from hydrology.core.observability import new_trace_id
        from hydrology.infra.logging import audit
        from hydrology.ui.workers import ReportWorker

        tid = new_trace_id()
        self.export_started.emit("report")
        audit(
            "export_report",
            params={
                "time_range": result.time_range.display_label,
                "save_path": str(save_path) if save_path else "(default)",
            },
        )

        # 构造 ReportRequest — 需要 RainFlowAnalysis (从 result 算出来)
        try:
            from hydrology.services.analysis import RainFlowAnalyzer
            from hydrology.services.reporting.report_builder import ReportRequest

            analysis = RainFlowAnalyzer().analyze(result)
            output_root = save_path.parent if save_path else self._root
            req = ReportRequest(
                result=result,
                analysis=analysis,
                output_root=output_root,
            )
        except (ImportError, TypeError) as exc:
            # 回退到 result-only — 让 builder 抛真实错误
            from loguru import logger

            logger.warning("ReportRequest 构造失败, fallback: {e}", e=exc)
            req = result  # type: ignore[assignment]

        def factory(seq: int, should_cancel) -> ReportWorker:  # type: ignore[no-untyped-def]
            worker = ReportWorker(
                seq,
                should_cancel,
                trace_id=tid,
                builder=self._report,
                request=req,
                save_path=save_path,
            )
            self._connect_signals(worker.signals, "report")
            return worker

        return self._orchestrator.submit(factory)

    # ---- 对比分析 --------------------------------------------------------

    def export_comparison(
        self,
        result: object,
        *,
        save_path: "Path | None" = None,
    ) -> int:
        """把一个已算好的 ``ComparisonResult`` 导出为 Excel。"""
        from hydrology.core.observability import new_trace_id
        from hydrology.infra.logging import audit
        from hydrology.ui.workers import ComparisonExportWorker

        tid = new_trace_id()
        self.export_started.emit("comparison")
        audit(
            "export_comparison",
            params={
                "save_path": str(save_path) if save_path else "(default)",
            },
        )

        output_root = save_path.parent if save_path else self._root

        def factory(seq: int, should_cancel) -> ComparisonExportWorker:  # type: ignore[no-untyped-def]
            worker = ComparisonExportWorker(
                seq,
                should_cancel,
                trace_id=tid,
                factory=self._comparison_export,
                result=result,
                output_root=output_root,
                save_path=save_path,
            )
            self._connect_signals(worker.signals, "comparison")
            return worker

        return self._orchestrator.submit(factory)

    # ---- 信号桥接 --------------------------------------------------------

    def _connect_signals(self, signals: object, action: str) -> None:
        signals.finished.connect(  # type: ignore[attr-defined]
            lambda seq, payload: self._on_finished(seq, action, payload),
        )
        signals.error.connect(  # type: ignore[attr-defined]
            lambda seq, exc: self._on_failed(seq, action, exc),
        )

    def _on_finished(self, seq: int, action: str, payload: object) -> None:
        self._orchestrator.mark_done(seq)
        self.export_succeeded.emit(action, payload)

    def _on_failed(self, seq: int, action: str, exc: object) -> None:
        self._orchestrator.mark_done(seq)
        self.export_failed.emit(action, exc)
