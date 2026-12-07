"""Serialisable configuration of the indicator panels (value, ON/OFF, gauge, bar graph).

A panel shows, for a set of series, their value at one X position: the « Lecture X »
playhead, the mouse tracker or an A/B cursor (``IndicatorPanelConfig.source``).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Any, Literal

IndicatorKind = Literal["value", "switch", "gauge", "bar"]
IndicatorSource = Literal["auto", "playhead", "tracker", "cursor_a", "cursor_b"]
PanelInterpolation = Literal["linear", "nearest", "previous"]

INDICATOR_KINDS: tuple[IndicatorKind, ...] = ("value", "switch", "gauge", "bar")
INDICATOR_SOURCES: tuple[IndicatorSource, ...] = (
    "auto",
    "playhead",
    "tracker",
    "cursor_a",
    "cursor_b",
)
PANEL_INTERPOLATIONS: tuple[PanelInterpolation, ...] = ("linear", "nearest", "previous")

ON_COLOR = "#2e7d32"
OFF_COLOR = "#9e9e9e"
ALARM_COLOR = "#c62828"


def _known_fields(cls: type, data: dict[str, Any]) -> dict[str, Any]:
    names = {f.name for f in fields(cls)}
    return {k: v for k, v in data.items() if k in names}


@dataclass
class IndicatorConfig:
    series_id: str
    kind: IndicatorKind = "value"
    label: str | None = None
    """Shown name; ``None`` = the series' display name."""
    color: str | None = None
    """``None`` = the colour of the series in the graphs (follows it)."""
    decimals: int | None = None
    """``None`` = automatic number format."""
    min: float = 0.0
    """Gauge / bar graph: bottom of the scale."""
    max: float = 1.0
    """Gauge / bar graph: top of the scale."""
    threshold: float = 0.5
    """ON/OFF: ON when the value is ≥ threshold."""
    on_text: str = "ON"
    off_text: str = "OFF"
    on_color: str = ON_COLOR
    off_color: str = OFF_COLOR
    alarm_low: float | None = None
    """Value, gauge, bar graph: shown in ``alarm_color`` below this value."""
    alarm_high: float | None = None
    """… and above this one."""
    alarm_color: str = ALARM_COLOR

    def is_on(self, value: float) -> bool:
        return value >= self.threshold

    def in_alarm(self, value: float) -> bool:
        return (self.alarm_low is not None and value < self.alarm_low) or (
            self.alarm_high is not None and value > self.alarm_high
        )

    def fraction(self, value: float) -> float:
        """Position of ``value`` on the gauge/bar scale, clamped to [0, 1]."""
        span = self.max - self.min
        if not span:
            return 0.0
        return min(1.0, max(0.0, (value - self.min) / span))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IndicatorConfig:
        kwargs = _known_fields(cls, data)
        if kwargs.get("kind") not in INDICATOR_KINDS:
            kwargs.pop("kind", None)
        return cls(**kwargs)


@dataclass
class IndicatorPanelConfig:
    source: IndicatorSource = "auto"
    """X position shown: ``auto`` = the last moved of the playhead and the tracker."""
    interpolation: PanelInterpolation = "linear"
    """Between two samples: linear, nearest sample or last sample (held value).
    ON/OFF indicators always use the last sample."""
    columns: int = 0
    """Number of columns of the grid; 0 = as many as the width allows."""
    indicators: list[IndicatorConfig] = field(default_factory=list)

    def indicator(self, series_id: str) -> IndicatorConfig | None:
        return next((i for i in self.indicators if i.series_id == series_id), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "interpolation": self.interpolation,
            "columns": self.columns,
            "indicators": [i.to_dict() for i in self.indicators],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> IndicatorPanelConfig:
        source = data.get("source", "auto")
        interpolation = data.get("interpolation", "linear")
        return cls(
            source=source if source in INDICATOR_SOURCES else "auto",
            interpolation=interpolation if interpolation in PANEL_INTERPOLATIONS else "linear",
            columns=max(0, int(data.get("columns", 0) or 0)),
            indicators=[IndicatorConfig.from_dict(i) for i in data.get("indicators", [])],
        )
