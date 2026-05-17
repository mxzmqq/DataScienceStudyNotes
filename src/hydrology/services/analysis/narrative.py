"""雨水情实况叙述生成 —— 严格对齐《青海水情信息》月报正文排版。

排版与措辞以报告模板 ``水情信息_A3版.docx`` 为准:

一、{时段}全省主要河流雨水情实况
（一）降水
    {全省概况句}: 整体偏多/偏少 + 全省降水量区间 + 极大站
    {四流域并为一段, 以"；"分隔, 末尾"。"}: 每段 = "{流域}各站降水量在
        {区间}mm之间，{分组叙述}{历年同期极值}"
（二）径流
    {每流域独立成段, 以"；"结尾, 末段以"。详见表1、图1。"结尾}: 每段 =
        "{流域}：{分组叙述}{历年同期极值}"

分组叙述规则 (按"较常年偏多/偏少/与常年持平"对站点分组):
  - 1 组: "各站{param}{趋势}{幅度}"
  - 2 组: "除{少数站}站{param}{趋势}{幅度}外，其余各站{param}{趋势}{幅度}"
  - ≥3 组: "{少数组1}，{少数组2}，其余各站{param}{趋势}{幅度}"
           降水段额外冠以"其中"(承接 mm 区间), 径流段不冠
  少数组排序: 站数升序, 站数相同时持平>偏多>偏少
  径流叙述给站名加河名前缀 (连续同河名只写一次), 降水叙述只用站名

输入 DataFrame 为 ``AnalysisResult.rain_flow_raw`` (SP 原始英文列):
``basin, stnm, river, p, p_anom, p_anom_pct, p_rank, q, q_anom_pct, q_rank``。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import polars as pl

from hydrology.core.constants import INLAND_BASIN_GROUP, MAIN_BASINS

if TYPE_CHECKING:
    from hydrology.core.time_range import AnyTimeRange

__all__ = ["build_narrative", "qh_lake_basin_lead"]

# 持平阈值: 百分比距平 ±5%, 绝对距平 ±0.1mm
_RATIO_EQUAL = 5.0
_DIFF_EQUAL = 0.1

_TREND_LABEL = {"more": "较常年偏多", "less": "较常年偏少", "equal": "与常年持平"}
_TREND_DESC = {"more": "偏多", "less": "偏少", "equal": "持平"}
# 站数相同时的优先级: 持平 > 偏多 > 偏少
_TIE_BREAK = {"equal": 3, "more": 2, "less": 1}


# ======================================================================
# 基础工具
# ======================================================================


def _trend_expr(col: pl.Expr, threshold: float) -> pl.Expr:
    """把距平列分类为 more / less / equal。"""
    return (
        pl.when(col > threshold)
        .then(pl.lit("more"))
        .when(col < -threshold)
        .then(pl.lit("less"))
        .otherwise(pl.lit("equal"))
    )


def _dominant_trend(trends: pl.Series) -> str:
    """序列中占主导的趋势 (偏多/偏少/持平)。"""
    clean = trends.drop_nulls()
    if clean.is_empty():
        return "持平"
    counts = clean.value_counts(sort=True)
    return _TREND_DESC.get(str(counts.row(0)[0]), "持平")


def _amount_range(series: pl.Series) -> str:
    """实测量值区间, 如 "22.2～141.4" (一位小数; 上下界相同时只返回一个数)。"""
    vals = series.cast(pl.Float64, strict=False).drop_nulls()
    if vals.is_empty():
        return ""
    lo, hi = float(vals.min()), float(vals.max())  # type: ignore[arg-type]
    return f"{lo:.1f}" if abs(hi - lo) < 0.05 else f"{lo:.1f}～{hi:.1f}"


def _anomaly_range(series: pl.Series, *, is_pct: bool) -> str:
    """距平幅度区间。

    ``is_pct=True``: 百分比距平 → "成 / 倍" (如 "4～7成"、"5成～1.2倍");
    ``is_pct=False``: 绝对距平 → "mm" (如 "3.5～8.2mm")。
    """
    vals = series.cast(pl.Float64, strict=False).drop_nulls().abs()
    if vals.is_empty():
        return ""
    lo, hi = float(vals.min()), float(vals.max())  # type: ignore[arg-type]

    if not is_pct:
        lo_s = f"{lo:.1f}".rstrip("0").rstrip(".")
        hi_s = f"{hi:.1f}".rstrip("0").rstrip(".")
        return f"{lo_s}mm" if lo_s == hi_s else f"{lo_s}～{hi_s}mm"

    def cheng_bei(pct: float) -> tuple[str, str]:
        """百分比 → (数值, 单位)。≥100% 记"倍", 否则四舍五入到"成"。"""
        if pct >= 100:
            return f"{round(pct / 100, 1):.1f}".replace(".0", ""), "倍"
        tenths = int(pct / 10 + 0.5)
        return ("1", "倍") if tenths >= 10 else (str(tenths), "成")

    lo_val, lo_unit = cheng_bei(lo)
    hi_val, hi_unit = cheng_bei(hi)
    if lo_val == hi_val and lo_unit == hi_unit:
        return f"{lo_val}{lo_unit}"
    if lo_unit == hi_unit:
        return f"{lo_val}～{hi_val}{lo_unit}"
    return f"{lo_val}{lo_unit}～{hi_val}{hi_unit}"


def _station_names(df: pl.DataFrame, *, with_river: bool) -> str:
    """站名顿号串。``with_river`` 时给站名加河名前缀, 连续同河名只写一次。"""
    if not with_river or "river" not in df.columns:
        return "、".join(df.get_column("stnm").drop_nulls().to_list())
    names: list[str] = []
    prev_river: str | None = None
    for river, stnm in df.select("river", "stnm").iter_rows():
        if river and river != prev_river:
            names.append(f"{river}{stnm}")
            prev_river = river
        else:
            names.append(str(stnm))
    return "、".join(names)


def _basin_subset(df: pl.DataFrame, basin: str) -> pl.DataFrame:
    """取某流域的子集。"内陆河流域"段并入青海湖流域 (与报告口径一致)。"""
    if basin == "内陆河流域":
        return df.filter(pl.col("basin").is_in(list(INLAND_BASIN_GROUP)))
    return df.filter(pl.col("basin") == basin)


# ======================================================================
# 分组叙述
# ======================================================================


def _group_label(trend: str, group: pl.DataFrame, val_col: str, *, is_pct: bool) -> str:
    """单个趋势组的"趋势 + 幅度"短语, 如 "较常年偏多4～7成"、"与常年持平"。"""
    label = _TREND_LABEL[trend]
    if trend != "equal":
        label += _anomaly_range(group.get_column(val_col), is_pct=is_pct)
    return label


def _distribution(
    df: pl.DataFrame,
    *,
    param: str,
    val_col: str,
    is_pct: bool,
    with_river: bool,
    qizhong: bool,
) -> str:
    """生成一个流域的站点分组叙述。"""
    work = df.with_columns(pl.col(val_col).cast(pl.Float64, strict=False)).drop_nulls(
        subset=[val_col],
    )
    if work.is_empty():
        return ""

    threshold = _RATIO_EQUAL if is_pct else _DIFF_EQUAL
    work = work.with_columns(_trend_expr(pl.col(val_col), threshold).alias("_trend"))

    groups: dict[str, pl.DataFrame] = {}
    for trend in _TREND_LABEL:
        g = work.filter(pl.col("_trend") == trend)
        if not g.is_empty():
            groups[trend] = g
    if not groups:
        return ""

    # 多数组("其余各站") = 站数最多的组; 少数组按站数升序、持平>偏多>偏少
    ranked = sorted(groups, key=lambda t: (groups[t].height, _TIE_BREAK[t]), reverse=True)
    major = ranked[0]
    minors = sorted(groups.keys() - {major}, key=lambda t: (groups[t].height, -_TIE_BREAK[t]))

    def named_clause(trend: str) -> str:
        stns = _station_names(groups[trend], with_river=with_river)
        return f"{stns}站{param}{_group_label(trend, groups[trend], val_col, is_pct=is_pct)}"

    # 单组: 全流域同一趋势
    if not minors:
        return f"各站{param}{_group_label(major, groups[major], val_col, is_pct=is_pct)}"

    major_clause = f"其余各站{param}{_group_label(major, groups[major], val_col, is_pct=is_pct)}"

    # 两组: "除……外，其余各站……"
    if len(minors) == 1:
        return f"除{named_clause(minors[0])}外，{major_clause}"

    # 三组: 少数组顺序排列后接"其余各站……"; 降水段冠以"其中"
    body = "，".join([*(named_clause(t) for t in minors), major_clause])
    return f"其中{body}" if qizhong else body


def _extreme_records(df: pl.DataFrame, rank_col: str, param: str) -> str:
    """历年同期最大 / 次大站点提醒, 以"，"接在分组叙述之后。"""
    if rank_col not in df.columns:
        return ""
    ranked = df.filter(pl.col(rank_col).is_in([1, 2]))
    if ranked.is_empty():
        return ""
    parts: list[str] = []
    for rank, word in ((1, "最大值"), (2, "次大值")):
        names = ranked.filter(pl.col(rank_col) == rank).get_column("stnm").drop_nulls().to_list()
        if names:
            parts.append(f"{'、'.join(names)}站{param}为历年同期{word}")
    return "，" + "，".join(parts) if parts else ""


# ======================================================================
# 段落组装
# ======================================================================


def _rain_overview(df: pl.DataFrame, period: str, *, val_col: str, is_pct: bool) -> str:
    """（一）降水的全省概况句。"""
    cols = [c for c in ("stnm", "p", val_col) if c in df.columns]
    if "p" not in cols or val_col not in cols:
        return ""
    work = df.select(cols).drop_nulls()
    if work.is_empty():
        return ""
    threshold = _RATIO_EQUAL if is_pct else _DIFF_EQUAL
    trends = work.select(_trend_expr(pl.col(val_col), threshold).alias("t")).get_column("t")
    major = _dominant_trend(trends)
    top = work.sort("p", descending=True)
    max_stn, max_v = top.item(0, "stnm"), float(top.item(0, "p"))
    min_v = float(work.get_column("p").min())  # type: ignore[arg-type]
    return (
        f"{period}全省各站降水量整体{major}，"
        f"各站降水量在{min_v:.1f}～{max_v:.1f}mm之间，"
        f"其中{max_stn}站降水量最大为{max_v:.1f}mm。"
    )


def _rain_basins(df: pl.DataFrame, *, val_col: str, is_pct: bool) -> str:
    """（一）降水的四流域并段, 以"；"分隔, 末尾"。"。"""
    segments: list[str] = []
    for basin in MAIN_BASINS:
        sub = _basin_subset(df, basin)
        if sub.is_empty():
            continue
        dist = _distribution(
            sub,
            param="降水量",
            val_col=val_col,
            is_pct=is_pct,
            with_river=False,
            qizhong=True,
        )
        if not dist:
            continue
        amount = _amount_range(sub.get_column("p")) if "p" in sub.columns else ""
        prefix = f"{basin}各站降水量在{amount}mm之间，" if amount else f"{basin}各站降水量"
        segments.append(f"{prefix}{dist}{_extreme_records(sub, 'p_rank', '降水量')}")
    return "；".join(segments) + "。" if segments else ""


def _flow_basins(df: pl.DataFrame) -> list[str]:
    """（二）径流的逐流域段落 (每流域独立成段)。"""
    paragraphs: list[str] = []
    for basin in MAIN_BASINS:
        sub = _basin_subset(df, basin)
        if sub.is_empty():
            continue
        dist = _distribution(
            sub,
            param="来水量",
            val_col="q_anom_pct",
            is_pct=True,
            with_river=True,
            qizhong=False,
        )
        if not dist:
            continue
        paragraphs.append(f"{basin}：{dist}{_extreme_records(sub, 'q_rank', '来水量')}")
    return paragraphs


def _period_phrase(tr: AnyTimeRange) -> str:
    """时段措辞: "8月" / "7～8月" / "8月上旬" / "8月上旬至9月中旬"。"""
    if tr.start_dekad is None:
        return (
            f"{tr.start_month}月" if tr.is_single_month else f"{tr.start_month}～{tr.end_month}月"
        )
    start = tr.start_dekad.label
    end_dekad = tr.end_dekad or tr.start_dekad
    if tr.is_single_month and end_dekad == tr.start_dekad:
        return f"{tr.start_month}月{start}"
    return f"{tr.start_month}月{start}至{tr.end_month}月{end_dekad.label}"


# ======================================================================
# 主入口
# ======================================================================


def build_narrative(df: pl.DataFrame, *, flood_season: bool, tr: AnyTimeRange) -> str:
    """生成"一、全省主要河流雨水情实况"完整叙述文本。

    Args:
        df: ``AnalysisResult.rain_flow_raw`` —— SP 原始英文列。
        flood_season: 是否汛期。汛期降水按百分比距平叙述, 非汛期按 mm 绝对距平。
        tr: 时段模型, 用于生成时段措辞。

    Returns:
        多行文本; 数据为空或缺必要列时返回空串 (调用方据此显示空状态)。
    """
    if df.is_empty() or not {"basin", "stnm"}.issubset(df.columns):
        return ""

    period = _period_phrase(tr)
    # 标题用"{m}月", 正文概况句用"{m}月份" (与水情月报模板措辞一致)。
    overview_period = (
        f"{tr.start_month}月份" if tr.start_dekad is None and tr.is_single_month else period
    )
    lines: list[str] = [f"一、{period}全省主要河流雨水情实况"]

    # （一）降水 —— 汛期看百分比距平, 非汛期看 mm 绝对距平
    rain_col = "p_anom_pct" if flood_season else "p_anom"
    lines.append("（一）降水")
    if rain_col in df.columns:
        overview = _rain_overview(df, overview_period, val_col=rain_col, is_pct=flood_season)
        if overview:
            lines.append(f"    {overview}")
        basins = _rain_basins(df, val_col=rain_col, is_pct=flood_season)
        if basins:
            lines.append(f"    {basins}")

    # （二）径流 —— 始终按百分比距平; 每流域独立成段
    lines.append("（二）径流")
    flow_paragraphs = _flow_basins(df)
    for i, paragraph in enumerate(flow_paragraphs):
        tail = "。详见表1、图1。" if i == len(flow_paragraphs) - 1 else "；"
        lines.append(f"    {paragraph}{tail}")
    if not flow_paragraphs:
        lines.append("    详见表1、图1。")

    return "\n".join(lines)


def qh_lake_basin_lead(df: pl.DataFrame, *, flood_season: bool) -> str:
    """青海湖流域的降水 + 径流引导句 (月报"二、青海湖水位面积实况"段首)。

    形如 "青海湖流域各站降水量在A～Bmm之间，{降水分组}；{径流分组}"。
    数据缺失时返回空串。
    """
    if df.is_empty() or "basin" not in df.columns:
        return ""
    sub = df.filter(pl.col("basin") == "青海湖流域")
    if sub.is_empty():
        return ""

    segments: list[str] = []
    rain_col = "p_anom_pct" if flood_season else "p_anom"
    if rain_col in sub.columns:
        rain = _distribution(
            sub,
            param="降水量",
            val_col=rain_col,
            is_pct=flood_season,
            with_river=False,
            qizhong=True,
        )
        if rain:
            amount = _amount_range(sub.get_column("p")) if "p" in sub.columns else ""
            head = f"青海湖流域各站降水量在{amount}mm之间，" if amount else "青海湖流域各站降水量"
            segments.append(f"{head}{rain}")
    if "q_anom_pct" in sub.columns:
        flow = _distribution(
            sub,
            param="来水量",
            val_col="q_anom_pct",
            is_pct=True,
            with_river=False,
            qizhong=False,
        )
        if flow:
            segments.append(flow)
    return "；".join(segments)
