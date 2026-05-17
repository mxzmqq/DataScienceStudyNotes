"""Exception tree — 全部业务异常的根 ``HydrologyError``。

新增 ``severity`` / ``retryable`` 标签字段，UI 层据此决定弹窗级别与是否
显示"重试"按钮。
"""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence


__all__ = [
    "AnalysisError",
    "ChartRenderError",
    "ConfigurationError",
    "ConnectionError_",
    "DataValidationError",
    "DatabaseError",
    "ErrorSeverity",
    "HydrologyError",
    "ReportingError",
    "SchemaDriftError",
    "StoredProcedureError",
]


class ErrorSeverity(StrEnum):
    """异常严重度分类 — UI 层据此决定展示策略。"""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class HydrologyError(Exception):
    """所有业务异常的根。"""

    severity: ErrorSeverity = ErrorSeverity.ERROR
    retryable: bool = False


class ConfigurationError(HydrologyError):
    """配置错误 — 缺失字段 / TOML 解析失败 / 密钥不可用。"""

    severity = ErrorSeverity.CRITICAL


class DatabaseError(HydrologyError):
    """数据库错误的根。"""

    severity = ErrorSeverity.ERROR


class ConnectionError_(DatabaseError):
    """连接失败 — 通常瞬时，可重试。"""

    severity = ErrorSeverity.CRITICAL
    retryable = True


class StoredProcedureError(DatabaseError):
    """存储过程执行失败。携带过程名 + 参数。"""

    severity = ErrorSeverity.ERROR
    retryable = True

    def __init__(
        self,
        proc: str,
        params: "Sequence[Any] | Mapping[str, Any]",
        cause: BaseException | None = None,
    ) -> None:
        if isinstance(params, list | tuple):
            params_str = repr(list(params))
        else:
            params_str = repr(dict(params))
        msg = f"存储过程 {proc} 执行失败，参数={params_str}"
        if cause is not None:
            msg += f"；底层异常: {cause!r}"
        super().__init__(msg)
        self.proc = proc
        self.params = params
        self.cause = cause


class SchemaDriftError(DatabaseError):
    """SP 返回结果列名集与期望不一致 —— 数据库 schema 漂移。

    解决 issue #7：之前 ``assert_schema`` 用 ``ValueError`` 包在 ``StoredProcedureError``
    里语义混淆。独立异常类后，CI 监控可单独告警此类错误。
    """

    severity = ErrorSeverity.CRITICAL
    retryable = False

    def __init__(self, context: str, missing: set[str], present: list[str]) -> None:
        super().__init__(
            f"{context}: 缺失列 {sorted(missing)}; 实际列={present}; 可能 SP schema 漂移",
        )
        self.context = context
        self.missing = missing
        self.present = present


class DataValidationError(HydrologyError):
    """域校验失败（月份越界 / 旬非法 / 日期颠倒）。用户可纠错。"""

    severity = ErrorSeverity.WARNING


class AnalysisError(HydrologyError):
    """业务统计 / 分析失败。"""

    severity = ErrorSeverity.WARNING


class ReportingError(HydrologyError):
    """报告 / Excel 导出失败。"""

    severity = ErrorSeverity.ERROR


class ChartRenderError(HydrologyError):
    """图表渲染失败。"""

    severity = ErrorSeverity.WARNING
