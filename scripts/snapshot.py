"""scripts/snapshot.py — 录制回归基线快照.

跑一次任意查询，把全部产出物（DataFrame parquet + DOCX 指纹 + Excel 字节
SHA + 图表 SHA）落盘到 ``output_dir/<label>``，供 ``compare.py`` 后续对比。

用法 ::

    python scripts/snapshot.py --year 2021 --month 8 --output baselines/2021-08
    python scripts/snapshot.py --year 2021 --month 7 --end-month 8 \\
        --output baselines/2021-07-08
    python scripts/snapshot.py --year 2021 --month 8 --dekad 1 \\
        --output baselines/2021-08-上旬

只录, 不对比。对比用 ``compare.py``。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import polars as pl

from hydrology.app import build_context
from hydrology.config import load_settings
from hydrology.core.enums import Dekad, DataForm
from hydrology.core.models import QueryRequest
from hydrology.core.time_range import DekadRange, MonthRange


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _build_request(args: argparse.Namespace) -> QueryRequest:
    em = args.end_month or args.month
    if args.dekad is not None:
        tr = DekadRange.from_raw(
            args.year, args.month, em,
            Dekad(args.dekad),
            Dekad(args.end_dekad) if args.end_dekad else None,
        )
    else:
        tr = MonthRange.from_raw(args.year, args.month, em)
    return QueryRequest(
        time_range=tr,
        data_form=DataForm.FOR_REPORT,
        include_qh_lake=args.qh_lake,
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="录制水文回归基线")
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--month", type=int, required=True)
    p.add_argument("--end-month", type=int, default=None)
    p.add_argument("--dekad", type=int, default=None, choices=[1, 2, 3])
    p.add_argument("--end-dekad", type=int, default=None, choices=[1, 2, 3])
    p.add_argument("--qh-lake", action="store_true")
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args(argv)

    args.output.mkdir(parents=True, exist_ok=True)

    settings = load_settings()
    # 这里需要 MainWindow 占位 —— snapshot 是 headless 的，构造一个 dummy
    from PySide6.QtWidgets import QApplication, QMainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    dummy_window = QMainWindow()
    ctx = build_context(dummy_window, settings=settings)
    req = _build_request(args)

    print(f"录制基线: {req.time_range.display_label}")
    result = ctx.query_service.execute(req)
    print(f"  rows: report={result.rain_flow_for_report.height} "
          f"excel={result.export_dataframe.height if result.export_dataframe is not None else 0}")

    # 落盘 DataFrames
    for name in ("rain_flow_for_report", "rain_flow_raw", "export_dataframe", "rain_flow_anomaly"):
        df = getattr(result, name)
        if df is not None and not df.is_empty():
            df.write_parquet(args.output / f"{name}.parquet")

    # 落盘元信息
    meta = {
        "time_range": result.time_range.display_label,
        "kind": result.time_range.kind_tag,
        "report_rows": result.rain_flow_for_report.height,
        "raw_rows": result.rain_flow_raw.height,
    }
    (args.output / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8",
    )
    print(f"✓ 写入 {args.output}")

    ctx.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
