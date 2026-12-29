"""A Dataset groups the series read from one source (a CSV file for now).

The class is source-agnostic so that live sources (ADS, MQTT…) can be added later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from csvjuggler.data.series import Series, make_series_id

if TYPE_CHECKING:
    from csvjuggler.data.importer import ImportSettings


def default_alias(path: str | Path) -> str:
    """Default dataset alias: the file name without extension, without ``/``."""
    return Path(path).stem.replace("/", "_") or "dataset"


def is_default_alias(alias: str, path: str | Path) -> bool:
    """Whether ``alias`` was made from the file name (``run``, ``run_2``…), not typed."""
    return re.fullmatch(re.escape(default_alias(path)) + r"(_\d+)?", alias) is not None


@dataclass(eq=False)
class Dataset:
    alias: str
    """Stable identifier (start of the series ids), kept when the file is replaced.
    To show the dataset to the user, use ``Session.dataset_label``."""
    series: dict[str, Series] = field(default_factory=dict)
    """Series keyed by column name, in file order."""
    path: Path | None = None
    import_settings: ImportSettings | None = None
    time_label: str = ""
    """Name of the column used as x (or empty when the row index is used)."""
    skipped_rows: int = 0
    """Rows dropped at import because their time could not be read."""
    named_after_file: bool = False
    """The displayed name follows the file; False when the user typed an alias."""

    def series_id(self, name: str) -> str:
        return make_series_id(self.alias, name)

    def get(self, name: str) -> Series | None:
        return self.series.get(name)

    def rename(self, alias: str) -> None:
        """Change the alias of the dataset and of its series."""
        self.alias = alias
        for s in self.series.values():
            s.source = alias

    @property
    def point_count(self) -> int:
        return sum(len(s) for s in self.series.values())
