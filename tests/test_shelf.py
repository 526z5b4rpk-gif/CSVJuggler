"""Shelf: graphs put aside, then back in place, dropped elsewhere, saved with the project."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QDropEvent, QImage

from csvjuggler.main_window import MainWindow
from csvjuggler.model.layout import DockConfig, Layout
from csvjuggler.model.session import Session
from csvjuggler.ui.shelf import DOCK_MIME_TYPE, zone_at


def _window(qtbot) -> MainWindow:
    w = MainWindow(Session())
    qtbot.addWidget(w)
    w.resize(1400, 1000)
    w.show()
    qtbot.waitExposed(w)
    return w


@pytest.fixture
def window(qtbot, tmp_path: Path, data_dir: Path) -> MainWindow:
    csv = tmp_path / "run.csv"
    shutil.copy(data_dir / "simple_comma.csv", csv)
    w = _window(qtbot)
    w.open_files([csv], interactive=False)
    w.new_plot()
    w.new_plot()
    for dock, name in zip(w.plot_docks, ("speed", "torque", "status"), strict=True):
        dock.plot.add_series([f"run/{name}"])
    return w


def _stored(w: MainWindow) -> list[str]:
    return [item.dock.dock_id for item in w.shelf.items]


def test_stash_and_back_in_place(window: MainWindow, qtbot) -> None:
    first, middle, last = window.plot_docks
    assert not window.shelf.isVisible()
    window.mark_saved()
    middle.stash()
    assert _stored(window) == [middle.dock_id] and window.shelf.isVisible()
    assert not middle.isVisible() and middle in window.plot_docks  # alive
    assert window.is_modified()
    assert not window.shelf.items[0].icon().isNull()
    window.shelf.items[0].click()
    assert not window.shelf.items and not window.shelf.isVisible()
    assert middle.isVisible() and window.current_dock is middle
    qtbot.waitUntil(lambda: first.y() < middle.y() < last.y())
    assert middle.plot.config.all_curves()[0].series_id == "run/torque"
    assert not window.is_modified()


def test_current_graph_moves_on(window: MainWindow, qtbot) -> None:
    for _ in range(3):
        window.stash_current_plot()
    assert window.current_dock is None and len(window.shelf.items) == 3
    window.stash_current_plot()  # nothing left: no effect
    added = window.new_plot()
    assert window.current_dock is added
    qtbot.waitUntil(added.isVisible)
    window.tile_plots()  # stored graphs stay stored
    assert len(window.shelf.items) == 3
    window.unstash_all()
    assert not window.shelf.items
    qtbot.waitUntil(lambda: all(d.isVisible() for d in window.plot_docks))


def test_detached_graph_keeps_its_window(window: MainWindow) -> None:
    dock = window.plot_docks[0]
    dock.detach()
    own = dock.plot_window
    assert own is not None
    dock.stash()
    assert not own.isVisible() and dock.detached
    dock.unstash()
    assert own.isVisible() and dock.plot_window is own


def test_close_for_good_from_the_shelf(window: MainWindow) -> None:
    dock = window.plot_docks[0]
    dock.stash()
    window.shelf.items[0].build_menu().actions()[-1].trigger()
    assert dock not in window.plot_docks and not window.shelf.items


def test_annotation_focus_shows_a_stored_graph(window: MainWindow) -> None:
    dock = window.plot_docks[0]
    dock.stash()
    window._raise_dock(dock.dock_id)
    assert dock.isVisible() and not dock.stored


def test_stored_graph_follows_the_sync_and_new_data(window: MainWindow) -> None:
    first, second, _ = window.plot_docks
    first.stash()
    second.plot.subplots[0].view_box.setXRange(0.1, 0.2, padding=0)
    assert first.plot.x_range() == pytest.approx((0.1, 0.2))
    window.reload_all()
    assert not window.shelf.items[0].icon().isNull()


def test_thumbnail_shows_the_curves(window: MainWindow) -> None:
    dock = window.plot_docks[0]
    empty = window.new_plot()
    size = QSize(80, 45)
    colors = [_colors(d.thumbnail(size).toImage()) for d in (dock, empty)]
    assert colors[0] > colors[1]


def _colors(image: QImage) -> int:
    return len({image.pixel(x, y) for x in range(image.width()) for y in range(image.height())})


def test_zone_at() -> None:
    rect = QRect(100, 100, 400, 200)
    assert zone_at(rect, QPoint(110, 200)) == "left"
    assert zone_at(rect, QPoint(490, 200)) == "right"
    assert zone_at(rect, QPoint(300, 105)) == "top"
    assert zone_at(rect, QPoint(300, 295)) == "bottom"
    assert zone_at(rect, QPoint(300, 200)) == "tab"


@pytest.mark.parametrize("zone", ["left", "right", "top", "bottom", "tab"])
def test_place_dock(window: MainWindow, qtbot, zone: str) -> None:
    target, _, dock = window.plot_docks
    dock.stash()
    window.place_dock(dock, target, zone)  # type: ignore[arg-type]
    assert not dock.stored
    if zone == "tab":
        assert target in window.plot_area.tabifiedDockWidgets(dock)
    elif zone in ("left", "right"):
        first, second = (dock, target) if zone == "left" else (target, dock)
        qtbot.waitUntil(lambda: first.y() == second.y() and first.x() < second.x())
    else:
        first, second = (dock, target) if zone == "top" else (target, dock)
        qtbot.waitUntil(lambda: first.x() == second.x() and first.y() < second.y())


def test_drop_on_the_overlay(window: MainWindow, qtbot) -> None:
    target, _, dock = window.plot_docks
    dock.stash()
    qtbot.wait(300)  # end of the dock animation
    window.drop_overlay.start()
    mime = QMimeData()
    mime.setData(DOCK_MIME_TYPE, dock.dock_id.encode())
    pos = QPointF(target.geometry().right() - 5, target.geometry().center().y())
    window.drop_overlay.dropEvent(
        QDropEvent(
            pos,
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
    )
    assert dock.stored  # applied once the drag is over
    window.drop_overlay.finish()
    assert not window.drop_overlay.isVisible() and not dock.stored
    qtbot.waitUntil(lambda: dock.x() > target.x() and dock.y() == target.y())


def test_saved_with_the_project(window: MainWindow, qtbot, tmp_path: Path) -> None:
    first, middle, last = window.plot_docks
    panel = window.new_indicator_panel(series_ids=["run/speed"])
    last.detach()
    for dock in (middle, last, panel):
        dock.stash()
    path = window.save_layout(tmp_path / "projet")

    w = _window(qtbot)
    w.load_layout(path, interactive=False)
    assert _stored(w) == [middle.dock_id, last.dock_id, panel.dock_id]
    assert not w.is_modified()
    by_id = {d.dock_id: d for d in w.plot_docks}
    qtbot.waitUntil(by_id[first.dock_id].isVisible)
    assert not by_id[middle.dock_id].isVisible()
    assert not w.shelf.items[0].icon().isNull()
    w.unstash_all()
    qtbot.waitUntil(by_id[middle.dock_id].isVisible)
    own = by_id[last.dock_id].plot_window
    assert own is not None and own.isVisible()
    w.new_project()
    assert not w.shelf.items


def test_older_projects_have_nothing_stored() -> None:
    assert DockConfig.from_dict({"dock_id": "plot_1"}).stored is False
    assert Layout.from_dict({"version": 1, "docks": [{"dock_id": "p"}]}).docks[0].stored is False
