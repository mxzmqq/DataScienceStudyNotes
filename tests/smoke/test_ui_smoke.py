"""UI 装配链端到端烟测 (qfluentwidgets stack).

历史 bug pin:
    - 构造顺序错（widget __init__ 用 self.X 但 X 还没赋值）
    - VM/widget 信号连线时方法名漏写
    - FluentWindow.addSubInterface 参数错

跑这个测试需要 PySide6 + qfluentwidgets + QT_QPA_PLATFORM=offscreen。
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qfluentwidgets")

from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="module")
def qt_app() -> QApplication:
    return QApplication.instance() or QApplication([])


# ============================================================
# Widget construction smoke
# ============================================================


def test_widget_query_form_constructs(qt_app: QApplication) -> None:
    """关键：query_form 的 4 个子表单 + SegmentedWidget 都正确装配."""
    from hydrology.ui.widgets import QueryForm

    w = QueryForm()
    assert w._stack.count() == 4
    assert w._month is not None
    assert w._dekad is not None
    assert w._week is not None
    assert w._date is not None


def test_widget_forecast_form_constructs(qt_app: QApplication) -> None:
    from hydrology.ui.widgets import ForecastForm

    w = ForecastForm()
    assert len(w._station_checks) >= 1


def test_widget_result_table_constructs(qt_app: QApplication) -> None:
    from hydrology.ui.widgets import ResultTable

    t = ResultTable()
    assert t.polars_model is not None


def test_widget_charts_construct(qt_app: QApplication) -> None:
    from hydrology.ui.widgets import AnomalyBarChart, LakeLineChart

    AnomalyBarChart()
    LakeLineChart()


# ============================================================
# Main window
# ============================================================


def test_main_window_constructs(qt_app: QApplication) -> None:
    """FluentWindow + 4 子界面装配正常."""
    from hydrology.ui.main_window import MainWindow

    mw = MainWindow()
    assert mw.windowTitle() == "青海水情桌面系统"
    # 4 个 sub-interface 在 stackedWidget 里
    assert mw.stackedWidget.count() == 4
    # 内部组件就位
    assert mw.analysis_view.query_form is not None
    assert mw.forecast_view.forecast_form is not None


def test_main_window_bind_full(qt_app: QApplication) -> None:
    """bind(ctx) 触发全部信号连线 — 任何 VM 方法漏写立即 AttributeError."""
    from hydrology.ui.controllers import ExportDispatcher, WorkerOrchestrator
    from hydrology.ui.main_window import MainWindow
    from hydrology.ui.view_model import ForecastViewModel, QueryViewModel

    orch = WorkerOrchestrator()
    qvm = QueryViewModel(orchestrator=orch, service=MagicMock(info={"size": 0, "maxsize": 10}))
    fvm = ForecastViewModel(orchestrator=orch, service=MagicMock())
    disp = ExportDispatcher(
        excel_factory=MagicMock(),
        report_builder=MagicMock(),
        comparison_export_factory=MagicMock(),
        output_root=Path("/tmp"),
        orchestrator=orch,
    )
    ctx = MagicMock()
    ctx.query_vm = qvm
    ctx.forecast_vm = fvm
    ctx.export_dispatcher = disp
    ctx.orchestrator = orch

    mw = MainWindow()
    mw.bind(ctx)


def test_view_models_have_cancel(qt_app: QApplication) -> None:
    """两个 VM 都必须有 cancel()。"""
    from hydrology.ui.controllers import WorkerOrchestrator
    from hydrology.ui.view_model import ForecastViewModel, QueryViewModel

    orch = WorkerOrchestrator()
    qvm = QueryViewModel(orchestrator=orch, service=MagicMock())
    fvm = ForecastViewModel(orchestrator=orch, service=MagicMock())
    assert callable(qvm.cancel)
    assert callable(fvm.cancel)
    qvm.cancel()
    fvm.cancel()


# ============================================================
# Theme switching
# ============================================================


def test_theme_setters_dont_crash(qt_app: QApplication) -> None:
    """setTheme LIGHT/DARK/AUTO 都不抛."""
    from qfluentwidgets import Theme, setTheme

    setTheme(Theme.LIGHT)
    setTheme(Theme.DARK)
    setTheme(Theme.AUTO)


def test_theme_controller_force_mode(qt_app: QApplication) -> None:
    from hydrology.ui.controllers import ThemeController
    from hydrology.ui.main_window import MainWindow

    mw = MainWindow()
    tc = ThemeController(mw)
    tc.apply_initial()
    tc.force_mode("light")
    tc.force_mode("dark")
    tc.force_mode("auto")


# ============================================================
# 真实点击模拟 — pin 死 SegmentedWidget/Pivot onClick signal-arity bug
# ============================================================


def test_query_form_segment_switching_via_signal(qt_app: QApplication) -> None:
    """模拟点击「按旬」→ stack 应切到 DekadSubForm.

    之前 bug：onClick 用 0 参 lambda，但 itemClicked 是 Signal(bool) 1 参，
    Qt 静默吞异常 → 点击没反应。
    """
    from hydrology.ui.widgets import QueryForm

    w = QueryForm()
    assert w._stack.currentIndex() == 0  # 默认按月

    # 模拟用户点击「按旬」— 通过 setCurrentItem 触发 currentItemChanged 信号
    w._segmented.setCurrentItem("dekad")
    assert w._stack.currentIndex() == 1, "切换到按旬失败"

    w._segmented.setCurrentItem("week")
    assert w._stack.currentIndex() == 2, "切换到按周失败"

    w._segmented.setCurrentItem("date")
    assert w._stack.currentIndex() == 3, "切换到按日期失败"

    w._segmented.setCurrentItem("month")
    assert w._stack.currentIndex() == 0


def test_analysis_pivot_view_switching(qt_app: QApplication) -> None:
    """模拟点击「青海湖水位」→ content_stack 应切到 LakeLineChart."""
    from hydrology.ui.main_window import AnalysisInterface

    av = AnalysisInterface()
    assert av._content_stack.currentIndex() == 0  # 数据表

    av.pivot.setCurrentItem("anomaly")
    assert av._content_stack.currentIndex() == 1, "切换距平柱状图失败"

    av.pivot.setCurrentItem("lake")
    assert av._content_stack.currentIndex() == 2, "切换青海湖水位失败"

    av.pivot.setCurrentItem("table")
    assert av._content_stack.currentIndex() == 0


# ============================================================
# 导出按钮的 QFileDialog 接线
# ============================================================


def test_export_dispatcher_accepts_save_path(qt_app: QApplication) -> None:
    """ExportDispatcher.export_excel/report/comparison 都必须接受 save_path 参数."""
    import inspect

    from hydrology.ui.controllers import ExportDispatcher

    for method_name in ("export_excel", "export_report", "export_comparison"):
        sig = inspect.signature(getattr(ExportDispatcher, method_name))
        assert "save_path" in sig.parameters, f"{method_name} 缺 save_path 参数"


# ============================================================
# ComparisonInterface 真实交互
# ============================================================


def test_comparison_interface_has_real_controls(qt_app: QApplication) -> None:
    """对比页应该有 DateEdit + 执行按钮 + 导出按钮 (不是占位 card)."""
    from hydrology.ui.main_window import ComparisonInterface

    cv = ComparisonInterface()
    # 关键控件就位
    assert cv._date_edit is not None
    assert cv._btn_run is not None
    assert cv._btn_export is not None
    # 信号定义
    assert hasattr(cv, "compare_requested")
    assert hasattr(cv, "export_requested")
    # 初始状态: 导出禁用 (没结果)
    assert not cv._btn_export.isEnabled()
    # preset_date 不崩
    from datetime import date

    cv.preset_date(date(2021, 8, 15))


def test_comparison_emit_compare_signal(qt_app: QApplication) -> None:
    """点击「执行对比」 → compare_requested 信号带 date 出来."""
    from hydrology.ui.main_window import ComparisonInterface

    cv = ComparisonInterface()
    captured = []
    cv.compare_requested.connect(lambda d: captured.append(d))
    cv._btn_run.click()
    assert len(captured) == 1
    from datetime import date

    assert isinstance(captured[0], date)


# ============================================================
# 图表真实列名 (青海湖)
# ============================================================


def test_lake_chart_uses_real_column_names(qt_app: QApplication) -> None:
    """LakeLineChart 必须用真实 SP 返回的列名 month_start + avg_water_level."""
    from datetime import date
    from unittest.mock import MagicMock

    import polars as pl

    from hydrology.ui.widgets import LakeLineChart

    # 模拟真实 qh_lake DataFrame
    qh_lake = pl.DataFrame(
        {
            "month_start": [date(2021, 1, 1), date(2021, 2, 1), date(2021, 3, 1)],
            "avg_water_level": [3196.50, 3196.80, 3197.00],
            "lake_area": [4543.0, 4544.5, 4546.0],
        }
    )
    result = MagicMock()
    result.qh_lake = qh_lake
    result.time_range.display_label = "2021年3月"

    chart = LakeLineChart()
    chart.update_from_result(result)  # 不该抛
    # canvas 应该被替换 (非 empty)
    assert chart._canvas is not None


def test_anomaly_chart_uses_real_column_names(qt_app: QApplication) -> None:
    """AnomalyBarChart 必须用真实列名 站名 + 降水量距平(%) / 流量距平(%)."""
    from unittest.mock import MagicMock

    import polars as pl

    from hydrology.ui.widgets import AnomalyBarChart

    anomaly = pl.DataFrame(
        {
            "站名": ["唐乃亥", "贵德", "民和"],
            "河名": ["黄河", "黄河", "湟水"],
            "降水量距平(%)": [12.5, -8.0, 25.3],
            "流量距平(%)": [5.0, -12.0, 18.0],
        }
    )
    result = MagicMock()
    result.rain_flow_anomaly = anomaly
    result.time_range.display_label = "2021年7月"

    chart = AnomalyBarChart()
    chart.update_from_result(result)
    assert chart._canvas is not None
