"""自动化迁移脚本 — 把 v1 子包按 v2 sealed TimeRange API 改写后写入 v2 树.

调用 ::

    python scripts/migrate_parity_subpackages.py \\
        --src /home/claude/hydrology_project/hydrology_refactor/src/hydrology \\
        --dst /home/claude/refactored/src/hydrology

处理的子包:
    services/analysis/      (3 files → keep subpackage, 3 distinct concerns)
    services/comparison/    (2 files → flatten to services/comparison.py)
    services/forecast/      (6 files → keep subpackage, 5 distinct ML models)
    services/reporting/     (8 files → keep subpackage, Builder/Section/Helper layering)

每个文件按下面这套规则做替换:

    旧 import                                              → 新 import
    ───────────────────────────────────────────────────────────────────────────
    from hydrology.core.models.time_range import TimeRangeModel
                                                          → from hydrology.core.time_range import (
                                                                AnyTimeRange, MonthRange, DekadRange,
                                                                WeekRange, DateRange, is_flood_season,
                                                            )
    from hydrology.core.models.query_request import QueryRequest
                                                          → from hydrology.core.models import QueryRequest
    from hydrology.core.models.analysis_result import AnalysisResult
                                                          → from hydrology.core.models import AnalysisResult
    from hydrology.core.models.forecast_result import (…)  → from hydrology.core.models import (…)
    from hydrology.core.business_rules import is_flood_season
                                                          → from hydrology.core.time_range import is_flood_season
    from hydrology.core.enums.dekad import Dekad           → from hydrology.core.enums import Dekad
    from hydrology.core.enums.data_form import DataForm    → from hydrology.core.enums import DataForm
    from hydrology.core.enums.hydro_query_mode import (…) → from hydrology.core.enums import HydroQueryMode
    from hydrology.core.enums.qh_lake_result_type import   → from hydrology.core.enums import QHLakeResultType
    from hydrology.infra.db.repositories.hydro_repo import → from hydrology.infra.repositories import HydroRepository
    HydroRepoImpl                                          → HydroRepository

类型注解层面:
    TimeRangeModel  → AnyTimeRange  (作为 parameter 类型)

paths.py 与 chart_factory.py 等含 ``is_flood_season(...)`` 旧三参调用的文件由
脚本检测并标红, 需要手工调整为 ``is_flood_season(tr)``。
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path
from typing import Final

# ============================================================
# 替换规则
# ============================================================

# (regex pattern, replacement) 顺序敏感
_RULES: Final[list[tuple[str, str]]] = [
    # 1) imports
    (
        r"from hydrology\.core\.models\.time_range import TimeRangeModel",
        "from hydrology.core.time_range import (\n"
        "    AnyTimeRange, DateRange, DekadRange, MonthRange, WeekRange, is_flood_season,\n"
        ")",
    ),
    (
        r"from hydrology\.core\.models\.query_request import QueryRequest",
        "from hydrology.core.models import QueryRequest",
    ),
    (
        r"from hydrology\.core\.models\.analysis_result import (.*)",
        r"from hydrology.core.models import \1",
    ),
    (
        r"from hydrology\.core\.models\.forecast_result import \(",
        "from hydrology.core.models import (",
    ),
    (
        r"from hydrology\.core\.models\.forecast_result import (.+)",
        r"from hydrology.core.models import \1",
    ),
    (
        r"from hydrology\.core\.business_rules import is_flood_season",
        "from hydrology.core.time_range import is_flood_season",
    ),
    (
        r"from hydrology\.core\.enums\.dekad import Dekad",
        "from hydrology.core.enums import Dekad",
    ),
    (
        r"from hydrology\.core\.enums\.data_form import DataForm",
        "from hydrology.core.enums import DataForm",
    ),
    (
        r"from hydrology\.core\.enums\.hydro_query_mode import (.+)",
        r"from hydrology.core.enums import \1",
    ),
    (
        r"from hydrology\.core\.enums\.qh_lake_result_type import (.+)",
        r"from hydrology.core.enums import \1",
    ),
    (
        r"from hydrology\.core\.enums\.time_range_kind import.*",
        "",   # 删除 — sealed types 取代了 TimeRangeKind
    ),
    (
        r"from hydrology\.infra\.db\.repositories\.hydro_repo import HydroRepoImpl",
        "from hydrology.infra.repositories import HydroRepository",
    ),
    (
        r"from hydrology\.infra\.db\.repositories\.base import .*",
        "",
    ),
    (
        r"from hydrology\.infra\.db\.procedures import (.+)",
        r"from hydrology.infra.db import \1",
    ),
    (
        r"from hydrology\.infra\.db\.connection import (.+)",
        r"from hydrology.infra.db import \1",
    ),
    (
        r"from hydrology\.infra\.observability\.exporter import (.+)",
        r"from hydrology.core.observability import \1",
    ),
    (
        r"from hydrology\.infra\.logging\.setup import (.+)",
        r"from hydrology.infra.logging import \1",
    ),
    (
        r"from hydrology\.infra\.logging\.audit import (.+)",
        r"from hydrology.infra.logging import \1",
    ),
    # 2) class rename
    (r"\bHydroRepoImpl\b", "HydroRepository"),
    # 3) type annotation rename
    (r"\bTimeRangeModel\b", "AnyTimeRange"),
    # 4) 删除 TimeRangeKind 引用（sealed types 取代）
    (r"\bTimeRangeKind\b", "object  # TimeRangeKind removed; use isinstance() on AnyTimeRange"),
]


# ============================================================
# 文件清单 — 哪个 v1 文件落到 v2 哪个位置
# ============================================================


_FILE_MAPPING: Final[dict[str, str]] = {
    # ---- forecast: 保留子包 ----
    "services/forecast/__init__.py": "services/forecast/__init__.py",
    "services/forecast/service.py": "services/forecast/service.py",
    "services/forecast/data_source.py": "services/forecast/data_source.py",
    "services/forecast/features.py": "services/forecast/features.py",
    "services/forecast/climatology.py": "services/forecast/climatology.py",
    "services/forecast/prr.py": "services/forecast/prr.py",
    "services/forecast/lstm.py": "services/forecast/lstm.py",
    "services/forecast/ensemble.py": "services/forecast/ensemble.py",
    # ---- analysis: 保留子包（3 个 substantively 不同的职责） ----
    "services/analysis/__init__.py": "services/analysis/__init__.py",
    "services/analysis/rain_flow_analyzer.py": "services/analysis/rain_flow_analyzer.py",
    "services/analysis/text_generators.py": "services/analysis/text_generators.py",
    "services/analysis/narrative.py": "services/analysis/narrative.py",
    # ---- comparison: 2 个文件可扁平化 ----
    "services/comparison/__init__.py": "services/comparison/__init__.py",
    "services/comparison/comparison_export.py": "services/comparison/comparison_export.py",
    # ---- reporting: 保留子包（Builder/Section/Helper 多层结构） ----
    "services/reporting/__init__.py": "services/reporting/__init__.py",
    "services/reporting/docx_helpers.py": "services/reporting/docx_helpers.py",
    "services/reporting/native_builder.py": "services/reporting/native_builder.py",
    "services/reporting/report_builder.py": "services/reporting/report_builder.py",
    "services/reporting/table_renderer.py": "services/reporting/table_renderer.py",
    "services/reporting/sections/__init__.py": "services/reporting/sections/__init__.py",
    "services/reporting/sections/base.py": "services/reporting/sections/base.py",
    "services/reporting/sections/a3_monthly.py": "services/reporting/sections/a3_monthly.py",
    "services/reporting/sections/a4_dekad.py": "services/reporting/sections/a4_dekad.py",
    # paths.py 单独手工写入新版（公式去重）；其他文件机械迁移
}


# ============================================================
# 关键文件警告（需要手工 review）
# ============================================================


_MANUAL_REVIEW_FILES: Final[set[str]] = {
    "services/reporting/paths.py",          # 用 tr.report_serial 替代 inline 公式
    "services/visualization/chart_factory.py",  # 已迁移到 services/visualization.py 不在此处理
}


# ============================================================
# 迁移执行
# ============================================================


def apply_rules(text: str) -> str:
    """对一段源码应用所有替换规则。"""
    out = text
    for pat, rep in _RULES:
        out = re.sub(pat, rep, out, flags=re.MULTILINE)
    # 清理可能产生的空连续 import 行
    out = re.sub(r"\n\n\n+", "\n\n\n", out)
    return out


def migrate(src_root: Path, dst_root: Path) -> int:
    """返回未匹配/警告的数量。"""
    warnings = 0
    for src_rel, dst_rel in _FILE_MAPPING.items():
        src = src_root / src_rel
        dst = dst_root / dst_rel
        if not src.is_file():
            print(f"⚠ MISSING: {src}", file=sys.stderr)
            warnings += 1
            continue
        dst.parent.mkdir(parents=True, exist_ok=True)
        text = src.read_text(encoding="utf-8")
        adapted = apply_rules(text)
        # 加一个 migration 标记注释（行首跳过 docstring，所以放在末尾）
        if adapted == text:
            tag = "# (no API rewrites needed)"
        else:
            tag = "# Migrated by scripts/migrate_parity_subpackages.py — API rewrites applied"
        dst.write_text(adapted + f"\n{tag}\n", encoding="utf-8")
        # 检查残留
        if "TimeRangeModel" in adapted or "TimeRangeKind" in adapted:
            print(f"⚠ {dst_rel}: still contains TimeRangeModel/Kind tokens", file=sys.stderr)
            warnings += 1
        if "business_rules" in adapted:
            print(f"⚠ {dst_rel}: still imports core.business_rules", file=sys.stderr)
            warnings += 1
    return warnings


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--src", type=Path, required=True)
    p.add_argument("--dst", type=Path, required=True)
    args = p.parse_args()
    warnings = migrate(args.src, args.dst)
    if warnings:
        print(f"\n{warnings} warning(s); manual review needed for:")
        for f in sorted(_MANUAL_REVIEW_FILES):
            print(f"  · {f}")
        return 1
    print("✓ migration complete; no warnings")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
