"""NativeReportBuilder — Phase 3 native section-based report generator.

Currently provides the orchestration skeleton.  Section composers in
``hydrology.services.reporting.sections`` are ported incrementally from the
legacy ``generate_report.py`` module, validated by the DOCX parity tests in
``tests.regression``.

The pattern:
    docx.Document  ──►  Section.compose(doc, ctx)  ──►  serialise

Each section is a small (≤200 LOC) class that handles exactly one logical
block of the report (title page, table 1, paragraph 2, etc.).  They are
composable so swapping the A3 layout vs A4 layout is just a different section
order.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import docx
from loguru import logger

from hydrology.core.exceptions import ReportingError
from hydrology.services.reporting.paths import (
    build_report_filename,
    resolve_output_folder,
)
from hydrology.services.reporting.report_builder import (
    ReportBuilder,
    ReportFormat,
    ReportRequest,
)
from hydrology.services.reporting.sections import (
    A3MonthlySection,
    A4DekadSection,
    ReportSection,
    SectionContext,
)

if TYPE_CHECKING:
    from pathlib import Path

__all__ = ["NativeReportBuilder"]


@dataclass(frozen=True, slots=True)
class _Plan:
    """Mapping ReportFormat → section composer + filename suffix."""

    section: type[ReportSection]
    filename_suffix: str
    ext: str = "docx"


_PLANS: dict[ReportFormat, _Plan] = {
    ReportFormat.A3_MONTHLY: _Plan(A3MonthlySection, "水情信息_A3版"),
    ReportFormat.A4_DEKAD: _Plan(A4DekadSection, "水情信息旬报"),
}


class NativeReportBuilder(ReportBuilder):
    """Pure-Python (no legacy import) report builder."""

    def build(self, req: ReportRequest) -> tuple[Path, ...]:
        outputs: list[Path] = []
        folder = resolve_output_folder(req.output_root, req.result.time_range)

        for fmt in req.formats:
            plan = _PLANS.get(fmt)
            if plan is None:
                raise ReportingError(f"Unsupported report format: {fmt}")

            doc = docx.Document()
            ctx = SectionContext(
                result=req.result,
                analysis=req.analysis,
                output_root=req.output_root,
                authors=req.author_signatures,
            )
            section = plan.section()
            section.compose(doc, ctx)

            filename = build_report_filename(
                req.result.time_range,
                plan.filename_suffix,
                ext=plan.ext,
            )
            path = folder / filename
            doc.save(str(path))
            outputs.append(path)
            logger.bind(channel="report").info(
                "NativeReportBuilder produced: {path}",
                path=path,
            )

        return tuple(outputs)
