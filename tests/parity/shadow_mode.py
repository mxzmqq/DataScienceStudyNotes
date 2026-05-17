"""Shadow mode 双写验证 —— 把 v1 与 v2 同时跑, 实时对比输出.

灰度上线策略
============
1. 把 ``ShadowQueryService`` 注入到 ``CachedQueryService`` 的位置;
2. 它内部持有 v1 (legacy) 与 v2 (refactored) 两个 service;
3. 每次查询主用 v2, 异步在线程池跑 v1; 比较输出后写 audit 日志;
4. 任何差异都会写到 ``shadow_diff.log`` 并发出 metrics counter, 但**不抛异常**
   (主流程已经返回 v2 结果);
5. 跑 1-2 周后, diff 数为 0, 删除 ShadowQueryService 替换为 v2 直连.

用法
====

    from hydrology.app import build_context
    from tests.parity.shadow_mode import ShadowQueryService, ShadowDiffSink

    ctx = build_context(window, settings=settings)
    diff_sink = ShadowDiffSink(log_path=Path("./shadow_diff.log"))
    # 包装 query service
    ctx.query_service = ShadowQueryService(
        primary=ctx.query_service,
        shadow=legacy_query_service,    # 你的 v1 service 实例
        diff_sink=diff_sink,
    )
    # MainWindow / VM 看到的还是 CachedQueryService 接口, 无感知

注意: ``shadow`` 必须实现 `.execute(req)` 与 v2 同接口 ——
适配旧 service 时可能要写薄 adapter.
"""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import polars as pl
from loguru import logger

from hydrology.core.observability import current_trace_id, global_metrics

if TYPE_CHECKING:
    from hydrology.core.models import AnalysisResult, QueryRequest
    from hydrology.core.protocols import ProgressCallback


__all__ = ["ShadowDiffSink", "ShadowQueryService"]


# ============================================================
# Diff sink
# ============================================================


@dataclass(frozen=True, slots=True)
class _Diff:
    field: str
    primary_summary: str
    shadow_summary: str


class ShadowDiffSink:
    """把 shadow diff 落地为 JSONL audit 日志。线程安全。"""

    __slots__ = ("_lock", "_path")

    def __init__(self, *, log_path: Path) -> None:
        self._path = log_path
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def record(
        self,
        *,
        request_label: str,
        trace_id: str,
        diffs: list[_Diff],
        v1_ms: float,
        v2_ms: float,
    ) -> None:
        payload: dict[str, Any] = {
            "ts": time.time(),
            "trace": trace_id,
            "request": request_label,
            "v1_ms": round(v1_ms, 1),
            "v2_ms": round(v2_ms, 1),
            "diff_count": len(diffs),
            "diffs": [
                {"field": d.field, "primary": d.primary_summary, "shadow": d.shadow_summary}
                for d in diffs
            ],
        }
        line = json.dumps(payload, ensure_ascii=False)
        with self._lock, self._path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


# ============================================================
# Service
# ============================================================


class ShadowQueryService:
    """同步主路径返回 ``primary``，异步对比 ``shadow``。"""

    __slots__ = ("_diff_sink", "_pool", "_primary", "_shadow")

    def __init__(
        self,
        *,
        primary: object,  # v2 service: CachedQueryService
        shadow: object,  # v1 service: legacy
        diff_sink: ShadowDiffSink,
    ) -> None:
        self._primary = primary
        self._shadow = shadow
        self._diff_sink = diff_sink
        # 1 个 worker 足够：shadow 跑慢点不影响主路径
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="shadow")

    def execute(
        self,
        req: "QueryRequest",
        *,
        progress: "ProgressCallback | None" = None,
    ) -> "AnalysisResult":
        tid = current_trace_id()
        # 1. 同步跑主路径
        t0 = time.perf_counter()
        primary_result = self._primary.execute(req, progress=progress)  # type: ignore[attr-defined]
        v2_ms = (time.perf_counter() - t0) * 1000

        # 2. 异步跑 shadow + diff（不阻塞 UI）
        def _compare_async() -> None:
            try:
                ts = time.perf_counter()
                shadow_result = self._shadow.execute(req)  # type: ignore[attr-defined]
                v1_ms = (time.perf_counter() - ts) * 1000
                diffs = _diff_results(primary_result, shadow_result)
                self._diff_sink.record(
                    request_label=req.time_range.display_label,
                    trace_id=tid,
                    diffs=diffs,
                    v1_ms=v1_ms,
                    v2_ms=v2_ms,
                )
                global_metrics().counter(
                    "hydro.shadow.diff_count",
                    tags={"n": str(len(diffs))},
                )
                if diffs:
                    logger.bind(trace=tid).warning(
                        "Shadow diff: {n} fields differ for {label}",
                        n=len(diffs),
                        label=req.time_range.display_label,
                    )
            except Exception as exc:
                logger.bind(trace=tid).warning(
                    "Shadow execute failed (ignored): {e!r}",
                    e=exc,
                )

        self._pool.submit(_compare_async)
        return primary_result

    @property
    def info(self) -> dict[str, int]:
        info = getattr(self._primary, "info", None)
        if isinstance(info, dict):
            return info
        return {"size": 0, "maxsize": 0}

    def shutdown(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)


# ============================================================
# Diff helpers
# ============================================================


def _df_summary(df: "pl.DataFrame | None") -> str:
    if df is None:
        return "None"
    return f"shape={df.height}x{df.width} cols={df.columns[:8]}"


def _df_equal(a: "pl.DataFrame | None", b: "pl.DataFrame | None") -> bool:
    """两个 DataFrame 是否值相同（处理 None / dtype 差异）。"""
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    if a.shape != b.shape:
        return False
    if a.columns != b.columns:
        return False
    try:
        return a.equals(b)
    except Exception:
        return False


def _diff_results(primary: "AnalysisResult", shadow: "AnalysisResult") -> list[_Diff]:
    diffs: list[_Diff] = []
    fields = (
        "rain_flow_for_report",
        "rain_flow_raw",
        "export_dataframe",
        "rain_flow_anomaly",
        "qh_lake",
        "qh_lake_discharge",
    )
    for f in fields:
        a = getattr(primary, f, None)
        b = getattr(shadow, f, None)
        if not _df_equal(a, b):
            diffs.append(
                _Diff(
                    field=f,
                    primary_summary=_df_summary(a),
                    shadow_summary=_df_summary(b),
                )
            )
    return diffs
