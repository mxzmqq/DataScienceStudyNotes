"""降水量与流量分析子服务."""

from hydrology.services.analysis.narrative import build_narrative, qh_lake_basin_lead
from hydrology.services.analysis.rain_flow_analyzer import (
    BasinSummary,
    RainFlowAnalysis,
    RainFlowAnalyzer,
)
from hydrology.services.analysis.text_generators import (
    format_decimal,
    generate_flow_description,
    generate_rain_description,
)

__all__ = [
    "BasinSummary",
    "RainFlowAnalysis",
    "RainFlowAnalyzer",
    "build_narrative",
    "format_decimal",
    "generate_flow_description",
    "generate_rain_description",
    "qh_lake_basin_lead",
]
