"""Views (see ``model/view.py``) taken from and applied to the main window, and the
full-screen presentation that goes through them."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING

import pyqtgraph as pg
from PySide6.QtCore import QByteArray, QEvent, QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QWidget

from csvjuggler.i18n import Msg, tr
from csvjuggler.model.view import PlotView, Range, View

if TYPE_CHECKING:
    from csvjuggler.main_window import MainWindow
    from csvjuggler.ui.detachable_dock import DetachableDock
    from csvjuggler.ui.plot_widget import PlotWidget


SETTLE_MS = 500
"""Time left to the window to reach its new size after a view is applied."""


def _range_of(view_box: pg.ViewBox, which: int) -> Range | None:
    if view_box.autoRangeEnabled()[which]:
        return None
    lo, hi = view_box.viewRange()[which]
    return float(lo), float(hi)


def _set_range(view_box: pg.ViewBox, which: int, rng: Range | None) -> None:
    if rng is None:
        view_box.enableAutoRange(axis=which, enable=True)
        view_box.updateAutoRange()
    elif rng[1] > rng[0]:
        set_range = view_box.setYRange if which else view_box.setXRange
        set_range(*rng, padding=0)


def capture_plot(plot: PlotWidget) -> PlotView:
    return PlotView(
        x=_range_of(plot.subplots[0].view_box, 0),
        y=[
            {axis.axis_id: _range_of(sub.view_for_axis(axis.axis_id), 1) for axis in cfg.y_axes}
            for sub, cfg in zip(plot.subplots, plot.config.subplots, strict=True)
        ],
        hidden=[
            (index, curve.series_id)
            for index, cfg in enumerate(plot.config.subplots)
            for curve in cfg.curves
            if not curve.visible
        ],
    )


class ViewManager(QObject):
    """The views of the project, in presentation order."""

    changed = Signal()
    """The list, a name or the current view changed."""

    def __init__(self, window: MainWindow) -> None:
        super().__init__(window)
        self.window = window
        self.views: list[View] = []
        self.current: View | None = None
        """Last view saved or applied."""
        self._sizes: dict[str, tuple[float, float]] = {}
        """Proportions to keep while the graph area changes size (full screen, bars)."""
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.timeout.connect(self._fit)
        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.setInterval(SETTLE_MS)
        self._release_timer.timeout.connect(self._sizes.clear)
        window.plot_area.installEventFilter(self)

    # -- list -----------------------------------------------------------------------------

    def set_views(self, views: list[View]) -> None:
        self.views = list(views)
        self.current = None
        self._notify()

    def add(self, name: str) -> View:
        """Save what is on screen as a new view, after the current one."""
        view = self.capture(name)
        index = self.index(self.current)
        self.views.insert(len(self.views) if index is None else index + 1, view)
        self.current = view
        self._notify()
        return view

    def index(self, view: View | None) -> int | None:
        return next((i for i, v in enumerate(self.views) if v is view), None)

    def replace(self, view: View) -> None:
        """Save what is on screen into ``view`` (same name, same rank)."""
        index = self.index(view)
        if index is not None:
            self.current = self.views[index] = self.capture(view.name)
            self._notify()

    def rename(self, view: View, name: str) -> None:
        if name:
            view.name = name
            self._notify()

    def remove(self, view: View) -> None:
        index = self.index(view)
        if index is not None:
            del self.views[index]
            if self.current is view:
                self.current = None
            self._notify()

    def reorder(self, views: list[View]) -> None:
        if sorted(map(id, views)) == sorted(map(id, self.views)):
            self.views = list(views)
        self._notify()

    def move(self, view: View, step: int) -> None:
        index = self.index(view)
        if index is not None and 0 <= index + step < len(self.views):
            self.views.insert(index + step, self.views.pop(index))
            self._notify()

    def forget_dock(self, dock_id: str) -> None:
        """A graph was closed: its id may be given to another one later."""
        for view in self.views:
            view.shown = [d for d in view.shown if d != dock_id]
            view.sizes.pop(dock_id, None)
            view.plots.pop(dock_id, None)

    def _notify(self) -> None:
        self.changed.emit()
        self.window.schedule_modified_check()

    # -- screen ---------------------------------------------------------------------------

    def _docks(self) -> list[DetachableDock]:
        return [*self.window.plot_docks, *self.window.indicator_docks]

    def capture(self, name: str) -> View:
        w = self.window
        area = w.plot_area.size()
        return View(
            name=name,
            sizes={
                d.dock_id: (d.width() / area.width(), d.height() / area.height())
                for d in self._docks()
                if not d.detached and not d.visibleRegion().isEmpty()  # e.g. a tab behind
            },
            shown=[d.dock_id for d in self._docks() if not d.stored],
            dock_state=bytes(w.plot_area.saveState().toBase64().data()).decode("ascii"),
            plots={d.dock_id: capture_plot(d.plot) for d in w.plot_docks},
            position=w.time_bar.position if w.time_bar.cursor_visible else None,
        )

    def apply(self, view: View) -> None:
        """Bring the graph area back to ``view``. Not an undo step, like any layout change."""
        w = self.window
        w.history.commit()
        for dock in self._docks():
            if dock.dock_id not in view.shown:
                dock.stash()  # first: its thumbnail cannot be drawn once updates are off
        w.plot_area.setUpdatesEnabled(False)
        try:
            self._arrange(view)
            w.time_bar.set_playing(False)
            if view.position is None:
                w.time_bar.show_check.setChecked(False)
            else:
                w.time_bar.set_position(view.position)  # before the ranges: it may pan them
            self._show_curves(view)
            self._set_ranges(view)
            self._release_timer.stop()
            self._sizes.clear()
            self._sizes.update(view.sizes)
            self._fit()
        finally:
            w.plot_area.setUpdatesEnabled(True)
        shown = [d for d in w.plot_docks if not d.stored]
        if w.current_dock not in shown:
            w._set_current(shown[0] if shown else None)
        w.history.rebase()
        self.current = view if self.index(view) is not None else self.current
        self._notify()

    # -- proportions ----------------------------------------------------------------------

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and self._sizes:
            self._fit_timer.start(0)  # once the docks have been laid out
        return super().eventFilter(obj, event)

    def _fit(self) -> None:
        """Give the docks their share of the graph area, whatever its size now."""
        area = self.window.plot_area
        docks = [d for d in self._docks() if d.dock_id in self._sizes and not d.stored]
        if docks:
            shares = [self._sizes[d.dock_id] for d in docks]
            widths = [max(1, round(w * area.width())) for w, _h in shares]
            heights = [max(1, round(h * area.height())) for _w, h in shares]
            area.resizeDocks(docks, widths, Qt.Orientation.Horizontal)
            area.resizeDocks(docks, heights, Qt.Orientation.Vertical)
        # In a window, the user then resizes freely; a presentation keeps its slides as saved.
        if self.window.presentation.active:
            self._release_timer.stop()
        elif not self._release_timer.isActive():
            self._release_timer.start()

    def _arrange(self, view: View) -> None:
        for dock in self._docks():
            if dock.dock_id in view.shown:
                dock.unstash()
                dock.attach()  # a view gathers its graphs in the main window
        if view.dock_state:
            state = QByteArray.fromBase64(view.dock_state.encode("ascii"))
            self.window.plot_area.restoreState(state)
        for dock in self._docks():  # the state also has its own idea of what is visible
            if not dock.detached:
                dock.setVisible(not dock.stored)

    def _show_curves(self, view: View) -> None:
        for dock in self.window.plot_docks:
            saved = view.plots.get(dock.dock_id)
            if saved is None:
                continue
            config = dock.plot.config_copy()
            for index, sub in enumerate(config.subplots):
                for curve in sub.curves:
                    curve.visible = (index, curve.series_id) not in saved.hidden
            if config != dock.plot.config:
                dock.plot.update_config(config)

    def _set_ranges(self, view: View) -> None:
        plots = [
            (d.plot, view.plots[d.dock_id])
            for d in self.window.plot_docks
            if d.dock_id in view.plots
        ]
        # Automatic X ranges last: setting a graph's range turns off that of its sync group.
        for plot, saved in sorted(plots, key=lambda p: p[1].x is None):
            _set_range(plot.subplots[0].view_box, 0, saved.x)
        for plot, saved in plots:
            for sub, cfg, ranges in zip(plot.subplots, plot.config.subplots, saved.y, strict=False):
                for axis in cfg.y_axes:
                    if axis.axis_id in ranges:
                        _set_range(sub.view_for_axis(axis.axis_id), 1, ranges[axis.axis_id])


class PresentationBar(QWidget):
    """Name of the view, its rank, previous / next / quit."""

    def __init__(self, presentation: Presentation) -> None:
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.title = QLabel()
        font = self.title.font()
        font.setPointSizeF(max(font.pointSizeF(), 9.0) * 2)
        font.setBold(True)
        self.title.setFont(font)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.counter = QLabel()
        self.previous_button = self._button("◀", Msg.TIP_VIEW_PREVIOUS, presentation.previous)
        self.next_button = self._button("▶", Msg.TIP_VIEW_NEXT, presentation.next)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 6, 8, 6)
        layout.addWidget(self.title, 1)
        for widget in (
            self.previous_button,
            self.counter,
            self.next_button,
            self._button("✕", Msg.TIP_PRESENTATION_QUIT, presentation.stop),
        ):
            layout.addWidget(widget)
        self.hide()

    def _button(self, text: str, tip: str, slot: Callable[[], None]) -> QToolButton:
        button = QToolButton()
        button.setText(text)
        button.setToolTip(tr(tip))
        button.setAutoRaise(True)
        button.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # the keyboard stays with the shortcuts
        button.clicked.connect(lambda: slot())
        return button

    def show_rank(self, title: str, index: int, count: int) -> None:
        self.title.setText(title)
        self.counter.setText(f"{index + 1} / {count}")
        for widget in (self.previous_button, self.counter, self.next_button):
            widget.setVisible(count > 1)
        self.previous_button.setEnabled(index > 0)
        self.next_button.setEnabled(index < count - 1)


class Presentation(QObject):
    """Full screen with only the graphs, one view after the other; then back as before."""

    def __init__(self, window: MainWindow, views: ViewManager) -> None:
        super().__init__(window)
        self.window = window
        self.views = views
        self.active = False
        self.index = 0
        self._slides: list[View] = []
        self._before = View("")
        self._detached: list[tuple[str, bool, QByteArray]] = []
        self._window_state = QByteArray()
        self._screen_state = Qt.WindowState.WindowNoState
        self.bar = PresentationBar(self)
        self._shortcuts: list[QShortcut] = []
        for keys, slot in (
            # Page up / down: also what presentation remotes send.
            ((Qt.Key.Key_Right, Qt.Key.Key_PageDown), self.next),
            ((Qt.Key.Key_Left, Qt.Key.Key_PageUp), self.previous),
            ((Qt.Key.Key_Home,), lambda: self.show(0)),
            ((Qt.Key.Key_End,), lambda: self.show(len(self._slides) - 1)),
            ((Qt.Key.Key_Escape,), self.stop),
        ):
            for key in keys:
                shortcut = QShortcut(QKeySequence(key), window)
                shortcut.activated.connect(slot)
                shortcut.setEnabled(False)
                self._shortcuts.append(shortcut)

    def _docks(self) -> list[DetachableDock]:
        return [*self.window.plot_docks, *self.window.indicator_docks]

    def start(self, first: View | None = None) -> None:
        """Present every view from ``first``; without any view, the graphs as they are."""
        if self.active:
            return
        w = self.window
        self._before = self.views.capture("")
        self._detached = [
            (d.dock_id, d.stored, d.plot_window.saveGeometry())
            for d in self._docks()
            if d.plot_window is not None
        ]
        self._window_state = w.saveState()
        self._screen_state = w.windowState()
        self._slides = list(self.views.views) or [self._before]
        self.active = True
        for side_dock in w.side_docks():
            side_dock.hide()
        w.annotation_toolbar.cancel()
        w.annotation_toolbar.hide()
        w.menuBar().hide()
        w.statusBar().hide()
        w.shelf.set_suppressed(True)
        self._set_presenting(True)
        self.bar.show()
        w.showFullScreen()
        self.bar.setFocus()
        self.show(self.views.index(first) or 0)

    def stop(self) -> None:
        """Leave the full screen; graphs, zooms and panels are back as they were."""
        if not self.active:
            return
        w = self.window
        self.active = False
        self.bar.hide()
        w.menuBar().show()
        w.statusBar().show()
        w.shelf.set_suppressed(False)
        self._set_presenting(False)
        w.setWindowState(self._screen_state)
        w.restoreState(self._window_state)
        self.views.apply(self._before)
        by_id = {d.dock_id: d for d in self._docks()}
        for dock_id, stored, geometry in self._detached:
            dock = by_id.get(dock_id)
            if dock is not None:
                dock.window_widget().restoreGeometry(geometry)
                if stored:
                    dock.stash()

    def _set_presenting(self, presenting: bool) -> None:
        for dock in self._docks():
            dock.set_presenting(presenting)
        for shortcut in self._shortcuts:
            shortcut.setEnabled(presenting)

    def show(self, index: int) -> None:
        if not self.active or not 0 <= index < len(self._slides):
            return
        self.index = index
        self.views.apply(self._slides[index])
        self.window.time_toolbar.setVisible(self.window.time_bar.cursor_visible)
        self.bar.show_rank(self._slides[index].name, index, len(self._slides))

    def next(self) -> None:
        self.show(self.index + 1)

    def previous(self) -> None:
        self.show(self.index - 1)
