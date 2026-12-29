"""Tree of loaded series (dataset → series), with a filter field. Drag source."""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import (
    QMimeData,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QAbstractItemView, QLineEdit, QTreeView, QVBoxLayout, QWidget

from csvjuggler.i18n import Msg, tr
from csvjuggler.model.session import Session

SERIES_MIME_TYPE = "application/x-csvjuggler-series-ids"
SERIES_ID_ROLE = Qt.ItemDataRole.UserRole + 1


def encode_series_ids(series_ids: Sequence[str]) -> QMimeData:
    mime = QMimeData()
    mime.setData(SERIES_MIME_TYPE, "\n".join(series_ids).encode("utf-8"))
    return mime


def decode_series_ids(mime: QMimeData) -> list[str]:
    if not mime.hasFormat(SERIES_MIME_TYPE):
        return []
    raw = bytes(mime.data(SERIES_MIME_TYPE).data()).decode("utf-8")
    return [s for s in raw.split("\n") if s]


class SeriesModel(QStandardItemModel):
    """Two levels: datasets, then their series. Series items carry their id."""

    def __init__(self, session: Session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._session = session
        self._rebuilding = False
        session.datasets_changed.connect(self.rebuild)
        session.dataset_labels_changed.connect(self.rebuild)
        # Queued: a rename comes from editing an item of this model (itemChanged); rebuilding
        # right away would delete that item inside its own setData and crash.
        session.series_names_changed.connect(self.rebuild, Qt.ConnectionType.QueuedConnection)
        self.itemChanged.connect(self._on_item_changed)
        self.rebuild()

    def rebuild(self) -> None:
        self._rebuilding = True
        try:
            self._rebuild()
        finally:
            self._rebuilding = False

    def _on_item_changed(self, item: QStandardItem) -> None:
        series_id = item.data(SERIES_ID_ROLE)
        if not self._rebuilding and series_id:
            self._session.rename_series(series_id, item.text())

    def _rebuild(self) -> None:
        self.clear()
        root = self.invisibleRootItem()
        for dataset in self._session.datasets:
            ds_label = self._session.dataset_label(dataset.alias)
            ds_item = QStandardItem(ds_label)
            ds_item.setEditable(False)
            if dataset.path is not None:
                ds_item.setToolTip(str(dataset.path))
            for series in dataset.series.values():
                item = QStandardItem(series.label)  # editable: rename (display alias)
                item.setData(series.id, SERIES_ID_ROLE)
                unit = f" [{series.unit}]" if series.unit else ""
                item.setToolTip(f"{ds_label}/{series.name}{unit} — {len(series)} pts")
                ds_item.appendRow(item)
            root.appendRow(ds_item)

    def mimeTypes(self) -> list[str]:
        return [SERIES_MIME_TYPE]

    def mimeData(self, indexes: Sequence[QModelIndex | QPersistentModelIndex]) -> QMimeData:
        ids: list[str] = []
        for index in indexes:
            item = self.itemFromIndex(self.index(index.row(), index.column(), index.parent()))
            if item is None:
                continue
            ids.extend(self._ids_of(item))
        return encode_series_ids(list(dict.fromkeys(ids)))  # dedupe, keep order

    def _ids_of(self, item: QStandardItem) -> list[str]:
        series_id = item.data(SERIES_ID_ROLE)
        if series_id:
            return [series_id]
        return [item.child(r).data(SERIES_ID_ROLE) for r in range(item.rowCount())]


class SeriesTree(QWidget):
    context_menu_requested = Signal(list, QPoint)
    """Right click: ``(selected series ids, global position)``."""

    def __init__(self, session: Session, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.model = SeriesModel(session, self)
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.model)
        self.proxy.setRecursiveFilteringEnabled(True)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText(tr(Msg.FILTER_PLACEHOLDER))
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self.proxy.setFilterFixedString)

        self.view = QTreeView(self)
        self.view.setModel(self.proxy)
        self.view.setHeaderHidden(True)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setDragEnabled(True)
        self.view.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.view.setDefaultDropAction(Qt.DropAction.CopyAction)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(
            lambda pos: self.context_menu_requested.emit(
                self.selected_series_ids(), self.view.viewport().mapToGlobal(pos)
            )
        )
        self.model.modelReset.connect(self.view.expandAll)
        self.proxy.rowsInserted.connect(lambda *_: self.view.expandAll())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.filter_edit)
        layout.addWidget(self.view)
        self.view.expandAll()

    def edit_series(self, series_id: str) -> None:
        """Start editing the display name of a series."""
        for row in range(self.model.rowCount()):
            ds_item = self.model.item(row)
            for child_row in range(ds_item.rowCount()):
                child = ds_item.child(child_row)
                if child.data(SERIES_ID_ROLE) == series_id:
                    self.view.edit(self.proxy.mapFromSource(child.index()))
                    return

    def selected_series_ids(self) -> list[str]:
        indexes = [self.proxy.mapToSource(i) for i in self.view.selectionModel().selectedIndexes()]
        return decode_series_ids(self.model.mimeData(indexes))
