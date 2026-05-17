"""业务常量 — 集中管理，禁止散落到 service / ui 内。"""

from __future__ import annotations

from typing import Final

# ----- Station-level filtering --------------------------------------------

# 旧 ``get_data.py`` 内嵌的 4 个永久排除站码。注释仅提及 3 站，但代码实际
# 排除 4 个；这里保留全部 4 个以保 parity。
EXCLUDED_STATION_CODES: Final[frozenset[str]] = frozenset(
    {"40405800", "40202350", "40201900", "40410600"},
)

# ----- Basin organisation -------------------------------------------------

MAIN_BASINS: Final[tuple[str, ...]] = (
    "湟水流域",
    "黄河上游",
    "内陆河流域",
    "长江上游",
)

QH_LAKE_BASIN: Final[str] = "青海湖流域"

HUANGSHUI_MAIN_STATIONS: Final[frozenset[str]] = frozenset(
    {"海晏", "湟源", "西宁", "乐都"},
)

INLAND_BASIN_GROUP: Final[tuple[str, ...]] = ("青海湖流域", "内陆河流域")

# ----- Seasonal -----------------------------------------------------------

FLOOD_SEASON_MONTHS: Final[frozenset[int]] = frozenset({6, 7, 8, 9})

# ----- Anomaly thresholds (legacy parity) ---------------------------------

ANOMALY_THRESHOLD_FLOOD: Final[float] = 8.0
ANOMALY_THRESHOLD_NORMAL: Final[float] = 0.01
FLOW_ANOMALY_THRESHOLD: Final[float] = 8.0
FLOOD_DEVIATION_THRESHOLD: Final[float] = ANOMALY_THRESHOLD_FLOOD

BASIN_DOMINANCE_RATIO: Final[float] = 0.6

# ----- Anomaly bar chart 10 站 ---------------------------------------------

ANOMALY_TARGET_STATIONS: Final[tuple[str, ...]] = (
    "海晏",
    "湟源",
    "西纳川",
    "桥头",
    "西宁",
    "乐都",
    "同仁",
    "德令哈",
    "布哈河口",
    "直门达",
)

# ----- Unit strings -------------------------------------------------------

M3_PER_S: Final[str] = f"m{chr(179)}/s"  # m³/s — 避免 unicode 拼写歧义
