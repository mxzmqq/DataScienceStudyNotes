"""Logging — Loguru 集中配置 + trace 字段 + audit 通道。

合并自 ``infra/logging/{setup,audit}.py``。

输出 sink 矩阵
==============
    stderr          : level≥INFO, 带 trace_id
    app_YYYYMMDD    : level=DEBUG, 30 天滚动
    sql_YYYYMMDD    : channel=='sql' 才输出, 用于 SP 调优
    audit_YYYYMMDD  : channel=='audit' 才输出, 用户行为审计

日志格式
========
::

    2026-05-17 10:23:45.123 | INFO     | trace=ab12cd34ef56 |
    hydrology.services.query:execute:67 - QueryService.execute: ...
"""

from __future__ import annotations

import json
import sys
from datetime import datetime
from typing import TYPE_CHECKING, Any

from loguru import logger

from hydrology.core.observability import current_trace_id

if TYPE_CHECKING:
    from pathlib import Path


__all__ = ["audit", "setup_logging"]


_FORMAT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | "
    "{level: <8} | trace={extra[trace]: <12} | "
    "{name}:{function}:{line} - {message}"
)


def _ensure_trace(record: dict[str, Any]) -> None:
    """每条日志记录确保 ``extra.trace`` 字段存在（取当前 ContextVar 值）。"""
    if "trace" not in record["extra"]:
        record["extra"]["trace"] = current_trace_id()


def setup_logging(*, log_dir: "Path", level: str = "INFO") -> None:
    """全局 Loguru 配置。在 ``app.main()`` 起点调用一次。"""
    logger.remove()

    # ContextVar → loguru extra
    logger.configure(patcher=_ensure_trace)

    # stderr: 用户看的
    logger.add(sys.stderr, level=level, format=_FORMAT, enqueue=True)

    log_dir.mkdir(parents=True, exist_ok=True)

    # 主应用日志
    logger.add(
        log_dir / "app_{time:YYYYMMDD}.log",
        level="DEBUG",
        rotation="00:00",
        retention="30 days",
        format=_FORMAT,
        encoding="utf-8",
        enqueue=True,
    )
    # SQL 通道（SP 调优）
    logger.add(
        log_dir / "sql_{time:YYYYMMDD}.log",
        level="DEBUG",
        rotation="00:00",
        retention="14 days",
        format=_FORMAT,
        filter=lambda r: r["extra"].get("channel") == "sql",
        encoding="utf-8",
        enqueue=True,
    )
    # Audit 通道（用户行为审计）
    logger.add(
        log_dir / "audit_{time:YYYYMMDD}.log",
        level="INFO",
        rotation="00:00",
        retention="180 days",
        format="{message}",  # audit 自己组织 JSON
        filter=lambda r: r["extra"].get("channel") == "audit",
        encoding="utf-8",
        enqueue=True,
    )


def audit(
    action: str,
    *,
    params: dict[str, Any] | None = None,
    outcome: str = "success",
    duration_ms: float | None = None,
    user: str | None = None,
) -> None:
    """记录用户行为。每行 JSON，便于 grep 与导入数仓。

    用法::

        audit("export_report", params={"year": 2021, "month": 8},
              outcome="success", duration_ms=4231)
    """
    import getpass

    payload = {
        "ts": datetime.now().isoformat(),
        "trace": current_trace_id(),
        "user": user or getpass.getuser(),
        "action": action,
        "params": params or {},
        "outcome": outcome,
    }
    if duration_ms is not None:
        payload["duration_ms"] = round(float(duration_ms), 1)
    logger.bind(channel="audit").info(json.dumps(payload, ensure_ascii=False))
