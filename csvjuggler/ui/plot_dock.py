"""A dock holding one graph and its local toolbar."""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication, QKeySequence, QScreen, QShortcut
from PySide6.QtWidgets import (
    QDockWidget,
    QInputDialog,
    QMenu,
    QToolBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from csvjuggler.i18n import Msg, tr
from csvjuggler.model.plot_config import PlotConfig
from csvjuggler.model.session import Session
from csvjuggler.ui.cursors import PLAYHEAD_PEN, ABCursors, Tracker, ValueCursor
from csvjuggler.ui.plot_menus import PlotController
from csvjuggler.ui.plot_widget import PlotWidget


class PlotWindow(QWidget):
    """Top-level window of a detached graph.

    A plain window, not a floating QDockWidget: a floating dock moves itself when its
    title bar is dragged (to be dropped back into the main window), which bypasses the
    system's move loop and so Windows snapping (drag to an edge = half / full screen).
    """

    def __init__(self, dock: PlotDock) -> None:
        super().__init__(None, Qt.WindowType.Window)
        self.dock = dock
        self.setWindowTitle(dock.windowTitle())
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.dock._closing:
            super().closeEvent(event)
            return
        # The close button puts the graph back (it is not lost);
        # « Graphe ▾ → Fermer le graphe » closes it for good.
        event.ignore()
        self.dock.attach()


class PlotDock(QDockWidget):
    closed = Signal(object)
    """Emitted with the dock when the user closes it."""
    title_changed = Signal(str)
    split_requested = Signal(object, object)
    zoom_requested = Signal(object, bool)
    """A zoom graph of this one is asked for: ``(dock, xy)`` (xy = X/Y zoom, else X only)."""
    """``(dock, Qt.Orientation)``: Horizontal → new graph on the right, Vertical → below."""

    def __init__(
        self,
        session: Session,
        dock_id: str,
        title: str,
        config: PlotConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(title, parent)
        self.setObjectName(dock_id)  # stable name, needed by QMainWindow.saveState
        self.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )  # not floatable: out of the main window = a real window (see PlotWindow)
        self.plot = PlotWidget(session, config)
        self.controller = PlotController(self.plot, self)
        self.tracker = Tracker(self.plot)
        self.playhead = ValueCursor(self.plot, PLAYHEAD_PEN, label_at_bottom=True, z=61)
        """Cursor driven by the « Lecture X » bar."""
        self.cursors = ABCursors(self.plot)

        self.toolbar = QToolBar(self)
        self.toolbar.setMovable(False)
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

        self.window_menu = QMenu(self)
        self.window_menu.aboutToShow.connect(self._fill_window_menu)
        self._add_menu_button(tr(Msg.BUTTON_WINDOW), self.window_menu)

        graph_menu = QMenu(self)
        graph_menu.addAction(tr(Msg.MENU_PLOT_SETTINGS), self.controller.edit_plot_settings)
        graph_menu.addAction(tr(Msg.ACTION_RENAME), self.ask_rename)
        graph_menu.addSeparator()
        graph_menu.addAction(tr(Msg.ACTION_CLEAR_PLOT), self.plot.clear_curves)
        graph_menu.addAction(tr(Msg.ACTION_CLOSE_PLOT), self.close_plot)
        self.graph_menu = graph_menu
        self._add_menu_button(tr(Msg.BUTTON_GRAPH), graph_menu)

        self._closing = False
        self.plot_window: PlotWindow | None = None
        """The graph's own window while detached."""

        self.body = QWidget(self)
        """Toolbar + graph: in the dock, or in ``plot_window`` while detached."""
        layout = QVBoxLayout(self.body)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.toolbar)
        layout.addWidget(self.plot)
        self.setWidget(self.body)

        # F11 = full screen, Esc = leave full screen (on the body: works in both places).
        for key, slot in (
            (Qt.Key.Key_F11, self.toggle_full_screen),
            (Qt.Key.Key_Escape, self._on_escape),
        ):
            shortcut = QShortcut(QKeySequence(key), self.body)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)

    def _add_menu_button(self, text: str, menu: QMenu) -> QToolButton:
        button = QToolButton(self.toolbar)
        button.setText(f"{text} ▾")
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.toolbar.addWidget(button)
        return button

    # -- separate window ------------------------------------------------------------------

    @property
    def detached(self) -> bool:
        """In its own window (maximisable, Windows snap, taskbar) rather than docked."""
        return self.plot_window is not None

    def window_widget(self) -> PlotWindow:
        """The graph's own window (detaching it first)."""
        self.detach()
        assert self.plot_window is not None
        return self.plot_window

    def detach(self) -> None:
        """Move the graph to its own top-level window."""
        if self.plot_window is not None:
            return
        size = self.size()
        origin = self.mapToGlobal(QPoint(0, 0)) if self.isVisible() else None
        window = PlotWindow(self)
        layout = window.layout()
        assert layout is not None  # PlotWindow builds its QVBoxLayout in __init__
        layout.addWidget(self.body)  # reparents: the same graph, nothing rebuilt
        self.body.show()
        self.plot_window = window
        self.hide()
        window.resize(max(size.width(), 900), max(size.height(), 560))
        if origin is not None:
            window.move(origin + QPoint(24, 24))
        window.show()
        window.raise_()
        window.activateWindow()

    def attach(self) -> None:
        """Put the graph back into the main window."""
        window = self.plot_window
        if window is None:
            return
        self.plot_window = None
        self.setWidget(self.body)
        self.body.show()
        window.hide()
        window.deleteLater()
        if self.isFloating():
            self.setFloating(False)
        self.show()
        self.raise_()

    def toggle_full_screen(self) -> None:
        window = self.window_widget()
        if window.isFullScreen():
            window.showNormal()
        else:
            window.showFullScreen()

    def _on_escape(self) -> None:
        if self.plot_window is not None and self.plot_window.isFullScreen():
            self.plot_window.showNormal()

    def is_full_screen(self) -> bool:
        return self.plot_window is not None and self.plot_window.isFullScreen()

    def show_maximized(self) -> None:
        self.window_widget().showMaximized()

    def place_on_screen(self, side: str, screen: QScreen | None = None) -> None:
        """Detached window on ``side`` (``left``, ``right``, ``full``) of ``screen``."""
        window = self.window_widget()
        screen = screen or window.screen() or QGuiApplication.primaryScreen()
        if screen is None:
            return
        if window.isFullScreen() or window.isMaximized():
            window.showNormal()
        area = screen.availableGeometry()
        if side == "left":
            target = QRect(area.left(), area.top(), area.width() // 2, area.height())
        elif side == "right":
            half = area.width() // 2
            target = QRect(area.left() + half, area.top(), area.width() - half, area.height())
        else:
            target = QRect(area)
        # setGeometry places the client area: leave room for the window frame.
        frame = window.frameGeometry()
        inner = window.geometry()
        left, top = inner.left() - frame.left(), inner.top() - frame.top()
        right, bottom = frame.right() - inner.right(), frame.bottom() - inner.bottom()
        window.setGeometry(target.adjusted(left, top, -right, -bottom))
        if side == "full":
            window.showMaximized()

    def move_to_screen(self, screen: QScreen) -> None:
        """Same window state (full screen, maximised, half…) on another screen."""
        window = self.window_widget()
        full = window.isFullScreen()
        if full or window.isMaximized():
            window.showNormal()
        area = screen.availableGeometry()
        size = window.size().boundedTo(area.size())
        window.setGeometry(
            QRect(area.center() - QRect(0, 0, size.width(), size.height()).center(), size)
        )
        if full:
            window.showFullScreen()

    def _fill_window_menu(self) -> None:
        menu = self.window_menu
        menu.clear()
        if self.detached:
            menu.addAction(tr(Msg.ACTION_ATTACH), self.attach)
        else:
            menu.addAction(tr(Msg.ACTION_DETACH), self.detach)
        full = menu.addAction(tr(Msg.ACTION_FULL_SCREEN), self.toggle_full_screen)
        full.setCheckable(True)
        full.setChecked(self.is_full_screen())
        full.setShortcut(QKeySequence(Qt.Key.Key_F11))
        menu.addAction(tr(Msg.ACTION_MAXIMIZE), self.show_maximized)
        menu.addAction(tr(Msg.ACTION_LEFT_HALF), partial(self.place_on_screen, "left"))
        menu.addAction(tr(Msg.ACTION_RIGHT_HALF), partial(self.place_on_screen, "right"))
        screens = QGuiApplication.screens()
        if len(screens) > 1:
            screens_menu = menu.addMenu(tr(Msg.MENU_MOVE_TO_SCREEN))
            current = self.plot_window.screen() if self.plot_window else self.screen()
            for index, screen in enumerate(screens, start=1):
                size = screen.size()
                action = screens_menu.addAction(
                    tr(Msg.SCREEN_NAME).format(
                        index=index, name=screen.name(), width=size.width(), height=size.height()
                    ),
                    partial(self.move_to_screen, screen),
                )
                action.setCheckable(True)
                action.setChecked(screen is current and self.detached)

    def close_plot(self) -> None:
        """Close (destroy) the graph, docked or detached."""
        self._closing = True
        window = self.plot_window
        if window is not None:
            self.plot_window = None
            self.setWidget(self.body)  # the graph dies with the dock
            window.close()
            window.deleteLater()
        self.close()

    def hide_window(self) -> None:
        """Main window closing: a detached window must not keep the application alive."""
        if self.plot_window is not None:
            self.plot_window.hide()

    def _request_zoom(self, xy: bool) -> None:
        self.zoom_requested.emit(self, xy)

    def _request_split(self, orientation: Qt.Orientation) -> None:
        self.split_requested.emit(self, orientation)

    @property
    def dock_id(self) -> str:
        return self.objectName()

    def rename(self, title: str) -> None:
        if title and title != self.windowTitle():
            self.setWindowTitle(title)
            if self.plot_window is not None:
                self.plot_window.setWindowTitle(title)
            self.title_changed.emit(title)

    def ask_rename(self) -> None:
        title, ok = QInputDialog.getText(
            self, tr(Msg.RENAME_PLOT_TITLE), tr(Msg.RENAME_PLOT_LABEL), text=self.windowTitle()
        )
        if ok:
            self.rename(title.strip())

    def event(self, event: QEvent) -> bool:
        # Double click on the title bar: detach (the dock is not floatable).
        if event.type() == QEvent.Type.MouseButtonDblClick:
            widget = self.widget()
            title_bottom = widget.geometry().top() if widget is not None else 0
            if event.position().y() < title_bottom:  # type: ignore[attr-defined]
                self.detach()
                return True
        return super().event(event)

    def closeEvent(self, event: QCloseEvent) -> None:
        super().closeEvent(event)
        if event.isAccepted():
            self.closed.emit(self)
