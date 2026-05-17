"""可观测性 — 调用链 trace ID + 进程内指标聚合。

零外部依赖（不依赖 OpenTelemetry / Prometheus），仅 ``ContextVar`` + ``dict``。

trace_id 流转
=============
1. ``QueryViewModel._dispatch`` 入口调 :func:`new_trace_id`
2. ``BaseWorker.run`` 内 :func:`with_trace` 在新线程中恢复
3. ``BaseRepository._query`` / Service / VM 内 ``logger.bind(trace=...)`` 输出
4. UI 状态栏右下角显示前 8 位（调试模式），用户截图就能反查

指标命名约定
============
    hydro.sp.duration_ms{proc}      — 单次 SP 调用耗时
    hydro.cache.hit{layer}          — 缓存命中
    hydro.cache.miss{layer}         — 缓存未命中
    hydro.report.duration_ms{fmt}   — 报告渲染耗时
    hydro.forecast.station_ms       — 单站预测耗时
    hydro.error.count{type}         — 异常计数（按异常类名）
"""

from __future__ import annotations

import json
import threading
import time
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "MetricsRegistry",
    "current_trace_id",
    "global_metrics",
    "new_trace_id",
    "trace_block",
    "with_trace",
]


# ============================================================
# Trace ID
# ============================================================


_trace_id_var: ContextVar[str] = ContextVar("hydro_trace_id", default="-")


def new_trace_id() -> str:
    """生成新 trace_id 并写入当前 ContextVar。返回新值供日志/状态栏显示。"""
    tid = uuid4().hex[:12]
    _trace_id_var.set(tid)
    return tid


def current_trace_id() -> str:
    """读当前 ContextVar；未设置返回 ``"-"``。"""
    return _trace_id_var.get()


@contextmanager
def with_trace(tid: str) -> Iterator[None]:
    """在 ``with`` 块内临时使用指定 trace_id（用于 worker 跨线程恢复）。"""
    token = _trace_id_var.set(tid)
    try:
        yield
    finally:
        _trace_id_var.reset(token)


# ============================================================
# Metrics
# ============================================================


class MetricsRegistry:
    """进程内聚合指标 — Counter + Histogram。

    线程安全：所有读写在 ``threading.RLock`` 保护下；竞争点是 SP 调用边界，
    写入频次 ~10/s 级别，锁开销可忽略。
    """

    __slots__ = ("_counters", "_histograms", "_lock")

    def __init__(self) -> None:
        self._counters: dict[str, int] = defaultdict(int)
        self._histograms: dict[str, list[float]] = defaultdict(list)
        self._lock = threading.RLock()

    def counter(self, name: str, *, tags: dict[str, str] | None = None) -> None:
        key = self._key(name, tags)
        with self._lock:
            self._counters[key] += 1

    def histogram(
        self,
        name: str,
        value_ms: float,
        *,
        tags: dict[str, str] | None = None,
    ) -> None:
        key = self._key(name, tags)
        with self._lock:
            buf = self._histograms[key]
            if len(buf) >= 4096:
                # 防内存爆炸：每 key 上限 4096 样本，超出删旧半
                buf[: len(buf) // 2] = []
            buf.append(value_ms)

    def snapshot(self) -> dict[str, object]:
        """快照所有计数器 + 直方图（P50/P95/P99/min/max/n）。"""
        with self._lock:
            counters = dict(self._counters)
            hist: dict[str, dict[str, float]] = {}
            for k, vs in self._histograms.items():
                if not vs:
                    continue
                sv = sorted(vs)
                n = len(sv)
                hist[k] = {
                    "n": float(n),
                    "p50": sv[n // 2],
                    "p95": sv[min(n - 1, int(n * 0.95))],
                    "p99": sv[min(n - 1, int(n * 0.99))],
                    "min": sv[0],
                    "max": sv[-1],
                }
        return {"counters": counters, "histograms": hist}

    def dump_jsonl(self, path: "Path") -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(self.snapshot(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @staticmethod
    def _key(name: str, tags: dict[str, str] | None) -> str:
        if not tags:
            return name
        tag_str = ",".join(f"{k}={v}" for k, v in sorted(tags.items()))
        return f"{name}{{{tag_str}}}"


_global = MetricsRegistry()


def global_metrics() -> MetricsRegistry:
    return _global


# ============================================================
# trace_block — 自动计时 + 异常计数
# ============================================================


@contextmanager
def trace_block(
    name: str,
    *,
    tags: dict[str, str] | None = None,
) -> Iterator[str]:
    """自动给一段代码计时并上报。异常时 ``hydro.error.count`` +1 后再 raise。

    用法::

        with trace_block("hydro.sp.duration_ms", tags={"proc": "usp_hydro_data_query"}):
            df = repo.fetch_hydro_data(...)
    """
    t0 = time.perf_counter()
    tid = current_trace_id()
    try:
        yield tid
    except Exception as exc:
        _global.counter(
            "hydro.error.count",
            tags={**(tags or {}), "type": type(exc).__name__},
        )
        raise
    finally:
        _global.histogram(name, (time.perf_counter() - t0) * 1000, tags=tags)
