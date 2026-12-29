"""Zoom graph: a graph showing a part of another graph.

X zoom: the source graph shows the zoomed X range as a band (one ``LinearRegionItem`` per
subplot). X/Y zoom: a rectangle (:class:`ZoomRect`) per subplot gives the X range and the
range of the subplot's main Y axis. Moving or resizing the band/rectangle moves the zoom
graph's view; panning or zooming in the zoom graph moves the band/rectangle.

Both graphs show the same curves: a change of curves, subplots or axes in one of them is
copied to the other (:func:`with_content_of`); title, style and ranges stay their own.
"""

from __future__ import annotations

import contextlib
from typing import Any

import pyqtgraph as pg
from PySide6.QtCore import QObject, QRectF

from csvjuggler.i18n import Msg, tr
from csvjuggler.model.plot_config import PlotConfig, with_content_of
from csvjuggler.ui.plot_widget import PlotWidget

ZOOM_BAND_COLOR = (140, 80, 220)  # violet: the playhead is orange
ZOOM_BAND_Z = 50  # above the curves, below the cursors (60+)

Range = tuple[float, float]


class ZoomRect(pg.ROI):
    """Filled rectangle, moved by dragging, resized by its corner and edge handles."""

    def __init__(self, x: Range, y: Range) -> None:
        super().__init__(
            (x[0], y[0]),
            (x[1] - x[0], y[1] - y[0]),
            pen=pg.mkPen(*ZOOM_BAND_COLOR, 200, width=1.5),
            hoverPen=pg.mkPen(*ZOOM_BAND_COLOR, 255, width=2.5),
            handlePen=pg.mkPen(*ZOOM_BAND_COLOR, 255),
            movable=True,
        )
        self._brush = pg.mkBrush(*ZOOM_BAND_COLOR, 40)
        for pos, center in (
            ((0, 0), (1, 1)),
            ((1, 1), (0, 0)),
            ((1, 0), (0, 1)),
            ((0, 1), (1, 0)),
            ((0.5, 0), (0.5, 1)),
            ((0.5, 1), (0.5, 0)),
            ((0, 0.5), (1, 0.5)),
            ((1, 0.5), (0, 0.5)),
        ):
            self.addScaleHandle(pos, center)

    def dismantle(self) -> None:
        """Release the handles of a removed rectangle.

        Left to the garbage collector, a handle is destroyed after its rectangle has begun
        to be, and tells it so (``itemChange``): crash.
        """
        for info in self.handles:
            handle = info["item"]
            with contextlib.suppress(RuntimeError):
                handle.disconnectROI(self)
                handle.setParentItem(None)
                if handle.scene() is not None:
                    handle.scene().removeItem(handle)
        self.handles.clear()

    def paint(self, p: Any, opt: Any, widget: Any) -> None:
        w, h = self.state["size"]
        p.fillRect(QRectF(0, 0, w, h).normalized(), self._brush)
        super().paint(p, opt, widget)

    def ranges(self) -> tuple[Range, Range]:
        (x, y), (w, h) = self.pos(), self.size()
        return (min(x, x + w), max(x, x + w)), (min(y, y + h), max(y, y + h))

    def set_ranges(self, x: Range, y: Range) -> None:
        self.setPos((x[0], y[0]), update=False, finish=False)
        self.setSize((x[1] - x[0], y[1] - y[0]), finish=False)


class ZoomLink(QObject):
    """Keeps the band/rectangles of ``source`` and the view of ``zoom`` in step, and their
    curves."""

    def __init__(
        self, source: PlotWidget, zoom: PlotWidget, xy: bool = False, parent: QObject | None = None
    ) -> None:
        super().__init__(parent)
        self.source = source
        self.zoom = zoom
        self.xy = xy
        """Rectangles (X and main Y axis of each subplot) instead of X bands."""
        self.regions: list[tuple[pg.ViewBox, pg.LinearRegionItem | ZoomRect]] = []
        """One band/rectangle per subplot of the source: ``(source view, item)``."""
        self._zoom_views: list[pg.ViewBox] = []
        self._updating = False
        self._mirroring = False
        source.config_changed.connect(self._on_source_config)
        zoom.config_changed.connect(self._on_zoom_config)
        self._mirror(source, zoom)  # same curves from the start (layout edited by hand…)
        self._refresh_structure()

    # -- bands / rectangles ---------------------------------------------------------------

    def _new_item(self) -> pg.LinearRegionItem | ZoomRect:
        item: pg.LinearRegionItem | ZoomRect
        if self.xy:
            item = ZoomRect((0.0, 1.0), (0.0, 1.0))
            item.setToolTip(tr(Msg.TIP_ZOOM_RECT))
        else:
            item = pg.LinearRegionItem(
                orientation="vertical",
                brush=pg.mkBrush(*ZOOM_BAND_COLOR, 40),
                hoverBrush=pg.mkBrush(*ZOOM_BAND_COLOR, 70),
                pen=pg.mkPen(*ZOOM_BAND_COLOR, 200, width=1.5),
                hoverPen=pg.mkPen(*ZOOM_BAND_COLOR, 255, width=2.5),
            )
            item.setToolTip(tr(Msg.TIP_ZOOM_BAND))
        item.setZValue(ZOOM_BAND_Z)
        item.sigRegionChanged.connect(self._on_item_changed)
        return item

    def _build_regions(self) -> None:
        self._remove_regions()
        for sub in self.source.subplots:
            item = self._new_item()
            sub.view_box.addItem(item, ignoreBounds=True)
            self.regions.append((sub.view_box, item))

    def _remove_regions(self) -> None:
        for view, item in self.regions:
            with contextlib.suppress(RuntimeError, TypeError):
                item.sigRegionChanged.disconnect(self._on_item_changed)
            with contextlib.suppress(RuntimeError):
                view.removeItem(item)
            if isinstance(item, ZoomRect):
                item.dismantle()
        self.regions.clear()

    def _connect_zoom_views(self) -> None:
        self._disconnect_zoom_views()
        self._zoom_views = [sub.view_box for sub in self.zoom.subplots]
        for view in self._zoom_views:
            view.sigRangeChanged.connect(self._on_zoom_range)

    def _disconnect_zoom_views(self) -> None:
        for view in self._zoom_views:
            with contextlib.suppress(RuntimeError, TypeError):
                view.sigRangeChanged.disconnect(self._on_zoom_range)
        self._zoom_views = []

    def _refresh_structure(self) -> None:
        """Subplots may have been added or removed: one item per current subplot."""
        changed = False
        if [sub.view_box for sub in self.source.subplots] != [v for v, _ in self.regions]:
            self._build_regions()
            changed = True
        if [sub.view_box for sub in self.zoom.subplots] != self._zoom_views:
            self._connect_zoom_views()
            changed = True
        if changed:
            self._sync_from_zoom()

    # -- same curves ----------------------------------------------------------------------

    @staticmethod
    def _content(config: PlotConfig) -> PlotConfig:
        return with_content_of(config, PlotConfig())

    def _mirror(self, src: PlotWidget, dst: PlotWidget) -> None:
        if self._mirroring:
            return
        if self._content(src.config).to_dict() == self._content(dst.config).to_dict():
            return
        self._mirroring = True
        try:
            dst.update_config(with_content_of(src.config, dst.config))
        finally:
            self._mirroring = False

    def _on_zoom_config(self) -> None:
        self._mirror(self.zoom, self.source)
        self._refresh_structure()

    def _on_source_config(self) -> None:
        self._mirror(self.source, self.zoom)
        self._refresh_structure()

    # -- synchronisation ------------------------------------------------------------------

    def _zoom_y(self, index: int) -> Range | None:
        if not self.xy or index >= len(self.zoom.subplots):
            return None
        lo, hi = self.zoom.subplots[index].view_box.viewRange()[1]
        return float(lo), float(hi)

    def _set_item(self, index: int, x: Range, y: Range | None) -> None:
        item = self.regions[index][1]
        if isinstance(item, ZoomRect):
            item.set_ranges(x, y if y is not None else item.ranges()[1])
        else:
            item.setRegion(x)

    def _sync_from_zoom(self) -> None:
        self._updating = True
        try:
            x = self.zoom.x_range()
            for i in range(len(self.regions)):
                self._set_item(i, x, self._zoom_y(i))
        finally:
            self._updating = False

    def _on_item_changed(self, item: pg.LinearRegionItem | ZoomRect) -> None:
        if self._updating:
            return
        index = next((i for i, (_v, it) in enumerate(self.regions) if it is item), None)
        if index is None:
            return
        if isinstance(item, ZoomRect):
            x, y = item.ranges()
        else:
            lo, hi = item.getRegion()
            x, y = (float(lo), float(hi)), None
        if not x[1] > x[0] or (y is not None and not y[1] > y[0]):
            return
        self._updating = True
        try:
            for i in range(len(self.regions)):
                if i != index:
                    self._set_item(i, x, self._zoom_y(i))
            # Through the view boxes: the zoom graph's own sync group (if any) follows.
            self.zoom.subplots[0].view_box.setXRange(*x, padding=0)
            if y is not None and index < len(self.zoom.subplots):
                self.zoom.subplots[index].view_box.setYRange(*y, padding=0)
        finally:
            self._updating = False

    def _on_zoom_range(self, *_args: object) -> None:
        if not self._updating:
            self._sync_from_zoom()

    def band(self) -> Range:
        """X range shown by the band/rectangle (that of the first subplot)."""
        item = self.regions[0][1]
        if isinstance(item, ZoomRect):
            return item.ranges()[0]
        lo, hi = item.getRegion()
        return float(lo), float(hi)

    def y_band(self, index: int = 0) -> Range | None:
        """Y range of the rectangle of subplot ``index`` (X/Y zoom only)."""
        item = self.regions[index][1]
        return item.ranges()[1] if isinstance(item, ZoomRect) else None

    def remove(self) -> None:
        """Forget the link: the bands/rectangles disappear from the source graph."""
        self._remove_regions()
        self._disconnect_zoom_views()
        with contextlib.suppress(RuntimeError, TypeError):
            self.source.config_changed.disconnect(self._on_source_config)
        with contextlib.suppress(RuntimeError, TypeError):
            self.zoom.config_changed.disconnect(self._on_zoom_config)
