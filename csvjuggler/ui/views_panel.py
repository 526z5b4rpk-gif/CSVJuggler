"""Side panel listing the views of the project, in presentation order."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from csvjuggler.i18n import Msg, tr
from csvjuggler.model.view import View
from csvjuggler.ui.presentation import ViewManager

VIEW_ROLE = Qt.ItemDataRole.UserRole + 1


class ViewsPanel(QWidget):
    def __init__(
        self,
        manager: ViewManager,
        present: Callable[[View | None], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self.present = present
        self.hint = QLabel(tr(Msg.VIEWS_HINT))
        self.hint.setWordWrap(True)
        self.hint.setEnabled(False)  # greyed out
        self.list = QListWidget()
        self.list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.list.itemClicked.connect(lambda item: manager.apply(self._view(item)))
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._on_menu)
        # Queued: the list is still handling the drop.
        self.list.model().rowsMoved.connect(self._on_moved, Qt.ConnectionType.QueuedConnection)
        self.add_button = QPushButton(tr(Msg.BUTTON_ADD_VIEW))
        self.add_button.setToolTip(tr(Msg.TIP_ADD_VIEW))
        self.add_button.clicked.connect(lambda: self.ask_add())
        self.present_button = QPushButton(tr(Msg.BUTTON_PRESENT))
        self.present_button.setToolTip(tr(Msg.TIP_PRESENT))
        self.present_button.clicked.connect(lambda: self.present(None))
        buttons = QHBoxLayout()
        buttons.addWidget(self.add_button)
        buttons.addWidget(self.present_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(buttons)
        layout.addWidget(self.hint)
        layout.addWidget(self.list, 1)
        manager.changed.connect(self.refresh)
        self.refresh()

    def _view(self, item: QListWidgetItem) -> View:
        # By rank: Qt would hand back a copy of a dataclass stored as item data.
        return self.manager.views[item.data(VIEW_ROLE)]

    def refresh(self) -> None:
        views = self.manager.views
        # Items are kept when possible: this runs inside their own click.
        while self.list.count() > len(views):
            self.list.takeItem(self.list.count() - 1)
        while self.list.count() < len(views):
            self.list.addItem(QListWidgetItem())
        for rank, view in enumerate(views):
            item = self.list.item(rank)
            item.setText(f"{rank + 1}. {view.name}")
            item.setData(VIEW_ROLE, rank)
        current = self.manager.index(self.manager.current)
        self.list.setCurrentRow(-1 if current is None else current)
        self.hint.setVisible(not views)

    def _on_moved(self, *_args: object) -> None:
        self.manager.reorder([self._view(self.list.item(i)) for i in range(self.list.count())])

    def ask_add(self) -> None:
        default = tr(Msg.VIEW_DEFAULT_NAME).format(index=len(self.manager.views) + 1)
        name = self._ask_name(Msg.ADD_VIEW_TITLE, default)
        if name:
            self.manager.add(name)

    def ask_rename(self, view: View) -> None:
        self.manager.rename(view, self._ask_name(Msg.RENAME_VIEW_TITLE, view.name))

    def _ask_name(self, title: str, default: str) -> str:
        name, ok = QInputDialog.getText(self, tr(title), tr(Msg.VIEW_NAME_LABEL), text=default)
        return name.strip() if ok else ""

    def build_menu(self, view: View) -> QMenu:
        manager = self.manager
        menu = QMenu(self)
        menu.addAction(tr(Msg.ACTION_PRESENT_FROM), lambda: self.present(view))
        menu.addSeparator()
        menu.addAction(tr(Msg.ACTION_REPLACE_VIEW), lambda: manager.replace(view))
        menu.addAction(tr(Msg.ACTION_RENAME), lambda: self.ask_rename(view))
        up = menu.addAction(tr(Msg.ACTION_VIEW_UP), lambda: manager.move(view, -1))
        down = menu.addAction(tr(Msg.ACTION_VIEW_DOWN), lambda: manager.move(view, 1))
        index = manager.index(view)
        up.setEnabled(index != 0)
        down.setEnabled(index != len(manager.views) - 1)
        menu.addSeparator()
        menu.addAction(tr(Msg.ACTION_DELETE_VIEW), lambda: manager.remove(view))
        return menu

    def _on_menu(self, pos: QPoint) -> None:
        item = self.list.itemAt(pos)
        if item is not None:
            self.build_menu(self._view(item)).exec(self.list.viewport().mapToGlobal(pos))
