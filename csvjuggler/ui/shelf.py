"""Shelf (« Réserve ») of the graph area: graphs and panels put aside, as thumbnails.

A stored dock stays alive (X sync, annotations, settings, saved with the project), it is only
hidden: see :meth:`DetachableDock.stash`. Click a thumbnail = back where it was; drag it onto
the graph area = put it next to (or in a tab with) the graph under the mouse.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from PySide6.QtCore import QMimeData, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QContextMenuEvent,
    QDrag,
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QIcon,
    QMouseEvent,
    QPainter,
    QPaintEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QScrollArea,
    QToolButton,
    QWidget,
)

from csvjuggler.i18n import Msg, tr
from csvjuggler.ui.detachable_dock import DetachableDock

DOCK_MIME_TYPE = "application/x-csvjuggler-dock-id"
THUMBNAIL = QSize(80, 45)
TITLE_WIDTH = 160
EDGE = 0.3
"""Part of a graph, along each side, where a drop goes next to it; the middle = a tab."""

Zone = Literal["left", "right", "top", "bottom", "tab"]


def zone_at(rect: QRect, pos: QPoint) -> Zone:
    """Where a dock dropped at ``pos`` goes relative to the dock occupying ``rect``."""
    fx = (pos.x() - rect.left()) / max(1, rect.width())
    fy = (pos.y() - rect.top()) / max(1, rect.height())
    sides: list[tuple[float, Zone]] = [
        (fx, "left"),
        (1 - fx, "right"),
        (fy, "top"),
        (1 - fy, "bottom"),
    ]
    distance, side = min(sides, key=lambda s: s[0])
    return side if distance < EDGE else "tab"


def zone_rect(rect: QRect, zone: Zone) -> QRect:
    """The part of ``rect`` highlighted for ``zone``."""
    w, h = rect.width() // 2, rect.height() // 2
    return {
        "left": rect.adjusted(0, 0, -w, 0),
        "right": rect.adjusted(w, 0, 0, 0),
        "top": rect.adjusted(0, 0, 0, -h),
        "bottom": rect.adjusted(0, h, 0, 0),
        "tab": rect,
    }[zone]


class DropOverlay(QWidget):
    """Covers the graph area while a thumbnail is dragged; shows where it would go."""

    dropped = Signal(str, object, str)
    """``(dock id, target dock or None, zone)``."""

    def __init__(self, area: QWidget, targets: Callable[[], list[DetachableDock]]) -> None:
        super().__init__(area)
        self._area = area
        self._targets = targets
        self._highlight = QRect()
        self._drop: tuple[str, DetachableDock | None, Zone] | None = None
        self.setAcceptDrops(True)
        self.hide()

    def start(self) -> None:
        self._highlight = QRect()
        self._drop = None
        self.setGeometry(self._area.rect())
        self.show()
        self.raise_()

    def finish(self) -> None:
        """End of the drag: only now apply the drop.

        During ``QDrag.exec`` (a nested event loop), it would delete the dragged thumbnail
        while its own mouse event is still running.
        """
        self.hide()
        drop, self._drop = self._drop, None
        if drop is not None:
            self.dropped.emit(*drop)

    def target_at(self, pos: QPoint) -> tuple[DetachableDock | None, Zone]:
        for dock in self._targets():
            # Tabs behind the current one have no visible region.
            if not dock.visibleRegion().isEmpty() and dock.geometry().contains(pos):
                return dock, zone_at(dock.geometry(), pos)
        return None, "tab"

    def _set_highlight(self, rect: QRect) -> None:
        if rect != self._highlight:
            self._highlight = rect
            self.update()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasFormat(DOCK_MIME_TYPE):
            event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        target, zone = self.target_at(event.position().toPoint())
        self._set_highlight(zone_rect(target.geometry() if target else self.rect(), zone))
        event.acceptProposedAction()

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        self._set_highlight(QRect())

    def dropEvent(self, event: QDropEvent) -> None:
        dock_id = bytes(event.mimeData().data(DOCK_MIME_TYPE).data()).decode("utf-8")
        self._drop = (dock_id, *self.target_at(event.position().toPoint()))
        event.acceptProposedAction()

    def paintEvent(self, event: QPaintEvent) -> None:
        if self._highlight.isEmpty():
            return
        painter = QPainter(self)
        color = QColor(self.palette().highlight().color())
        painter.setPen(color)
        color.setAlpha(90)
        painter.setBrush(color)
        painter.drawRect(self._highlight.adjusted(2, 2, -3, -3))
        painter.end()


class ShelfItem(QToolButton):
    """Thumbnail and title of a stored dock."""

    drag_started = Signal()
    drag_finished = Signal()

    def __init__(self, dock: DetachableDock, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.dock = dock
        self._press: QPoint | None = None
        self.setAutoRaise(True)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.setIconSize(THUMBNAIL)
        self.setToolTip(tr(Msg.SHELF_ITEM_TIP).format(title=dock.windowTitle()))
        self.setText(
            self.fontMetrics()
            .elidedText(dock.windowTitle(), Qt.TextElideMode.ElideRight, TITLE_WIDTH)
            .replace("&", "&&")
        )
        self.refresh_thumbnail()
        self.clicked.connect(dock.unstash)

    def refresh_thumbnail(self) -> None:
        self.setIcon(QIcon(self.dock.thumbnail(THUMBNAIL)))

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if (
            self._press is not None
            and event.buttons() & Qt.MouseButton.LeftButton
            and (event.position().toPoint() - self._press).manhattanLength()
            >= QApplication.startDragDistance()
        ):
            self._press = None
            self.setDown(False)  # the end of the drag is not a click
            self._drag()
            return
        super().mouseMoveEvent(event)

    def _drag(self) -> None:
        mime = QMimeData()
        mime.setData(DOCK_MIME_TYPE, self.dock.dock_id.encode("utf-8"))
        # Owned by the application: a drop removes this item while the drag is running.
        drag = QDrag(self.window())
        drag.setMimeData(mime)
        drag.setPixmap(self.icon().pixmap(THUMBNAIL))
        self.drag_started.emit()
        try:
            drag.exec(Qt.DropAction.MoveAction)
        finally:
            self.drag_finished.emit()

    def build_menu(self) -> QMenu:
        menu = QMenu(self)
        menu.addAction(tr(Msg.ACTION_UNSTASH), self.dock.unstash)
        menu.addSeparator()
        menu.addAction(tr(Msg.ACTION_CLOSE_STORED), self.dock.close_plot)
        return menu

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.build_menu().exec(event.globalPos())


class Shelf(QFrame):
    """The bar under the graphs; hidden while nothing is stored."""

    def __init__(self, overlay: DropOverlay, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.overlay = overlay
        self.items: list[ShelfItem] = []
        self._suppressed = False
        self._content = QWidget()
        self._row = QHBoxLayout(self._content)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(self._content)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.addWidget(QLabel(tr(Msg.SHELF_TITLE)))
        layout.addWidget(scroll, 1)
        self.setFixedHeight(THUMBNAIL.height() + 34)  # room for a horizontal scroll bar
        self.hide()

    def set_docks(self, docks: list[DetachableDock]) -> None:
        """Show exactly ``docks``; the ones already there keep their place."""
        kept = [item for item in self.items if item.dock in docks]
        for item in self.items:
            if item not in kept:
                self._row.removeWidget(item)
                item.hide()
                item.deleteLater()  # maybe inside its own click or drag
        shown = [item.dock for item in kept]
        for dock in docks:
            if dock not in shown:
                item = ShelfItem(dock, self._content)
                item.drag_started.connect(self.overlay.start)
                item.drag_finished.connect(self.overlay.finish)
                self._row.insertWidget(self._row.count() - 1, item)
                kept.append(item)
        self.items = kept
        self.setVisible(bool(kept) and not self._suppressed)

    def set_suppressed(self, suppressed: bool) -> None:
        """Out of sight during a presentation, whatever it holds."""
        self._suppressed = suppressed
        self.setVisible(bool(self.items) and not suppressed)

    def refresh_thumbnails(self) -> None:
        for item in self.items:
            item.refresh_thumbnail()
