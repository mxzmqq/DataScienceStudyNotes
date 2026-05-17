"""ViewModel — MVVM 中间层。

QueryViewModel / ForecastViewModel 负责：

  · 接收 UI 的请求并发到 WorkerOrchestrator
  · 接收 worker 信号，过滤过期（seq 守卫）
  · 把 service 层结果转成 UI 友好的信号
  · 跟踪 trace_id 并 emit 出来供状态栏显示

UI 层（widgets）只 connect 这些信号，不直接调 service。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Signal

from hydrology.core.observability import new_trace_id

if TYPE_CHECKING:
    from hydrology.core.models import QueryRequest
    from hydrology.ui.controllers import WorkerOrchestrator
    from hydrology.ui.workers import WorkerSignals


__all__ = ["ForecastViewModel", "QueryViewModel"]


class QueryViewModel(QObject):
    """主查询的 VM。"""

    # UI 侧消费的信号
    started = Signal(str)  # trace_id
    progress = Signal(int)  # percent
    succeeded = Signal(object)  # AnalysisResult
    failed = Signal(object)  # Exception
    cancelled = Signal()
    cache_state = Signal(int, int)  # (size, maxsize)

    def __init__(
        self,
        *,
        orchestrator: "WorkerOrchestrator",
        service: object,  # CachedQueryService
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._orchestrator = orchestrator
        self._service = service

    # ---- 用户触发 ------------------------------------------------------

    def dispatch(self, request: "QueryRequest") -> int:
        """UI 点击\"开始查询\"时调。返回 seq 号。"""
        tid = new_trace_id()
        self.started.emit(tid)

        from hydrology.ui.workers import QueryWorker

        def factory(seq: int, should_cancel) -> "QueryWorker":  # type: ignore[no-untyped-def]
            worker = QueryWorker(
                seq,
                should_cancel,
                trace_id=tid,
                service=self._service,
                request=request,
            )
            self._connect(worker.signals)
            return worker

        return self._orchestrator.submit(factory)

    def cancel(self) -> None:
        self._orchestrator.cancel_all()

    # ---- 信号过滤 ------------------------------------------------------

    def _connect(self, signals: "WorkerSignals") -> None:
        signals.progress.connect(self._on_progress)
        signals.finished.connect(self._on_finished)
        signals.error.connect(self._on_error)
        signals.cancelled.connect(self._on_cancelled)

    def _on_progress(self, seq: int, percent: int) -> None:
        if self._orchestrator.is_current(seq):
            self.progress.emit(percent)

    def _on_finished(self, seq: int, payload: object) -> None:
        self._orchestrator.mark_done(seq)
        if self._orchestrator.is_current(seq):
            self.succeeded.emit(payload)
            # cache state 上报
            info = getattr(self._service, "info", None)
            if isinstance(info, dict):
                self.cache_state.emit(info.get("size", 0), info.get("maxsize", 0))

    def _on_error(self, seq: int, exc: object) -> None:
        self._orchestrator.mark_done(seq)
        if self._orchestrator.is_current(seq):
            self.failed.emit(exc)

    def _on_cancelled(self, seq: int) -> None:
        self._orchestrator.mark_done(seq)
        if self._orchestrator.is_current(seq):
            self.cancelled.emit()


class ForecastViewModel(QObject):
    """预测的 VM —— 模式同上。"""

    started = Signal(str)
    progress = Signal(int)
    succeeded = Signal(object)
    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        *,
        orchestrator: "WorkerOrchestrator",
        service: object,  # ForecastService
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._orchestrator = orchestrator
        self._service = service

    def dispatch(self, request: object) -> int:
        tid = new_trace_id()
        self.started.emit(tid)

        from hydrology.ui.workers import ForecastWorker

        def factory(seq: int, should_cancel) -> "ForecastWorker":  # type: ignore[no-untyped-def]
            worker = ForecastWorker(
                seq,
                should_cancel,
                trace_id=tid,
                service=self._service,
                request=request,
            )
            worker.signals.progress.connect(
                lambda s, p: self.progress.emit(p) if self._orchestrator.is_current(s) else None,
            )
            worker.signals.finished.connect(self._on_finished)
            worker.signals.error.connect(self._on_error)
            worker.signals.cancelled.connect(self._on_cancelled)
            return worker

        return self._orchestrator.submit(factory)

    def cancel(self) -> None:
        """请求取消当前活跃的预测任务。orchestrator 会标记所有活跃 worker 取消。"""
        self._orchestrator.cancel_all()

    def _on_finished(self, seq: int, payload: object) -> None:
        self._orchestrator.mark_done(seq)
        if self._orchestrator.is_current(seq):
            self.succeeded.emit(payload)

    def _on_error(self, seq: int, exc: object) -> None:
        self._orchestrator.mark_done(seq)
        if self._orchestrator.is_current(seq):
            self.failed.emit(exc)

    def _on_cancelled(self, seq: int) -> None:
        self._orchestrator.mark_done(seq)
        if self._orchestrator.is_current(seq):
            self.cancelled.emit()
