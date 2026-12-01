"""Unloading CSV files and starting a new, empty project."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings

from csvjuggler.main_window import KEY_LAST_LAYOUT, MainWindow
from csvjuggler.model.annotation import Annotation
from csvjuggler.model.session import Session


@pytest.fixture
def settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def window(qtbot, settings: QSettings) -> MainWindow:
    w = MainWindow(Session(), settings)
    qtbot.addWidget(w)
    w.show()
    qtbot.waitExposed(w)
    return w


@pytest.fixture
def csvs(tmp_path: Path, data_dir: Path) -> list[Path]:
    paths = [tmp_path / "run.csv", tmp_path / "other.csv"]
    for path in paths:
        shutil.copy(data_dir / "simple_comma.csv", path)
    return paths


def test_close_one_file(window: MainWindow, csvs: list[Path]) -> None:
    window.open_files(csvs, interactive=False)
    plot = window.plot_docks[0].plot
    plot.add_series(["run/speed", "other/speed"])
    window.session.annotations.add(Annotation(kind="vline", x=0.2, dataset_alias="run"))

    menu = window.build_tree_menu(["run/speed"])
    close = next(a for a in menu.actions() if a.text() == "Fermer le fichier « run »")
    close.trigger()

    assert [d.alias for d in window.session.file_datasets] == ["other"]
    assert [c.series_id for c in plot.config.all_curves()] == ["other/speed"]
    assert window.session.annotations.for_dataset("run") == []
    # The annotation is still in the companion file: reopening the CSV brings it back.
    assert csvs[0].with_name("run.csv.annotations.json").is_file()
    window.open_files([csvs[0]], interactive=False)
    assert len(window.session.annotations.for_dataset("run")) == 1


def test_close_file_menu_lists_files(window: MainWindow, csvs: list[Path]) -> None:
    window.open_files(csvs, interactive=False)
    window.close_file_menu.aboutToShow.emit()
    texts = [a.text() for a in window.close_file_menu.actions()]
    assert texts == ["Fermer le fichier « run »", "Fermer le fichier « other »"]


def test_new_project_starts_empty_and_is_not_reopened(
    qtbot, window: MainWindow, settings: QSettings, csvs: list[Path], tmp_path: Path
) -> None:
    window.open_files(csvs, interactive=False)
    window.plot_docks[0].plot.add_series(["run/speed"])
    window.new_plot()
    window.save_layout(tmp_path / "essai")
    assert settings.value(KEY_LAST_LAYOUT)

    assert window.new_project()
    assert window.session.datasets == []
    assert len(window.plot_docks) == 1
    assert window.plot_docks[0].plot.config.all_curves() == []
    assert window.layout_path is None and not window.is_modified()
    assert not settings.value(KEY_LAST_LAYOUT, "")

    restarted = MainWindow(Session(), settings)
    qtbot.addWidget(restarted)
    assert not restarted.restore_last_layout()
    assert restarted.session.datasets == []
