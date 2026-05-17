"""异常 → UI 展示策略统一映射。

替代旧 ``ui/error_presentation.py``。利用 ``HydrologyError.severity`` /
``retryable`` 标签自动选择展示组件 + 是否显示"重试"按钮。

调用方式::

    try:
        result = service.execute(req)
    except HydrologyError as exc:
        ErrorHandler.show(self, exc, retry=lambda: self._dispatch(req))
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from loguru import logger
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QPushButton

from hydrology.core.exceptions import (
    AnalysisError,
    ChartRenderError,
    ConfigurationError,
    ConnectionError_,
    DataValidationError,
    ErrorSeverity,
    HydrologyError,
    ReportingError,
    SchemaDriftError,
    StoredProcedureError,
)
from hydrology.core.observability import current_trace_id, global_metrics

if TYPE_CHECKING:
    from PySide6.QtWidgets import QWidget


__all__ = ["ErrorHandler", "ErrorPresentation", "map_exception"]


# ============================================================
# Presentation DTO
# ============================================================


@dataclass(frozen=True, slots=True)
class ErrorPresentation:
    """异常的 UI 友好描述。"""

    title: str
    summary: str  # 一行总结
    detail: str  # 详细原因 + 操作建议
    severity: ErrorSeverity
    retryable: bool
    trace_id: str


# ============================================================
# Exception → ErrorPresentation
# ============================================================


def map_exception(exc: BaseException) -> ErrorPresentation:
    """把任意异常映射为 UI 展示模型。

    业务异常用其 ``severity`` 标签；非 HydrologyError 统一报 CRITICAL。
    """
    tid = current_trace_id()
    global_metrics().counter(
        "hydro.error.count",
        tags={"type": type(exc).__name__},
    )
    logger.bind(trace=tid).opt(exception=exc).error(
        "exception surfaced to UI: {t}",
        t=type(exc).__name__,
    )

    match exc:
        case DataValidationError():
            return ErrorPresentation(
                title="输入有误",
                summary="请检查查询条件是否合法",
                detail=f"{exc}\n\n请修正后重试。",
                severity=ErrorSeverity.WARNING,
                retryable=False,
                trace_id=tid,
            )
        case SchemaDriftError():
            return ErrorPresentation(
                title="数据库结构异常",
                summary="存储过程返回的列名集与期望不一致",
                detail=(
                    f"{exc}\n\n这通常意味着 DBA 改动了 SP 返回结构，"
                    f"或数据库部署有差异。请联系系统管理员。"
                ),
                severity=ErrorSeverity.CRITICAL,
                retryable=False,
                trace_id=tid,
            )
        case ConnectionError_():
            return ErrorPresentation(
                title="数据库连接失败",
                summary="无法连接到水文数据库",
                detail=(
                    f"{exc}\n\n可能原因:\n"
                    f"  · VPN 未连接\n  · 数据库服务暂时不可用\n"
                    f'  · 配置中的服务器地址有误\n\n点击"重试"再次尝试。'
                ),
                severity=ErrorSeverity.CRITICAL,
                retryable=True,
                trace_id=tid,
            )
        case StoredProcedureError():
            cause_repr = repr(exc.cause) if exc.cause else "未知"
            return ErrorPresentation(
                title="存储过程执行失败",
                summary=f"调用 {exc.proc} 出错",
                detail=(
                    f"参数: {exc.params}\n\n"
                    f"底层原因: {cause_repr}\n\n"
                    f"请截图本错误（含 trace ID）联系开发。"
                ),
                severity=ErrorSeverity.ERROR,
                retryable=True,
                trace_id=tid,
            )
        case ConfigurationError():
            return ErrorPresentation(
                title="配置错误",
                summary="settings.toml 配置不正确",
                detail=f"{exc}\n\n请检查配置文件后重启应用。",
                severity=ErrorSeverity.CRITICAL,
                retryable=False,
                trace_id=tid,
            )
        case AnalysisError():
            return ErrorPresentation(
                title="数据不足",
                summary="本次查询无可用数据",
                detail=f"{exc}\n\n请尝试调整时间范围或站点筛选。",
                severity=ErrorSeverity.WARNING,
                retryable=False,
                trace_id=tid,
            )
        case ReportingError():
            return ErrorPresentation(
                title="报告生成失败",
                summary="文档导出出错",
                detail=f"{exc}\n\n请检查输出路径是否可写。",
                severity=ErrorSeverity.ERROR,
                retryable=True,
                trace_id=tid,
            )
        case ChartRenderError():
            return ErrorPresentation(
                title="图表渲染失败",
                summary="无法绘制图表",
                detail=str(exc),
                severity=ErrorSeverity.WARNING,
                retryable=False,
                trace_id=tid,
            )
        case HydrologyError():
            return ErrorPresentation(
                title="业务异常",
                summary=type(exc).__name__,
                detail=str(exc),
                severity=getattr(exc, "severity", ErrorSeverity.ERROR),
                retryable=getattr(exc, "retryable", False),
                trace_id=tid,
            )
        case _:
            return ErrorPresentation(
                title="未预期错误",
                summary=f"{type(exc).__name__}: {exc}",
                detail=(f"{exc!r}\n\n这是未捕获的系统级异常，请将 trace ID（{tid}）告知开发者。"),
                severity=ErrorSeverity.CRITICAL,
                retryable=False,
                trace_id=tid,
            )


# ============================================================
# Dialog
# ============================================================


_ICON_BY_SEVERITY: dict[ErrorSeverity, QMessageBox.Icon] = {
    ErrorSeverity.INFO: QMessageBox.Icon.Information,
    ErrorSeverity.WARNING: QMessageBox.Icon.Warning,
    ErrorSeverity.ERROR: QMessageBox.Icon.Critical,
    ErrorSeverity.CRITICAL: QMessageBox.Icon.Critical,
}


class ErrorHandler:
    """UI 异常呈现器 — 静态方法风格便于在任意位置调用。"""

    @staticmethod
    def show(
        parent: "QWidget | None",
        exc: BaseException,
        *,
        retry: Callable[[], None] | None = None,
    ) -> None:
        pres = map_exception(exc)
        box = QMessageBox(parent)
        box.setWindowTitle(pres.title)
        box.setIcon(_ICON_BY_SEVERITY[pres.severity])
        box.setText(pres.summary)
        box.setInformativeText(pres.detail)
        box.setDetailedText(f"trace_id = {pres.trace_id}")
        box.setStandardButtons(QMessageBox.StandardButton.Close)
        box.setDefaultButton(QMessageBox.StandardButton.Close)

        retry_btn: QPushButton | None = None
        if pres.retryable and retry is not None:
            retry_btn = box.addButton("重试", QMessageBox.ButtonRole.ActionRole)

        # Win11 圆角对话框
        box.setWindowFlags(box.windowFlags() | Qt.WindowType.Dialog)

        box.exec()

        if retry_btn is not None and box.clickedButton() is retry_btn:
            retry()
