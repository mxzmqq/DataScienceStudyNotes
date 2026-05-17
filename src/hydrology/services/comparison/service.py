"""Day / dekad / month comparison service.

Replaces the legacy ``spCompareMonthPeriodDayValue`` stored procedure (which
returned three result sets side-by-side) with three orchestrated calls to the
new ``usp_hydro_data_query``:

    - **Day**  : DATE_RANGE mode over a single date
    - **Dekad**: DEKAD mode over (month, dekad)
    - **Month**: MONTH mode over the same month

The three resulting DataFrames are joined on ``stcd`` to produce a side-by-side
comparison table matching the legacy ``compare_day_period_month_data`` output.

Because the new SP returns extra historical columns (rank, anomaly percent),
the comparison view is **richer** than the legacy output — callers that need
the legacy column subset can use :meth:`ComparisonResult.legacy_view`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import polars as pl
from loguru import logger

from hydrology.core.enums import HydroQueryMode

if TYPE_CHECKING:
    from datetime import date

    from hydrology.core.protocols import HydroRepository


__all__ = ["ComparisonResult", "ComparisonService"]


@dataclass(frozen=True, slots=True)
class ComparisonResult:
    """Bundle of three projections + a wide side-by-side view."""

    day: pl.DataFrame
    dekad: pl.DataFrame
    month: pl.DataFrame
    wide: pl.DataFrame
    target_date: date

    def legacy_view(self) -> pl.DataFrame:
        """Subset matching the legacy 4-column display.

        Legacy ``compare_day_period_month_data`` exposed (河名/站名 + 3 numeric
        columns: 日, 旬, 月). We reproduce that here using rainfall.
        """
        return self.wide.select(
            "stcd",
            "stnm",
            "river",
            pl.col("p_day").alias("日降水量(mm)"),
            pl.col("p_dekad").alias("旬降水量(mm)"),
            pl.col("p_month").alias("月降水量(mm)"),
        )


class ComparisonService:
    """Compute day vs. dekad vs. month side-by-side comparisons."""

    __slots__ = ("_repo",)

    def __init__(self, repo: HydroRepository) -> None:
        self._repo = repo

    def compare(self, target_day: date) -> ComparisonResult:
        """Produce the comparison for *target_day* (its month + dekad + day)."""
        year, month, day_of_month = target_day.year, target_day.month, target_day.day
        # Dekad mapping: 1-10 → 上旬, 11-20 → 中旬, 21-EOM → 下旬.
        dekad = 1 if day_of_month <= 10 else 2 if day_of_month <= 20 else 3

        logger.info(
            "ComparisonService.compare year={y} month={m} day={d} dekad={k}",
            y=year,
            m=month,
            d=day_of_month,
            k=dekad,
        )

        day_df = self._repo.fetch_hydro_data(
            HydroQueryMode.DATE_RANGE,
            start_date=target_day,
            end_date=target_day,
        )
        dekad_df = self._repo.fetch_hydro_data(
            HydroQueryMode.DEKAD,
            year=year,
            start_month=month,
            end_month=month,
            start_dekad=dekad,
            end_dekad=dekad,
        )
        month_df = self._repo.fetch_hydro_data(
            HydroQueryMode.MONTH,
            year=year,
            start_month=month,
            end_month=month,
        )

        wide = self._build_wide(day_df, dekad_df, month_df)
        return ComparisonResult(
            day=day_df,
            dekad=dekad_df,
            month=month_df,
            wide=wide,
            target_date=target_day,
        )

    @staticmethod
    def _build_wide(
        day: pl.DataFrame,
        dekad: pl.DataFrame,
        month: pl.DataFrame,
    ) -> pl.DataFrame:
        """Side-by-side join on ``stcd``. Keeps station metadata from MONTH (richest)."""
        keys = ["stcd"]
        out = month.select("stcd", "stnm", "river", "basin", "address")

        for tag, df in (("day", day), ("dekad", dekad), ("month", month)):
            sub = df.select(
                "stcd",
                pl.col("p").alias(f"p_{tag}"),
                pl.col("p_anom_pct").alias(f"p_anom_pct_{tag}"),
                pl.col("q").alias(f"q_{tag}"),
                pl.col("q_anom_pct").alias(f"q_anom_pct_{tag}"),
            )
            out = out.join(sub, on=keys, how="left")
        return out
