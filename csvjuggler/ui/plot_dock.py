"""A dock holding one graph and its local toolbar."""

from __future__ import annotations

from functools import partial

import numpy as np
from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QMenu, QWidget

from csvjuggler.i18n import Msg, tr
from csvjuggler.model.plot_config import PlotConfig
from csvjuggler.model.session import Session
from csvjuggler.ui.cursors import PLAYHEAD_PEN, ABCursors, Tracker, ValueCursor
from csvjuggler.ui.detachable_dock import DetachableDock, DockWindow
from csvjuggler.ui.plot_menus import PlotController
from csvjuggler.ui.plot_widget import PlotWidget

PRESENTATION_TEXT_SCALE = 1.4
"""Axes, legend, title and cursor values, read from the back of a meeting room."""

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
        self._add_stash_button()

        self.body_layout.addWidget(self.plot)

    def set_presenting(self, presenting: bool) -> None:
        super().set_presenting(presenting)
        self.plot.set_text_scale(PRESENTATION_TEXT_SCALE if presenting else 1.0)

    def thumbnail(self, size: QSize) -> QPixmap:
        """The curves alone, over the visible X range: a scaled screenshot is unreadable."""
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap(size * ratio)
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(self.palette().base().color())
        painter = QPainter(pixmap)
        try:  # Qt crashes if the pixmap dies with an active painter
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._draw_curves(painter, size)
            painter.setPen(self.palette().mid().color())
            painter.drawRect(0, 0, size.width() - 1, size.height() - 1)
        finally:
            painter.end()
        return pixmap

    def _draw_curves(self, painter: QPainter, size: QSize) -> None:
        lo, hi = self.plot.x_range()
        if not hi > lo:
            return
        height = size.height() / max(1, len(self.plot.subplots))
        for index, (sub, config) in enumerate(
            zip(self.plot.subplots, self.plot.config.subplots, strict=False)
        ):
            by_axis: dict[str, list[tuple[str, np.ndarray, np.ndarray]]] = {}
            for curve in config.curves:
                item = sub.items.get(curve.series_id)
                x, y = item.getOriginalDataset() if item is not None else (None, None)
                if not curve.visible or x is None or y is None:
                    continue
                inside = (x >= lo) & (x <= hi) & np.isfinite(y)
                if np.count_nonzero(inside) > 1:
                    points = _envelope(x[inside], y[inside], 2 * size.width())
                    by_axis.setdefault(curve.axis_id, []).append((curve.color, *points))
            for curves in by_axis.values():
                y_lo = min(float(y.min()) for _, _, y in curves)
                y_span = max(float(y.max()) for _, _, y in curves) - y_lo or 1.0
                for color, x, y in curves:
                    px = 2 + (x - lo) / (hi - lo) * (size.width() - 4)
                    py = (index + 1) * height - 3 - (y - y_lo) / y_span * (height - 6)
                    painter.setPen(QPen(QColor(color), 1.2))
                    painter.drawPolyline(
                        QPolygonF(
                            [QPointF(a, b) for a, b in zip(px.tolist(), py.tolist(), strict=True)]
                        )
                    )

    def _request_zoom(self, xy: bool) -> None:
        self.zoom_requested.emit(self, xy)

    def _request_split(self, orientation: Qt.Orientation) -> None:
        self.split_requested.emit(self, orientation)


def _envelope(x: np.ndarray, y: np.ndarray, count: int) -> tuple[np.ndarray, np.ndarray]:
    """At most about ``count`` points keeping the minimum and maximum of each block."""
    block = len(y) // max(1, count // 2)
    if block < 2:
        return x, y
    n = len(y) // block
    blocks = y[: n * block].reshape(n, block)
    ys = np.column_stack((blocks.min(axis=1), blocks.max(axis=1))).ravel()
    return np.repeat(x[: n * block : block], 2), ys
