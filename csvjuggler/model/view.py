"""Views: named arrangements of the graph area, replayed one after the other in a meeting.

A view does not copy the graphs: it only says which ones are shown, where, on which ranges
and with which curves. Correcting a graph therefore corrects every view that shows it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

Range = tuple[float, float]


@dataclass
class PlotView:
    """What a view remembers of one graph. Ranges are in view units (log10 on a log axis)."""

    x: Range | None = None
    """``None``: automatic range."""
    y: list[dict[str, Range | None]] = field(default_factory=list)
    """Per subplot: axis id → range (``None``: automatic)."""
    hidden: list[tuple[int, str]] = field(default_factory=list)
    """Curves not shown: ``(subplot, series id)``."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "x": _pair_out(self.x),
            "y": [{axis: _pair_out(r) for axis, r in sub.items()} for sub in self.y],
            "hidden": [[index, series_id] for index, series_id in self.hidden],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PlotView:
        return cls(
            x=_pair_in(data.get("x")),
            y=[{str(a): _pair_in(r) for a, r in sub.items()} for sub in data.get("y") or []],
            hidden=[(int(index), str(sid)) for index, sid in data.get("hidden") or []],
        )


@dataclass
class View:
    name: str
    shown: list[str] = field(default_factory=list)
    """Ids of the graphs and indicator panels on screen; every other one is stored."""
    dock_state: str = ""
    """Base64 of ``QMainWindow.saveState()`` of the graph area."""
    sizes: dict[str, tuple[float, float]] = field(default_factory=dict)
    """Share of the graph area's width and height taken by each dock on screen.

    ``dock_state`` holds pixels, which Qt spreads unevenly over an area of another size."""
    plots: dict[str, PlotView] = field(default_factory=dict)
    position: float | None = None
    """« Lecture X » position, if its cursor was shown."""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "shown": list(self.shown),
            "dock_state": self.dock_state,
            "sizes": {dock_id: [w, h] for dock_id, (w, h) in self.sizes.items()},
            "plots": {dock_id: plot.to_dict() for dock_id, plot in self.plots.items()},
            "position": self.position,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> View:
        position = data.get("position")
        return cls(
            name=str(data.get("name", "")),
            shown=[str(dock_id) for dock_id in data.get("shown") or []],
            dock_state=str(data.get("dock_state", "")),
            sizes={str(k): (float(w), float(h)) for k, (w, h) in (data.get("sizes") or {}).items()},
            plots={str(k): PlotView.from_dict(v) for k, v in (data.get("plots") or {}).items()},
            position=float(position) if position is not None else None,
        )


def _pair_out(value: Range | None) -> list[float] | None:
    return None if value is None else [value[0], value[1]]


def _pair_in(value: Any) -> Range | None:
    if value is None:
        return None
    lo, hi = value
    return float(lo), float(hi)
