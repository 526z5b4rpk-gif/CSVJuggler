"""Complete layout (``*.cjl.json``): datasets and their import settings, docks and their
arrangement, graphs, axes, curves (by series id), indicator panels, annotations, derived
series, X sync.

The JSON carries a ``version``; :func:`migrate` upgrades older files.

A *template* (``*.cjt.json``) is a layout without data: same content, but the datasets keep
only their alias and import settings (no file path) and there are no annotations (they belong
to a recording). Applying it to other CSV files rebuilds the same view on new data.
"""

from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from csvjuggler.data.dataset import is_default_alias
from csvjuggler.data.importer import ImportSettings
from csvjuggler.model.annotation import Annotation, write_atomic
from csvjuggler.model.indicator import IndicatorPanelConfig
from csvjuggler.model.plot_config import PlotConfig
from csvjuggler.model.view import View

log = logging.getLogger(__name__)

LAYOUT_VERSION = 1
LAYOUT_SUFFIX = ".cjl.json"
TEMPLATE_SUFFIX = ".cjt.json"


class LayoutError(Exception):
    """The file is not a readable layout."""


@dataclass
class DatasetRef:
    alias: str
    path: str
    import_settings: ImportSettings = field(default_factory=ImportSettings)
    named_after_file: bool = True
    """See ``Dataset.named_after_file``."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "alias": self.alias,
            "path": self.path,
            "import_settings": self.import_settings.to_dict(),
            "named_after_file": self.named_after_file,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DatasetRef:
        alias, path = str(data["alias"]), str(data.get("path", ""))
        # Older files do not say: compare the alias with the file name (none in a template).
        guess = not path or is_default_alias(alias, path)
        return cls(
            alias=alias,
            path=path,
            import_settings=ImportSettings.from_dict(data.get("import_settings") or {}),
            named_after_file=bool(data.get("named_after_file", guess)),
        )

    def candidate_paths(self, layout_dir: Path | None) -> list[Path]:
        """Where to look for the file: the stored path, then next to the layout."""
        paths = [Path(self.path)] if self.path else []
        if layout_dir is not None and self.path:
            paths.append(layout_dir / Path(self.path).name)
        return paths


@dataclass
class DockConfig:
    dock_id: str
    title: str
    plot: PlotConfig = field(default_factory=PlotConfig)
    detached: bool = False
    """Shown in its own window (outside the main window)."""
    window_geometry: str = ""
    """``QWidget.saveGeometry()`` of that window, base64 (screen, size, maximised…)."""
    stored: bool = False
    """Put aside in the shelf (see ``ui/shelf.py``)."""
    zoom_range: list[float] | None = None
    """Zoom graph (``plot.zoom_of``): its X range, i.e. the band shown on the source graph."""
    zoom_y_ranges: list[list[float]] | None = None
    """X/Y zoom graph: Y range of the main axis of each subplot (the rectangles' heights)."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "dock_id": self.dock_id,
            "title": self.title,
            "plot": self.plot.to_dict(),
            "detached": self.detached,
            "window_geometry": self.window_geometry,
            "stored": self.stored,
            "zoom_range": self.zoom_range,
            "zoom_y_ranges": self.zoom_y_ranges,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DockConfig:
        return cls(
            dock_id=str(data["dock_id"]),
            title=str(data.get("title", "")),
            plot=PlotConfig.from_dict(data.get("plot") or {}),
            detached=bool(data.get("detached", False)),
            window_geometry=str(data.get("window_geometry", "")),
            stored=bool(data.get("stored", False)),
            zoom_range=_float_pair(data.get("zoom_range")),
            zoom_y_ranges=_float_pairs(data.get("zoom_y_ranges")),
        )


def _float_pairs(value: Any) -> list[list[float]] | None:
    if not isinstance(value, list):
        return None
    pairs = [_float_pair(v) for v in value]
    return None if any(p is None for p in pairs) else [p for p in pairs if p is not None]


def _float_pair(value: Any) -> list[float] | None:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        try:
            return [float(value[0]), float(value[1])]
        except (TypeError, ValueError):
            return None
    return None


@dataclass
class IndicatorDockConfig:
    dock_id: str
    title: str
    panel: IndicatorPanelConfig = field(default_factory=IndicatorPanelConfig)
    detached: bool = False
    window_geometry: str = ""
    """``QWidget.saveGeometry()`` of its own window, base64 (see ``DockConfig``)."""
    stored: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "dock_id": self.dock_id,
            "title": self.title,
            "panel": self.panel.to_dict(),
            "detached": self.detached,
            "window_geometry": self.window_geometry,
            "stored": self.stored,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IndicatorDockConfig:
        return cls(
            dock_id=str(data["dock_id"]),
            title=str(data.get("title", "")),
            panel=IndicatorPanelConfig.from_dict(data.get("panel") or {}),
            detached=bool(data.get("detached", False)),
            window_geometry=str(data.get("window_geometry", "")),
            stored=bool(data.get("stored", False)),
        )


@dataclass
class Layout:
    version: int = LAYOUT_VERSION
    datasets: list[DatasetRef] = field(default_factory=list)
    docks: list[DockConfig] = field(default_factory=list)
    indicator_docks: list[IndicatorDockConfig] = field(default_factory=list)
    dock_state: str = ""
    """Base64 of ``QMainWindow.saveState()`` of the graph area."""
    window_state: str = ""
    """Base64 of ``QMainWindow.saveState()`` of the main window (side panels)."""
    annotations: list[Annotation] = field(default_factory=list)
    derived: list[dict[str, Any]] = field(default_factory=list)
    """Derived series definitions (see ``data.derived``)."""
    views: list[View] = field(default_factory=list)
    """Views of the presentation, in order."""
    template: bool = False
    """A template: no file paths, no annotations (see :meth:`as_template`)."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "template": self.template,
            "datasets": [d.to_dict() for d in self.datasets],
            "docks": [d.to_dict() for d in self.docks],
            "indicator_docks": [d.to_dict() for d in self.indicator_docks],
            "dock_state": self.dock_state,
            "window_state": self.window_state,
            "annotations": [a.to_dict() for a in self.annotations],
            "derived": list(self.derived),
            "views": [v.to_dict() for v in self.views],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Layout:
        data = migrate(data)
        return cls(
            version=LAYOUT_VERSION,
            datasets=[DatasetRef.from_dict(d) for d in data.get("datasets", [])],
            docks=[DockConfig.from_dict(d) for d in data.get("docks", [])],
            indicator_docks=[
                IndicatorDockConfig.from_dict(d) for d in data.get("indicator_docks", [])
            ],
            dock_state=str(data.get("dock_state", "")),
            window_state=str(data.get("window_state", "")),
            annotations=[Annotation.from_dict(a) for a in data.get("annotations", [])],
            derived=list(data.get("derived", [])),
            views=[View.from_dict(v) for v in data.get("views", [])],
            template=bool(data.get("template", False)),
        )

    def as_template(self) -> Layout:
        """Copy of this layout without its data: file paths and annotations are dropped."""
        template = copy.deepcopy(self)
        template.template = True
        template.annotations = []
        for ref in template.datasets:
            ref.path = ""
        return template

    def series_ids(self) -> set[str]:
        ids = {c.series_id for d in self.docks for c in d.plot.all_curves()}
        ids |= {i.series_id for d in self.indicator_docks for i in d.panel.indicators}
        return ids

    def save(self, path: str | Path) -> Path:
        path = Path(path)
        write_atomic(path, json.dumps(self.to_dict(), indent=2, ensure_ascii=False))
        return path

    @classmethod
    def load(cls, path: str | Path) -> Layout:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise LayoutError("Le fichier ne contient pas un layout.")
            return cls.from_dict(data)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise LayoutError(str(exc)) from exc


def migrate(data: dict[str, Any]) -> dict[str, Any]:
    """Upgrade a layout dictionary to :data:`LAYOUT_VERSION`."""
    version = int(data.get("version", 0))
    if version > LAYOUT_VERSION:
        log.warning("Layout version %d is newer than supported (%d)", version, LAYOUT_VERSION)
    if version < 1:
        # Version 0 (unversioned drafts): plots held a flat "curves" list.
        for dock in data.get("docks", []):
            plot = dock.get("plot") or {}
            if "curves" in plot and "subplots" not in plot:
                plot["subplots"] = [{"curves": plot.pop("curves")}]
        data["version"] = 1
    return data


def with_layout_suffix(path: str | Path, suffix: str = LAYOUT_SUFFIX) -> Path:
    path = Path(path)
    return path if path.name.endswith(suffix) else path.with_name(path.name + suffix)
