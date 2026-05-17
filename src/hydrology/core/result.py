"""``Result[T, E] = Ok[T] | Err[E]`` — 函数式失败建模。

用法场景：Service 层的"预期失败"（数据为空、用户传错参数）不抛异常，
而是返回 ``Err``。**未预期崩溃**仍走异常（解释器级错误、类型错误等）。

::

    def execute(req: QueryRequest) -> Result[AnalysisResult, HydrologyError]:
        match strat.fetch(req):
            case Ok(df):
                return Ok(self._build_analysis(df, req))
            case Err(e):
                return Err(e)

UI 侧用 ``match`` 拆包：

    match svc.execute(req):
        case Ok(result):
            self._show(result)
        case Err(error):
            self._handle(error)
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Ok[T]:
    value: T


@dataclass(frozen=True, slots=True)
class Err[E: BaseException]:
    error: E


type Result[T, E] = Ok[T] | Err[E]


__all__ = ["Err", "Ok", "Result"]
