"""Composition root —— DI 装配 + main() 入口。

旧 ``bootstrap/`` 4 文件（container / repositories / services / ui）合并到这里。
扁平后总共 ~150 LOC，**一处看清完整依赖图**：

    Config ─→ ConnectionRegistry ─→ HydroRepository
                                  └→ MonthlyPanelRepository
                                       │
                                       ▼
                                  ForecastService
                                       │
    HydroRepository ─→ QueryService ─→ CachedQueryService
                                              │
                                              ▼
                                       QueryViewModel ── connect ──┐
    MonthlyPanelRepository ─→ ForecastService ─→ ForecastVM ──────┤
                                                                    │
                                                              MainWindow

入口：

    python -m hydrology
    或
    hydrology-app  (pyproject.toml console_scripts)
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from loguru import logger
from PySide6.QtWidgets import QApplication

from hydrology.config import Settings, load_settings
from hydrology.core.observability import global_metrics
from hydrology.infra import (
    ConnectionRegistry,
    HydroRepository,
    MonthlyPanelRepository,
    setup_logging,
)
from hydrology.services.query import CachedQueryService, QueryService
from hydrology.ui.controllers import (
    ExportDispatcher,
    ThemeController,
    WorkerOrchestrator,
)
from hydrology.ui.view_model import ForecastViewModel, QueryViewModel

if TYPE_CHECKING:
    from hydrology.ui.main_window import MainWindow


__all__ = ["AppContext", "build_context", "main"]


# ============================================================
# Context — 所有装配出来的对象集中持有
# ============================================================


class AppContext:
    """运行时所有依赖的容器。``MainWindow`` 持一个引用即可。"""

    __slots__ = (
        "_pool",
        "comparison_service",
        "export_dispatcher",
        "forecast_service",
        "forecast_vm",
        "hydro_repo",
        "monthly_repo",
        "orchestrator",
        "query_service",
        "query_vm",
        "settings",
        "theme",
    )

    def __init__(
        self,
        *,
        settings: Settings,
        pool: ThreadPoolExecutor,
        hydro_repo: HydroRepository,
        monthly_repo: MonthlyPanelRepository,
        query_service: CachedQueryService,
        forecast_service: object,
        comparison_service: object,
        orchestrator: WorkerOrchestrator,
        query_vm: QueryViewModel,
        forecast_vm: ForecastViewModel,
        export_dispatcher: ExportDispatcher,
        theme: ThemeController,
    ) -> None:
        self.settings = settings
        self._pool = pool
        self.hydro_repo = hydro_repo
        self.monthly_repo = monthly_repo
        self.query_service = query_service
        self.forecast_service = forecast_service
        self.comparison_service = comparison_service
        self.orchestrator = orchestrator
        self.query_vm = query_vm
        self.forecast_vm = forecast_vm
        self.export_dispatcher = export_dispatcher
        self.theme = theme

    def shutdown(self) -> None:
        """关窗时调，等 worker、关线程池、dump 指标。"""
        logger.info("AppContext.shutdown begin")
        self.orchestrator.cancel_all()
        self.orchestrator.wait_all(timeout_ms=3000)
        self._pool.shutdown(wait=True, cancel_futures=True)
        # 指标 dump 落盘（运维/开发用）
        try:
            global_metrics().dump_jsonl(self.settings.paths.log_dir / "metrics.json")
        except Exception as exc:
            logger.warning("metrics dump failed: {e}", e=exc)
        logger.info("AppContext.shutdown done")


# ============================================================
# Composition
# ============================================================


def build_context(window: "MainWindow", *, settings: Settings) -> AppContext:
    """从 Settings 构造完整依赖图。

    Args:
        window: ThemeController 需要它做窗体引用；其他依赖与 window 无关。
        settings: 配置（连接串、路径、缓存大小、阈值）。
    """
    # ---- 共享线程池（QueryService 内 QH lake 3 路并发用）----
    pool = ThreadPoolExecutor(
        max_workers=settings.runtime.thread_pool_size,
        thread_name_prefix="hydro-svc",
    )

    # ---- 仓储 ----
    registry = ConnectionRegistry(settings.databases)
    hydro_repo = HydroRepository(registry)
    monthly_repo = MonthlyPanelRepository(
        registry,
        cache_maxsize=settings.runtime.monthly_panel_cache_size,
        cache_ttl_seconds=settings.runtime.monthly_panel_cache_ttl_seconds,
    )

    # ---- Services ----
    inner_query = QueryService(repo=hydro_repo, pool=pool)
    query_service = CachedQueryService(
        inner_query,
        maxsize=settings.runtime.query_cache_size,
        ttl_seconds=settings.runtime.query_cache_ttl_seconds,
    )

    # forecast service：延迟到首次使用再 import，避免启动加载 sklearn / torch
    forecast_service = _build_forecast_service(monthly_repo)

    # 导出相关 services
    from hydrology.services.comparison import (
        ComparisonExportFactory,
        ComparisonService,
    )
    from hydrology.services.excel import ExcelExportFactory
    from hydrology.services.reporting.native_builder import NativeReportBuilder

    excel_factory = ExcelExportFactory()
    report_builder = NativeReportBuilder()
    comparison_service = ComparisonService(repo=hydro_repo)
    comparison_export_factory = ComparisonExportFactory()

    # ---- UI controllers + VMs ----
    orchestrator = WorkerOrchestrator(
        max_threads=settings.runtime.qthreadpool_size,
        parent=window,
    )
    query_vm = QueryViewModel(
        orchestrator=orchestrator,
        service=query_service,
        parent=window,
    )
    forecast_vm = ForecastViewModel(
        orchestrator=orchestrator,
        service=forecast_service,
        parent=window,
    )
    theme = ThemeController(window, parent=window)
    export_dispatcher = ExportDispatcher(
        excel_factory=excel_factory,
        report_builder=report_builder,
        comparison_export_factory=comparison_export_factory,
        output_root=settings.paths.output_dir,
        orchestrator=orchestrator,
        parent=window,
    )

    return AppContext(
        settings=settings,
        pool=pool,
        hydro_repo=hydro_repo,
        monthly_repo=monthly_repo,
        query_service=query_service,
        forecast_service=forecast_service,
        comparison_service=comparison_service,
        orchestrator=orchestrator,
        query_vm=query_vm,
        forecast_vm=forecast_vm,
        export_dispatcher=export_dispatcher,
        theme=theme,
    )


def _build_forecast_service(monthly_repo: MonthlyPanelRepository) -> object:
    """延迟构造 forecast service —— sklearn/torch 导入耗时，避免阻塞启动。"""
    from hydrology.services.forecast.service import ForecastService

    return ForecastService(data_source=monthly_repo)


# ============================================================
# main()
# ============================================================


def main(argv: list[str] | None = None) -> int:
    """应用入口。"""
    if argv is None:
        argv = sys.argv

    settings = load_settings()
    setup_logging(log_dir=settings.paths.log_dir, level=settings.runtime.log_level)
    logger.info("Hydrology app starting (settings={s})", s=settings.summary())

    app = QApplication(argv)
    app.setApplicationName("青海水情桌面系统")
    app.setOrganizationName("Qinghai Hydrology")
    app.setApplicationVersion("2.0.0")

    # MainWindow 延迟 import 避免循环
    from hydrology.ui.main_window import MainWindow

    window = MainWindow()
    ctx = build_context(window, settings=settings)
    window.bind(ctx)
    ctx.theme.apply_initial()
    window.show()

    rc = app.exec()
    ctx.shutdown()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
