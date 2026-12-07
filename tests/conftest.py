from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

DATA_DIR = Path(__file__).parent / "data"


@pytest.fixture
def data_dir() -> Path:
    return DATA_DIR


@pytest.fixture(autouse=True)
def _no_companion_files_in_test_data():
    """Tests must not write annotation companion files next to the shared sample CSVs."""
    yield
    leaked = sorted(DATA_DIR.glob("*.annotations.json"))
    for path in leaked:
        path.unlink()
    assert not leaked, f"companion files written in tests/data: {leaked}"


@pytest.fixture(autouse=True)
def _isolated_settings(tmp_path):
    """Each test gets empty, file-based settings: never the user's own, and a valid store
    on Windows too (a QSettings() without organisation name there writes nothing)."""
    from PySide6.QtCore import QCoreApplication, QSettings

    QCoreApplication.setOrganizationName("CsvJugglerTests")
    QCoreApplication.setApplicationName("CsvJugglerTests")
    QSettings.setDefaultFormat(QSettings.Format.IniFormat)
    QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, str(tmp_path))
    yield


@pytest.fixture(autouse=True)
def _no_unsaved_prompt(monkeypatch):
    """Closing a window must not open the « save the project? » box (it would block)."""
    from csvjuggler.main_window import MainWindow

    monkeypatch.setattr(MainWindow, "confirm_unsaved", False)
