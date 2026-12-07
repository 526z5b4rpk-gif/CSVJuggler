from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtWidgets import QPushButton

from csvjuggler.data.analysis import held_value
from csvjuggler.data.series import Series
from csvjuggler.main_window import MainWindow
from csvjuggler.model.indicator import IndicatorConfig, IndicatorPanelConfig
from csvjuggler.model.layout import IndicatorDockConfig, Layout
from csvjuggler.model.session import Session
from csvjuggler.ui.indicators import (
    IndicatorDock,
    IndicatorTile,
    format_value,
    indicator_value,
    is_binary,
    new_indicator,
)


@pytest.fixture
def window(qtbot, data_dir: Path) -> MainWindow:
    w = MainWindow(Session())
    qtbot.addWidget(w)
    w.resize(1400, 900)
    w.show()
    qtbot.waitExposed(w)
    w.open_files([data_dir / "simple_comma.csv"], interactive=False)
    w.plot_docks[0].plot.add_series(["simple_comma/speed"])
    return w


def _series(y: list[float], name: str = "s") -> Series:
    x = np.arange(len(y), dtype=float)
    return Series(name, x, np.asarray(y, dtype=float), "d")


# -- pure helpers ---------------------------------------------------------------------------


def test_held_value_is_the_last_sample() -> None:
    x = np.array([0.0, 1.0, 2.0])
    y = np.array([10.0, 20.0, 30.0])
    assert held_value(x, y, 0.0) == 10.0
    assert held_value(x, y, 0.99) == 10.0
    assert held_value(x, y, 1.0) == 20.0
    assert held_value(x, y, 2.0) == 30.0
    assert math.isnan(held_value(x, y, -0.1))
    assert math.isnan(held_value(x, y, 2.1))


def test_new_indicator_guesses_kind_and_scale() -> None:
    assert is_binary(_series([0, 1, 1, 0]))
    assert not is_binary(_series([0, 0.5, 1]))
    switch = new_indicator(_series([0, 1, 0]), "#123456")
    assert switch.kind == "switch" and switch.color == "#123456"
    value = new_indicator(_series([-2.0, 5.0, np.nan]), "#000000")
    assert value.kind == "value" and (value.min, value.max) == (-2.0, 5.0)
    flat = new_indicator(_series([3.0, 3.0]), "#000000")
    assert (flat.min, flat.max) == (3.0, 4.0)


def test_indicator_value_modes() -> None:
    s = _series([0.0, 10.0])
    assert indicator_value(s, "value", 0.25, "linear") == pytest.approx(2.5)
    assert indicator_value(s, "value", 0.75, "nearest") == 10.0
    assert indicator_value(s, "gauge", 0.75, "previous") == 0.0
    assert indicator_value(s, "switch", 0.75, "linear") == 0.0  # a light never interpolates
    assert math.isnan(indicator_value(None, "value", 0.5, "linear"))
    assert math.isnan(indicator_value(s, "value", None, "linear"))


def test_indicator_config_helpers() -> None:
    cfg = IndicatorConfig("d/s", min=0.0, max=10.0, threshold=0.5, alarm_high=8.0)
    assert cfg.fraction(5.0) == 0.5 and cfg.fraction(-3) == 0.0 and cfg.fraction(30) == 1.0
    assert cfg.is_on(0.5) and not cfg.is_on(0.4)
    assert cfg.in_alarm(9.0) and not cfg.in_alarm(7.0)
    assert format_value(1.23456, 2) == "1.23"
    assert format_value(math.nan, 2) == "—"


def test_panel_config_round_trip() -> None:
    panel = IndicatorPanelConfig(
        source="cursor_b",
        interpolation="previous",
        columns=3,
        indicators=[IndicatorConfig("d/a", kind="gauge", alarm_low=1.0, label="A")],
    )
    dock = IndicatorDockConfig("indicators_1", "Panneau", panel, detached=True)
    back = Layout.from_dict(Layout(indicator_docks=[dock]).to_dict()).indicator_docks[0]
    assert back == dock
    assert Layout.from_dict(Layout(indicator_docks=[dock]).to_dict()).series_ids() == {"d/a"}
    odd = IndicatorPanelConfig.from_dict(
        {"source": "??", "interpolation": "??", "indicators": [{"series_id": "x", "kind": "?"}]}
    )
    assert odd.source == "auto" and odd.interpolation == "linear"
    assert odd.indicators[0].kind == "value"


# -- tiles ----------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["value", "switch", "gauge", "bar"])
def test_tiles_paint(qtbot, kind: str) -> None:
    cfg = IndicatorConfig("d/s", kind=kind, max=10.0, alarm_high=5.0)  # type: ignore[arg-type]
    tile = IndicatorTile(cfg)
    qtbot.addWidget(tile)
    tile.set_config(tile.config, "Vitesse", "m/s")
    tile.resize(200, 150)
    for value in (math.nan, 0.0, 7.0):
        tile.set_value(value)
        tile.grab()  # paints without error
    assert tile.text == ("ON" if kind == "switch" else "7 m/s")


# -- in the application ---------------------------------------------------------------------


def test_new_panel_follows_the_playhead(window: MainWindow) -> None:
    dock = window.new_indicator_panel()
    assert isinstance(dock, IndicatorDock)
    assert window.indicator_docks == [dock]
    panel = dock.panel
    assert panel.add_series(["simple_comma/speed", "simple_comma/status"]) == [
        "simple_comma/speed",
        "simple_comma/status",
    ]
    assert panel.config.indicator("simple_comma/status").kind == "switch"  # 0/1 values
    window.time_bar.set_position(0.15)
    assert panel.value_text("simple_comma/speed") == "15.35"
    assert panel.value_text("simple_comma/status") == "ON"
    window.time_bar.set_position(0.0)
    assert panel.value_text("simple_comma/status") == "OFF"
    assert panel.header.text() == "Lecture X ou tracker (le dernier déplacé) : x = 0"
    assert panel.add_series(["simple_comma/speed"]) == []  # already there


def test_panel_follows_tracker_and_ab_cursors(window: MainWindow) -> None:
    panel = window.new_indicator_panel(series_ids=["simple_comma/speed"]).panel
    plot_dock = window.plot_docks[0]
    plot_dock.tracker.set_enabled(True)
    window._on_tracker_moved(plot_dock, 0.1)  # what the tracker does when the mouse moves
    assert panel.value_text("simple_comma/speed") == "10.2"  # auto: last of playhead/tracker

    panel.set_source("cursor_b")
    plot_dock.cursors_action.setChecked(True)
    plot_dock.cursors.set_positions(0.1, 0.2)
    assert panel.position == pytest.approx(0.2)
    assert panel.value_text("simple_comma/speed") == "20.5"
    panel.set_source("cursor_a")
    assert panel.value_text("simple_comma/speed") == "10.2"
    window.time_bar.set_position(0.3)  # not followed any more
    assert panel.value_text("simple_comma/speed") == "10.2"

    panel.set_source("tracker")
    assert panel.value_text("simple_comma/speed") == "10.2"
    panel.set_interpolation("previous")
    window._on_tracker_moved(plot_dock, 0.19)
    assert panel.value_text("simple_comma/speed") == "10.2"


def test_tile_menu_changes_kind_and_removes(window: MainWindow) -> None:
    panel = window.new_indicator_panel(series_ids=["simple_comma/speed"]).panel
    menu = panel.build_tile_menu("simple_comma/speed")
    kinds = next(a for a in menu.actions() if a.text() == "Type").menu()
    next(a for a in kinds.actions() if a.text() == "Jauge").trigger()
    assert panel.config.indicators[0].kind == "gauge"
    menu = panel.build_tile_menu("simple_comma/speed")
    next(a for a in menu.actions() if a.text() == "Retirer l'indicateur").trigger()
    assert panel.config.indicators == [] and panel.tiles == {}


def test_tree_menu_adds_to_a_panel(window: MainWindow) -> None:
    menu = window.build_tree_menu(["simple_comma/torque"])
    sub = next(a for a in menu.actions() if a.text().startswith("Afficher dans un panneau")).menu()
    next(a for a in sub.actions() if a.text() == "Nouveau panneau…").trigger()
    assert len(window.indicator_docks) == 1
    dock = window.indicator_docks[0]
    menu = window.build_tree_menu(["simple_comma/speed"])
    sub = next(a for a in menu.actions() if a.text().startswith("Afficher dans un panneau")).menu()
    next(a for a in sub.actions() if a.text() == dock.windowTitle()).trigger()
    assert [i.series_id for i in dock.panel.config.indicators] == [
        "simple_comma/torque",
        "simple_comma/speed",
    ]


def test_edit_dialog_result_is_applied(window: MainWindow) -> None:
    panel = window.new_indicator_panel(series_ids=["simple_comma/speed"]).panel

    def fake_dialog(_parent, cfg, series):
        assert series is not None and series.name == "speed"
        cfg.kind, cfg.label, cfg.decimals = "bar", "Vitesse", 1
        return cfg

    panel.edit_dialog = fake_dialog
    panel.edit_indicator("simple_comma/speed")
    ind = panel.config.indicators[0]
    assert (ind.kind, ind.label, ind.decimals) == ("bar", "Vitesse", 1)
    assert panel.tiles["simple_comma/speed"].name == "Vitesse"


def test_indicator_dialog_round_trip(qtbot) -> None:
    from csvjuggler.ui.dialogs.indicator_dialog import IndicatorDialog

    cfg = IndicatorConfig("d/s", kind="switch", threshold=2.0, on_text="Marche")
    dialog = IndicatorDialog(cfg, _series([0, 5]))
    qtbot.addWidget(dialog)
    dialog.high_check.setChecked(True)
    dialog.high_spin.setValue(4.0)
    dialog._fit_scale()
    out = dialog.result_config()
    assert out.kind == "switch" and out.threshold == 2.0 and out.on_text == "Marche"
    assert out.alarm_high == 4.0 and out.alarm_low is None
    assert (out.min, out.max) == (0.0, 5.0)
    assert out.label is None and out.decimals is None


def test_panels_saved_restored_and_modified(window: MainWindow, tmp_path: Path) -> None:
    dock = window.new_indicator_panel(series_ids=["simple_comma/speed"])
    dock.panel.set_source("cursor_a")
    dock.rename("Banc")
    window.mark_saved()
    dock.panel.set_kind("simple_comma/speed", "gauge")
    window.update_modified()
    assert window.is_modified()
    path = window.save_layout(tmp_path / "ind.cjl.json")

    window.load_layout(path, interactive=False)
    assert len(window.indicator_docks) == 1
    restored = window.indicator_docks[0]
    assert restored is not dock
    assert restored.windowTitle() == "Banc"
    assert restored.panel.config.source == "cursor_a"
    assert restored.panel.config.indicators[0].kind == "gauge"


def test_detach_close_and_clear(window: MainWindow) -> None:
    dock = window.new_indicator_panel(series_ids=["simple_comma/speed"])
    dock.detach()
    assert dock.detached
    second = window.new_indicator_panel()
    window.close_all_plots()
    assert window.indicator_docks == [] and window.plot_docks == []
    assert second.panel is not None


def test_new_project_closes_panels(window: MainWindow) -> None:
    window.new_indicator_panel(series_ids=["simple_comma/speed"])
    window.new_project()
    assert window.indicator_docks == []


def test_zoom_graphs_and_panels_together(window: MainWindow, tmp_path: Path) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source, xy=True)
    zoom.plot.subplots[0].view_box.setRange(xRange=(0.1, 0.2), yRange=(5.0, 25.0), padding=0)
    panel_dock = window.new_indicator_panel(series_ids=["simple_comma/speed"])
    panel_dock.detach()
    window.time_bar.set_position(0.1)
    assert panel_dock.panel.value_text("simple_comma/speed") == "10.2"
    path = window.save_layout(tmp_path / "both.cjl.json")

    window.load_layout(path, interactive=False)
    assert list(window.zoom_links) == [zoom.dock_id]
    restored_zoom = next(d for d in window.plot_docks if d.dock_id == zoom.dock_id)
    assert restored_zoom.plot.x_range() == pytest.approx((0.1, 0.2))
    assert restored_zoom.plot.subplots[0].view_box.viewRange()[1] == pytest.approx([5.0, 25.0])
    assert len(window.indicator_docks) == 1 and window.indicator_docks[0].detached
    window.close_all_plots()
    assert not window.zoom_links and not window.indicator_docks


# -- one colour per series ------------------------------------------------------------------


def test_series_color_reuses_or_picks_unused() -> None:
    from csvjuggler.utils.colors import DEFAULT_PALETTE, series_color

    known = {"d/a": "#123456", "d/b": DEFAULT_PALETTE[0]}
    assert series_color("d/a", known) == "#123456"
    assert series_color("d/c", known) == DEFAULT_PALETTE[1]  # first palette colour unused


def test_same_series_same_color_in_every_graph(window: MainWindow) -> None:
    first = window.plot_docks[0]
    speed = first.plot.curve_config(0, "simple_comma/speed")
    assert speed is not None
    second = window.new_plot()
    second.plot.add_series(["simple_comma/torque", "simple_comma/speed"])
    torque = second.plot.curve_config(0, "simple_comma/torque")
    again = second.plot.curve_config(0, "simple_comma/speed")
    assert again is not None and again.color == speed.color  # same series, same colour
    assert torque is not None and torque.color != speed.color  # unused colour, application-wide
    first.plot.add_series(["simple_comma/torque"])
    assert first.plot.curve_config(0, "simple_comma/torque").color == torque.color


def test_indicators_follow_the_graph_colors(window: MainWindow) -> None:
    first = window.plot_docks[0]
    panel = window.new_indicator_panel(series_ids=["simple_comma/speed", "simple_comma/status"])
    speed = panel.panel.config.indicator("simple_comma/speed")
    status = panel.panel.config.indicator("simple_comma/status")
    assert speed.color is None  # follows the graph
    graph_color = first.plot.curve_config(0, "simple_comma/speed").color
    assert panel.panel.tiles["simple_comma/speed"].color == graph_color

    curve = first.plot.curve_config(0, "simple_comma/speed")
    curve.color = "#abcdef"
    first.plot.set_curve_config(0, curve)  # colour changed in the graph: the tile follows
    assert panel.panel.tiles["simple_comma/speed"].color == "#abcdef"

    # A series in no graph gets a fixed, unused colour, then reused by a graph.
    assert status.color is not None and status.color != "#abcdef"
    first.plot.add_series(["simple_comma/status"])
    assert first.plot.curve_config(0, "simple_comma/status").color == status.color


def test_indicator_own_color_and_back_to_graph(window: MainWindow, qtbot) -> None:
    from csvjuggler.ui.dialogs.indicator_dialog import IndicatorDialog

    panel = window.new_indicator_panel(series_ids=["simple_comma/speed"]).panel
    ind = panel.config.indicator("simple_comma/speed")
    ind.color = "#00ff00"
    panel.set_indicator(ind)
    assert panel.tiles["simple_comma/speed"].color == "#00ff00"
    dialog = IndicatorDialog(panel.config_copy().indicators[0], None)
    qtbot.addWidget(dialog)
    next(b for b in dialog.findChildren(QPushButton) if b.text() == "Comme le graphe").click()
    panel.set_indicator(dialog.result_config())
    graph = window.plot_docks[0].plot.curve_config(0, "simple_comma/speed").color
    assert panel.config.indicators[0].color is None
    assert panel.tiles["simple_comma/speed"].color == graph
