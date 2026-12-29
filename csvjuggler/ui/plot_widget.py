"""pyqtgraph wrapper: a graph made of vertically stacked subplots sharing the X axis.

The widget displays what its :class:`PlotConfig` describes. ``apply_config`` updates existing
curve items (``setData``/``setPen``) instead of recreating them, and only touches view ranges
when the range settings themselves changed (so the user's zoom survives style changes).
"""

from __future__ import annotations

import copy
import logging
import math
from collections.abc import Callable
from typing import Any

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import (
    QDragEnterEvent,
    QDragLeaveEvent,
    QDragMoveEvent,
    QDropEvent,
    QFont,
    QFontInfo,
    QKeyEvent,
    QMouseEvent,
)
from PySide6.QtWidgets import QRubberBand, QWidget

from csvjuggler.data.series import Series
from csvjuggler.model.plot_config import (
    PRIMARY_Y_AXIS_ID,
    X_AXIS_ID,
    AxisConfig,
    AxisSide,
    CurveConfig,
    PlotConfig,
    SubplotConfig,
)
from csvjuggler.model.session import Session
from csvjuggler.ui import theme
from csvjuggler.ui.multi_axis import MultiAxis
from csvjuggler.ui.plot_items import DateAxis, FormattedAxis, PlotViewBox
from csvjuggler.ui.series_tree import SERIES_MIME_TYPE, decode_series_ids
from csvjuggler.utils.colors import next_color

log = logging.getLogger(__name__)

PEN_STYLES = {
    "solid": Qt.PenStyle.SolidLine,
    "dash": Qt.PenStyle.DashLine,
    "dot": Qt.PenStyle.DotLine,
}
LEGEND_ANCHORS: dict[str, tuple[tuple[int, int], tuple[int, int], tuple[int, int]]] = {
    "top-left": ((0, 0), (0, 0), (10, 10)),
    "top-right": ((1, 0), (1, 0), (-10, 10)),
    "bottom-left": ((0, 1), (0, 1), (10, -10)),
    "bottom-right": ((1, 1), (1, 1), (-10, -10)),
}
CURVE_PICK_DISTANCE_PX = 8.0
RIGHT_MARGIN_DROP_PX = 40.0
LEFT_MARGIN_DROP_PX = 25.0
"""A drop this close to the right edge of the plotting area (or beyond) creates a new axis."""


def display_data(
    series: Series, curve: CurveConfig, x_series: Series | None
) -> tuple[np.ndarray, np.ndarray]:
    """x/y actually drawn for ``curve``: gain/offset applied, X replaced in XY mode."""
    x = series.x
    if x_series is not None:
        if x_series.x is series.x or np.array_equal(x_series.x, series.x):
            x = x_series.y
        else:
            x = np.interp(series.x, x_series.x, x_series.y, left=np.nan, right=np.nan)
    y = series.y
    if curve.gain != 1.0 or curve.offset != 0.0:
        y = curve.gain * y + curve.offset
    return x, y


XY_MAX_POINTS = 500_000
"""XY mode: above that many points, draw one point out of k (pairs kept together)."""


def _set_sampling(item: pg.PlotDataItem, xy: bool, count: int) -> None:
    """Downsampling suited to the X vector of the curve.

    Time mode (X increasing): automatic « peak » downsampling and clip to view. XY mode
    (X = another series, not sorted): both would pair x and y of different samples — pyqtgraph
    cuts blocks along X and derives the step from ``x[-1] - x[0]`` — and draw a jagged mess.
    So no clipping, and plain subsampling (whole samples) only for very large curves.
    """
    if xy:
        item.setClipToView(False)
        step = max(1, math.ceil(count / XY_MAX_POINTS))
        item.setDownsampling(ds=step, auto=False, method="subsample")
    else:
        item.setDownsampling(auto=True, method="peak")
        item.setClipToView(True)


def _range_key(cfg: AxisConfig) -> tuple[Any, ...]:
    return (cfg.auto_range, cfg.min, cfg.max, cfg.log, cfg.inverted)


LEGEND_TEXT_PT = 9
"""pyqtgraph's default."""


class SubPlot:
    """One PlotItem of the graph, its axes and the curve items it holds."""

    def __init__(self, owner: PlotWidget, row: int) -> None:
        self.owner = owner
        self.view_box = PlotViewBox()
        self.left_axis = FormattedAxis("left", PRIMARY_Y_AXIS_ID)
        self.bottom_axis: FormattedAxis | DateAxis = FormattedAxis("bottom", X_AXIS_ID)
        self.plot_item: pg.PlotItem = owner.ci.addPlot(
            row=row,
            col=0,
            viewBox=self.view_box,
            axisItems={"left": self.left_axis, "bottom": self.bottom_axis},
        )
        self.legend = self.plot_item.addLegend()
        self.items: dict[str, pg.PlotDataItem] = {}
        self._data_keys: dict[str, tuple[Any, ...]] = {}
        self._range_keys: dict[str, tuple[Any, ...]] = {}
        self._text_scale = 1.0
        self._keep_axes_under_curves()
        self.multi_axis = MultiAxis(self.plot_item, self.view_box, self._connect_axis)
        self.view_box.menu_requested.connect(self._on_menu)
        self.view_box.double_clicked.connect(lambda _ev: owner.plot_settings_requested.emit())
        self._connect_axis(self.left_axis)
        self._connect_axis(self.bottom_axis)

    # -- helpers --------------------------------------------------------------------------

    @property
    def index(self) -> int:
        return self.owner.subplots.index(self)

    def config(self) -> SubplotConfig:
        return self.owner.config.subplots[self.index]

    def _keep_axes_under_curves(self) -> None:
        # Axes draw the grid; keep them (and the grid) under the curves.
        for name in ("left", "bottom", "right", "top"):
            self.plot_item.getAxis(name).setZValue(-1000)

    def _connect_axis(self, axis: FormattedAxis | DateAxis) -> None:
        axis.menu_requested.connect(
            lambda axis_id, pos: self.owner.axis_menu_requested.emit(self.index, axis_id, pos)
        )
        axis.double_clicked.connect(
            lambda axis_id: self.owner.axis_settings_requested.emit(self.index, axis_id)
        )

    def _on_menu(self, ev) -> None:
        self.owner.plot_menu_requested.emit(self.index, ev.scenePos(), ev.screenPos())

    def view_for_axis(self, axis_id: str) -> pg.ViewBox:
        if axis_id in self.multi_axis:
            return self.multi_axis.view(axis_id)
        return self.view_box

    def axis_item(self, axis_id: str) -> FormattedAxis | DateAxis:
        if axis_id == X_AXIS_ID:
            return self.bottom_axis
        if axis_id in self.multi_axis:
            return self.multi_axis.axis(axis_id)
        return self.left_axis

    def is_in_right_margin(self, scene_pos: QPointF) -> bool:
        rect = self.view_box.sceneBoundingRect()
        return scene_pos.x() >= rect.right() - RIGHT_MARGIN_DROP_PX

    def is_in_left_margin(self, scene_pos: QPointF) -> bool:
        """On the primary axis, the left secondary axes, or the first pixels of the view."""
        rect = self.view_box.sceneBoundingRect()
        return scene_pos.x() <= rect.left() + LEFT_MARGIN_DROP_PX

    # -- apply ----------------------------------------------------------------------------

    def apply(self, cfg: SubplotConfig, plot_cfg: PlotConfig, is_last: bool) -> list[str]:
        """Synchronise the subplot with ``cfg``. Returns the ids of unresolved series."""
        self._apply_x_axis(plot_cfg.x_axis, show_values=is_last)
        self._apply_y_axes(cfg)
        self.plot_item.showGrid(
            x=plot_cfg.show_grid_x, y=plot_cfg.show_grid_y, alpha=plot_cfg.grid_alpha
        )
        self._apply_legend(plot_cfg.legend_position)
        missing = self._apply_curves(cfg, plot_cfg)
        secondary = {a.axis_id for a in cfg.y_axes[1:]}
        self.multi_axis.remove_unused(secondary)
        for axis_id in [a for a in self._range_keys if a != X_AXIS_ID]:
            if axis_id not in secondary and axis_id != cfg.y_axes[0].axis_id:
                del self._range_keys[axis_id]
        for view in [self.view_box, *self.view_box.secondary_views]:
            if any(view.autoRangeEnabled()):
                view.updateAutoRange()
        self._apply_text_scale(cfg)
        return missing

    def _apply_text_scale(self, cfg: SubplotConfig) -> None:
        scale = self.owner.text_scale
        if scale == self._text_scale == 1.0:
            return  # pyqtgraph's own sizes
        self._text_scale = scale
        enlarged = scale != 1.0
        font = self.owner.scaled_font()
        for axis in [self.bottom_axis, *(self.axis_item(a.axis_id) for a in cfg.y_axes)]:
            axis.setStyle(tickFont=font if enlarged else None)
            style = {k: v for k, v in axis.labelStyle.items() if k != "font-size"}
            if enlarged:
                style["font-size"] = f"{font.pointSizeF():g}pt"
            axis.labelStyle = style
            axis.setLabel(axis.labelText)
        size = f"{LEGEND_TEXT_PT * scale:g}pt"
        self.legend.setLabelTextSize(size)
        for _sample, label in self.legend.items:
            label.setText(label.text, size=size)
        self.legend.updateSize()

    def _apply_x_axis(self, cfg: AxisConfig, show_values: bool) -> None:
        want_date = cfg.x_mode == "absolute"
        if want_date != isinstance(self.bottom_axis, DateAxis):
            axis_cls = DateAxis if want_date else FormattedAxis
            self.bottom_axis = axis_cls("bottom", X_AXIS_ID)
            self.plot_item.setAxisItems({"bottom": self.bottom_axis})
            self.bottom_axis.setZValue(-1000)
            self._connect_axis(self.bottom_axis)
            self.multi_axis.relayout()  # setAxisItems re-adds it at its unshifted cell
        axis = self.bottom_axis
        axis.setStyle(showValues=show_values)
        axis.set_format(cfg)
        axis.setLogMode(cfg.log and not want_date)
        title = cfg.title if show_values else ""
        axis.setLabel(title)
        axis.showLabel(bool(title))
        self._apply_axis_color(axis, cfg.color)
        key = _range_key(cfg)
        if self._range_keys.get(X_AXIS_ID) != key:
            self._range_keys[X_AXIS_ID] = key
            self.view_box.invertX(cfg.inverted)
            if self.index == 0:
                self._apply_range(self.view_box, pg.ViewBox.XAxis, cfg)

    def _apply_y_axes(self, cfg: SubplotConfig) -> None:
        self._apply_y_axis(self.left_axis, self.view_box, cfg.y_axes[0], None)
        secondary = cfg.y_axes[1:]
        self.multi_axis.ensure([(a.axis_id, a.side) for a in secondary])
        for axis_cfg in secondary:
            first = next((c for c in cfg.curves if c.axis_id == axis_cfg.axis_id), None)
            self._apply_y_axis(
                self.multi_axis.axis(axis_cfg.axis_id),
                self.multi_axis.view(axis_cfg.axis_id),
                axis_cfg,
                first.color if first else None,
            )

    def _apply_y_axis(
        self,
        axis: FormattedAxis,
        view_box: pg.ViewBox,
        cfg: AxisConfig,
        default_color: str | None,
    ) -> None:
        axis.set_format(cfg)
        axis.setLogMode(cfg.log)
        axis.setLabel(cfg.title)
        axis.showLabel(bool(cfg.title))
        self._apply_axis_color(axis, cfg.color or default_color)
        key = _range_key(cfg)
        if self._range_keys.get(cfg.axis_id) != key:
            self._range_keys[cfg.axis_id] = key
            view_box.invertY(cfg.inverted)
            self._apply_range(view_box, pg.ViewBox.YAxis, cfg)

    @staticmethod
    def _apply_axis_color(axis: pg.AxisItem, color: str | None) -> None:
        if color:
            axis.setPen(color)
            axis.setTextPen(color)
        else:
            axis.setPen()
            axis.setTextPen()

    @staticmethod
    def _apply_range(view_box: pg.ViewBox, which: int, cfg: AxisConfig) -> None:
        if cfg.auto_range:
            view_box.enableAutoRange(axis=which, enable=True)
            return
        lo, hi = cfg.min, cfg.max
        if cfg.log:
            lo, hi = (float(np.log10(v)) if v > 0 else -1.0 for v in (lo, hi))
        view_box.disableAutoRange(axis=which)
        if which == pg.ViewBox.XAxis:
            view_box.setXRange(lo, hi, padding=0)
        else:
            view_box.setYRange(lo, hi, padding=0)

    def _apply_legend(self, position: str) -> None:
        if position == "hidden":
            self.legend.setVisible(False)
            return
        self.legend.setVisible(True)
        self.legend.setLabelTextColor(theme.plot_colors().foreground)
        item_pos, parent_pos, offset = LEGEND_ANCHORS.get(position, LEGEND_ANCHORS["top-left"])
        self.legend.anchor(item_pos, parent_pos, offset)

    def _apply_curves(self, cfg: SubplotConfig, plot_cfg: PlotConfig) -> list[str]:
        session = self.owner.session
        wanted = {c.series_id for c in cfg.curves}
        for series_id in list(self.items):
            if series_id not in wanted:
                self.remove_item(series_id)

        x_cfg = plot_cfg.x_axis
        x_series = (
            session.get_series(x_cfg.x_series_id)
            if x_cfg.x_mode == "series" and x_cfg.x_series_id
            else None
        )
        missing: list[str] = []
        for curve in cfg.curves:
            series = session.get_series(curve.series_id)
            if series is None:
                missing.append(curve.series_id)
                if curve.series_id in self.items:
                    self.remove_item(curve.series_id)
                continue
            axis_cfg = cfg.axis(curve.axis_id) or cfg.y_axes[0]
            item = self.items.get(curve.series_id) or self._create_item(curve, axis_cfg.axis_id)
            self._move_to_view(item, self.view_for_axis(axis_cfg.axis_id))
            data_key = (
                id(series.x),
                id(series.y),
                curve.gain,
                curve.offset,
                curve.mode,
                id(x_series.y) if x_series is not None else None,
            )
            if self._data_keys.get(curve.series_id) != data_key:
                self._data_keys[curve.series_id] = data_key
                x, y = display_data(series, curve, x_series)
                _set_sampling(item, xy=x_series is not None, count=len(x))
                item.setData(x, y, stepMode="left" if curve.mode == "step" else None)
            item.setLogMode(x_cfg.log and x_cfg.x_mode != "absolute", axis_cfg.log)
            self._style_item(item, curve, curve.alias or series.label)
        return missing

    def _create_item(self, curve: CurveConfig, axis_id: str) -> pg.PlotDataItem:
        item = pg.PlotDataItem(name=curve.series_id, pen=pg.mkPen(curve.color))
        self.view_for_axis(axis_id).addItem(item)
        self.legend.addItem(item, curve.series_id)
        # Set after the item is in a ViewBox: with clipToView enabled before, pyqtgraph 0.14
        # queries the QGraphicsView instead of the ViewBox and fails.
        item.setDownsampling(auto=True, method="peak")
        item.setClipToView(True)
        item.visibleChanged.connect(lambda sid=curve.series_id: self._on_visibility(sid))
        self.items[curve.series_id] = item
        return item

    @staticmethod
    def _move_to_view(item: pg.PlotDataItem, view_box: pg.ViewBox) -> None:
        current = item.getViewBox()
        if current is not view_box:
            # Same pyqtgraph 0.14 pitfall as in _create_item: while it moves, the item briefly
            # has no ViewBox parent, which clipToView does not survive.
            clip = bool(item.opts["clipToView"])
            item.setClipToView(False)
            if current is not None:
                current.removeItem(item)
            view_box.addItem(item)
            item.setClipToView(clip)

    def _style_item(self, item: pg.PlotDataItem, curve: CurveConfig, name: str) -> None:
        marker = None if curve.marker == "none" else curve.marker
        if curve.mode == "points":
            item.setPen(None)
            marker = marker or "o"
        else:
            item.setPen(pg.mkPen(curve.color, width=curve.width, style=PEN_STYLES[curve.style]))
        item.setSymbol(marker)
        if marker is not None:
            item.setSymbolSize(curve.marker_size)
            item.setSymbolBrush(curve.color)
            item.setSymbolPen(curve.color)
        if item.isVisible() != curve.visible:
            item.setVisible(curve.visible)
        if item.name() != name:
            item.opts["name"] = name
            self.legend.removeItem(item)
            self.legend.addItem(item, name)

    def _on_visibility(self, series_id: str) -> None:
        """Legend clicks toggle item visibility; mirror it into the config."""
        item = self.items.get(series_id)
        if item is not None:
            self.owner.set_curve_visible(series_id, item.isVisible())

    def remove_item(self, series_id: str) -> None:
        item = self.items.pop(series_id)
        self._data_keys.pop(series_id, None)
        self.legend.removeItem(item)
        view_box = item.getViewBox()
        if view_box is not None:
            view_box.removeItem(item)

    def clear(self) -> None:
        for series_id in list(self.items):
            self.remove_item(series_id)
        self.multi_axis.remove_unused(set())
        self._range_keys.clear()

    # -- picking --------------------------------------------------------------------------

    def contains_scene_point(self, scene_pos: QPointF) -> bool:
        return self.plot_item.sceneBoundingRect().contains(scene_pos)

    def curve_near(self, scene_pos: QPointF, max_px: float = CURVE_PICK_DISTANCE_PX) -> str | None:
        """Id of the visible curve closest (vertically) to ``scene_pos``, if close enough."""
        best: tuple[float, str] | None = None
        for series_id, item in self.items.items():
            if not item.isVisible():
                continue
            x, y = item.getData()
            if x is None or len(x) == 0:
                continue
            view_box = item.getViewBox()
            point = view_box.mapSceneToView(scene_pos)
            order = np.argsort(x) if np.any(np.diff(x) < 0) else slice(None)
            y_at = np.interp(point.x(), x[order], y[order], left=np.nan, right=np.nan)
            if not np.isfinite(y_at):
                continue
            scene_y = view_box.mapViewToScene(QPointF(point.x(), float(y_at))).y()
            dist = abs(scene_y - scene_pos.y())
            if dist <= max_px and (best is None or dist < best[0]):
                best = (dist, series_id)
        return best[1] if best else None


class PlotWidget(pg.GraphicsLayoutWidget):
    """A graph fed by series ids. Accepts series dropped from the series tree."""

    config_changed = Signal()
    missing_series_changed = Signal(list)
    """Emitted after ``apply_config`` with the ids that could not be resolved."""
    x_range_changed = Signal(float, float)
    """The X range of the graph changed (not emitted for :meth:`set_x_range`)."""
    activated = Signal()
    """The user interacted with this graph (it becomes the current one)."""
    plot_menu_requested = Signal(int, QPointF, QPointF)
    """Right click in a subplot: ``(subplot, scene pos, screen pos)``."""
    axis_menu_requested = Signal(int, str, QPointF)
    """Right click on an axis: ``(subplot, axis id, screen pos)``."""
    plot_settings_requested = Signal()
    axis_settings_requested = Signal(int, str)
    text_scale_changed = Signal()
    placed = Signal(int, QPointF, QPointF)
    """While :attr:`placing`: ``(subplot, scene pos of the press, of the release)``."""
    placing_cancelled = Signal()

    def __init__(
        self, session: Session, config: PlotConfig | None = None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.session = session
        self._config = PlotConfig()
        self.subplots: list[SubPlot] = []
        self._applying = False
        self._syncing_x = False
        self._placing = False
        self._place_span = False
        self._place_press: tuple[int, QPointF] | None = None
        self._place_done = False
        self._place_band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
        self.text_scale = 1.0
        """Size of the texts (axes, legend, title): enlarged during a presentation."""
        self.annotation_layer: Any = None
        self.color_picker: Callable[[str], str] | None = None
        """Colour of a series added to this graph (set by the main window: the same colour
        as elsewhere in the application). ``None``: next colour unused in this graph."""
        """Set by the annotation manager (``ui.annotation_items.AnnotationLayer``)."""
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.apply_config(config or PlotConfig())

    # -- config ---------------------------------------------------------------------------

    @property
    def config(self) -> PlotConfig:
        return self._config

    def apply_config(self, config: PlotConfig) -> None:
        """Make the display match ``config``."""
        self._config = config
        self._applying = True
        try:
            self.setBackground(theme.effective_background(config.background))
            self._sync_subplot_count(len(config.subplots))
            missing: list[str] = []
            last = len(self.subplots) - 1
            for i, (sub, sub_cfg) in enumerate(zip(self.subplots, config.subplots, strict=True)):
                title = config.title if (i == 0 and config.show_title and config.title) else None
                sub.plot_item.setTitle(title, size=f"{config.title_size * self.text_scale:g}pt")
                missing += sub.apply(sub_cfg, config, is_last=i == last)
                self.ci.layout.setRowStretchFactor(i, max(1, round(sub_cfg.ratio * 100)))
        finally:
            self._applying = False
        if missing:
            log.warning("Missing series in plot: %s", ", ".join(missing))
        self.missing_series_changed.emit(missing)

    def update_config(self, config: PlotConfig) -> None:
        """Replace the whole configuration (dialogs) and notify."""
        self._config = config
        self._commit()

    def _sync_subplot_count(self, count: int) -> None:
        while len(self.subplots) > count:
            sub = self.subplots.pop()
            sub.clear()
            self.ci.removeItem(sub.plot_item)
        while len(self.subplots) < count:
            sub = SubPlot(self, len(self.subplots))
            if self.subplots:
                sub.plot_item.setXLink(self.subplots[0].plot_item)
            else:
                sub.view_box.sigXRangeChanged.connect(self._on_x_range_changed)
            self.subplots.append(sub)

    def _commit(self) -> None:
        """Apply the (mutated) current config and notify listeners."""
        for sub_cfg in self._config.subplots:
            sub_cfg.prune_axes()  # an axis without curves is removed
        self.apply_config(self._config)
        self.config_changed.emit()

    def refresh_data(self) -> None:
        """Series objects were replaced (reload): data keys change, items get ``setData``."""
        self.apply_config(self._config)

    def config_copy(self) -> PlotConfig:
        return copy.deepcopy(self._config)

    # -- subplots -------------------------------------------------------------------------

    def split(self) -> None:
        """Add a subplot at the bottom."""
        self._config.subplots.append(SubplotConfig())
        self._commit()

    def remove_subplot(self, index: int) -> None:
        if len(self._config.subplots) <= 1 or not 0 <= index < len(self._config.subplots):
            return
        del self._config.subplots[index]
        # Subplots below the removed one shift up: their items are rebuilt.
        for sub in self.subplots[index:]:
            sub.clear()
        self._commit()

    def subplot_at(self, scene_pos: QPointF) -> int:
        for i, sub in enumerate(self.subplots):
            if sub.contains_scene_point(scene_pos):
                return i
        return 0

    # -- axes -----------------------------------------------------------------------------

    def axis_config(self, subplot: int, axis_id: str) -> AxisConfig | None:
        if axis_id == X_AXIS_ID:
            return self._config.x_axis
        return self._config.subplots[subplot].axis(axis_id)

    def set_axis_config(self, subplot: int, axis: AxisConfig) -> None:
        if axis.axis_id == X_AXIS_ID:
            self._config.x_axis = axis
        else:
            axes = self._config.subplots[subplot].y_axes
            for i, existing in enumerate(axes):
                if existing.axis_id == axis.axis_id:
                    axes[i] = axis
        self._commit()

    def data_range(self, subplot: int, axis_id: str) -> tuple[float, float] | None:
        """Bounds of the data shown on an axis (in data units, even for log axes)."""
        cfg = self.axis_config(subplot, axis_id)
        is_x = axis_id == X_AXIS_ID
        subs = self.subplots if is_x else [self.subplots[subplot]]
        bounds: list[tuple[float, float]] = []
        for sub in subs:
            view_box = sub.view_for_axis(axis_id)
            rng = view_box.childrenBounds()[0 if is_x else 1]
            if rng is not None:
                bounds.append((float(rng[0]), float(rng[1])))
        if not bounds:
            return None
        lo, hi = min(b[0] for b in bounds), max(b[1] for b in bounds)
        if cfg is not None and cfg.log:
            lo, hi = 10.0**lo, 10.0**hi
        return lo, hi

    def auto_range_once(self, subplot: int, axis_id: str) -> None:
        """Fit the axis to the data once, then keep that range as a manual range."""
        cfg = self.axis_config(subplot, axis_id)
        if cfg is None:
            return
        is_x = axis_id == X_AXIS_ID
        sub = self.subplots[0 if is_x else subplot]
        view_box = sub.view_for_axis(axis_id)
        which = pg.ViewBox.XAxis if is_x else pg.ViewBox.YAxis
        view_box.enableAutoRange(axis=which, enable=True)
        view_box.updateAutoRange()
        lo, hi = view_box.viewRange()[0 if is_x else 1]
        if cfg.log:
            lo, hi = 10.0**lo, 10.0**hi
        cfg.auto_range, cfg.min, cfg.max = False, float(lo), float(hi)
        self._commit()

    def set_sync_group(self, group: str) -> None:
        if group != self._config.sync_group:
            self._config.sync_group = group
            self._commit()

    # -- curves ---------------------------------------------------------------------------

    def add_series(
        self,
        series_ids: list[str],
        subplot: int = 0,
        new_axis: bool = False,
        side: AxisSide = "right",
    ) -> list[str]:
        """Add curves to ``subplot`` (already present ids are skipped). Returns added ids.

        With ``new_axis`` the curves go to a new secondary Y axis.
        """
        sub_cfg = self._config.subplots[min(subplot, len(self._config.subplots) - 1)]
        ids = [
            sid
            for sid in series_ids
            if not sub_cfg.curve(sid) and self.session.get_series(sid) is not None
        ]
        if not ids:
            return []
        axis_id = self._new_axis(sub_cfg, ids[0], side) if new_axis else sub_cfg.y_axes[0].axis_id
        for series_id in ids:
            if self.color_picker is not None:
                color = self.color_picker(series_id)
            else:
                color = next_color(c.color for c in self._config.all_curves())
            sub_cfg.curves.append(CurveConfig(series_id=series_id, color=color, axis_id=axis_id))
        self._commit()
        return ids

    def _new_axis(self, sub_cfg: SubplotConfig, series_id: str, side: AxisSide = "right") -> str:
        series = self.session.get_series(series_id)
        axis = AxisConfig(
            axis_id=sub_cfg.new_axis_id(), side=side, unit=series.unit if series else ""
        )
        sub_cfg.y_axes.append(axis)
        return axis.axis_id

    def move_curve_to_axis(
        self, subplot: int, series_id: str, axis_id: str | None, side: AxisSide = "right"
    ) -> str:
        """Attach a curve to ``axis_id`` (``None`` → a new secondary axis on ``side``).

        Returns the axis id."""
        sub_cfg = self._config.subplots[subplot]
        curve = sub_cfg.curve(series_id)
        if curve is None:
            raise KeyError(series_id)
        if axis_id is None:
            axis_id = self._new_axis(sub_cfg, series_id, side)
        elif sub_cfg.axis(axis_id) is None:
            raise KeyError(axis_id)
        curve.axis_id = axis_id
        self._commit()
        return axis_id

    def curve_config(self, subplot: int, series_id: str) -> CurveConfig | None:
        return self._config.subplots[subplot].curve(series_id)

    def set_curve_config(self, subplot: int, curve: CurveConfig) -> None:
        curves = self._config.subplots[subplot].curves
        for i, existing in enumerate(curves):
            if existing.series_id == curve.series_id:
                curves[i] = curve
        self._commit()

    def remove_curve(self, series_id: str, subplot: int) -> None:
        curves = self._config.subplots[subplot].curves
        curves[:] = [c for c in curves if c.series_id != series_id]
        self._commit()

    def set_curve_visible(self, series_id: str, visible: bool) -> None:
        if self._applying:
            return
        changed = False
        for curve in self._config.all_curves():
            if curve.series_id == series_id and curve.visible != visible:
                curve.visible = visible
                changed = True
        if changed:
            self._commit()

    def clear_curves(self) -> None:
        if not self._config.all_curves():
            return
        for sub_cfg in self._config.subplots:
            sub_cfg.curves.clear()
        self._commit()

    def curve_item(self, series_id: str, subplot: int = 0) -> pg.PlotDataItem | None:
        return self.subplots[subplot].items.get(series_id)

    def series_label(self, curve: CurveConfig) -> str:
        series = self.session.get_series(curve.series_id)
        return curve.alias or (series.label if series else curve.series_id)

    # -- text size ------------------------------------------------------------------------

    def set_text_scale(self, scale: float) -> None:
        if scale != self.text_scale:
            self.text_scale = scale
            self.apply_config(self._config)
            self.text_scale_changed.emit()

    def scaled_font(self) -> QFont:
        font = QFont()
        font.setPointSizeF(QFontInfo(font).pointSizeF() * self.text_scale)
        return font

    # -- X range --------------------------------------------------------------------------

    def set_antialias(self, enabled: bool) -> None:
        """Smooth (antialiased) curves or not, for the existing curve items.

        New items take pyqtgraph's ``antialias`` option, set by the main window."""
        for sub in self.subplots:
            for item in sub.items.values():
                item.opts["antialias"] = enabled
                for child in (item.curve, item.scatter):
                    child.opts["antialias"] = enabled
                    child.update()

    def x_range(self) -> tuple[float, float]:
        lo, hi = self.subplots[0].view_box.viewRange()[0]
        return float(lo), float(hi)

    def set_x_range(self, lo: float, hi: float) -> None:
        """Set the X range without emitting :attr:`x_range_changed` (used by sync)."""
        self._syncing_x = True
        try:
            self.subplots[0].view_box.setXRange(lo, hi, padding=0)
        finally:
            self._syncing_x = False

    def auto_range(self) -> None:
        for sub in self.subplots:
            sub.plot_item.enableAutoRange()

    def restore_ranges(self) -> None:
        """Fixed axes go back to their configured range, automatic ones fit the data."""
        for sub in self.subplots:
            sub._range_keys.clear()
        self.apply_config(self._config)

    def _on_x_range_changed(self, _vb, rng) -> None:
        if not self._syncing_x:
            self.x_range_changed.emit(float(rng[0]), float(rng[1]))

    # -- events ---------------------------------------------------------------------------

    @property
    def placing(self) -> bool:
        return self._placing

    def set_placing(self, placing: bool, span: bool = False) -> None:
        """The next click says where to put something (``span``: from where to where)."""
        self._placing = placing
        self._place_span = span
        self._place_press = None
        self._place_band.hide()
        if placing:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.viewport().unsetCursor()

    def _show_place_band(self, pos: QPointF) -> None:
        assert self._place_press is not None
        index, press = self._place_press
        view = self.mapFromScene(self.subplots[index].view_box.sceneBoundingRect()).boundingRect()
        x0, x1 = sorted((self.mapFromScene(press).x(), round(pos.x())))
        self._place_band.setGeometry(
            QRect(x0, view.top(), max(1, x1 - x0), view.height()).intersected(view)
        )
        self._place_band.show()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        self.activated.emit()
        self._place_done = False
        if self._placing:
            event.accept()
            scene_pos = self.mapToScene(event.position().toPoint())
            if event.button() == Qt.MouseButton.RightButton:
                self._place_done = True  # its release must not open the context menu
                self.placing_cancelled.emit()
            elif event.button() == Qt.MouseButton.LeftButton:
                for index, sub in enumerate(self.subplots):
                    if sub.view_box.sceneBoundingRect().contains(scene_pos):
                        self._place_press = (index, scene_pos)
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._place_press is not None:
            event.accept()
            if self._place_span:
                self._show_place_band(event.position())
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._place_press is not None and event.button() == Qt.MouseButton.LeftButton:
            event.accept()
            index, press = self._place_press
            self._place_press = None
            self._place_done = True
            self._place_band.hide()
            self.placed.emit(index, press, self.mapToScene(event.position().toPoint()))
            return
        if self._placing or self._place_done:
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if self._placing or self._place_done:  # second click of a hasty placement
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if (
            event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace)
            and self.annotation_layer is not None
            and self.annotation_layer.delete_selected()
        ):
            event.accept()
            return
        super().keyPressEvent(event)

    @staticmethod
    def _accept_series_drag(event: QDragMoveEvent) -> None:
        # QDragEnterEvent derives from QDragMoveEvent.
        if event.mimeData().hasFormat(SERIES_MIME_TYPE):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            event.ignore()

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        self._accept_series_drag(event)

    def dragMoveEvent(self, event: QDragMoveEvent) -> None:
        self._accept_series_drag(event)

    def dragLeaveEvent(self, event: QDragLeaveEvent) -> None:
        # Enter/move are handled here without QGraphicsView, so the leave must be too
        # (otherwise Qt warns "drag leave received before drag enter").
        event.accept()

    def dropEvent(self, event: QDropEvent) -> None:
        ids = decode_series_ids(event.mimeData())
        if not ids:
            event.ignore()
            return
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        scene_pos = self.mapToScene(event.position().toPoint())
        self.activated.emit()
        subplot = self.subplot_at(scene_pos)
        target = self.subplots[subplot]
        if target.is_in_right_margin(scene_pos):
            self.add_series(ids, subplot, new_axis=True, side="right")
        elif target.is_in_left_margin(scene_pos):
            self.add_series(ids, subplot, new_axis=True, side="left")
        else:
            self.add_series(ids, subplot)
