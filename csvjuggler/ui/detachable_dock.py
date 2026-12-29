"""Base of the docks of the graph area (graphs, indicator panels).

Such a dock can leave the main window for a real window of its own (:class:`DockWindow`),
go full screen, take half of a screen, move to another screen, be renamed and closed. It can
also be stored (hidden, see ``ui/shelf.py``) and shown again where it was.
"""

from __future__ import annotations

from functools import partial

from PySide6.QtCore import QEvent, QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication, QKeySequence, QPixmap, QScreen, QShortcut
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


class DockWindow(QWidget):
    """Top-level window of a detached dock.

    A plain window, not a floating QDockWidget: a floating dock moves itself when its
    title bar is dragged (to be dropped back into the main window), which bypasses the
    system's move loop and so Windows snapping (drag to an edge = half / full screen).
    """

    def __init__(self, dock: DetachableDock) -> None:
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
        # The close button puts the dock back (it is not lost);
        # « … ▾ → Fermer » closes it for good.
        event.ignore()
        self.dock.attach()


class DetachableDock(QDockWidget):
    """Dock whose content (``body`` = toolbar + content) can live in its own window."""

    closed = Signal(object)
    """Emitted with the dock when the user closes it."""
    title_changed = Signal(str)
    stored_changed = Signal(object)
    """Emitted with the dock when it is stored or shown again."""
    rename_title = Msg.RENAME_PLOT_TITLE
    rename_label = Msg.RENAME_PLOT_LABEL

    def __init__(self, dock_id: str, title: str, parent: QWidget | None = None) -> None:
        super().__init__(title, parent)
        self.setObjectName(dock_id)  # stable name, needed by QMainWindow.saveState
        self.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )  # not floatable: out of the main window = a real window (see DockWindow)
        self._closing = False
        self.plot_window: DockWindow | None = None
        """The dock's own window while detached."""
        self.stored = False
        """Put aside in the shelf: alive but hidden."""
        self.presenting = False
        self._thumbnail = QPixmap()
        self.toolbar = QToolBar(self)
        self.toolbar.setMovable(False)
        self.window_menu = QMenu(self)
        self.window_menu.aboutToShow.connect(self._fill_window_menu)

        self.body = QWidget(self)
        """Toolbar + content: in the dock, or in ``plot_window`` while detached."""
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(0)
        self.body_layout.addWidget(self.toolbar)
        self.setWidget(self.body)

        self._body_shortcuts: list[QShortcut] = []
        # F11 = full screen, Esc = leave full screen (on the body: works in both places).
        for key, slot in (
            (Qt.Key.Key_F11, self.toggle_full_screen),
            (Qt.Key.Key_Escape, self._on_escape),
        ):
            shortcut = QShortcut(QKeySequence(key), self.body)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
            self._body_shortcuts.append(shortcut)

    def set_presenting(self, presenting: bool) -> None:
        """Content only (no toolbar, no close button) during a presentation."""
        self.presenting = presenting
        self.toolbar.setVisible(not presenting)
        movable = (
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetClosable
        )
        self.setFeatures(
            QDockWidget.DockWidgetFeature.NoDockWidgetFeatures if presenting else movable
        )
        self.set_shortcuts_enabled(not presenting)

    def set_shortcuts_enabled(self, enabled: bool) -> None:
        """Off while Esc has another meaning (it would be ambiguous)."""
        for shortcut in self._body_shortcuts:
            shortcut.setEnabled(enabled and not self.presenting)

    def _add_stash_button(self) -> None:
        action = self.toolbar.addAction(tr(Msg.ACTION_STASH), self.stash)
        action.setToolTip(tr(Msg.TIP_STASH))
        action.setStatusTip(tr(Msg.TIP_STASH))

    def _add_menu_button(self, text: str, menu: QMenu) -> QToolButton:
        button = QToolButton(self.toolbar)
        button.setText(f"{text} ▾")
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.toolbar.addWidget(button)
        return button

    # -- shelf ----------------------------------------------------------------------------

    def stash(self) -> None:
        """Hide the dock (or its window) without closing it.

        Qt keeps the place of a hidden dock, so :meth:`unstash` puts it back there.
        """
        if self.stored:
            return
        self.stored = True
        if self.isVisible() or self.plot_window is not None:
            self._thumbnail = self.body.grab()  # as it was on screen
        (self.plot_window or self).hide()
        # Otherwise offered (ticked = shown) by the context menu of the graph area.
        self.toggleViewAction().setVisible(False)
        self.stored_changed.emit(self)

    def unstash(self) -> None:
        """Show the dock again, where it was."""
        if not self.stored:
            return
        self.stored = False
        self.toggleViewAction().setVisible(True)
        if self.plot_window is not None:
            self.plot_window.show()
            self.plot_window.raise_()
            self.plot_window.activateWindow()
        else:
            self.show()
            self.raise_()
        self.stored_changed.emit(self)

    def thumbnail(self, size: QSize) -> QPixmap:
        """Small picture of the content (``size`` in logical pixels)."""
        if self._thumbnail.isNull():
            self._thumbnail = self.body.grab()
        ratio = self.devicePixelRatioF()
        pixmap = self._thumbnail.scaled(
            size * ratio,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pixmap.setDevicePixelRatio(ratio)
        return pixmap

    def forget_thumbnail(self) -> None:
        """The content changed while stored: draw the picture again when needed."""
        self._thumbnail = QPixmap()

    # -- separate window ------------------------------------------------------------------

    @property
    def detached(self) -> bool:
        """In its own window (maximisable, Windows snap, taskbar) rather than docked."""
        return self.plot_window is not None

    def window_widget(self) -> DockWindow:
        """The graph's own window (detaching it first)."""
        self.detach()
        assert self.plot_window is not None
        return self.plot_window

    def detach(self) -> None:
        """Move the graph to its own top-level window."""
        self.unstash()
        if self.plot_window is not None:
            return
        size = self.size()
        origin = self.mapToGlobal(QPoint(0, 0)) if self.isVisible() else None
        window = DockWindow(self)
        layout = window.layout()
        assert layout is not None  # DockWindow builds its QVBoxLayout in __init__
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
        self.unstash()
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
        menu.addAction(tr(Msg.ACTION_STASH), self.stash).setStatusTip(tr(Msg.TIP_STASH))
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
        """Close (destroy) the dock, docked or detached."""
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
            self, tr(self.rename_title), tr(self.rename_label), text=self.windowTitle()
        )
        if ok:
            self.rename(title.strip())

    def event(self, event: QEvent) -> bool:
        # Double click on the title bar: detach (the dock is not floatable).
        if event.type() == QEvent.Type.MouseButtonDblClick and not self.presenting:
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
