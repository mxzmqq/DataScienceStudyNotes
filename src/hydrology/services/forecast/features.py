"""特征工程 — 把月时序 DataFrame 转成模型可吃的 (X, y) 矩阵.

特征清单 (与 PRR / LSTM 共享):

  ┌──────────────────┬─────────────────────────────────────┬──────────────┐
  │ 特征名           │ 含义                                 │ 数据来源     │
  ├──────────────────┼─────────────────────────────────────┼──────────────┤
  │ lag_q_1          │ 上月径流                             │ q_m3s.shift(1)│
  │ lag_q_3_avg      │ 前 3 个月平均径流 (基流 proxy)        │ rolling mean │
  │ p_current        │ 当月降水                             │ p_mm         │
  │ lag_p_1          │ 上月降水 (土壤前期含水)              │ p_mm.shift(1)│
  │ lag_p_3_sum      │ 前 3 个月累计降水                    │ rolling sum  │
  │ month_sin        │ 月份周期 sin (季节性 1)              │ derived      │
  │ month_cos        │ 月份周期 cos (季节性 2)              │ derived      │
  │ is_flood         │ 是否汛期 6-9 月                      │ derived      │
  │ climatology_q    │ 该月历史均值 (baseline)              │ groupby month│
  └──────────────────┴─────────────────────────────────────┴──────────────┘

  目标 y = q_m3s (当月径流)

设计要点:
  - 用 polars 算所有特征 (零 pandas, 性能高)
  - 缺测处理: 滞后特征因 shift/rolling 产生的前几个月 NaN, 训练时 drop
  - 季节编码用 sin/cos 而不是 1-12 整数, 避免给模型 "12 ≈ 1" 的环形结构造成误判
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

import polars as pl

__all__ = ["FEATURE_COLS", "FeatureMatrix", "build_feature_matrix"]


# 特征列顺序 — 模型构造矩阵时必须按这个顺序
FEATURE_COLS: Final[tuple[str, ...]] = (
    "lag_q_1",
    "lag_q_3_avg",
    "p_current",
    "lag_p_1",
    "lag_p_3_sum",
    "month_sin",
    "month_cos",
    "is_flood",
    "climatology_q",
)

# 汛期月份
_FLOOD_MONTHS: Final[frozenset[int]] = frozenset({6, 7, 8, 9})


@dataclass(frozen=True, slots=True)
class FeatureMatrix:
    """训练用 (X, y) + 行元数据."""

    X: pl.DataFrame  # shape (n, len(FEATURE_COLS)), float
    y: pl.Series  # shape (n,), float, target = q_m3s
    years: pl.Series  # shape (n,), int (供 train/val 分割)
    months: pl.Series  # shape (n,), int
    climatology_by_month: dict[int, float]  # month → 该月历史均值 (1..12)

    @property
    def n_samples(self) -> int:
        return self.X.height


def build_feature_matrix(monthly: pl.DataFrame) -> FeatureMatrix:
    """从月序列构造特征矩阵.

    Args:
        monthly: schema = {year:i32, month:i32, q_m3s:f64, p_mm:f64}, 按 (year, month) 升序

    Returns:
        FeatureMatrix; 行数 < 输入行数 (前 3 个月因滞后/滚动会被 drop)

    Raises:
        ValueError: 输入列缺失 / 行数过少 (< 12)
    """
    required = {"year", "month", "q_m3s", "p_mm"}
    if not required.issubset(monthly.columns):
        raise ValueError(
            f"monthly DataFrame is missing required columns: {required - set(monthly.columns)}",
        )
    if monthly.height < 12:
        raise ValueError(
            f"need at least 12 months of data for feature engineering, got {monthly.height}",
        )

    # ---- climatology: 该月历史均值 (1..12), 用全段数据算 ----
    clim_df = (
        monthly.group_by("month").agg(pl.col("q_m3s").mean().alias("climatology_q")).sort("month")
    )
    climatology_by_month = {
        int(row["month"]): float(row["climatology_q"])
        for row in clim_df.iter_rows(named=True)
        if row["climatology_q"] is not None
    }

    # ---- 派生特征 (polars expressions, lazy + vectorized) ----
    enriched = monthly.with_columns(
        # 滞后
        pl.col("q_m3s").shift(1).alias("lag_q_1"),
        pl.col("p_mm").shift(1).alias("lag_p_1"),
        # 滚动窗口 (3 个月)
        pl.col("q_m3s").rolling_mean(window_size=3, min_samples=3).shift(1).alias("lag_q_3_avg"),
        pl.col("p_mm").rolling_sum(window_size=3, min_samples=3).shift(1).alias("lag_p_3_sum"),
        # 季节性正交编码
        ((pl.col("month").cast(pl.Float64) - 1) * (2 * math.pi / 12)).sin().alias("month_sin"),
        ((pl.col("month").cast(pl.Float64) - 1) * (2 * math.pi / 12)).cos().alias("month_cos"),
        # 汛期 binary
        pl.col("month").is_in(list(_FLOOD_MONTHS)).cast(pl.Float64).alias("is_flood"),
    ).rename({"p_mm": "p_current"})

    # climatology join (按 month)
    clim_lookup = pl.DataFrame(
        {
            "month": list(climatology_by_month.keys()),
            "climatology_q": list(climatology_by_month.values()),
        }
    ).with_columns(pl.col("month").cast(pl.Int64))

    enriched = enriched.with_columns(pl.col("month").cast(pl.Int64)).join(
        clim_lookup,
        on="month",
        how="left",
    )

    # 丢掉滞后产生 null 的前几行 + target null 的行
    enriched = enriched.drop_nulls(subset=[*FEATURE_COLS, "q_m3s"])

    if enriched.height == 0:
        raise ValueError("after dropping null-lagged rows, no samples remain")

    X = enriched.select(list(FEATURE_COLS))
    y = enriched.get_column("q_m3s")
    years = enriched.get_column("year")
    months = enriched.get_column("month")

    return FeatureMatrix(
        X=X,
        y=y,
        years=years,
        months=months,
        climatology_by_month=climatology_by_month,
    )
