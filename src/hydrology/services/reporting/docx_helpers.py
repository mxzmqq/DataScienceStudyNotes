"""docx 操作辅助函数. 抽离自 legacy ``function.py``, 与业务解耦.

These low-level docx manipulation primitives are imported by section composers.
They are **not** business logic — purely visual / structural primitives.

The legacy code repeated these helpers in dozens of places; here they live
once, get unit-tested via the section parity DOCX-diff tests.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from docx.enum.table import WD_ALIGN_VERTICAL, WD_ROW_HEIGHT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Inches, Pt, RGBColor

__all__ = [
    "BORDER_NONE",
    "BORDER_THIN",
    # re-exports of docx enums commonly used by section composers
    "WD_ALIGN_PARAGRAPH",
    "WD_ALIGN_VERTICAL",
    "WD_ROW_HEIGHT",
    "BorderSpec",
    "Cm",
    "Inches",
    "Pt",
    "RGBColor",
    "remove_row",
    "set_cell_border",
    "set_repeat_table_header",
    "style_paragraph",
    "style_run",
]

# Common border specs reused across sections.
BORDER_THIN: Final[Mapping[str, object]] = {
    "sz": 6,
    "val": "single",
    "color": "#000000",
}
BORDER_NONE: Final[Mapping[str, object]] = {
    "sz": 6,
    "val": "none",
    "color": "#000000",
}

BorderSpec = Mapping[str, object]  # type alias for clarity


def set_cell_border(cell: Any, **kwargs: BorderSpec) -> None:
    """Apply border styles to a docx table cell.

    Keyword arguments correspond to edges: ``start``, ``top``, ``end``,
    ``bottom``, ``insideH``, ``insideV``. Each value is a dict of attributes
    like ``{"sz": 6, "val": "single", "color": "#000000"}``.
    """
    tc = cell._tc
    tcPr = tc.get_or_add_tcPr()
    tcBorders = tcPr.first_child_found_in("w:tcBorders")
    if tcBorders is None:
        tcBorders = OxmlElement("w:tcBorders")
        tcPr.append(tcBorders)
    for edge in ("start", "top", "end", "bottom", "insideH", "insideV"):
        data = kwargs.get(edge)
        if not data:
            continue
        tag = f"w:{edge}"
        element = tcBorders.find(qn(tag))
        if element is None:
            element = OxmlElement(tag)
            tcBorders.append(element)
        for key in ("sz", "val", "color", "space", "shadow"):
            if key in data:
                element.set(qn(f"w:{key}"), str(data[key]))


def set_repeat_table_header(row: Any) -> Any:
    """Mark *row* as a repeating header (across page breaks)."""
    tr = row._tr
    trPr = tr.get_or_add_trPr()
    header = OxmlElement("w:tblHeader")
    header.set(qn("w:val"), "true")
    trPr.append(header)
    return row


def remove_row(table: Any, row: Any) -> None:
    """Remove *row* from *table* in-place."""
    table._tbl.remove(row._tr)


def style_run(
    run: Any,
    *,
    size_pt: float | None = None,
    font_name: str | None = None,
    bold: bool | None = None,
    color: tuple[int, int, int] | None = None,
) -> None:
    """Apply common run styling. Handles east-Asian font name fix.

    legacy::

        run.font.size = Pt(14)
        run.font.name = '宋体'
        run._element.rPr.rFonts.set(qn('w:eastAsia'), '宋体')
        run.bold = True
    """
    if size_pt is not None:
        run.font.size = Pt(size_pt)
    if font_name is not None:
        run.font.name = font_name
        # eastAsia font name must be set explicitly for Chinese-rendering parity
        if run._element.rPr is None:
            run._element.get_or_add_rPr()
        rfonts = run._element.rPr.rFonts
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            run._element.rPr.append(rfonts)
        rfonts.set(qn("w:eastAsia"), font_name)
    if bold is not None:
        run.bold = bold
    if color is not None:
        run.font.color.rgb = RGBColor(*color)


def style_paragraph(
    paragraph: Any,
    *,
    alignment: Any = None,
    space_before_pt: float | None = None,
    space_after_pt: float | None = None,
    line_spacing_pt: float | None = None,
    line_spacing: float | None = None,
    left_indent_pt: float | None = None,
    first_line_indent_pt: float | None = None,
) -> None:
    """Apply common paragraph styling in one call."""
    pf = paragraph.paragraph_format
    if alignment is not None:
        paragraph.alignment = alignment
    if space_before_pt is not None:
        pf.space_before = Pt(space_before_pt)
    if space_after_pt is not None:
        pf.space_after = Pt(space_after_pt)
    if line_spacing_pt is not None:
        pf.line_spacing = Pt(line_spacing_pt)
    elif line_spacing is not None:
        pf.line_spacing = line_spacing
    if left_indent_pt is not None:
        pf.left_indent = Pt(left_indent_pt)
    if first_line_indent_pt is not None:
        pf.first_line_indent = Pt(first_line_indent_pt)
