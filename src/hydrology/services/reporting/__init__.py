"""报告生成子服务."""

from hydrology.services.reporting.native_builder import NativeReportBuilder
from hydrology.services.reporting.paths import (
    build_report_filename,
    resolve_output_folder,
)
from hydrology.services.reporting.report_builder import (
    ReportBuilder,
    ReportFormat,
    ReportRequest,
)

__all__ = [
    "NativeReportBuilder",
    "ReportBuilder",
    "ReportFormat",
    "ReportRequest",
    "build_report_filename",
    "resolve_output_folder",
]
