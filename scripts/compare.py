"""scripts/compare.py — 对比两个基线快照, 判定 parity 是否破坏.

对比策略
========
    *.parquet       : 用 polars frame_equal (按列、按行、按 dtype)
    *.docx          : 用 DocxFingerprint 语义比对
    *.xlsx          : 字节级 SHA-256
    *.png/*.jpg     : 字节级 SHA-256

用法 ::

    python scripts/compare.py baselines/2021-08 snapshots/v2-2021-08

返回值
======
    0  : 全部一致, parity OK
    1  : 检测到差异, 详情打印到 stderr
    2  : 输入目录不存在等错误
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

import polars as pl


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def _compare_parquet(a: Path, b: Path) -> list[str]:
    diffs: list[str] = []
    df_a = pl.read_parquet(a)
    df_b = pl.read_parquet(b)
    if df_a.columns != df_b.columns:
        diffs.append(f"columns differ: a={df_a.columns} b={df_b.columns}")
        return diffs
    if df_a.dtypes != df_b.dtypes:
        diffs.append(f"dtypes differ: a={df_a.dtypes} b={df_b.dtypes}")
    if df_a.height != df_b.height:
        diffs.append(f"rows differ: a={df_a.height} b={df_b.height}")
        return diffs
    if not df_a.equals(df_b):
        # 找第一处差异
        try:
            different_cols = [
                c for c in df_a.columns
                if not df_a[c].equals(df_b[c])
            ]
            diffs.append(f"values differ in columns: {different_cols}")
        except Exception as exc:
            diffs.append(f"values differ (comparison failed: {exc})")
    return diffs


def _compare_docx(a: Path, b: Path) -> list[str]:
    """语义级 — 不被 zip 时间戳干扰。"""
    try:
        from tests.parity.docx_parity import DocxFingerprint
    except ImportError:
        return [f"docx parity tooling missing; install -e . first"]
    fa = DocxFingerprint.from_file(a)
    fb = DocxFingerprint.from_file(b)
    return fa.diff(fb)


def _compare_bytes(a: Path, b: Path) -> list[str]:
    sa, sb = _file_sha256(a), _file_sha256(b)
    if sa != sb:
        return [f"sha256 differ: a={sa[:16]}… b={sb[:16]}…"]
    return []


def compare(base: Path, snap: Path) -> int:
    if not base.is_dir() or not snap.is_dir():
        print(f"❌ 目录不存在: base={base} snap={snap}", file=sys.stderr)
        return 2

    total = 0
    failed = 0
    base_files = {p.name: p for p in base.iterdir() if p.is_file()}
    snap_files = {p.name: p for p in snap.iterdir() if p.is_file()}

    only_in_base = set(base_files) - set(snap_files)
    only_in_snap = set(snap_files) - set(base_files)
    if only_in_base or only_in_snap:
        failed += 1
        print("文件清单不一致:", file=sys.stderr)
        if only_in_base:
            print(f"  仅 base 有: {sorted(only_in_base)}", file=sys.stderr)
        if only_in_snap:
            print(f"  仅 snap 有: {sorted(only_in_snap)}", file=sys.stderr)

    common = set(base_files) & set(snap_files)
    for name in sorted(common):
        total += 1
        a, b = base_files[name], snap_files[name]
        ext = a.suffix.lower()
        if ext == ".parquet":
            diffs = _compare_parquet(a, b)
        elif ext == ".docx":
            diffs = _compare_docx(a, b)
        elif ext in (".xlsx", ".png", ".jpg", ".jpeg"):
            diffs = _compare_bytes(a, b)
        elif ext == ".json":
            diffs = (
                ["json content differs"]
                if a.read_text(encoding="utf-8") != b.read_text(encoding="utf-8")
                else []
            )
        else:
            diffs = _compare_bytes(a, b)

        if diffs:
            failed += 1
            print(f"❌ {name}:", file=sys.stderr)
            for d in diffs[:10]:
                print(f"    {d}", file=sys.stderr)
            if len(diffs) > 10:
                print(f"    ... 还有 {len(diffs) - 10} 条差异", file=sys.stderr)
        else:
            print(f"✓ {name}")

    print(f"\n汇总: {total - failed}/{total} 通过")
    return 0 if failed == 0 else 1


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("base", type=Path, help="v1 基线目录")
    p.add_argument("snap", type=Path, help="v2 快照目录")
    args = p.parse_args(argv)
    return compare(args.base, args.snap)


if __name__ == "__main__":
    raise SystemExit(main())
