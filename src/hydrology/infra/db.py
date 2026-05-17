"""Database 底座 — connection registry + procedures + parameterized SQL + retry.

合并自 ``infra/db/{connection,procedures,repositories/base}.py`` 三处。
设计点：

1. **零 SQL 字面量拼接** —— ``build_named_exec_sql`` 与 ``build_dynamic_query``
   是项目里**唯二**允许产生 SQL 字符串的地方；都严格类型校验后转义。
2. **重试装饰器** ``with_retry`` —— 仅对瞬时连接错误重试（指数退避），
   业务异常直通。
3. **指标 + trace** —— ``_run_sql`` 是项目唯一的 connectorx 调用点，
   自动写 metrics + 日志带 trace_id。
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping, Sequence
from datetime import date
from enum import StrEnum
from functools import wraps
from typing import TYPE_CHECKING, Any, ParamSpec, TypeVar

import polars as pl
from loguru import logger

from hydrology.core.enums import HydroQueryMode, QHLakeResultType
from hydrology.core.exceptions import (
    ConfigurationError,
    ConnectionError_,
    DataValidationError,
    StoredProcedureError,
)
from hydrology.core.observability import current_trace_id, global_metrics, trace_block

if TYPE_CHECKING:
    from hydrology.config import DatabasesConfig


__all__ = [
    "ConnectionRegistry",
    "DatabaseName",
    "HydroQueryMode",  # re-export
    "QHLakeResultType",  # re-export
    "StoredProcedure",
    "build_dynamic_query",
    "build_named_exec_sql",
    "run_sql",
    "with_retry",
]


# ============================================================
# Database names + connection registry
# ============================================================


class DatabaseName(StrEnum):
    """4 个数据库的逻辑名。"""

    BASIC_HYDRO = "basic_hydro"  # 基础水文数据库
    REALTIME = "realtime"  # 实时雨水情数据库（SP 主入口）
    SMALL_RIVER = "small_river"
    HOH_XIL = "hoh_xil"


class ConnectionRegistry:
    """按 ``DatabaseName`` 集中保管 connectorx URI。"""

    __slots__ = ("_config",)

    def __init__(self, config: "DatabasesConfig") -> None:
        self._config = config

    def get_url(self, name: DatabaseName) -> str:
        match name:
            case DatabaseName.BASIC_HYDRO:
                return self._config.basic_hydro.connectorx_url()
            case DatabaseName.REALTIME:
                return self._config.realtime.connectorx_url()
            case DatabaseName.SMALL_RIVER:
                if self._config.small_river is None:
                    raise ConfigurationError("small_river 数据库未配置")
                return self._config.small_river.connectorx_url()
            case DatabaseName.HOH_XIL:
                if self._config.hoh_xil is None:
                    raise ConfigurationError("hoh_xil 数据库未配置")
                return self._config.hoh_xil.connectorx_url()


# ============================================================
# Stored procedures
# ============================================================


class StoredProcedure(StrEnum):
    """全部已注册的存储过程。"""

    HYDRO_DATA_QUERY = "dbo.usp_hydro_data_query"
    QINGHAI_LAKE_STATS = "dbo.usp_qinghai_lake_stats"


# ============================================================
# Safe SQL string construction
# ============================================================


def _quote_literal(value: object) -> str:
    """Python 值 → SQL 字面量。严格 allow-list。

    支持: int, str, date, None；其他抛 ``DataValidationError``。
    """
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        raise DataValidationError(f"bool 不允许作为 SP 参数: {value!r}")
    if isinstance(value, int):
        return str(int(value))
    if isinstance(value, date):
        return f"'{value.isoformat()}'"
    if isinstance(value, str):
        if "\x00" in value:
            raise DataValidationError("字符串参数含 null byte")
        return "N'" + value.replace("'", "''") + "'"
    raise DataValidationError(
        f"不支持的 SP 参数类型: {type(value).__name__}={value!r}",
    )


def build_named_exec_sql(proc: StoredProcedure, params: Mapping[str, object]) -> str:
    """产出 ``EXEC <proc> @key1 = <lit1>, @key2 = <lit2>``。

    与 connectorx 兼容，零注入面。**这是项目中唯一允许产生 EXEC SQL 的函数**。
    """
    if not params:
        return f"EXEC {proc.value}"
    pieces = [f"@{name} = {_quote_literal(value)}" for name, value in params.items()]
    return f"EXEC {proc.value} {', '.join(pieces)}"


def build_dynamic_query(
    query_text: str,
    params_decl: str,
    params: Mapping[str, object],
) -> str:
    """产出 ``EXEC sp_executesql N'<sql>', N'<decl>', @p = <val>, ...``。

    用法（``MonthlyPanelRepository`` 等需要参数化裸 SELECT 的场景）::

        sql = build_dynamic_query(
            "SELECT * FROM hy_mtq_e WHERE yr BETWEEN @lo AND @hi",
            "@lo INT, @hi INT",
            {"lo": 2014, "hi": 2024},
        )

    **这是项目中唯一允许产生动态 SQL 的函数**。Ruff 规则禁止其他位置 f-string SQL。
    """
    if "\x00" in query_text or "\x00" in params_decl:
        raise DataValidationError("SQL 文本含 null byte")
    body_quoted = "N'" + query_text.replace("'", "''") + "'"
    decl_quoted = "N'" + params_decl.replace("'", "''") + "'"
    bindings = ", ".join(f"@{name} = {_quote_literal(value)}" for name, value in params.items())
    return f"EXEC sp_executesql {body_quoted}, {decl_quoted}, {bindings}".strip(", ")


# ============================================================
# Retry decorator
# ============================================================


_P = ParamSpec("_P")
_R = TypeVar("_R")


def with_retry(
    *,
    max_attempts: int = 3,
    backoff_start: float = 0.5,
    backoff_max: float = 4.0,
    retry_on: tuple[type[BaseException], ...] = (ConnectionError_, OSError),
) -> Callable[[Callable[_P, _R]], Callable[_P, _R]]:
    """指数退避重试装饰器。仅对**瞬时**连接错误重试；业务错误直通。"""

    def deco(fn: Callable[_P, _R]) -> Callable[_P, _R]:
        @wraps(fn)
        def wrapper(*args: _P.args, **kwargs: _P.kwargs) -> _R:
            wait = backoff_start
            last_exc: BaseException | None = None
            for attempt in range(1, max_attempts + 1):
                try:
                    return fn(*args, **kwargs)
                except retry_on as exc:
                    last_exc = exc
                    if attempt == max_attempts:
                        break
                    logger.bind(
                        trace=current_trace_id(),
                    ).warning(
                        "retry {fn} attempt={i}/{n} after {w:.1f}s due to {e!r}",
                        fn=fn.__name__,
                        i=attempt,
                        n=max_attempts,
                        w=wait,
                        e=exc,
                    )
                    global_metrics().counter(
                        "hydro.db.retry",
                        tags={"fn": fn.__name__, "type": type(exc).__name__},
                    )
                    time.sleep(wait)
                    wait = min(wait * 2, backoff_max)
            assert last_exc is not None
            raise last_exc

        return wrapper

    return deco


# ============================================================
# Centralised connectorx invocation
# ============================================================


def _connectorx() -> Any:
    """Lazy import：connectorx 是 ~100MB native dep，dev/test 环境可能未装。"""
    try:
        import connectorx
    except ImportError as exc:
        raise StoredProcedureError(
            "connectorx",
            {},
            ImportError(
                "connectorx 未安装；请 `pip install connectorx`（≥ 0.4）",
            ),
        ) from exc
    return connectorx


@with_retry()
def run_sql(
    *,
    url: str,
    sql: str,
    label: str,
    partition_on: str | None = None,
    partition_num: int = 4,
) -> pl.DataFrame:
    """项目里唯一的 connectorx 调用入口。

    职责：
        - 计时（``hydro.sp.duration_ms{proc=label}``）
        - 日志（``logger.bind(channel='sql', trace=...)``）
        - 重试（``with_retry`` 装饰）
        - 异常包装（``StoredProcedureError``）
    """
    log = logger.bind(channel="sql", trace=current_trace_id())
    log.debug("run_sql label={label} partition_on={p}", label=label, p=partition_on)
    t0 = time.perf_counter()
    with trace_block("hydro.sp.duration_ms", tags={"proc": label}):
        try:
            cx = _connectorx()
            kwargs: dict[str, Any] = {"return_type": "polars"}
            if partition_on is not None:
                kwargs.update(
                    {"partition_on": partition_on, "partition_num": partition_num},
                )
            df = cx.read_sql(url, sql, **kwargs)
            if not isinstance(df, pl.DataFrame):
                raise StoredProcedureError(
                    label,
                    {},
                    TypeError(
                        f"connectorx 返回 {type(df).__name__}，期望 pl.DataFrame；"
                        f"检查 connectorx 版本（需 ≥ 0.4）",
                    ),
                )
        except StoredProcedureError:
            raise
        except Exception as exc:
            log.exception("SQL failed: {label}", label=label)
            raise StoredProcedureError(label, {}, exc) from exc
    ms = (time.perf_counter() - t0) * 1000
    log.info("SQL {label} rows={n} cost={ms:.1f}ms", label=label, n=df.height, ms=ms)
    return df


# ============================================================
# Convenience: invoke a stored procedure with named params
# ============================================================


def exec_proc(
    *,
    url: str,
    proc: StoredProcedure,
    params: Mapping[str, object],
    partition_on: str | None = None,
    partition_num: int = 4,
) -> pl.DataFrame:
    """合并 ``build_named_exec_sql`` + ``run_sql``。仓储层主入口。"""
    sql = build_named_exec_sql(proc, params)
    return run_sql(
        url=url,
        sql=sql,
        label=proc.value,
        partition_on=partition_on,
        partition_num=partition_num,
    )


# ============================================================
# Schema validation (#7 fix)
# ============================================================


def assert_schema(df: pl.DataFrame, expected: Sequence[str], context: str) -> None:
    """断言 DataFrame 含全部 ``expected`` 列。

    解决 issue #7：SP 改列名后下游静默崩。在每个仓储方法返回前调一次，
    第一时间报错。
    """
    from hydrology.core.exceptions import SchemaDriftError  # 避免循环

    missing = set(expected) - set(df.columns)
    if missing:
        raise SchemaDriftError(context, missing, df.columns)
