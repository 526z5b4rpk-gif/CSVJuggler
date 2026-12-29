"""Indicator panels: the value of some series at one X position, as tiles.

Kinds of tile (``IndicatorConfig.kind``): numeric value, ON/OFF light, gauge and bar graph.
The panel follows the « Lecture X » playhead, the mouse tracker or an A/B cursor
(``IndicatorPanelConfig.source``): :class:`MainWindow` pushes every position to every panel
(:meth:`IndicatorPanel.set_position`), the panel shows the one it follows. Values are the
real values of the series (no gain/offset of a graph).
"""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from functools import partial

import numpy as np
from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QContextMenuEvent,
    QDragEnterEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QResizeEvent,
)
from PySide6.QtWidgets import (
    QGridLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from csvjuggler.data.analysis import format_number, held_value, value_at
from csvjuggler.data.series import Series
from csvjuggler.i18n import Msg, tr
from csvjuggler.model.indicator import (
    INDICATOR_KINDS,
    INDICATOR_SOURCES,
    PANEL_INTERPOLATIONS,
    IndicatorConfig,
    IndicatorKind,
    IndicatorPanelConfig,
    IndicatorSource,
    PanelInterpolation,
)
from csvjuggler.model.session import Session
from csvjuggler.ui.detachable_dock import DetachableDock
from csvjuggler.ui.series_tree import SERIES_MIME_TYPE, decode_series_ids
from csvjuggler.ui.timeline import format_x
from csvjuggler.utils.colors import color_for_index, next_color

EditDialog = Callable[[QWidget, IndicatorConfig, Series | None], IndicatorConfig | None]
"""``(parent, config, series) -> new config`` or ``None`` if cancelled."""

TILE_WIDTH = 190
TILE_HEIGHT = {"value": 96, "switch": 96, "gauge": 150, "bar": 104}
GAUGE_START_DEG = 225.0
GAUGE_SWEEP_DEG = 270.0
NO_VALUE = "—"

KIND_NAMES = {
    "value": Msg.INDICATOR_KIND_VALUE,
    "switch": Msg.INDICATOR_KIND_SWITCH,
    "gauge": Msg.INDICATOR_KIND_GAUGE,
    "bar": Msg.INDICATOR_KIND_BAR,
}
SOURCE_NAMES = {
    "auto": Msg.INDICATOR_SOURCE_AUTO,
    "playhead": Msg.INDICATOR_SOURCE_PLAYHEAD,
    "tracker": Msg.INDICATOR_SOURCE_TRACKER,
    "cursor_a": Msg.INDICATOR_SOURCE_A,
    "cursor_b": Msg.INDICATOR_SOURCE_B,
}
INTERPOLATION_NAMES = {
    "linear": Msg.INDICATOR_INTERP_LINEAR,
    "nearest": Msg.INDICATOR_INTERP_NEAREST,
    "previous": Msg.INDICATOR_INTERP_PREVIOUS,
}


# -- pure helpers ---------------------------------------------------------------------------


def is_binary(series: Series) -> bool:
    """Only 0 and 1 values (a boolean signal): shown as an ON/OFF light by default."""
    y = np.asarray(series.y, dtype=float)
    y = y[np.isfinite(y)]
    return len(y) > 0 and bool(np.isin(y, (0.0, 1.0)).all())


def new_indicator(series: Series, color: str | None = None) -> IndicatorConfig:
    """Indicator of a series dropped on a panel: kind and scale guessed from its data."""
    y = np.asarray(series.y, dtype=float)
    y = y[np.isfinite(y)]
    lo, hi = (float(y.min()), float(y.max())) if len(y) else (0.0, 1.0)
    if hi <= lo:
        hi = lo + 1.0
    return IndicatorConfig(
        series_id=series.id,
        kind="switch" if is_binary(series) else "value",
        color=color,
        min=lo,
        max=hi,
    )


def indicator_value(
    series: Series | None, kind: IndicatorKind, x: float | None, mode: PanelInterpolation
) -> float:
    """Value shown by an indicator at ``x``: NaN if unknown (no series, outside its data)."""
    if series is None or x is None:
        return math.nan
    if kind == "switch" or mode == "previous":
        return held_value(series.x, series.y, x)
    return value_at(series.x, series.y, x, mode)


def format_value(value: float, decimals: int | None) -> str:
    if not math.isfinite(value):
        return NO_VALUE
    if decimals is None:
        return format_number(value)
    return f"{value:.{decimals}f}"


# -- one tile -------------------------------------------------------------------------------


class IndicatorTile(QWidget):
    """One indicator, drawn by hand (follows the application palette: light/dark theme)."""

    menu_requested = Signal(str, QPoint)
    """``(series id, global position)``."""
    edit_requested = Signal(str)

    def __init__(self, config: IndicatorConfig, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.config = config
        self.name = config.series_id
        self.unit = ""
        self.color = config.color or "#7f7f7f"
        """Resolved colour (``config.color`` or that of the series in the graphs)."""
        self.value = math.nan
        self.setMinimumSize(TILE_WIDTH - 40, 80)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def sizeHint(self) -> QSize:
        return QSize(TILE_WIDTH, TILE_HEIGHT[self.config.kind])

    def set_config(
        self, config: IndicatorConfig, name: str, unit: str, color: str | None = None
    ) -> None:
        self.config, self.name, self.unit = config, name, unit
        self.color = color or config.color or self.color
        self.setFixedHeight(TILE_HEIGHT[config.kind])
        self.setToolTip(f"{name}\n{config.series_id}")
        self.update()

    def set_value(self, value: float) -> None:
        same = value == self.value or (math.isnan(value) and math.isnan(self.value))
        if not same:
            self.value = value
            self.update()

    @property
    def text(self) -> str:
        """What the tile shows as value (``ON``/``OFF`` for a light)."""
        cfg = self.config
        if cfg.kind == "switch":
            if not math.isfinite(self.value):
                return NO_VALUE
            return cfg.on_text if cfg.is_on(self.value) else cfg.off_text
        text = format_value(self.value, cfg.decimals)
        return f"{text} {self.unit}" if self.unit and text != NO_VALUE else text

    def _value_color(self) -> QColor:
        cfg = self.config
        if math.isfinite(self.value) and cfg.in_alarm(self.value):
            return QColor(cfg.alarm_color)
        return QColor(self.color)

    # -- drawing --------------------------------------------------------------------------

    def paintEvent(self, _event: QPaintEvent) -> None:
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pal = self.palette()
        text_color = pal.color(QPalette.ColorRole.WindowText)
        frame = QRectF(self.rect()).adjusted(3, 3, -3, -3)
        p.setPen(QPen(pal.color(QPalette.ColorRole.Mid), 1))
        p.setBrush(pal.color(QPalette.ColorRole.Base))
        p.drawRoundedRect(frame, 8, 8)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.color))
        p.drawRoundedRect(QRectF(frame.left(), frame.top() + 8, 4, frame.height() - 16), 2, 2)

        inner = frame.adjusted(12, 6, -8, -6)
        title_font = QFont(self.font())
        title_font.setBold(True)
        p.setFont(title_font)
        p.setPen(text_color)
        title_h = p.fontMetrics().height()
        title = p.fontMetrics().elidedText(
            self.name, Qt.TextElideMode.ElideRight, int(inner.width())
        )
        p.drawText(QRectF(inner.left(), inner.top(), inner.width(), title_h), title)
        body = inner.adjusted(0, title_h + 4, 0, 0)
        draw = {
            "value": self._paint_value,
            "switch": self._paint_switch,
            "gauge": self._paint_gauge,
            "bar": self._paint_bar,
        }[self.config.kind]
        draw(p, body, text_color)
        p.end()

    def _big_font(self, height: float) -> QFont:
        font = QFont(self.font())
        font.setPixelSize(max(12, int(height)))
        font.setBold(True)
        return font

    def _paint_value(self, p: QPainter, r: QRectF, text_color: QColor) -> None:
        p.setFont(self._big_font(min(r.height() * 0.6, 30)))
        finite = math.isfinite(self.value)
        p.setPen(self._value_color() if finite else text_color)
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.text)

    def _paint_switch(self, p: QPainter, r: QRectF, text_color: QColor) -> None:
        cfg = self.config
        known = math.isfinite(self.value)
        on = known and cfg.is_on(self.value)
        d = min(r.height() * 0.8, 34.0)
        led = QRectF(r.left() + 4, r.center().y() - d / 2, d, d)
        color = QColor(cfg.on_color if on else cfg.off_color)
        if not known:
            color.setAlpha(60)
        if on:  # halo
            halo = QColor(color)
            halo.setAlpha(70)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(halo)
            p.drawEllipse(led.adjusted(-4, -4, 4, 4))
        p.setPen(QPen(color.darker(130), 1.5))
        p.setBrush(QBrush(color))
        p.drawEllipse(led)
        p.setFont(self._big_font(min(r.height() * 0.5, 24)))
        p.setPen(QColor(cfg.on_color) if on else text_color)
        p.drawText(
            r.adjusted(d + 16, 0, 0, 0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self.text,
        )

    def _paint_gauge(self, p: QPainter, r: QRectF, text_color: QColor) -> None:
        cfg = self.config
        size = min(r.width(), r.height() * 1.25)
        arc = QRectF(r.center().x() - size / 2, r.top() + 4, size, size).adjusted(8, 8, -8, -8)
        width = max(6.0, size * 0.08)
        track = QPen(self.palette().color(QPalette.ColorRole.Midlight), width)
        track.setCapStyle(Qt.PenCapStyle.FlatCap)
        p.setPen(track)
        p.setBrush(Qt.BrushStyle.NoBrush)
        start, sweep = int(GAUGE_START_DEG * 16), int(-GAUGE_SWEEP_DEG * 16)
        p.drawArc(arc, start, sweep)
        if math.isfinite(self.value):
            pen = QPen(self._value_color(), width)
            pen.setCapStyle(Qt.PenCapStyle.FlatCap)
            p.setPen(pen)
            p.drawArc(arc, start, int(sweep * cfg.fraction(self.value)))
            # Needle.
            angle = math.radians(GAUGE_START_DEG - GAUGE_SWEEP_DEG * cfg.fraction(self.value))
            c = arc.center()
            length = arc.width() / 2 - width
            tip = QPointF(c.x() + length * math.cos(angle), c.y() - length * math.sin(angle))
            needle = QPen(text_color, 2)
            needle.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(needle)
            p.drawLine(c, tip)
            p.setBrush(text_color)
            p.drawEllipse(c, 3.5, 3.5)
        small = QFont(self.font())
        small.setPixelSize(10)
        p.setFont(small)
        p.setPen(text_color)
        bottom = arc.bottom() - arc.height() * 0.08
        p.drawText(
            QRectF(arc.left() - 8, bottom, arc.width() / 2, 14),
            Qt.AlignmentFlag.AlignLeft,
            format_value(cfg.min, cfg.decimals),
        )
        p.drawText(
            QRectF(arc.center().x(), bottom, arc.width() / 2 + 8, 14),
            Qt.AlignmentFlag.AlignRight,
            format_value(cfg.max, cfg.decimals),
        )
        p.setFont(self._big_font(min(size * 0.15, 20)))
        p.drawText(
            QRectF(r.left(), arc.center().y() + size * 0.12, r.width(), size * 0.25),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
            self.text,
        )

    def _paint_bar(self, p: QPainter, r: QRectF, text_color: QColor) -> None:
        cfg = self.config
        p.setFont(self._big_font(min(r.height() * 0.32, 20)))
        p.setPen(self._value_color() if math.isfinite(self.value) else text_color)
        text_h = p.fontMetrics().height()
        p.drawText(
            QRectF(r.left(), r.top(), r.width(), text_h), Qt.AlignmentFlag.AlignLeft, self.text
        )
        bar = QRectF(r.left(), r.top() + text_h + 4, r.width(), max(10.0, r.height() * 0.22))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.palette().color(QPalette.ColorRole.Midlight))
        p.drawRoundedRect(bar, 3, 3)
        if math.isfinite(self.value):
            p.setBrush(self._value_color())
            filled = QRectF(
                bar.left(), bar.top(), bar.width() * cfg.fraction(self.value), bar.height()
            )
            p.drawRoundedRect(filled, 3, 3)
        small = QFont(self.font())
        small.setPixelSize(10)
        p.setFont(small)
        p.setPen(text_color)
        scale = QRectF(bar.left(), bar.bottom() + 2, bar.width(), 14)
        p.drawText(scale, Qt.AlignmentFlag.AlignLeft, format_value(cfg.min, cfg.decimals))
        p.drawText(scale, Qt.AlignmentFlag.AlignRight, format_value(cfg.max, cfg.decimals))

    # -- mouse ----------------------------------------------------------------------------

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        self.menu_requested.emit(self.config.series_id, event.globalPos())
        event.accept()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        self.edit_requested.emit(self.config.series_id)
        event.accept()


# -- the panel ------------------------------------------------------------------------------


class IndicatorPanel(QWidget):
    """Grid of indicator tiles; accepts series dropped from the series tree."""

    config_changed = Signal()

    def __init__(
        self,
        session: Session,
        config: IndicatorPanelConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.session = session
        self._config = IndicatorPanelConfig()
        self.positions: dict[str, float] = {}
        """Last position of each X source (``auto`` = last of playhead and tracker)."""
        self.tiles: dict[str, IndicatorTile] = {}
        self.edit_dialog: EditDialog | None = None
        """Opens the settings of an indicator (set by the main window)."""
        self.graph_color: Callable[[str], str | None] | None = None
        """Colour of a series in the graphs, if shown there (set by the main window)."""
        self.color_picker: Callable[[str], str] | None = None
        """Colour for a series shown in no graph (set by the main window)."""
        self.setAcceptDrops(True)

        self.header = QLabel(self)
        self.header.setContentsMargins(8, 4, 8, 4)
        self.hint = QLabel(tr(Msg.INDICATOR_DROP_HINT), self)
        self.hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hint.setWordWrap(True)
        self.hint.setEnabled(False)  # greyed out
        self.grid_widget = QWidget(self)
        self.grid = QGridLayout(self.grid_widget)
        self.grid.setContentsMargins(4, 0, 4, 4)
        self.grid.setSpacing(2)
        self.grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(self.grid_widget)
        self.scroll_area = scroll
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.hint)
        layout.addWidget(scroll, 1)
        self._columns = 0
        session.series_data_changed.connect(self.refresh)
        session.series_names_changed.connect(self.refresh)
        session.datasets_changed.connect(self.refresh)
        self.apply_config(config or IndicatorPanelConfig())

    # -- config ---------------------------------------------------------------------------

    @property
    def config(self) -> IndicatorPanelConfig:
        return self._config

    def config_copy(self) -> IndicatorPanelConfig:
        return copy.deepcopy(self._config)

    def apply_config(self, config: IndicatorPanelConfig) -> None:
        self._config = config
        wanted = [i.series_id for i in config.indicators]
        for series_id in list(self.tiles):
            if series_id not in wanted:
                tile = self.tiles.pop(series_id)
                self.grid.removeWidget(tile)
                tile.deleteLater()
        for ind in config.indicators:
            if ind.series_id not in self.tiles:
                tile = IndicatorTile(ind, self.grid_widget)
                tile.menu_requested.connect(self._on_tile_menu)
                tile.edit_requested.connect(self.edit_indicator)
                self.tiles[ind.series_id] = tile
        self._columns = -1  # force a new arrangement (order may have changed)
        self._arrange()
        self.hint.setVisible(not config.indicators)
        self.refresh()

    def update_config(self, config: IndicatorPanelConfig) -> None:
        self.apply_config(config)
        self.config_changed.emit()

    def _commit(self) -> None:
        self.update_config(self._config)

    def _arrange(self) -> None:
        width = max(1, self.scroll_area.viewport().width())
        columns = self._config.columns or max(1, width // TILE_WIDTH)
        if columns == self._columns:
            return
        self._columns = columns
        for tile in self.tiles.values():
            self.grid.removeWidget(tile)
        for index, ind in enumerate(self._config.indicators):
            self.grid.addWidget(
                self.tiles[ind.series_id],
                index // columns,
                index % columns,
                Qt.AlignmentFlag.AlignTop,  # tiles of a row have different heights
            )
        for c in range(self.grid.columnCount()):
            self.grid.setColumnStretch(c, 1 if c < columns else 0)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._arrange()

    # -- values ---------------------------------------------------------------------------

    @property
    def position(self) -> float | None:
        """Position shown (that of the followed source), ``None`` if it never moved."""
        return self.positions.get(self._config.source)

    def set_position(self, source: IndicatorSource, x: float) -> None:
        """A source moved (pushed by the main window to every panel)."""
        self.positions[source] = x
        if source in ("playhead", "tracker"):
            self.positions["auto"] = x
        if source == self._config.source or (
            self._config.source == "auto" and source in ("playhead", "tracker")
        ):
            self._update_values()

    def refresh(self, *_args: object) -> None:
        """Names, units and values again (series reloaded or renamed)."""
        for ind in self._config.indicators:
            series = self.session.get_series(ind.series_id)
            name = ind.label or (series.label if series else ind.series_id)
            unit = series.unit if series else ""
            self.tiles[ind.series_id].set_config(ind, name, unit, self.color_of(ind))
        self._update_values()

    def color_of(self, ind: IndicatorConfig) -> str:
        """Own colour, else that of the series in the graphs, else a palette colour."""
        if ind.color:
            return ind.color
        if self.graph_color is not None and (color := self.graph_color(ind.series_id)):
            return color
        index = self._config.indicators.index(ind) if ind in self._config.indicators else 0
        return color_for_index(index)

    def _update_values(self) -> None:
        x = self.position
        for ind in self._config.indicators:
            series = self.session.get_series(ind.series_id)
            value = indicator_value(series, ind.kind, x, self._config.interpolation)
            self.tiles[ind.series_id].set_value(value)
        self._update_header()

    def _update_header(self) -> None:
        source = tr(SOURCE_NAMES[self._config.source])
        x = self.position
        if x is None:
            self.header.setText(f"{source} : {NO_VALUE}")
            return
        absolute = self.session.absolute_time()
        self.header.setText(f"{source} : x = {format_x(x, absolute, full=absolute)}")

    def value_text(self, series_id: str) -> str:
        tile = self.tiles.get(series_id)
        return tile.text if tile is not None else ""

    # -- editing --------------------------------------------------------------------------

    def add_series(self, series_ids: list[str]) -> list[str]:
        """Add an indicator per series (kind guessed from the data). Returns the added ids."""
        added: list[str] = []
        for series_id in series_ids:
            series = self.session.get_series(series_id)
            if series is None or self._config.indicator(series_id) is not None:
                continue
            self._config.indicators.append(new_indicator(series, self._new_color(series_id)))
            added.append(series_id)
        if added:
            self._commit()
        return added

    def _new_color(self, series_id: str) -> str | None:
        """``None`` (follow the graphs) if a graph shows the series, else a fixed colour."""
        if self.graph_color is not None and self.graph_color(series_id):
            return None
        if self.color_picker is not None:
            return self.color_picker(series_id)
        return next_color(self.color_of(i) for i in self._config.indicators)

    def remove_indicator(self, series_id: str) -> None:
        self._config.indicators = [i for i in self._config.indicators if i.series_id != series_id]
        self._commit()

    def clear(self) -> None:
        self._config.indicators = []
        self._commit()

    def set_kind(self, series_id: str, kind: IndicatorKind) -> None:
        ind = self._config.indicator(series_id)
        if ind is not None and ind.kind != kind:
            ind.kind = kind
            self._commit()

    def set_indicator(self, config: IndicatorConfig) -> None:
        for index, ind in enumerate(self._config.indicators):
            if ind.series_id == config.series_id:
                self._config.indicators[index] = config
                self._commit()
                return

    def move_indicator(self, series_id: str, step: int) -> None:
        items = self._config.indicators
        index = next((i for i, ind in enumerate(items) if ind.series_id == series_id), None)
        if index is None or not 0 <= index + step < len(items):
            return
        items[index], items[index + step] = items[index + step], items[index]
        self._commit()

    def set_source(self, source: IndicatorSource) -> None:
        if source != self._config.source:
            self._config.source = source
            self._commit()

    def set_interpolation(self, mode: PanelInterpolation) -> None:
        if mode != self._config.interpolation:
            self._config.interpolation = mode
            self._commit()

    def set_columns(self, columns: int) -> None:
        if columns != self._config.columns:
            self._config.columns = max(0, columns)
            self._commit()

    def edit_indicator(self, series_id: str) -> None:
        ind = self._config.indicator(series_id)
        if ind is None or self.edit_dialog is None:
            return
        result = self.edit_dialog(self, copy.deepcopy(ind), self.session.get_series(series_id))
        if result is not None:
            self.set_indicator(result)

    # -- menus ----------------------------------------------------------------------------

    def build_tile_menu(self, series_id: str) -> QMenu:
        menu = QMenu(self)
        ind = self._config.indicator(series_id)
        if ind is None:
            return menu
        menu.addAction(tr(Msg.INDICATOR_SETTINGS), partial(self.edit_indicator, series_id))
        kinds = menu.addMenu(tr(Msg.INDICATOR_KIND_MENU))
        for kind in INDICATOR_KINDS:
            action = kinds.addAction(tr(KIND_NAMES[kind]), partial(self.set_kind, series_id, kind))
            action.setCheckable(True)
            action.setChecked(kind == ind.kind)
        menu.addSeparator()
        menu.addAction(tr(Msg.INDICATOR_MOVE_BEFORE), partial(self.move_indicator, series_id, -1))
        menu.addAction(tr(Msg.INDICATOR_MOVE_AFTER), partial(self.move_indicator, series_id, 1))
        menu.addSeparator()
        menu.addAction(tr(Msg.INDICATOR_REMOVE), partial(self.remove_indicator, series_id))
        return menu

    def _on_tile_menu(self, series_id: str, global_pos: QPoint) -> None:
        self.build_tile_menu(series_id).exec(global_pos)

    def fill_follow_menu(self, menu: QMenu) -> None:
        menu.clear()
        for source in INDICATOR_SOURCES:
            action = menu.addAction(tr(SOURCE_NAMES[source]), partial(self.set_source, source))
            action.setCheckable(True)
            action.setChecked(source == self._config.source)
        menu.addSeparator()
        interp = menu.addMenu(tr(Msg.INDICATOR_INTERP_MENU))
        for mode in PANEL_INTERPOLATIONS:
            action = interp.addAction(
                tr(INTERPOLATION_NAMES[mode]), partial(self.set_interpolation, mode)
            )
            action.setCheckable(True)
            action.setChecked(mode == self._config.interpolation)

    def ask_columns(self) -> None:
        columns, ok = QInputDialog.getInt(
            self,
            tr(Msg.INDICATOR_COLUMNS_TITLE),
            tr(Msg.INDICATOR_COLUMNS_LABEL),
            self._config.columns,
            0,
            20,
        )
        if ok:
            self.set_columns(columns)

    # -- drag and drop --------------------------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasFormat(SERIES_MIME_TYPE):
            event.acceptProposedAction()

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        if event.mimeData().hasFormat(SERIES_MIME_TYPE):
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        ids = decode_series_ids(event.mimeData())
        if ids:
            self.add_series(ids)
            event.acceptProposedAction()


# -- the dock -------------------------------------------------------------------------------


class IndicatorDock(DetachableDock):
    """A panel of indicators in the graph area (or in its own window)."""

    rename_title = Msg.RENAME_INDICATORS_TITLE
    rename_label = Msg.RENAME_INDICATORS_LABEL

    def __init__(
        self,
        session: Session,
        dock_id: str,
        title: str,
        config: IndicatorPanelConfig | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(dock_id, title, parent)
        self.panel = IndicatorPanel(session, config)
        self.follow_menu = QMenu(self)
        self.follow_menu.aboutToShow.connect(lambda: self.panel.fill_follow_menu(self.follow_menu))
        self._add_menu_button(tr(Msg.BUTTON_FOLLOW), self.follow_menu)
        self._add_menu_button(tr(Msg.BUTTON_WINDOW), self.window_menu)
        panel_menu = QMenu(self)
        panel_menu.addAction(tr(Msg.INDICATOR_COLUMNS), self.panel.ask_columns)
        panel_menu.addAction(tr(Msg.ACTION_RENAME), self.ask_rename)
        panel_menu.addSeparator()
        panel_menu.addAction(tr(Msg.INDICATOR_CLEAR), self.panel.clear)
        panel_menu.addAction(tr(Msg.INDICATOR_CLOSE), self.close_plot)
        self.panel_menu = panel_menu
        self._add_menu_button(tr(Msg.BUTTON_PANEL), panel_menu)
        self._add_stash_button()
        self.body_layout.addWidget(self.panel, 1)
