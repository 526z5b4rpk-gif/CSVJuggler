from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPointF

from csvjuggler.main_window import MainWindow
from csvjuggler.model.layout import DockConfig, Layout
from csvjuggler.model.plot_config import PlotConfig
from csvjuggler.model.session import Session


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


def test_zoom_plot_copies_curves_and_shows_a_band(window: MainWindow) -> None:
    source = window.plot_docks[0]
    source.plot.subplots[0].view_box.setXRange(0.0, 1.0, padding=0)
    zoom = window.zoom_plot(source)
    assert zoom.plot.config.zoom_of == source.dock_id
    assert zoom.plot.config.sync_group == ""
    assert [c.series_id for c in zoom.plot.config.all_curves()] == ["simple_comma/speed"]
    assert zoom.plot.x_range() == pytest.approx((0.4, 0.6))
    link = window.zoom_links[zoom.dock_id]
    assert link.band() == pytest.approx((0.4, 0.6))
    assert source.plot.x_range() == pytest.approx((0.0, 1.0))  # the source does not move


def test_band_and_zoom_range_follow_each_other(window: MainWindow) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source)
    link = window.zoom_links[zoom.dock_id]
    link.regions[0][1].setRegion((0.1, 0.2))  # drag the band
    assert zoom.plot.x_range() == pytest.approx((0.1, 0.2))
    zoom.plot.subplots[0].view_box.setXRange(0.3, 0.35, padding=0)  # pan the zoom graph
    assert link.band() == pytest.approx((0.3, 0.35))
    assert source.plot.x_range() != pytest.approx((0.3, 0.35))


def test_band_in_every_subplot_of_the_source(window: MainWindow) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source)
    source.plot.split()
    link = window.zoom_links[zoom.dock_id]
    assert len(link.regions) == 2
    link.regions[1][1].setRegion((0.2, 0.25))
    assert link.regions[0][1].getRegion() == pytest.approx((0.2, 0.25))
    assert zoom.plot.x_range() == pytest.approx((0.2, 0.25))


def test_closing_the_zoom_or_the_source(window: MainWindow) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source)
    region = window.zoom_links[zoom.dock_id].regions[0][1]
    zoom.close_plot()
    assert not window.zoom_links
    assert region.scene() is None  # the band left the source graph

    zoom = window.zoom_plot(source)
    source.close_plot()
    assert not window.zoom_links
    assert zoom.plot.config.zoom_of == ""  # becomes an ordinary graph


def test_zoom_from_menus(window: MainWindow) -> None:
    source = window.plot_docks[0]
    next(a for a in source.split_menu.actions() if a.text() == "Graphe zoom X").trigger()
    assert len(window.zoom_links) == 1
    menu = source.controller.build_plot_menu(0, QPointF(10, 10))
    next(a for a in menu.actions() if a.text() == "Créer un graphe zoom X de ce graphe").trigger()
    assert len(window.zoom_links) == 2


def test_zoom_is_saved_and_restored(window: MainWindow, tmp_path: Path) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source)
    zoom.plot.subplots[0].view_box.setXRange(0.12, 0.18, padding=0)
    window.mark_saved()
    zoom.plot.subplots[0].view_box.setXRange(0.2, 0.3, padding=0)
    assert not window.is_modified()  # panning the zoom graph is not a change
    path = window.save_layout(tmp_path / "zoom.cjl.json")

    window.load_layout(path, interactive=False)
    zoom_id = zoom.dock_id
    assert list(window.zoom_links) == [zoom_id]
    restored = next(d for d in window.plot_docks if d.dock_id == zoom_id)
    assert restored.plot.x_range() == pytest.approx((0.2, 0.3))
    assert window.zoom_links[zoom_id].band() == pytest.approx((0.2, 0.3))


def test_dock_config_zoom_range_round_trip() -> None:
    dock = DockConfig("plot_2", "Zoom", PlotConfig(zoom_of="plot_1"), zoom_range=[1.0, 2.0])
    back = Layout.from_dict(Layout(docks=[dock]).to_dict()).docks[0]
    assert back.zoom_range == [1.0, 2.0]
    assert back.plot.zoom_of == "plot_1"
    assert DockConfig.from_dict({"dock_id": "x", "zoom_range": "bad"}).zoom_range is None


def test_zoom_follows_the_curves_of_the_source(window: MainWindow) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source)
    source.plot.add_series(["simple_comma/torque"])
    assert [c.series_id for c in zoom.plot.config.all_curves()] == [
        "simple_comma/speed",
        "simple_comma/torque",
    ]
    assert zoom.plot.curve_item("simple_comma/torque") is not None
    curve = source.plot.curve_config(0, "simple_comma/speed")
    assert curve is not None
    curve.color, curve.width = "#123456", 3.0
    source.plot.set_curve_config(0, curve)
    mirrored = zoom.plot.curve_config(0, "simple_comma/speed")
    assert mirrored is not None and (mirrored.color, mirrored.width) == ("#123456", 3.0)
    source.plot.remove_curve("simple_comma/speed", 0)
    assert [c.series_id for c in zoom.plot.config.all_curves()] == ["simple_comma/torque"]


def test_source_follows_the_curves_of_the_zoom(window: MainWindow) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source)
    zoom.plot.add_series(["simple_comma/torque"])
    assert len(source.plot.config.all_curves()) == 2
    zoom.plot.split()
    assert len(source.plot.config.subplots) == 2
    assert len(window.zoom_links[zoom.dock_id].regions) == 2  # band in the new subplot
    zoom.plot.add_series(["simple_comma/status"], subplot=1)
    assert source.plot.curve_item("simple_comma/status", 1) is not None
    zoom.plot.remove_subplot(0)
    assert [c.series_id for c in source.plot.config.all_curves()] == ["simple_comma/status"]


def test_zoom_keeps_its_own_title_style_and_ranges(window: MainWindow) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source)
    config = zoom.plot.config_copy()
    config.title, config.background, config.show_grid_x = "Détail", "#eeeeee", False
    zoom.plot.update_config(config)
    assert source.plot.config.title == "" and source.plot.config.background == "#ffffff"
    assert source.plot.config.show_grid_x
    zoom.plot.subplots[0].view_box.setXRange(0.1, 0.12, padding=0)
    source.plot.auto_range_once(0, "y0")  # manual Y range on the source only
    assert not source.plot.config.subplots[0].y_axes[0].auto_range
    assert zoom.plot.config.subplots[0].y_axes[0].auto_range
    assert zoom.plot.x_range() == pytest.approx((0.1, 0.12))
    assert source.plot.config.zoom_of == "" and zoom.plot.config.sync_group == ""


def test_with_content_of_keeps_ranges() -> None:
    from csvjuggler.model.plot_config import AxisConfig, CurveConfig, SubplotConfig, with_content_of

    src = PlotConfig(
        title="A",
        subplots=[
            SubplotConfig(
                y_axes=[AxisConfig(label="v", auto_range=False, min=1, max=2)],
                curves=[CurveConfig("d/a", "#ff0000")],
            )
        ],
    )
    src.x_axis.auto_range, src.x_axis.label = False, "t"
    dst = PlotConfig(title="B", zoom_of="plot_1")
    out = with_content_of(src, dst)
    assert out.title == "B" and out.zoom_of == "plot_1"
    assert out.subplots[0].curves[0].series_id == "d/a"
    assert out.subplots[0].y_axes[0].label == "v" and out.subplots[0].y_axes[0].auto_range
    assert out.x_axis.label == "t" and out.x_axis.auto_range
    assert out.subplots is not src.subplots


def test_undo_restores_both_graphs(window: MainWindow, qtbot) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source)
    window.history.commit()
    source.plot.add_series(["simple_comma/torque"])
    window.history.commit()
    assert len(zoom.plot.config.all_curves()) == 2
    window.history.undo()
    assert len(source.plot.config.all_curves()) == 1
    assert len(zoom.plot.config.all_curves()) == 1
    window.history.redo()
    assert len(source.plot.config.all_curves()) == 2
    assert len(zoom.plot.config.all_curves()) == 2


def test_xy_zoom_rectangle_follows_and_drives_the_view(window: MainWindow) -> None:
    from csvjuggler.ui.zoom_link import ZoomRect

    source = window.plot_docks[0]
    source.plot.subplots[0].view_box.setRange(xRange=(0.0, 1.0), yRange=(0.0, 40.0), padding=0)
    zoom = window.zoom_plot(source, xy=True)
    assert zoom.plot.config.zoom_xy
    link = window.zoom_links[zoom.dock_id]
    assert isinstance(link.regions[0][1], ZoomRect)
    assert zoom.plot.x_range() == pytest.approx((0.4, 0.6))
    assert link.band() == pytest.approx((0.4, 0.6))
    assert link.y_band() == pytest.approx((10.0, 30.0))
    assert zoom.plot.subplots[0].view_box.viewRange()[1] == pytest.approx([10.0, 30.0])

    link.regions[0][1].set_ranges((0.1, 0.3), (5.0, 15.0))  # drag/resize the rectangle
    assert zoom.plot.x_range() == pytest.approx((0.1, 0.3))
    assert zoom.plot.subplots[0].view_box.viewRange()[1] == pytest.approx([5.0, 15.0])

    zoom.plot.subplots[0].view_box.setRange(xRange=(0.2, 0.25), yRange=(1.0, 2.0), padding=0)
    assert link.band() == pytest.approx((0.2, 0.25))
    assert link.y_band() == pytest.approx((1.0, 2.0))
    assert source.plot.x_range() == pytest.approx((0.0, 1.0))  # the source does not move


def test_xy_zoom_one_rectangle_per_subplot(window: MainWindow) -> None:
    source = window.plot_docks[0]
    zoom = window.zoom_plot(source, xy=True)
    source.plot.split()
    source.plot.add_series(["simple_comma/torque"], subplot=1)
    link = window.zoom_links[zoom.dock_id]
    assert len(link.regions) == 2 and len(zoom.plot.subplots) == 2
    link.regions[1][1].set_ranges((0.2, 0.3), (1.6, 1.7))
    assert zoom.plot.x_range() == pytest.approx((0.2, 0.3))
    assert zoom.plot.subplots[1].view_box.viewRange()[1] == pytest.approx([1.6, 1.7])
    assert link.band() == pytest.approx((0.2, 0.3))  # X shared by every rectangle
    assert link.y_band(0) != pytest.approx((1.6, 1.7))  # Y of each subplot its own


def test_xy_zoom_from_menus_and_saved(window: MainWindow, tmp_path: Path) -> None:
    source = window.plot_docks[0]
    next(a for a in source.split_menu.actions() if a.text() == "Graphe zoom X/Y").trigger()
    menu = source.controller.build_plot_menu(0, QPointF(10, 10))
    next(a for a in menu.actions() if a.text() == "Créer un graphe zoom X/Y de ce graphe").trigger()
    assert [link.xy for link in window.zoom_links.values()] == [True, True]
    zoom = next(d for d in window.plot_docks if d.dock_id in window.zoom_links)
    zoom.plot.subplots[0].view_box.setRange(xRange=(0.1, 0.2), yRange=(3.0, 7.0), padding=0)
    path = window.save_layout(tmp_path / "xy.cjl.json")
    window.load_layout(path, interactive=False)
    restored = next(d for d in window.plot_docks if d.dock_id == zoom.dock_id)
    link = window.zoom_links[zoom.dock_id]
    assert link.xy
    assert restored.plot.x_range() == pytest.approx((0.1, 0.2))
    assert restored.plot.subplots[0].view_box.viewRange()[1] == pytest.approx([3.0, 7.0])
    assert link.y_band() == pytest.approx((3.0, 7.0))


def test_closed_xy_zoom_releases_its_handles(window: MainWindow) -> None:
    """Handles left on a removed rectangle could crash the garbage collector."""
    zoom = window.zoom_plot(window.plot_docks[0], xy=True)
    rect = window.zoom_links[zoom.dock_id].regions[0][1]
    handles = [info["item"] for info in rect.handles]
    assert len(handles) == 8
    zoom.close_plot()
    assert rect.handles == []
    assert all(h.parentItem() is None and h.scene() is None for h in handles)
