"""Worker — 后台任务统一基类 + 4 个具体实现.

合并自旧 ``ui/workers/{base,query_worker,report_worker,comparison_worker,forecast_worker}.py``。

设计点
======
1. **trace_id 跨线程传播** —— 主线程发起时 ``new_trace_id()``，传 ``tid`` 给
   worker；worker 在 ``run()`` 内 ``with_trace(tid)`` 恢复。
2. **seq 守卫** —— worker 持 ``my_seq``，发信号时带上；UI 收到信号比对
   ``orchestrator.is_current(seq)``，过期信号丢弃。
3. **协作式取消** —— ``should_cancel`` 是个 ``Callable[[], bool]``，所有耗时
   循环（forecast、SP、文件 IO）在循环顶部检查。
4. **异常不外抛** —— ``run()`` 顶层 ``try/except``，捕获后用 ``error`` 信号发出。

信号约定
========
    started   : (seq: int)
    progress  : (seq: int, percent: int)
    finished  : (seq: int, payload: object)   # payload 类型按 worker 各异
    error     : (seq: int, exc: BaseException)
    cancelled : (seq: int)
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

from loguru import logger
from PySide6.QtCore import QObject, QRunnable, Signal

from hydrology.core.observability import with_trace

if TYPE_CHECKING:
    from pathlib import Path

    from hydrology.core.models import AnalysisResult, QueryRequest


__all__ = [
    "BaseWorker",
    "ComparisonExportWorker",
    "ComparisonWorker",
    "ExcelWorker",
    "ForecastWorker",
    "QueryWorker",
    "ReportWorker",
    "WorkerSignals",
]


# ============================================================
# Signals — 单独 QObject，QRunnable 自身不能挂信号
# ============================================================


class WorkerSignals(QObject):
    started = Signal(int)
    progress = Signal(int, int)  # (seq, percent)
    finished = Signal(int, object)  # (seq, payload)
    error = Signal(int, object)  # (seq, exception)
    cancelled = Signal(int)


# ============================================================
# BaseWorker
# ============================================================


class BaseWorker(QRunnable):
    """所有 worker 的基类。"""

    def __init__(
        self,
        seq: int,
        should_cancel: Callable[[], bool],
        *,
        trace_id: str,
    ) -> None:
        super().__init__()
        self.seq = seq
        self._should_cancel = should_cancel
        self._trace_id = trace_id
        self.signals = WorkerSignals()

    # 子类只实现这个：
    def _execute(self) -> object:
        """子类的核心逻辑。返回值会作为 ``finished`` 信号 payload。"""
        raise NotImplementedError

    # 模板方法：固定 trace + 异常 + 取消 + 信号流程
    def run(self) -> None:
        with with_trace(self._trace_id):
            log = logger.bind(trace=self._trace_id, worker=type(self).__name__)
            self.signals.started.emit(self.seq)
            try:
                if self._should_cancel():
                    log.info("cancelled before start")
                    self.signals.cancelled.emit(self.seq)
                    return
                log.debug("worker run start")
                payload = self._execute()
                if self._should_cancel():
                    log.info("cancelled mid-execution; discarding payload")
                    self.signals.cancelled.emit(self.seq)
                    return
                log.debug("worker run ok")
                self.signals.finished.emit(self.seq, payload)
            except BaseException as exc:  # need to capture everything
                log.opt(exception=exc).error("worker raised")
                self.signals.error.emit(self.seq, exc)


# ============================================================
# QueryWorker — 主查询
# ============================================================


class QueryWorker(BaseWorker):
    def __init__(
        self,
        seq: int,
        should_cancel: Callable[[], bool],
        *,
        trace_id: str,
        service: object,  # CachedQueryService 注入
        request: "QueryRequest",
    ) -> None:
        super().__init__(seq, should_cancel, trace_id=trace_id)
        self._service = service
        self._request = request

    def _execute(self) -> "AnalysisResult":
        def progress(percent: int) -> None:
            if 0 <= percent <= 100:
                self.signals.progress.emit(self.seq, percent)

        return self._service.execute(self._request, progress=progress)  # type: ignore[attr-defined]


# ============================================================
# ReportWorker — DOCX 报告生成
# ============================================================


class ReportWorker(BaseWorker):
    def __init__(
        self,
        seq: int,
        should_cancel: Callable[[], bool],
        *,
        trace_id: str,
        builder: object,  # NativeReportBuilder
        request: object,  # ReportRequest
        save_path: "Path | None" = None,
    ) -> None:
        super().__init__(seq, should_cancel, trace_id=trace_id)
        self._builder = builder
        self._request = request
        self._save_path = save_path

    def _execute(self) -> "Path":
        result = self._builder.build(self._request)  # type: ignore[attr-defined]
        # NativeReportBuilder.build() 返回 tuple[Path, ...] — 取第一个 (A3_MONTHLY 报告)
        # 兼容：若实现回退返回单个 Path
        if isinstance(result, tuple):
            if not result:
                raise RuntimeError("报告生成返回空文件列表")
            generated = result[0]
        else:
            generated = result
        # 用户选了路径 → 搬到目标
        if self._save_path is not None and generated is not None:
            import shutil
            from pathlib import Path as _Path

            target = _Path(self._save_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(generated), str(target))
            return target
        return generated  # type: ignore[no-any-return]


# ============================================================
# ComparisonWorker — 运行日/旬/月对比
# ============================================================


class ComparisonWorker(BaseWorker):
    """后台运行 ``ComparisonService.compare(date)``，返回 ``ComparisonResult``。"""

    def __init__(
        self,
        seq: int,
        should_cancel: Callable[[], bool],
        *,
        trace_id: str,
        service: object,  # ComparisonService
        target_day: object,  # datetime.date
    ) -> None:
        super().__init__(seq, should_cancel, trace_id=trace_id)
        self._service = service
        self._target_day = target_day

    def _execute(self) -> object:
        return self._service.compare(self._target_day)  # type: ignore[attr-defined]


# ============================================================
# ComparisonExportWorker — 把 ComparisonResult 导出为 Excel
# ============================================================


class ComparisonExportWorker(BaseWorker):
    """后台把 ``ComparisonResult`` 写成 Excel 文件并返回 Path。"""

    def __init__(
        self,
        seq: int,
        should_cancel: Callable[[], bool],
        *,
        trace_id: str,
        factory: object,  # ComparisonExportFactory
        result: object,  # ComparisonResult
        output_root: "Path",
        save_path: "Path | None" = None,
    ) -> None:
        super().__init__(seq, should_cancel, trace_id=trace_id)
        self._factory = factory
        self._result = result
        self._output_root = output_root
        self._save_path = save_path

    def _execute(self) -> "Path":
        from hydrology.services.comparison import ComparisonExportRequest

        req = ComparisonExportRequest(
            result=self._result,  # type: ignore[arg-type]
            output_root=self._output_root,
        )
        generated = self._factory.export(req)  # type: ignore[attr-defined]
        if self._save_path is not None and generated is not None:
            import shutil
            from pathlib import Path as _Path

            target = _Path(self._save_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(generated), str(target))
            return target
        return generated  # type: ignore[no-any-return]


# ============================================================
# ForecastWorker — ML 月径流预测
# ============================================================


class ForecastWorker(BaseWorker):
    def __init__(
        self,
        seq: int,
        should_cancel: Callable[[], bool],
        *,
        trace_id: str,
        service: object,  # ForecastService
        request: object,  # ForecastRequest
    ) -> None:
        super().__init__(seq, should_cancel, trace_id=trace_id)
        self._service = service
        self._request = request

    def _execute(self) -> object:
        def progress(done: int, total: int, station: str) -> None:
            pct = int(done / max(total, 1) * 100)
            self.signals.progress.emit(self.seq, pct)

        return self._service.forecast_batch(  # type: ignore[attr-defined]
            self._request,
            progress=progress,
            should_cancel=self._should_cancel,
        )


# ============================================================
# ExcelWorker — Excel 导出 (走 worker 避免主线程 IO 阻塞)
# ============================================================


class ExcelWorker(BaseWorker):
    """从 AnalysisResult 生成 Excel 文件并返回 Path."""

    def __init__(
        self,
        seq: int,
        should_cancel: Callable[[], bool],
        *,
        trace_id: str,
        factory: object,  # ExcelExportFactory 注入
        result: object,  # AnalysisResult
        output_root: "Path",
        save_path: "Path | None" = None,
    ) -> None:
        super().__init__(seq, should_cancel, trace_id=trace_id)
        self._factory = factory
        self._result = result
        self._output_root = output_root
        self._save_path = save_path

    def _execute(self) -> "Path":
        from hydrology.services.excel import ExcelExportRequest

        req = ExcelExportRequest(
            result=self._result,  # type: ignore[arg-type]
            output_root=self._output_root,
        )
        generated = self._factory.export(req)  # type: ignore[attr-defined]
        # 用户指定路径 → 搬到目标
        if self._save_path is not None and generated is not None:
            import shutil
            from pathlib import Path as _Path

            target = _Path(self._save_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(generated), str(target))
            return target
        return generated  # type: ignore[no-any-return]
