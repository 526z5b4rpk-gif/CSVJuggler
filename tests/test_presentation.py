"""Views of the graph area and the full-screen presentation."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog

from csvjuggler.main_window import MainWindow
from csvjuggler.model.layout import Layout
from csvjuggler.model.session import Session
from csvjuggler.model.view import View
from csvjuggler.ui.plot_dock import PRESENTATION_TEXT_SCALE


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
    w.plot_docks[0].plot.add_series(["run/speed", "run/torque"])
    w.plot_docks[1].plot.add_series(["run/status"])
    return w


def _x(dock) -> tuple[float, float]:
    return pytest.approx(dock.plot.x_range(), abs=1e-6)


def _zoom(dock, lo: float, hi: float) -> None:
    dock.plot.subplots[0].view_box.setXRange(lo, hi, padding=0)


def _two_views(w: MainWindow) -> tuple[View, View]:
    """« Tout »: both graphs, automatic. « Détail »: first graph, zoomed, one curve."""
    first, second = w.plot_docks
    everything = w.views.add("Tout")
    second.stash()
    _zoom(first, 0.1, 0.2)
    first.plot.subplots[0].view_box.setYRange(5, 7, padding=0)
    first.plot.set_curve_visible("run/torque", False)
    return everything, w.views.add("Détail")


def _visible(dock) -> list[bool]:
    return [c.visible for c in dock.plot.config.all_curves()]


def test_view_brings_back_graphs_ranges_and_curves(window: MainWindow) -> None:
    first, second = window.plot_docks
    everything, detail = _two_views(window)
    window.views.apply(everything)
    assert not second.stored and second.isVisible()
    assert _visible(first) == [True, True]
    assert first.plot.subplots[0].view_box.autoRangeEnabled()[1]
    window.views.apply(detail)
    assert second.stored and not second.isVisible()
    assert _visible(first) == [True, False]
    assert _x(first) == (0.1, 0.2)
    assert first.plot.subplots[0].view_box.viewRange()[1] == pytest.approx([5, 7])
    assert window.views.current is detail


def test_view_keeps_the_arrangement(window: MainWindow, qtbot) -> None:
    first, second = window.plot_docks
    above = window.views.add("Dessus")
    window.place_dock(second, first, "left")
    qtbot.waitUntil(lambda: second.x() < first.x())
    side = window.views.add("Côte à côte")
    window.views.apply(above)
    qtbot.waitUntil(lambda: first.y() < second.y() and first.x() == second.x())
    window.views.apply(side)
    qtbot.waitUntil(lambda: second.x() < first.x() and first.y() == second.y())


def test_later_and_closed_graphs(window: MainWindow) -> None:
    everything, _detail = _two_views(window)
    third = window.new_plot()
    second = window.plot_docks[1]
    window.views.apply(everything)
    assert third.stored  # unknown to the view: not on the slide
    second.close_plot()
    assert second.dock_id not in everything.shown and second.dock_id not in everything.plots
    window.views.apply(everything)
    assert [d.stored for d in window.plot_docks] == [False, True]


def test_applying_a_view_is_not_an_undo_step(window: MainWindow) -> None:
    everything, detail = _two_views(window)
    window.history.commit()
    count = window.history.stack.count()
    window.views.apply(everything)
    window.views.apply(detail)
    window.history.commit()
    assert window.history.stack.count() == count


def test_views_are_saved_with_the_project(window: MainWindow, tmp_path: Path, qtbot) -> None:
    window.mark_saved()
    _two_views(window)
    assert window.is_modified()
    path = window.save_layout(tmp_path / "p")
    assert not window.is_modified()
    other = _window(qtbot)
    other.load_layout(path, interactive=False)
    assert not other.is_modified()
    assert [v.to_dict() for v in other.views.views] == [v.to_dict() for v in window.views.views]
    other.views.apply(other.views.views[1])
    assert _x(other.plot_docks[0]) == (0.1, 0.2)
    other.new_project()
    assert other.views.views == [] and other.views_panel.list.count() == 0


def test_older_projects_have_no_views() -> None:
    assert Layout.from_dict({"version": 1}).views == []


def test_panel(window: MainWindow, monkeypatch) -> None:
    panel = window.views_panel
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **k: (k["text"], True))
    panel.add_button.click()
    panel.add_button.click()
    views = window.views
    assert [v.name for v in views.views] == ["Vue 1", "Vue 2"]
    first, second = views.views
    views.rename(second, "Bilan")
    views.move(second, -1)
    assert [panel.list.item(i).text() for i in range(2)] == ["1. Bilan", "2. Vue 1"]
    # What a drag in the list does.
    panel.list.model().moveRow(panel.list.rootIndex(), 0, panel.list.rootIndex(), 2)
    panel._on_moved()
    assert [v.name for v in views.views] == ["Vue 1", "Bilan"]
    assert panel.list.item(0).text() == "1. Vue 1"
    window.plot_docks[1].stash()
    views.replace(first)
    assert views.views[0].name == "Vue 1" and len(views.views[0].shown) == 1
    views.remove(second)
    assert [v.name for v in views.views] == ["Vue 1"]
    assert not panel.build_menu(views.views[0]).isEmpty()


def test_presentation_keys_and_return(window: MainWindow, qtbot) -> None:
    first, second = window.plot_docks
    _two_views(window)
    second.unstash()
    _zoom(first, 0.0, 0.3)
    window.mark_saved()
    window.toolbox_dock.hide()
    qtbot.keyClick(window, Qt.Key.Key_F5)
    show = window.presentation
    assert show.active and window.isFullScreen()
    assert show.bar.isVisible() and show.bar.title.text() == "Tout"
    assert not window.menuBar().isVisible() and not first.toolbar.isVisible()
    assert not any(d.isVisible() for d in window.side_docks())
    assert first.plot.text_scale == PRESENTATION_TEXT_SCALE
    for key, title in (
        (Qt.Key.Key_PageDown, "Détail"),
        (Qt.Key.Key_Right, "Détail"),  # last one: stays
        (Qt.Key.Key_Left, "Tout"),
        (Qt.Key.Key_End, "Détail"),
    ):
        qtbot.keyClick(window, key)
        assert show.bar.title.text() == title
    assert not window.shelf.isVisible() and second.stored
    qtbot.keyClick(window, Qt.Key.Key_T)
    assert window.tracker_enabled
    # From a graph too: its own Esc shortcut must not get in the way.
    first.plot.setFocus()
    qtbot.keyClick(first.plot, Qt.Key.Key_Escape)
    assert not show.active and not window.isFullScreen()
    assert window.menuBar().isVisible() and first.toolbar.isVisible()
    assert window.series_tree_dock.isVisible() and not window.toolbox_dock.isVisible()
    assert not second.stored and _x(first) == (0.0, 0.3)
    assert first.plot.text_scale == 1.0
    assert not window.is_modified()
    # The usual shortcuts are back.
    qtbot.keyClick(window, Qt.Key.Key_F5)
    assert show.active


def test_text_size_is_back_to_normal(window: MainWindow) -> None:
    dock = window.plot_docks[0]
    config = dock.plot.config_copy()
    config.x_axis.label = "Temps"
    dock.plot.update_config(config)
    sub = dock.plot.subplots[0]
    normal = sub.bottom_axis.label.toHtml()
    dock.set_presenting(True)
    assert sub.bottom_axis.style["tickFont"] is not None
    assert sub.bottom_axis.label.toHtml() != normal
    assert sub.legend.opts["labelTextSize"] == "12.6pt"
    dock.set_presenting(False)
    assert sub.bottom_axis.style["tickFont"] is None
    assert sub.bottom_axis.label.toHtml() == normal
    assert sub.legend.opts["labelTextSize"] == "9pt"


def test_presentation_without_views_and_detached_graphs(window: MainWindow) -> None:
    first, second = window.plot_docks
    first.detach()
    second.detach()
    second.stash()
    window.presentation.start()
    assert not first.detached and first.isVisible()
    assert not window.presentation.bar.counter.isVisible()
    window.presentation.stop()
    assert first.detached and not first.stored
    assert second.detached and second.stored
    assert not second.plot_window.isVisible()


def test_start_from_a_view_and_close(window: MainWindow) -> None:
    _everything, detail = _two_views(window)
    window.presentation.start(detail)
    assert window.presentation.index == 1
    assert window.new_plot().toolbar.isHidden()
    window.close()
    assert not window.presentation.active


def test_zoom_graph_in_a_view(window: MainWindow) -> None:
    zoom = window.zoom_plot(window.plot_docks[0])
    _zoom(zoom, 0.1, 0.15)
    view = window.views.add("Zoom")
    _zoom(zoom, 0.2, 0.4)
    window.views.apply(view)
    assert _x(zoom) == (0.1, 0.15)
    assert window.zoom_links[zoom.dock_id].band() == pytest.approx((0.1, 0.15))


def test_stored_indicators_keep_a_thumbnail(window: MainWindow) -> None:
    window.views.add("Sans indicateurs")
    panel = window.new_indicator_panel(series_ids=["run/speed"])
    window.views.apply(window.views.views[0])
    assert panel.stored
    image = window.shelf.items[-1].icon().pixmap(80, 45).toImage()
    pixels = {image.pixel(x, y) for x in range(image.width()) for y in range(image.height())}
    assert len(pixels) > 5


def test_reading_cursor_belongs_to_its_view(window: MainWindow) -> None:
    bar = window.time_bar
    window.views.add("Sans curseur")
    bar.set_position(0.2)
    window.views.add("Avec curseur")
    window.presentation.start()
    assert not bar.cursor_visible and not window.time_toolbar.isVisible()
    window.presentation.next()
    assert bar.cursor_visible and bar.position == pytest.approx(0.2)
    assert window.time_toolbar.isVisible()
    window.presentation.previous()
    assert not bar.cursor_visible and not window.time_toolbar.isVisible()
    window.presentation.stop()
    assert bar.cursor_visible and window.time_toolbar.isVisible()  # as before


def test_proportions_are_kept_on_another_screen_size(window: MainWindow, qtbot) -> None:
    for panel in window.side_docks():
        panel.hide()
    window.resize(700, 600)  # smaller than the simulated screen (800 x 800), as in real use
    first, second = window.plot_docks
    third = window.new_plot()
    window.place_dock(third, second, "right")
    qtbot.wait(50)
    area = window.plot_area
    area.resizeDocks([first, second], [200, 300], Qt.Orientation.Vertical)
    area.resizeDocks([second, third], [400, 700], Qt.Orientation.Horizontal)
    qtbot.wait(50)

    def shares() -> list[float]:
        docks = [d for d in window.plot_docks if not d.stored]
        return [d.width() / area.width() for d in docks] + [
            d.height() / area.height() for d in docks
        ]

    saved, size = shares(), area.size()
    assert saved[1] < 0.45 and saved[3] < 0.45  # not an even split
    view = window.views.add("Inégal")
    first.stash()
    window.views.add("Autre")
    window.views.apply(view)
    qtbot.waitUntil(lambda: shares() == pytest.approx(saved, abs=0.03))
    window.presentation.start()
    qtbot.waitUntil(lambda: area.size() != size)
    for step in (window.presentation.next, window.presentation.previous):
        step()
    qtbot.waitUntil(lambda: shares() == pytest.approx(saved, abs=0.03))
    window.presentation.stop()
    qtbot.waitUntil(lambda: abs(area.width() - size.width()) < 10)  # back in the window
    qtbot.waitUntil(lambda: shares() == pytest.approx(saved, abs=0.03))
