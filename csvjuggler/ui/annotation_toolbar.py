"""Toolbar of the annotations: pick an icon, then click in a graph where it goes."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import QToolBar, QWidget

from csvjuggler.i18n import Msg, tr
from csvjuggler.model.annotation import AnnotationKind
from csvjuggler.ui.annotation_items import AnnotationManager, annotation_icon
from csvjuggler.ui.plot_dock import PlotDock

TOOLS: tuple[tuple[AnnotationKind, str, str], ...] = (
    ("text", Msg.ANN_TEXT, Msg.TIP_PLACE_POINT),
    ("bubble", Msg.ANN_BUBBLE, Msg.TIP_PLACE_CURVE),
    ("delta", Msg.ANN_DELTA_KIND, Msg.TIP_PLACE_DELTA),
    ("vline", Msg.ANN_VLINE, Msg.TIP_PLACE_POINT),
    ("hline", Msg.ANN_HLINE, Msg.TIP_PLACE_POINT),
    ("region", Msg.ANN_REGION, Msg.TIP_PLACE_REGION),
)
SPAN_KINDS = ("region", "delta")


class AnnotationToolbar(QToolBar):
    message = Signal(str)
    """Instructions for the status bar ("" = clear)."""

    def __init__(
        self,
        manager: AnnotationManager,
        docks: Callable[[], list[PlotDock]],
        parent: QWidget,
    ) -> None:
        super().__init__(tr(Msg.TOOLBAR_ANNOTATIONS), parent)
        self.setObjectName("annotation_toolbar")
        self.setIconSize(QSize(20, 20))
        self.manager = manager
        self._docks = docks
        self.tool: AnnotationKind | None = None
        """The kind the next click adds."""
        self.actions_by_kind: dict[AnnotationKind, QAction] = {}
        for kind, name, tip in TOOLS:
            if kind == "vline":
                self.addSeparator()  # points and curves | whole height or width
            action = QAction(tr(name), self)
            action.setCheckable(True)
            action.setToolTip(tr(tip).format(name=tr(name)))
            action.triggered.connect(lambda checked, k=kind: self.set_tool(k if checked else None))
            self.addAction(action)
            self.actions_by_kind[kind] = action
        # Application-wide: a detached graph is another window.
        self._escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self._escape.setContext(Qt.ShortcutContext.ApplicationShortcut)
        self._escape.activated.connect(self.cancel)
        self._escape.setEnabled(False)
        self.refresh_icons()

    def refresh_icons(self) -> None:
        """Icons in the colours of the theme."""
        for kind, action in self.actions_by_kind.items():
            action.setIcon(annotation_icon(kind))

    def register(self, dock: PlotDock) -> None:
        # Queued: placing opens a dialog, not inside the mouse event.
        dock.plot.placed.connect(
            lambda sub, press, release: self._on_placed(dock, sub, press, release),
            Qt.ConnectionType.QueuedConnection,
        )
        dock.plot.placing_cancelled.connect(self.cancel)
        self._arm(dock)

    def set_tool(self, kind: AnnotationKind | None) -> None:
        self.tool = kind
        for other, action in self.actions_by_kind.items():
            action.setChecked(other == kind)
        self._escape.setEnabled(kind is not None)
        for dock in self._docks():
            self._arm(dock)
        tip = self.actions_by_kind[kind].toolTip() if kind is not None else ""
        self.message.emit(tr(Msg.STATUS_PLACE_CANCEL).format(tip=tip) if tip else "")

    def _arm(self, dock: PlotDock) -> None:
        dock.set_shortcuts_enabled(self.tool is None)
        dock.plot.set_placing(self.tool is not None, span=self.tool in SPAN_KINDS)

    def cancel(self) -> None:
        self.set_tool(None)

    def _on_placed(self, dock: PlotDock, subplot: int, press: QPointF, release: QPointF) -> None:
        kind = self.tool
        if kind is None or dock not in self._docks():
            return
        self.set_tool(None)
        if not self.manager.place(kind, dock.dock_id, dock.plot, subplot, press, release):
            self.message.emit(tr(Msg.STATUS_PLACE_NO_CURVE))
