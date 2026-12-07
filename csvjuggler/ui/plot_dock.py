"""A dock holding one graph and its local toolbar."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QMenu, QWidget

from csvjuggler.i18n import Msg, tr
from csvjuggler.model.plot_config import PlotConfig
from csvjuggler.model.session import Session
from csvjuggler.ui.cursors import PLAYHEAD_PEN, ABCursors, Tracker, ValueCursor
from csvjuggler.ui.detachable_dock import DetachableDock, DockWindow
from csvjuggler.ui.plot_menus import PlotController
from csvjuggler.ui.plot_widget import PlotWidget

PlotWindow = DockWindow
"""Top-level window of a detached graph (see :class:`DockWindow`)."""


class PlotDock(DetachableDock):
    split_requested = Signal(object, object)
    """``(dock, Qt.Orientation)``: Horizontal → new graph on the right, Vertical → below."""
    zoom_requested = Signal(object, bool)
    """A zoom graph of this one is asked for: ``(dock, xy)`` (xy = X/Y zoom, else X only)."""

    def __init__(
        self,
        session: Session,
        dock_id: str,
        title: str,
        config: PlotConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(dock_id, title, parent)
        self.plot = PlotWidget(session, config)
        self.controller = PlotController(self.plot, self)
        self.tracker = Tracker(self.plot)
        self.playhead = ValueCursor(self.plot, PLAYHEAD_PEN, label_at_bottom=True, z=61)
        """Cursor driven by the « Lecture X » bar."""
        self.cursors = ABCursors(self.plot)

        self.toolbar.addAction(tr(Msg.ACTION_AUTO_RANGE), self.plot.auto_range)
        self.cursors_action = self.toolbar.addAction(tr(Msg.ACTION_AB_CURSORS))
        self.cursors_action.setCheckable(True)
        self.cursors_action.toggled.connect(self.cursors.set_enabled)

        split_menu = QMenu(self)
        for text, tip, orientation in (
            (Msg.ACTION_SPLIT_RIGHT, Msg.TIP_SPLIT_RIGHT, Qt.Orientation.Horizontal),
            (Msg.ACTION_SPLIT_DOWN, Msg.TIP_SPLIT_DOWN, Qt.Orientation.Vertical),
        ):
            action = split_menu.addAction(tr(text), partial(self._request_split, orientation))
            action.setToolTip(tr(tip))
            action.setStatusTip(tr(tip))
        for text, tip, xy in (
            (Msg.ACTION_ZOOM_PLOT, Msg.TIP_ZOOM_PLOT, False),
            (Msg.ACTION_ZOOM_XY_PLOT, Msg.TIP_ZOOM_XY_PLOT, True),
        ):
            zoom_action = split_menu.addAction(tr(text), partial(self._request_zoom, xy))
            zoom_action.setToolTip(tr(tip))
            zoom_action.setStatusTip(tr(tip))
        split_menu.addSeparator()
        split_menu.addAction(tr(Msg.ACTION_SPLIT), self.plot.split).setStatusTip(tr(Msg.TIP_SPLIT))
        split_menu.addAction(
            tr(Msg.ACTION_UNSPLIT), lambda: self.plot.remove_subplot(len(self.plot.subplots) - 1)
        ).setStatusTip(tr(Msg.TIP_UNSPLIT))
        self.split_menu = split_menu
        self._add_menu_button(tr(Msg.BUTTON_SPLIT), split_menu)

        self._add_menu_button(tr(Msg.BUTTON_WINDOW), self.window_menu)

        graph_menu = QMenu(self)
        graph_menu.addAction(tr(Msg.MENU_PLOT_SETTINGS), self.controller.edit_plot_settings)
        graph_menu.addAction(tr(Msg.ACTION_RENAME), self.ask_rename)
        graph_menu.addSeparator()
        graph_menu.addAction(tr(Msg.ACTION_CLEAR_PLOT), self.plot.clear_curves)
        graph_menu.addAction(tr(Msg.ACTION_CLOSE_PLOT), self.close_plot)
        self.graph_menu = graph_menu
        self._add_menu_button(tr(Msg.BUTTON_GRAPH), graph_menu)

        self.body_layout.addWidget(self.plot)

    def _request_zoom(self, xy: bool) -> None:
        self.zoom_requested.emit(self, xy)

    def _request_split(self, orientation: Qt.Orientation) -> None:
        self.split_requested.emit(self, orientation)
