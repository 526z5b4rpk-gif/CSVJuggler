"""View templates (``*.cjt.json``) and replacing a file's data in the same window."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pytest
from PySide6.QtCore import QSettings

from csvjuggler.main_window import KEY_LAST_LAYOUT, MainWindow
from csvjuggler.model.annotation import Annotation, save_companion
from csvjuggler.model.layout import Layout
from csvjuggler.model.session import Session


@pytest.fixture
def settings(tmp_path: Path) -> QSettings:
    return QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)


@pytest.fixture
def files(tmp_path: Path, data_dir: Path) -> dict[str, Path]:
    run = tmp_path / "run.csv"
    shutil.copy(data_dir / "simple_comma.csv", run)
    run2 = tmp_path / "other" / "run_b.csv"
    run2.parent.mkdir()
    run2.write_text("time,speed,torque,status\n0,1,2,0\n1,3,4,1\n2,5,6,0\n")
    return {"run": run, "run2": run2}


def _window(qtbot, settings: QSettings) -> MainWindow:
    w = MainWindow(Session(), settings)
    qtbot.addWidget(w)
    w.resize(1200, 800)
    w.show()
    qtbot.waitExposed(w)
    return w


def _build(w: MainWindow, files: dict[str, Path]) -> None:
    w.open_files([files["run"]], interactive=False)
    plot = w.plot_docks[0].plot
    plot.add_series(["run/speed", "run/torque"])
    axis = plot.config.subplots[0].y_axes[0]
    axis.auto_range, axis.min, axis.max = False, -10.0, 50.0
    plot.update_config(plot.config)
    plot.split()
    plot.add_series(["run/status"], 1)
    w.annotations.create("vline", w.plot_docks[0].dock_id, plot, 0, 0.2, 0.0, "pic")


def test_template_has_no_data(qtbot, settings, files, tmp_path) -> None:
    w = _window(qtbot, settings)
    _build(w, files)
    path = w.save_template(tmp_path / "vue")
    assert path.name == "vue.cjt.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["template"] is True
    assert data["annotations"] == []
    assert [d["path"] for d in data["datasets"]] == [""]
    assert data["datasets"][0]["alias"] == "run"
    # Saving a template does not change the current project.
    assert w.layout_path is None
    assert Layout.from_dict(data).as_template() == Layout.from_dict(data)


def test_apply_template_on_other_csv_keeps_view_and_scales(qtbot, settings, files, tmp_path):
    w = _window(qtbot, settings)
    _build(w, files)
    template = w.save_template(tmp_path / "vue")
    project = w.save_layout(tmp_path / "projet")
    config = w.plot_docks[0].plot.config

    w2 = _window(qtbot, settings)
    missing = w2.apply_template(template, [files["run2"]], interactive=False)
    assert missing == []
    plot = w2.plot_docks[0].plot
    assert plot.config == config
    np.testing.assert_allclose(plot.curve_item("run/speed").getData()[1], [1, 3, 5])
    # The fixed scale is applied, not replaced by an automatic one.
    lo, hi = plot.subplots[0].view_box.viewRange()[1]
    assert (lo, hi) == pytest.approx((-10.0, 50.0))
    # Annotations belong to the original recording, not to the template.
    assert w2.session.annotations.all() == []
    # A new, untitled project: Ctrl+S must not overwrite the template.
    assert w2.layout_path is None and not w2.is_modified()
    assert settings.value(KEY_LAST_LAYOUT) == str(project.resolve())
    assert w2.recent("recent_templates") == [str(template.resolve())]


def test_template_through_load_layout_and_without_file(qtbot, settings, files, tmp_path):
    w = _window(qtbot, settings)
    _build(w, files)
    template = w.save_template(tmp_path / "vue")

    w2 = _window(qtbot, settings)
    w2.load_layout(template, file_overrides=[files["run2"]], interactive=False)
    assert w2.layout_path is None
    assert w2.session.dataset("run").path == files["run2"].resolve()

    w3 = _window(qtbot, settings)
    missing = w3.apply_template(template, [None], interactive=False)
    assert missing == ["run/speed", "run/status", "run/torque"]
    assert len(w3.plot_docks[0].plot.config.all_curves()) == 3


def test_replace_file_keeps_the_window(qtbot, settings, files, tmp_path) -> None:
    save_companion(files["run2"], [Annotation(kind="vline", x=1.5, text="autre")])
    w = _window(qtbot, settings)
    _build(w, files)
    w.history.commit()
    steps = w.history.stack.count()
    dock = w.plot_docks[0]
    config = dock.plot.config
    dock.plot.subplots[0].view_box.setXRange(0.5, 1.5, padding=0)

    assert w.replace_file("run", files["run2"], interactive=False)
    assert dock is w.plot_docks[0] and dock.plot.config == config
    np.testing.assert_allclose(dock.plot.curve_item("run/speed").getData()[1], [1, 3, 5])
    assert w.session.dataset("run").path == files["run2"].resolve()
    assert dock.plot.x_range() == pytest.approx((0.5, 1.5))  # the zoom is kept
    # Annotations follow the files: the old ones stay next to run.csv.
    assert [a.text for a in w.session.annotations.all()] == ["autre"]
    assert files["run"].with_name("run.csv.annotations.json").is_file()
    assert w.history.stack.count() == steps  # not an undoable edit


def test_replace_file_menu(qtbot, settings, files) -> None:
    w = _window(qtbot, settings)
    w.open_files([files["run"]], interactive=False)
    w.replace_file_menu.aboutToShow.emit()
    assert [a.text() for a in w.replace_file_menu.actions()] == [
        "Remplacer « run » par un autre CSV…"
    ]
    menu = w.build_tree_menu(["run/speed"])
    assert any("Remplacer « run »" in a.text() for a in menu.actions())


def _tree_names(w: MainWindow) -> list[str]:
    model = w.series_tree.model
    return [model.item(r).text() for r in range(model.rowCount())]


def test_replace_file_updates_the_displayed_name(qtbot, settings, files, tmp_path) -> None:
    w = _window(qtbot, settings)
    _build(w, files)
    assert w.replace_file("run", files["run2"], interactive=False)
    assert _tree_names(w) == ["run_b"]
    assert [name for name, _, _ in w.session.dataset_extents()] == ["run_b"]
    w.replace_file_menu.aboutToShow.emit()
    assert "« run_b »" in w.replace_file_menu.actions()[0].text()
    assert w.session.get_series("run/speed") is not None  # the ids are stable

    # The original file opened again next to it: the names stay distinct.
    w.open_files([files["run"], files["run2"]], interactive=False)
    assert _tree_names(w) == ["run_b", "run_2", "run_b_2"]

    project = w.save_layout(tmp_path / "projet")
    template = w.save_template(tmp_path / "vue")
    w2 = _window(qtbot, settings)
    w2.load_layout(project, interactive=False)
    assert _tree_names(w2) == ["run_b", "run_2", "run_b_2"]
    w3 = _window(qtbot, settings)
    w3.apply_template(template, [files["run2"]], interactive=False)
    assert _tree_names(w3) == ["run_b"]

    assert w.replace_file("run", files["run"], interactive=False)
    assert _tree_names(w)[0] == "run"


def test_replace_file_keeps_a_typed_alias(qtbot, settings, files, tmp_path) -> None:
    w = _window(qtbot, settings)
    w.session.load_csv(files["run"], alias="Essai A")
    assert w.replace_file("Essai A", files["run2"], interactive=False)
    assert _tree_names(w) == ["Essai A"]
    project = w.save_layout(tmp_path / "projet")
    w2 = _window(qtbot, settings)
    w2.load_layout(project, interactive=False)
    assert _tree_names(w2) == ["Essai A"]
