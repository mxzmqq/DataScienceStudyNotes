"""DOCX 语义级对比 — 用于回归 parity 测试。

字节级 SHA-256 对比对 DOCX 不可靠：python-docx 生成的 zip 内部时间戳、
XML 命名空间顺序、entry 顺序都会变。本模块提取**语义指纹**：

  · 全部段落文本 (paragraph_texts)
  · 全部 table 形状 (rows × cols)
  · 全部表格单元格文本
  · 嵌入图片数量 + 各图片字节 SHA-256

两份 docx 指纹相同 ≡ 业务输出相同。

用法 (pytest)::

    def test_a3_monthly_parity(...):
        before = build_v1_legacy_report(req)
        after = build_v2_refactored_report(req)
        assert DocxFingerprint.from_file(before) == DocxFingerprint.from_file(after)
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path


__all__ = ["DocxFingerprint"]


@dataclass(frozen=True, slots=True)
class DocxFingerprint:
    """文档的语义指纹 — 用于业务对比。"""

    paragraph_texts: tuple[str, ...]
    table_shapes: tuple[tuple[int, int], ...]
    table_cells: tuple[tuple[str, ...], ...]
    image_sha256s: tuple[str, ...]

    @classmethod
    def from_file(cls, path: "Path") -> "DocxFingerprint":
        from docx import Document

        doc = Document(str(path))

        paragraphs: list[str] = [p.text.strip() for p in doc.paragraphs if p.text.strip()]

        table_shapes: list[tuple[int, int]] = []
        table_cells_all: list[tuple[str, ...]] = []
        for tbl in doc.tables:
            n_rows = len(tbl.rows)
            n_cols = max((len(r.cells) for r in tbl.rows), default=0)
            table_shapes.append((n_rows, n_cols))
            for r in tbl.rows:
                table_cells_all.append(
                    tuple(cell.text.strip() for cell in r.cells),
                )

        image_sha256s: list[str] = []
        # python-docx 把图片放在 part.related_parts；提取所有 .image
        for rel in doc.part.related_parts.values():
            if rel.content_type.startswith("image/"):
                image_sha256s.append(hashlib.sha256(rel.blob).hexdigest())

        return cls(
            paragraph_texts=tuple(paragraphs),
            table_shapes=tuple(table_shapes),
            table_cells=tuple(table_cells_all),
            image_sha256s=tuple(sorted(image_sha256s)),  # 排序避免顺序敏感
        )

    def diff(self, other: "DocxFingerprint") -> list[str]:
        """两份指纹的人类可读差异。空列表 = 完全相同。"""
        diffs: list[str] = []
        if self.paragraph_texts != other.paragraph_texts:
            for i, (a, b) in enumerate(
                zip(self.paragraph_texts, other.paragraph_texts, strict=False),
            ):
                if a != b:
                    diffs.append(f"para[{i}]:\n  a={a!r}\n  b={b!r}")
            if len(self.paragraph_texts) != len(other.paragraph_texts):
                diffs.append(
                    f"para count: a={len(self.paragraph_texts)} b={len(other.paragraph_texts)}",
                )
        if self.table_shapes != other.table_shapes:
            diffs.append(f"table_shapes: a={self.table_shapes} b={other.table_shapes}")
        if self.table_cells != other.table_cells:
            for i, (a, b) in enumerate(
                zip(self.table_cells, other.table_cells, strict=False),
            ):
                if a != b:
                    diffs.append(f"table_row[{i}]:\n  a={a}\n  b={b}")
        if self.image_sha256s != other.image_sha256s:
            diffs.append(
                f"images: a={len(self.image_sha256s)} sha={self.image_sha256s} | "
                f"b={len(other.image_sha256s)} sha={other.image_sha256s}",
            )
        return diffs
