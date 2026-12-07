from __future__ import annotations

from pathlib import Path

import pyqtgraph as pg
import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QFont

from csvjuggler.main_window import KEY_ANTIALIAS, KEY_SMOOTH_TEXT, MainWindow, setting_enabled
from csvjuggler.model.session import Session
from csvjuggler.ui import theme


@pytest.fixture
def window(qtbot, data_dir: Path) -> MainWindow:
    w = MainWindow(Session())
    qtbot.addWidget(w)
    w.open_files([data_dir / "simple_comma.csv"], interactive=False)
    w.plot_docks[0].plot.add_series(["simple_comma/speed"])
    return w


def test_setting_enabled_reads_stored_strings(tmp_path: Path) -> None:
    settings = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    assert setting_enabled(settings, "missing")  # default on
    assert not setting_enabled(settings, "missing", default=False)
    settings.setValue("a", "false")
    settings.setValue("b", "true")
    settings.setValue("c", False)
    assert not setting_enabled(settings, "a")
    assert setting_enabled(settings, "b")
    assert not setting_enabled(settings, "c")


def test_curves_are_smooth_by_default(window: MainWindow) -> None:
    assert pg.getConfigOption("antialias") is True
    item = window.plot_docks[0].plot.curve_item("simple_comma/speed")
    assert item is not None and item.curve.opts["antialias"] is True
    assert window.antialias_action.isChecked()


def test_antialias_option_applies_live_and_is_remembered(window: MainWindow) -> None:
    plot = window.plot_docks[0].plot
    window.antialias_action.setChecked(False)  # Fenêtre → Rendu → Lissage des courbes
    item = plot.curve_item("simple_comma/speed")
    assert item.opts["antialias"] is False and item.curve.opts["antialias"] is False
    assert item.scatter.opts["antialias"] is False
    assert not setting_enabled(window.settings, KEY_ANTIALIAS)
    plot.add_series(["simple_comma/torque"])  # new curves too
    assert plot.curve_item("simple_comma/torque").curve.opts["antialias"] is False
    window.plot_docks[0].plot.grab()  # paints without error
    window.set_antialias(True)
    assert item.curve.opts["antialias"] is True and window.antialias_action.isChecked()


def test_smooth_text_option_is_remembered(window: MainWindow, qapp) -> None:
    font = qapp.font()
    try:
        window.smooth_text_action.setChecked(False)
        assert not setting_enabled(window.settings, KEY_SMOOTH_TEXT)
        window.smooth_text_action.setChecked(True)
        assert setting_enabled(window.settings, KEY_SMOOTH_TEXT)
    finally:
        qapp.setFont(font)
        theme._smooth_text = True


def test_windows_ui_font() -> None:
    smooth = theme.ui_font(True)
    assert smooth.families() == theme.WINDOWS_FONT_FAMILIES
    assert smooth.pointSize() == 9
    assert smooth.hintingPreference() == QFont.HintingPreference.PreferVerticalHinting
    assert smooth.styleStrategy() & QFont.StyleStrategy.NoSubpixelAntialias
    plain = theme.ui_font(False)
    assert plain.hintingPreference() == QFont.HintingPreference.PreferDefaultHinting
    assert not plain.styleStrategy() & QFont.StyleStrategy.NoSubpixelAntialias
