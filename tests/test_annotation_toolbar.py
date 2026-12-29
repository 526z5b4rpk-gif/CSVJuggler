"""Toolbar of the annotations: pick a tool, then click (or drag) in a graph."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt

from csvjuggler.main_window import MainWindow
from csvjuggler.model.session import Session

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def window(qtbot, tmp_path: Path, data_dir: Path) -> MainWindow:
    csv = tmp_path / "run.csv"
    shutil.copy(data_dir / "simple_comma.csv", csv)
    w = MainWindow(Session())
    qtbot.addWidget(w)
    w.annotations._edit_dialog = lambda ann, _parent: ann  # « OK » at once
    w.resize(1400, 1000)
    w.show()
    qtbot.waitExposed(w)
    w.open_files([csv], interactive=False)
    w.plot_docks[0].plot.add_series(["run/speed"])
    qtbot.wait(50)
    return w


def _at(plot, fx: float, fy: float = 0.5) -> QPoint:
    """Viewport position at a fraction of the plotting area."""
    rect = plot.subplots[0].view_box.sceneBoundingRect()
    return plot.mapFromScene(
        QPointF(rect.left() + fx * rect.width(), rect.top() + fy * rect.height())
    )


def _x(plot, pos: QPoint) -> float:
    return plot.subplots[0].view_box.mapSceneToView(plot.mapToScene(pos)).x()


def _pick(w: MainWindow, kind: str) -> None:
    w.annotation_toolbar.actions_by_kind[kind].trigger()


@pytest.mark.parametrize("kind", ["text", "bubble", "delta", "vline", "hline", "region"])
def test_pick_then_click(window: MainWindow, qtbot, kind: str) -> None:
    plot = window.plot_docks[0].plot
    bar = window.annotation_toolbar
    _pick(window, kind)
    assert bar.actions_by_kind[kind].isChecked() and plot.placing
    assert "Échap" in window.statusBar().currentMessage()
    pos = _at(plot, 0.4)
    qtbot.mouseClick(plot.viewport(), LEFT, pos=pos)
    store = window.session.annotations
    qtbot.waitUntil(lambda: len(store.all()) == 1)
    ann = store.all()[0]
    assert ann.kind == kind and ann.plot_id == window.plot_docks[0].dock_id
    assert (ann.center_x if kind == "region" else ann.x) == pytest.approx(_x(plot, pos))
    # One click, one annotation: back to normal.
    assert bar.tool is None and not plot.placing
    assert not any(a.isChecked() for a in bar.actions_by_kind.values())
    qtbot.mouseClick(plot.viewport(), LEFT, pos=_at(plot, 0.7))
    qtbot.wait(20)
    assert len(store.all()) == 1


@pytest.mark.parametrize("kind", ["region", "delta"])
@pytest.mark.parametrize("ends", [(0.2, 0.6), (0.6, 0.2)])
def test_drag_gives_both_ends(window: MainWindow, qtbot, kind: str, ends) -> None:
    plot = window.plot_docks[0].plot
    view = plot.viewport()
    start, end = _at(plot, ends[0]), _at(plot, ends[1])
    before = plot.x_range()
    _pick(window, kind)
    qtbot.mousePress(view, LEFT, pos=start)
    qtbot.mouseMove(view, end)
    assert plot._place_band.isVisible()
    qtbot.mouseRelease(view, LEFT, pos=end)
    store = window.session.annotations
    qtbot.waitUntil(lambda: len(store.all()) == 1)
    ann = store.all()[0]
    expected = [_x(plot, start), _x(plot, end)]
    assert [ann.x, ann.x2] == pytest.approx(sorted(expected) if kind == "region" else expected)
    assert not plot._place_band.isVisible()
    assert plot.x_range() == before  # placed, not panned


def test_cancel(window: MainWindow, qtbot) -> None:
    plot = window.plot_docks[0].plot
    bar = window.annotation_toolbar
    _pick(window, "text")
    _pick(window, "vline")  # another tool replaces it
    assert bar.tool == "vline" and not bar.actions_by_kind["text"].isChecked()
    _pick(window, "vline")  # same icon again
    assert bar.tool is None
    _pick(window, "text")
    plot.setFocus()
    qtbot.keyClick(plot, Qt.Key.Key_Escape)
    assert bar.tool is None and not plot.placing
    assert window.statusBar().currentMessage() == ""
    opened = []
    plot.plot_menu_requested.connect(lambda *a: opened.append(a))
    _pick(window, "text")
    qtbot.mouseClick(plot.viewport(), Qt.MouseButton.RightButton, pos=_at(plot, 0.5))
    assert bar.tool is None and not opened
    assert window.session.annotations.all() == []


def test_escape_still_leaves_full_screen(window: MainWindow, qtbot) -> None:
    dock = window.plot_docks[0]
    dock.toggle_full_screen()
    dock.plot.setFocus()  # the shortcuts of a graph need the focus
    qtbot.waitUntil(dock.plot.hasFocus)
    qtbot.keyClick(dock.plot, Qt.Key.Key_Escape)
    assert not dock.is_full_screen()
    dock.toggle_full_screen()
    _pick(window, "text")
    qtbot.keyClick(dock.plot, Qt.Key.Key_Escape)
    assert dock.is_full_screen()  # first the tool…
    qtbot.keyClick(dock.plot, Qt.Key.Key_Escape)
    assert not dock.is_full_screen()  # …then the full screen


def test_no_curve(window: MainWindow, qtbot) -> None:
    empty = window.new_plot()
    qtbot.wait(50)
    _pick(window, "bubble")
    qtbot.mouseClick(empty.plot.viewport(), LEFT, pos=_at(empty.plot, 0.5))
    qtbot.waitUntil(lambda: "Aucune courbe" in window.statusBar().currentMessage())
    assert window.session.annotations.all() == []


def test_cancelled_dialog_and_undo(window: MainWindow, qtbot) -> None:
    plot = window.plot_docks[0].plot
    store = window.session.annotations
    window.annotations._edit_dialog = lambda _ann, _parent: None
    _pick(window, "text")
    qtbot.mouseClick(plot.viewport(), LEFT, pos=_at(plot, 0.5))
    qtbot.waitUntil(lambda: window.annotation_toolbar.tool is None)
    assert store.all() == []
    _pick(window, "delta")
    qtbot.mouseClick(plot.viewport(), LEFT, pos=_at(plot, 0.5))
    qtbot.waitUntil(lambda: len(store.all()) == 1)
    window.history.undo()
    assert store.all() == []


def test_older_project_keeps_the_toolbar_and_presentation_hides_it(window: MainWindow) -> None:
    window.presentation.start()
    assert not window.annotation_toolbar.isVisible()
    window.presentation.stop()
    assert window.annotation_toolbar.isVisible()
    # Window state saved before the toolbar existed.
    other = MainWindow(Session())
    other.removeToolBar(other.annotation_toolbar)
    other.annotation_toolbar.setObjectName("")
    window.restoreState(other.saveState())
    assert window.annotation_toolbar.isVisible()
    other.deleteLater()


def test_icons_follow_the_theme_and_menu_has_them(window: MainWindow) -> None:
    def ink() -> int:
        action = window.annotation_toolbar.actions_by_kind["text"]
        image = action.icon().pixmap(32, 32).toImage()
        opaque = [
            image.pixelColor(x, y).lightness()
            for x in range(image.width())
            for y in range(image.height())
            if image.pixelColor(x, y).alpha() == 255
        ]
        assert opaque
        return sum(opaque) // len(opaque)

    light = ink()
    window.set_theme("dark")
    assert ink() > light
    window.set_theme("light")
    dock = window.plot_docks[0]
    menu = dock.controller.build_plot_menu(0, QPointF(10, 10))
    sub_menu = next(a.menu() for a in menu.actions() if a.text() == "Ajouter une annotation")
    assert sub_menu.actions() and all(not a.icon().isNull() for a in sub_menu.actions())
