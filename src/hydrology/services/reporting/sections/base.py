"""Section composer base class.

Each section receives the shared :class:`SectionContext` and a fresh
``docx.Document`` and appends its block of content. Sections are intentionally
small classes so they can be unit-tested with golden DOCX snapshot diffing.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

    from docx.document import Document

    from hydrology.core.models import AnalysisResult
    from hydrology.services.analysis.rain_flow_analyzer import RainFlowAnalysis


__all__ = ["ReportSection", "SectionContext"]


@dataclass(frozen=True, slots=True)
class SectionContext:
    """Read-only shared context passed to each section."""

    result: AnalysisResult
    analysis: RainFlowAnalysis
    output_root: Path
    authors: tuple[str, str, str] = ("", "", "")


class ReportSection(ABC):
    """Single-section composer interface."""

    @abstractmethod
    def compose(self, doc: Document, ctx: SectionContext) -> None:
        """Append this section's content to *doc*."""
        raise NotImplementedError
