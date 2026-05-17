"""日 / 旬 / 月对比子服务。

ComparisonService        — 编排三次 SP 调用并合成宽表
ComparisonResult         — 对比结果 DTO
ComparisonExportFactory  — 把 ComparisonResult 写成 Excel
"""

from hydrology.services.comparison.comparison_export import (
    ComparisonExportFactory,
    ComparisonExportRequest,
)
from hydrology.services.comparison.service import ComparisonResult, ComparisonService

__all__ = [
    "ComparisonExportFactory",
    "ComparisonExportRequest",
    "ComparisonResult",
    "ComparisonService",
]
