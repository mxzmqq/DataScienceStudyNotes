"""ReportBuilder — 报表生成统一入口.

The legacy ``generate_report.py`` is a 1641-line god class that mixes:
  - Section composition (paragraphs, tables, page breaks)
  - Cell-level docx primitives (borders, fonts, alignment)
  - Business logic (text generation, anomaly thresholding)
  - I/O (file save paths)

The new architecture decomposes this into the following collaborators:

    ReportBuilder       — orchestrates section composition + persistence
        ├── A3MonthlyReportSections — A3 monthly report layout
        ├── A4PeriodReportSections  — A4 period (旬报) layout
        └── docx_helpers            — pure docx primitive helpers

History:
  - Phase 1 (retired 2026-Q2): the temporary ``LegacyReportBuilder`` bridge
    wrapped the old ``generate_report`` class so the new UI / Service entry
    points could be wired up before the section-by-section port was complete.
  - Phase 2 (active): ``NativeReportBuilder`` is the only implementation;
    section composers in ``hydrology.services.reporting.sections`` produce
    the DOCX directly. Parity is enforced by snapshot tests in
    ``tests.regression``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from hydrology.core.models import AnalysisResult
    from hydrology.services.analysis.rain_flow_analyzer import RainFlowAnalysis

__all__ = ["ReportBuilder", "ReportFormat", "ReportRequest"]


class ReportFormat(StrEnum):
    """报告版式 (A3 月报 / A4 旬报)."""

    A3_MONTHLY = "a3_monthly"
    A4_DEKAD = "a4_dekad"


@dataclass(frozen=True, slots=True)
class ReportRequest:
    """报告生成请求."""

    result: AnalysisResult
    analysis: RainFlowAnalysis
    output_root: Path
    formats: tuple[ReportFormat, ...] = (ReportFormat.A3_MONTHLY,)
    author_signatures: tuple[str, str, str] = ("", "", "")  # (制作, 审核, 签发)


class ReportBuilder(ABC):
    """报告构建器统一接口.

    Implementations must guarantee that the produced ``.docx`` files are
    byte-equivalent to the legacy outputs for the canonical scenarios defined
    in ``tests.regression.snapshot.standard_scenarios``.
    """

    @abstractmethod
    def build(self, req: ReportRequest) -> tuple[Path, ...]:
        """Build all requested report formats. Returns the produced file paths."""
        raise NotImplementedError
