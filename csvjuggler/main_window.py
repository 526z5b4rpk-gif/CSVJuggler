"""Main window: menus, series tree on the left, plot docks in the central area."""

from __future__ import annotations

import contextlib
import copy
import importlib.metadata
import itertools
import json
import logging
import math
import platform
import sys
import traceback
from collections.abc import Callable, Iterable
from functools import partial
from pathlib import Path

import numpy as np
import pandas as pd
import pyqtgraph as pg
import pyqtgraph.exporters
from PySide6.QtCore import QByteArray, QPoint, QRectF, QSettings, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QDragEnterEvent,
    QDropEvent,
    QGuiApplication,
    QKeySequence,
    QPainter,
)
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QGraphicsView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from csvjuggler.data.dataset import Dataset
from csvjuggler.data.derived import DERIVED_ALIAS, DerivedSeriesConfig, FormulaError
from csvjuggler.data.export import export_csv
from csvjuggler.data.importer import (
    CsvImportCancelled,
    CsvImportError,
    ImportSettings,
    ProgressCallback,
    analyze,
    default_alias,
    load_csv,
)
from csvjuggler.i18n import Msg, tr
from csvjuggler.model.indicator import IndicatorPanelConfig, IndicatorSource
from csvjuggler.model.layout import (
    TEMPLATE_SUFFIX,
    DatasetRef,
    DockConfig,
    IndicatorDockConfig,
    Layout,
    LayoutError,
    with_layout_suffix,
)
from csvjuggler.model.plot_config import PlotConfig
from csvjuggler.model.session import Session
from csvjuggler.ui import theme
from csvjuggler.ui.annotation_items import AnnotationManager
from csvjuggler.ui.annotation_panel import AnnotationPanel
from csvjuggler.ui.annotation_toolbar import AnnotationToolbar
from csvjuggler.ui.detachable_dock import DetachableDock
from csvjuggler.ui.dialogs.annotation_dialog import edit_annotation
from csvjuggler.ui.dialogs.derived_dialog import DerivedDialog
from csvjuggler.ui.dialogs.export_dialog import ExportCsvDialog
from csvjuggler.ui.dialogs.import_dialog import ImportDialog
from csvjuggler.ui.dialogs.indicator_dialog import edit_indicator
from csvjuggler.ui.history import EditHistory
from csvjuggler.ui.indicators import IndicatorDock
from csvjuggler.ui.measure_panel import MeasurePanel
from csvjuggler.ui.plot_dock import PlotDock
from csvjuggler.ui.presentation import Presentation, ViewManager
from csvjuggler.ui.progress import run_with_progress
from csvjuggler.ui.series_tree import SeriesTree
from csvjuggler.ui.shelf import DropOverlay, Shelf, Zone
from csvjuggler.ui.time_slider import TimeSliderBar
from csvjuggler.ui.timeline import Lane
from csvjuggler.ui.toolbox import ToolboxPanel
from csvjuggler.ui.views_panel import ViewsPanel
from csvjuggler.ui.x_sync import XSyncManager
from csvjuggler.ui.zoom_link import ZoomLink
from csvjuggler.utils.colors import color_for_index, series_color

log = logging.getLogger(__name__)

CSV_SUFFIXES = {".csv", ".tsv", ".txt"}
MAX_RECENT = 10
KEY_RECENT_FILES = "recent_files"
KEY_RECENT_LAYOUTS = "recent_layouts"
KEY_LAST_LAYOUT = "last_layout"
KEY_RECENT_TEMPLATES = "recent_templates"
KEY_THEME = "theme"
KEY_ANTIALIAS = "antialias"
"""Smooth (antialiased) curves; default on."""
KEY_SMOOTH_TEXT = "smooth_text"
"""macOS-like text on Windows; default on."""


def setting_enabled(settings: QSettings, key: str, default: bool = True) -> bool:
    """A yes/no setting (QSettings may return strings from its ini/registry storage)."""
    value = settings.value(key, default)
    if isinstance(value, str):
        return value.lower() in ("true", "1", "yes")
    return bool(value)


def _csv_paths(urls: Iterable) -> list[Path]:
    paths = [Path(u.toLocalFile()) for u in urls if u.isLocalFile()]
    return [p for p in paths if p.suffix.lower() in CSV_SUFFIXES]


def _load(
    path: Path, settings: ImportSettings | None, alias: str, report: ProgressCallback
) -> Dataset:
    return load_csv(path, settings, alias, report)


def error_details(exc: BaseException) -> str:
    """Versions and full traceback (with the original cause) of an error, for a bug report."""
    versions = (
        f"CsvJuggler {_app_version()} — Python {platform.python_version()} — "
        f"pandas {pd.__version__} — numpy {np.__version__} — {platform.platform()}"
    )
    return versions + "\n\n" + "".join(traceback.format_exception(exc))


def _app_version() -> str:
    try:
        return importlib.metadata.version("csvjuggler")
    except importlib.metadata.PackageNotFoundError:
        return "?"


def _render_svg(widget: QWidget, path: Path) -> None:
    """Vector rendering of ``widget`` (and its children) into an SVG file."""
    # SVG 1.1 keeps the clip paths (curves clipped to their view boxes; Tiny 1.2 has none),
    # and the widget's DPI keeps text metrics and layout identical to the screen.
    generator = QSvgGenerator(QSvgGenerator.SvgVersion.Svg11)
    generator.setResolution(widget.logicalDpiX())
    generator.setFileName(str(path))
    generator.setSize(widget.size())
    generator.setViewBox(QRectF(0, 0, widget.width(), widget.height()))
    generator.setTitle(tr(Msg.APP_NAME))
    painter = QPainter(generator)
    try:
        if isinstance(widget, QGraphicsView):
            # QGraphicsView.render() is the scene-rendering overload.
            widget.render(
                painter, QRectF(0, 0, widget.width(), widget.height()), widget.viewport().rect()
            )
        else:
            widget.render(painter, QPoint())
    finally:
        painter.end()


class MainWindow(QMainWindow):
    confirm_unsaved = True
    """Ask to save a modified project before closing it (disabled in the test suite)."""

    def __init__(
        self,
        session: Session,
        settings: QSettings | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.session = session
        self.settings = settings if settings is not None else QSettings()
        self.layout_path: Path | None = None
        self._saved_snapshot = ""
        self._dirty_timer = QTimer(self)
        self._dirty_timer.setSingleShot(True)
        self._dirty_timer.setInterval(200)
        self._dirty_timer.timeout.connect(self.update_modified)
        self.resize(1280, 800)
        self.setAcceptDrops(True)
        # Before any graph: new curve items take this option.
        pg.setConfigOptions(antialias=setting_enabled(self.settings, KEY_ANTIALIAS))

        # Plot docks live in an inner QMainWindow so they never mix with the side panels.
        self.plot_area = QMainWindow(self)
        self.plot_area.setWindowFlags(Qt.WindowType.Widget)
        self.plot_area.setDockNestingEnabled(True)
        self.plot_area.setDockOptions(
            QMainWindow.DockOption.AllowNestedDocks
            | QMainWindow.DockOption.AllowTabbedDocks
            | QMainWindow.DockOption.AnimatedDocks
        )
        self.drop_overlay = DropOverlay(self.plot_area, self._drop_targets)
        self.drop_overlay.dropped.connect(self._on_stored_dropped)
        self.shelf = Shelf(self.drop_overlay)
        self.views = ViewManager(self)
        self.presentation = Presentation(self, self.views)
        central = QWidget(self)
        central_layout = QVBoxLayout(central)
        central_layout.setContentsMargins(0, 0, 0, 0)
        central_layout.setSpacing(0)
        central_layout.addWidget(self.presentation.bar)
        central_layout.addWidget(self.plot_area, 1)
        central_layout.addWidget(self.shelf)
        self.setCentralWidget(central)

        self.series_tree = SeriesTree(session)
        tree_dock = QDockWidget(tr(Msg.DOCK_SERIES), self)
        self.series_tree_dock = tree_dock
        tree_dock.setObjectName("series_tree_dock")
        tree_dock.setWidget(self.series_tree)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, tree_dock)

        self._plot_counter = 0
        self.plot_docks: list[PlotDock] = []
        self.current_dock: PlotDock | None = None
        self.x_sync = XSyncManager(self)
        self._indicators_counter = 0
        self.indicator_docks: list[IndicatorDock] = []
        self.zoom_links: dict[str, ZoomLink] = {}
        """Zoom graphs (by dock id) and their link to the graph they zoom into."""

        self.annotations = AnnotationManager(
            session,
            lambda: [(d.dock_id, d.plot) for d in self.plot_docks],
            self,
            edit_dialog=edit_annotation,
        )
        self.annotations.focus_requested.connect(self._raise_dock)
        self.history = EditHistory(session.annotations, lambda: list(self.plot_docks), self)
        session.annotations.annotations_changed.connect(self.history.schedule)
        self.annotation_panel = AnnotationPanel(self.annotations)
        self.annotation_dock = QDockWidget(tr(Msg.DOCK_ANNOTATIONS), self)
        self.annotation_dock.setObjectName("annotation_dock")
        self.annotation_dock.setWidget(self.annotation_panel)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.annotation_dock)
        self.views_panel = ViewsPanel(self.views, self.presentation.start)
        self.views_dock = QDockWidget(tr(Msg.DOCK_VIEWS), self)
        self.views_dock.setObjectName("views_dock")
        self.views_dock.setWidget(self.views_panel)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, self.views_dock)
        self.tabifyDockWidget(self.annotation_dock, self.views_dock)
        self.annotation_dock.raise_()
        # Companion files are written shortly after the last change.
        self._companion_timer = QTimer(self)
        self._companion_timer.setSingleShot(True)
        self._companion_timer.setInterval(500)
        self._companion_timer.timeout.connect(session.save_companions)
        session.annotations.annotations_changed.connect(self._companion_timer.start)

        self.measure_panel = MeasurePanel(session.annotations)
        self.measure_dock = QDockWidget(tr(Msg.DOCK_MEASURES), self)
        self.measure_dock.setObjectName("measure_dock")
        self.measure_dock.setWidget(self.measure_panel)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.measure_dock)

        self.toolbox = ToolboxPanel(self.annotations)
        self.toolbox_dock = QDockWidget(tr(Msg.DOCK_TOOLBOX), self)
        self.toolbox_dock.setObjectName("toolbox_dock")
        self.toolbox_dock.setWidget(self.toolbox)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.toolbox_dock)
        self.annotation_toolbar = AnnotationToolbar(
            self.annotations, lambda: list(self.plot_docks), self
        )
        self.annotation_toolbar.message.connect(self.statusBar().showMessage)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, self.annotation_toolbar)
        self.tracker_enabled = False
        self.tracker_mode = "linear"

        self.time_bar = TimeSliderBar()
        self.time_toolbar = QToolBar(tr(Msg.TOOLBAR_SLIDER), self)
        self.time_toolbar.setObjectName("time_toolbar")
        self.time_toolbar.setMovable(False)
        self.time_toolbar.addWidget(self.time_bar)
        self.addToolBar(Qt.ToolBarArea.BottomToolBarArea, self.time_toolbar)
        self.time_bar.position_changed.connect(self._on_playhead_moved)
        self.time_bar.timeline.lane_activated.connect(self.frame_x)
        self.time_bar.visibility_changed.connect(self._on_playhead_visibility)
        session.datasets_changed.connect(self._update_time_range)
        session.series_data_changed.connect(self._update_time_range)
        self._build_menus()
        for signal in (
            session.datasets_changed,
            session.series_names_changed,
            session.annotations.annotations_changed,
        ):
            signal.connect(self.schedule_modified_check)
        session.series_data_changed.connect(self._on_series_data_changed)
        session.series_names_changed.connect(self._refresh_all_plots)
        session.datasets_changed.connect(self._refresh_all_plots)
        self.series_tree.context_menu_requested.connect(self._on_tree_menu)
        self.new_plot()
        self._initial_panel_sizes()
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_system_colors_changed)
        self.mark_saved()  # an empty window with its default graph is not a modification
        self.history.reset()

    # -- menus ----------------------------------------------------------------------------

    def _build_menus(self) -> None:
        file_menu = self.menuBar().addMenu(tr(Msg.MENU_FILE))
        new_project = QAction(tr(Msg.ACTION_NEW_PROJECT), self)
        new_project.setShortcut(QKeySequence("Ctrl+Shift+N"))
        new_project.setStatusTip(tr(Msg.TIP_NEW_PROJECT))
        new_project.triggered.connect(self.new_project)
        file_menu.addAction(new_project)
        file_menu.addSeparator()
        open_action = QAction(tr(Msg.ACTION_OPEN), self)
        open_action.setShortcut(QKeySequence.StandardKey.Open)
        open_action.triggered.connect(self._on_open)
        file_menu.addAction(open_action)
        reload_action = QAction(tr(Msg.ACTION_RELOAD), self)
        reload_action.setShortcut(QKeySequence("Ctrl+R"))
        reload_action.triggered.connect(self.reload_all)
        file_menu.addAction(reload_action)
        self.replace_file_menu = file_menu.addMenu(tr(Msg.MENU_REPLACE_FILE))
        self.replace_file_menu.aboutToShow.connect(self._fill_replace_file_menu)
        self.close_file_menu = file_menu.addMenu(tr(Msg.MENU_CLOSE_FILE))
        self.close_file_menu.aboutToShow.connect(self._fill_close_file_menu)
        self.recent_files_menu = file_menu.addMenu(tr(Msg.MENU_RECENT_FILES))
        self.recent_files_menu.aboutToShow.connect(
            lambda: self._fill_recent(self.recent_files_menu, KEY_RECENT_FILES)
        )
        file_menu.addSeparator()
        open_layout = QAction(tr(Msg.ACTION_OPEN_LAYOUT), self)
        open_layout.setShortcut(QKeySequence("Ctrl+L"))
        open_layout.triggered.connect(self._on_open_layout)
        file_menu.addAction(open_layout)
        save_layout = QAction(tr(Msg.ACTION_SAVE_LAYOUT), self)
        save_layout.setShortcut(QKeySequence.StandardKey.Save)
        save_layout.triggered.connect(self._on_save_layout)
        file_menu.addAction(save_layout)
        save_layout_as = QAction(tr(Msg.ACTION_SAVE_LAYOUT_AS), self)
        save_layout_as.setShortcut(QKeySequence("Ctrl+Shift+S"))
        save_layout_as.triggered.connect(self._on_save_layout_as)
        file_menu.addAction(save_layout_as)
        self.recent_layouts_menu = file_menu.addMenu(tr(Msg.MENU_RECENT_LAYOUTS))
        self.recent_layouts_menu.aboutToShow.connect(
            lambda: self._fill_recent(self.recent_layouts_menu, KEY_RECENT_LAYOUTS)
        )
        file_menu.addSeparator()
        save_template = QAction(tr(Msg.ACTION_SAVE_TEMPLATE), self)
        save_template.setStatusTip(tr(Msg.TIP_SAVE_TEMPLATE))
        save_template.triggered.connect(self._on_save_template)
        file_menu.addAction(save_template)
        apply_template = QAction(tr(Msg.ACTION_APPLY_TEMPLATE), self)
        apply_template.setShortcut(QKeySequence("Ctrl+Shift+T"))
        apply_template.setStatusTip(tr(Msg.TIP_APPLY_TEMPLATE))
        apply_template.triggered.connect(self._on_apply_template)
        file_menu.addAction(apply_template)
        self.recent_templates_menu = file_menu.addMenu(tr(Msg.MENU_RECENT_TEMPLATES))
        self.recent_templates_menu.aboutToShow.connect(
            lambda: self._fill_recent(self.recent_templates_menu, KEY_RECENT_TEMPLATES)
        )
        file_menu.addSeparator()
        quit_action = QAction(tr(Msg.ACTION_QUIT), self)
        quit_action.setShortcut(QKeySequence.StandardKey.Quit)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        edit_menu = self.menuBar().addMenu(tr(Msg.MENU_EDIT))
        self.undo_action = QAction(tr(Msg.ACTION_UNDO), self)
        self.undo_action.setShortcuts(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self.history.undo)
        self.redo_action = QAction(tr(Msg.ACTION_REDO), self)
        self.redo_action.setShortcuts(
            [*QKeySequence.keyBindings(QKeySequence.StandardKey.Redo), QKeySequence("Ctrl+Shift+Z")]
        )
        self.redo_action.triggered.connect(self.history.redo)
        edit_menu.addAction(self.undo_action)
        edit_menu.addAction(self.redo_action)
        edit_menu.aboutToShow.connect(self._on_edit_menu)
        self.history.changed.connect(self._update_undo_actions)
        self._update_undo_actions()

        window_menu = self.menuBar().addMenu(tr(Msg.MENU_WINDOW))
        new_action = QAction(tr(Msg.ACTION_NEW_PLOT), self)
        new_action.setShortcut(QKeySequence.StandardKey.New)
        new_action.triggered.connect(self.new_plot)
        window_menu.addAction(new_action)
        new_indicators = QAction(tr(Msg.ACTION_NEW_INDICATORS), self)
        new_indicators.setShortcut(QKeySequence("Ctrl+I"))
        new_indicators.setStatusTip(tr(Msg.TIP_NEW_INDICATORS))
        new_indicators.triggered.connect(lambda: self.new_indicator_panel())
        window_menu.addAction(new_indicators)
        window_menu.addAction(tr(Msg.ACTION_TILE), self.tile_plots)
        window_menu.addAction(tr(Msg.ACTION_CLOSE_ALL), self.close_all_plots)
        window_menu.addSeparator()
        for dock in (self.annotation_dock, self.views_dock, self.measure_dock, self.toolbox_dock):
            window_menu.addAction(dock.toggleViewAction())
        window_menu.addAction(self.annotation_toolbar.toggleViewAction())
        window_menu.addAction(self.time_toolbar.toggleViewAction())
        window_menu.addSeparator()
        theme_menu = window_menu.addMenu(tr(Msg.MENU_THEME))
        self.theme_actions = QActionGroup(self)
        for label, mode in (
            (Msg.THEME_LIGHT, "light"),
            (Msg.THEME_DARK, "dark"),
            (Msg.THEME_SYSTEM, "system"),
        ):
            action = theme_menu.addAction(tr(label), partial(self.set_theme, mode))
            action.setCheckable(True)
            action.setData(mode)
            self.theme_actions.addAction(action)
        self._check_theme_action(self.theme_mode())
        render_menu = window_menu.addMenu(tr(Msg.MENU_RENDERING))
        self.antialias_action = render_menu.addAction(tr(Msg.ACTION_ANTIALIAS))
        self.antialias_action.setCheckable(True)
        self.antialias_action.setChecked(setting_enabled(self.settings, KEY_ANTIALIAS))
        self.antialias_action.setStatusTip(tr(Msg.TIP_ANTIALIAS))
        self.antialias_action.toggled.connect(self.set_antialias)
        self.smooth_text_action = render_menu.addAction(tr(Msg.ACTION_SMOOTH_TEXT))
        self.smooth_text_action.setCheckable(True)
        self.smooth_text_action.setChecked(setting_enabled(self.settings, KEY_SMOOTH_TEXT))
        self.smooth_text_action.setStatusTip(tr(Msg.TIP_SMOOTH_TEXT))
        self.smooth_text_action.toggled.connect(self.set_smooth_text)
        self.smooth_text_action.setVisible(sys.platform == "win32")  # macOS renders so already
        window_menu.addSeparator()
        stash_action = QAction(tr(Msg.ACTION_STASH_CURRENT), self)
        stash_action.setShortcut(QKeySequence("Ctrl+M"))
        stash_action.setStatusTip(tr(Msg.TIP_STASH))
        stash_action.triggered.connect(self.stash_current_plot)
        window_menu.addAction(stash_action)
        window_menu.addAction(tr(Msg.ACTION_UNSTASH_ALL), self.unstash_all)
        window_menu.addAction(tr(Msg.ACTION_DETACH_CURRENT), self.detach_current_plot)
        window_menu.addAction(tr(Msg.ACTION_FULL_SCREEN_CURRENT), self.full_screen_current_plot)

        measure_menu = self.menuBar().addMenu(tr(Msg.MENU_MEASURE))
        self.tracker_action = QAction(tr(Msg.ACTION_TRACKER), self)
        self.tracker_action.setShortcut(QKeySequence("T"))
        self.tracker_action.setCheckable(True)
        self.tracker_action.toggled.connect(self.set_tracker_enabled)
        self.addAction(self.tracker_action)  # T also works while the menu bar is hidden
        measure_menu.addAction(self.tracker_action)
        interp_menu = measure_menu.addMenu(tr(Msg.MENU_INTERPOLATION))
        group = QActionGroup(self)
        for text, mode in ((Msg.INTERP_LINEAR, "linear"), (Msg.INTERP_NEAREST, "nearest")):
            action = interp_menu.addAction(tr(text), partial(self.set_tracker_mode, mode))
            action.setCheckable(True)
            action.setChecked(mode == "linear")
            group.addAction(action)
        ab_action = QAction(tr(Msg.ACTION_AB_CURSORS), self)
        ab_action.setShortcut(QKeySequence("Ctrl+B"))
        ab_action.triggered.connect(self.toggle_current_cursors)
        measure_menu.addAction(ab_action)

        series_menu = self.menuBar().addMenu(tr(Msg.MENU_SERIES))
        series_menu.addAction(tr(Msg.ACTION_NEW_DERIVED), self.new_derived_series)

        export_menu = self.menuBar().addMenu(tr(Msg.MENU_EXPORT))
        export_menu.addAction(tr(Msg.ACTION_EXPORT_PLOT_IMAGE), self._on_export_plot_image)
        export_menu.addAction(tr(Msg.ACTION_EXPORT_WINDOW_IMAGE), self._on_export_window_image)
        copy_image = QAction(tr(Msg.ACTION_COPY_PLOT_IMAGE), self)
        copy_image.setShortcut(QKeySequence("Ctrl+Shift+C"))
        copy_image.triggered.connect(self.copy_plot_image)
        export_menu.addAction(copy_image)
        export_menu.addSeparator()
        export_menu.addAction(tr(Msg.ACTION_EXPORT_CSV), self._on_export_csv)

        presentation_menu = self.menuBar().addMenu(tr(Msg.MENU_PRESENTATION))
        present = QAction(tr(Msg.ACTION_PRESENT), self)
        present.setShortcut(QKeySequence(Qt.Key.Key_F5))
        present.setStatusTip(tr(Msg.TIP_PRESENT))
        present.triggered.connect(lambda: self.presentation.start())
        presentation_menu.addAction(present)
        add_view = QAction(tr(Msg.ACTION_ADD_VIEW), self)
        add_view.setShortcut(QKeySequence("Ctrl+Shift+V"))
        add_view.setStatusTip(tr(Msg.TIP_ADD_VIEW))
        add_view.triggered.connect(lambda: self.views_panel.ask_add())
        presentation_menu.addAction(add_view)
        presentation_menu.addAction(self.views_dock.toggleViewAction())

    def side_docks(self) -> list[QDockWidget]:
        return [
            self.series_tree_dock,
            self.annotation_dock,
            self.views_dock,
            self.measure_dock,
            self.toolbox_dock,
        ]

    # -- plots ----------------------------------------------------------------------------

    def new_plot(
        self,
        config: PlotConfig | None = None,
        dock_id: str | None = None,
        title: str | None = None,
        split_from: PlotDock | None = None,
        orientation: Qt.Orientation = Qt.Orientation.Vertical,
    ) -> PlotDock:
        self.history.commit()
        self._plot_counter += 1
        while dock_id is None or any(d.dock_id == dock_id for d in self.plot_docks):
            dock_id = f"plot_{self._plot_counter}"
            self._plot_counter += 1
        dock = PlotDock(
            self.session,
            dock_id=dock_id,
            title=title or tr(Msg.DOCK_PLOT).format(index=len(self.plot_docks) + 1),
            config=config,
            parent=self.plot_area,
        )
        dock.plot.missing_series_changed.connect(self._on_missing_series)
        dock.plot.color_picker = self.pick_series_color
        dock.plot.config_changed.connect(self._refresh_indicator_colors)
        dock.plot.activated.connect(lambda d=dock: self._set_current(d))
        dock.closed.connect(self._on_dock_closed)
        dock.stored_changed.connect(self._on_stored_changed)
        dock.split_requested.connect(self.split_plot)
        dock.zoom_requested.connect(self.zoom_plot)
        dock.plot.config_changed.connect(self.schedule_modified_check)
        dock.title_changed.connect(self.schedule_modified_check)
        dock.plot.config_changed.connect(self.history.schedule)
        dock.title_changed.connect(self.history.schedule)
        self.x_sync.register(dock.plot)
        dock.controller.menu_extensions.append(self._split_menu_extension(dock))
        dock.controller.menu_extensions.append(self.annotations.menu_extension(dock.dock_id))
        if split_from is not None:
            self.plot_area.splitDockWidget(split_from, dock, orientation)
        elif self.plot_docks:
            neighbour = self._last_shown_plot() or self.plot_docks[-1]
            self.plot_area.splitDockWidget(neighbour, dock, Qt.Orientation.Vertical)
        else:
            self.plot_area.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, dock)
        self.plot_docks.append(dock)
        self.annotations.register_plot(dock.plot)
        self.annotation_toolbar.register(dock)
        dock.tracker.set_mode(self.tracker_mode)  # type: ignore[arg-type]
        dock.tracker.set_enabled(self.tracker_enabled)
        dock.tracker.moved.connect(lambda x, d=dock: self._on_tracker_moved(d, x))
        dock.cursors.changed.connect(lambda d=dock: self._on_cursors_changed(d))
        dock.playhead.set_mode(self.tracker_mode)  # type: ignore[arg-type]
        dock.playhead.x = self.time_bar.position
        dock.playhead.set_enabled(self.time_bar.cursor_visible)
        self._link_zooms()
        if self.presentation.active:  # split from the graph's context menu
            dock.set_presenting(True)
        self._set_current(dock)
        self.schedule_modified_check()
        self.history.rebase()
        return dock

    # -- shelf ----------------------------------------------------------------------------

    def _last_shown_plot(self) -> PlotDock | None:
        return next((d for d in reversed(self.plot_docks) if not d.stored), None)

    def _drop_targets(self) -> list[DetachableDock]:
        """Docks of the graph area next to which a stored one can be put."""
        docks: list[DetachableDock] = [*self.plot_docks, *self.indicator_docks]
        return [d for d in docks if not d.stored and not d.detached]

    def _on_stored_changed(self, dock: DetachableDock) -> None:
        if dock.stored:
            if dock is self.current_dock:
                self._set_current(self._last_shown_plot())
        elif isinstance(dock, PlotDock):
            self._set_current(dock)
        self._update_shelf()
        self.schedule_modified_check()

    def _update_shelf(self) -> None:
        docks: list[DetachableDock] = [*self.plot_docks, *self.indicator_docks]
        self.shelf.set_docks([d for d in docks if d.stored])

    def stash_current_plot(self) -> None:
        if self.current_dock is not None:
            self.current_dock.stash()

    def unstash_all(self) -> None:
        for item in list(self.shelf.items):
            item.dock.unstash()

    def _on_stored_dropped(self, dock_id: str, target: DetachableDock | None, zone: Zone) -> None:
        for item in list(self.shelf.items):
            if item.dock.dock_id == dock_id:
                self.place_dock(item.dock, target, zone)

    def place_dock(self, dock: DetachableDock, target: DetachableDock | None, zone: Zone) -> None:
        """Show ``dock`` in the graph area, on the ``zone`` side of ``target`` (or in a tab)."""
        dock.unstash()
        dock.attach()
        if target is None or target is dock:
            return
        if zone == "tab":
            self.plot_area.tabifyDockWidget(target, dock)
        else:
            side_by_side = zone in ("left", "right")
            orientation = Qt.Orientation.Horizontal if side_by_side else Qt.Orientation.Vertical
            self.plot_area.splitDockWidget(target, dock, orientation)
            if zone in ("left", "top"):  # Qt only splits « after »: swap them
                self.plot_area.splitDockWidget(dock, target, orientation)
        dock.show()
        dock.raise_()

    # -- measurement ----------------------------------------------------------------------

    def set_tracker_enabled(self, enabled: bool) -> None:
        self.tracker_enabled = enabled
        if self.tracker_action.isChecked() != enabled:
            self.tracker_action.setChecked(enabled)
        for dock in self.plot_docks:
            dock.tracker.set_enabled(enabled)

    def set_tracker_mode(self, mode: str) -> None:
        self.tracker_mode = mode
        for dock in self.plot_docks:
            dock.tracker.set_mode(mode)  # type: ignore[arg-type]
            dock.playhead.set_mode(mode)  # type: ignore[arg-type]

    def _on_tracker_moved(self, source: PlotDock, x: float) -> None:
        """The tracker follows the mouse on the synchronised graphs too."""
        self._push_position("tracker", x)
        peers = set(map(id, self.x_sync.peers(source.plot)))
        for dock in self.plot_docks:
            if id(dock.plot) in peers:
                dock.tracker.set_x(x)

    def _update_time_range(self, *_args: object) -> None:
        self.time_bar.set_range(self.session.x_extent())
        self._push_position("playhead", self.time_bar.position)  # may have been clamped
        lanes = [
            Lane(alias, lo, hi, color_for_index(index))
            for index, (alias, lo, hi) in enumerate(self.session.dataset_extents())
        ]
        self.time_bar.set_lanes(lanes, self.session.absolute_time())

    def _update_view_band(self, *_args: object) -> None:
        dock = self.current_dock
        self.time_bar.set_view_range(dock.plot.x_range() if dock is not None else None)

    def frame_x(self, lo: float, hi: float) -> None:
        """Show [lo, hi] in the current graph (and, through the X sync, its group)."""
        dock = self.current_dock or (self.plot_docks[0] if self.plot_docks else None)
        if dock is None or not hi > lo:
            return
        margin = (hi - lo) * 0.02
        dock.plot.subplots[0].view_box.setXRange(lo - margin, hi + margin, padding=0)

    def _on_playhead_visibility(self, visible: bool) -> None:
        for dock in self.plot_docks:
            dock.playhead.x = self.time_bar.position
            dock.playhead.set_enabled(visible)

    def _on_playhead_moved(self, x: float) -> None:
        """The « Lecture X » bar moved: cursor on every graph, views follow if asked."""
        self._push_position("playhead", x)
        for dock in self.plot_docks:
            dock.playhead.set_x(x)
        if not self.time_bar.follow:
            return
        for dock in self.plot_docks:
            lo, hi = dock.plot.x_range()  # may already have moved through the X sync
            if not lo <= x <= hi:
                width = hi - lo
                dock.plot.subplots[0].view_box.setXRange(x - width / 2, x + width / 2, padding=0)

    def _on_cursors_changed(self, dock: PlotDock) -> None:
        """A/B cursors of a graph moved (or were switched on): indicator panels follow."""
        if dock.cursors.enabled:
            self._push_position("cursor_a", dock.cursors.a)
            self._push_position("cursor_b", dock.cursors.b)

    def _push_position(self, source: IndicatorSource, x: float) -> None:
        for dock in self.indicator_docks:
            dock.panel.set_position(source, x)

    # -- indicator panels -----------------------------------------------------------------

    def new_indicator_panel(
        self,
        config: IndicatorPanelConfig | None = None,
        dock_id: str | None = None,
        title: str | None = None,
        series_ids: list[str] | None = None,
    ) -> IndicatorDock:
        """New panel of indicators, on the right of the graph area."""
        existing = {d.dock_id for d in self.indicator_docks}
        while dock_id is None or dock_id in existing:
            self._indicators_counter += 1
            dock_id = f"indicators_{self._indicators_counter}"
        dock = IndicatorDock(
            self.session,
            dock_id=dock_id,
            title=title or tr(Msg.DOCK_INDICATORS).format(index=len(self.indicator_docks) + 1),
            config=config,
            parent=self.plot_area,
        )
        dock.panel.edit_dialog = edit_indicator
        dock.panel.graph_color = self.graph_series_color
        dock.panel.color_picker = self.pick_series_color
        dock.closed.connect(self._on_indicator_dock_closed)
        dock.stored_changed.connect(self._on_stored_changed)
        dock.panel.config_changed.connect(self.schedule_modified_check)
        dock.title_changed.connect(self.schedule_modified_check)
        # Panels stack on the right of the first graph (below the previous panel).
        if self.indicator_docks:
            self.plot_area.splitDockWidget(self.indicator_docks[-1], dock, Qt.Orientation.Vertical)
        elif self.plot_docks:
            self.plot_area.splitDockWidget(self.plot_docks[0], dock, Qt.Orientation.Horizontal)
            self.plot_area.resizeDocks(
                [self.plot_docks[0], dock],
                [3 * self.plot_area.width() // 4, 380],
                Qt.Orientation.Horizontal,
            )
        else:
            self.plot_area.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, dock)
        self.indicator_docks.append(dock)
        # Start on the current positions of the sources.
        dock.panel.set_position("playhead", self.time_bar.position)
        for plot_dock in self.plot_docks:
            if plot_dock.cursors.enabled:
                dock.panel.set_position("cursor_a", plot_dock.cursors.a)
                dock.panel.set_position("cursor_b", plot_dock.cursors.b)
        if series_ids:
            dock.panel.add_series(series_ids)
        if self.presentation.active:
            dock.set_presenting(True)
        self.schedule_modified_check()
        return dock

    # -- one colour per series ------------------------------------------------------------

    def graph_series_color(self, series_id: str) -> str | None:
        """Colour of the series in the first graph that shows it."""
        for dock in self.plot_docks:
            for curve in dock.plot.config.all_curves():
                if curve.series_id == series_id:
                    return curve.color
        return None

    def series_colors(self) -> dict[str, str]:
        """Colour of every series shown somewhere: graphs first, then indicators."""
        colors: dict[str, str] = {}
        for plot_dock in self.plot_docks:
            for curve in plot_dock.plot.config.all_curves():
                colors.setdefault(curve.series_id, curve.color)
        for ind_dock in self.indicator_docks:
            for ind in ind_dock.panel.config.indicators:
                colors.setdefault(ind.series_id, ind_dock.panel.color_of(ind))
        return colors

    def pick_series_color(self, series_id: str) -> str:
        """Colour of a series being added: the same as elsewhere, else an unused one."""
        return series_color(series_id, self.series_colors())

    def _refresh_indicator_colors(self) -> None:
        """A graph changed (curve added, colour changed…): indicators that follow it too."""
        for dock in self.indicator_docks:
            dock.panel.refresh()

    def _on_indicator_dock_closed(self, dock: IndicatorDock) -> None:
        if dock in self.indicator_docks:
            self.indicator_docks.remove(dock)
        self.views.forget_dock(dock.dock_id)
        self._update_shelf()
        self.plot_area.removeDockWidget(dock)
        dock.deleteLater()
        self.schedule_modified_check()

    def close_indicator_panels(self) -> None:
        for dock in list(self.indicator_docks):
            dock.close_plot()

    def _add_to_indicators(self, series_ids: list[str], dock: IndicatorDock | None) -> None:
        if dock is None:
            self.new_indicator_panel(series_ids=series_ids)
            return
        dock.unstash()
        dock.panel.add_series(series_ids)
        if dock.plot_window is not None:
            dock.plot_window.raise_()
        else:
            dock.show()
            dock.raise_()

    def toggle_current_cursors(self) -> None:
        if self.current_dock is not None:
            self.current_dock.cursors_action.toggle()

    def split_plot(self, source: PlotDock, orientation: Qt.Orientation) -> PlotDock:
        """New graph next to ``source`` (right if Horizontal, below if Vertical), X-synced.

        The new graph joins the sync group of ``source``; if ``source`` was not synchronised,
        both join a new named group (other graphs are not affected).
        """
        group = source.plot.config.sync_group
        if not group:
            used = {d.plot.config.sync_group for d in self.plot_docks}
            n = 1
            while tr(Msg.SPLIT_GROUP).format(index=n) in used:
                n += 1
            group = tr(Msg.SPLIT_GROUP).format(index=n)
            source.plot.set_sync_group(group)
        config = PlotConfig(sync_group=group)
        lo, hi = source.plot.x_range()
        source.attach()
        if source.isFloating():
            source.setFloating(False)
        dock = self.new_plot(config, split_from=source, orientation=orientation)
        dock.plot.set_x_range(lo, hi)
        return dock

    def zoom_plot(self, source: PlotDock, xy: bool = False) -> PlotDock:
        """New graph below ``source`` showing a part of it (same curves, not X-synced).

        ``source`` shows the zoomed range as a band (``xy``: a rectangle per subplot, X and
        main Y axis); it and the zoom graph's view follow each other (:class:`ZoomLink`).
        """
        config = source.plot.config_copy()
        config.sync_group = ""
        config.zoom_of = source.dock_id
        config.zoom_xy = xy
        config.title = ""
        config.x_axis.auto_range = True
        lo, hi = source.plot.x_range()
        source.attach()
        dock = self.new_plot(
            config,
            title=tr(Msg.ZOOM_XY_TITLE if xy else Msg.ZOOM_TITLE).format(
                title=source.windowTitle()
            ),
            split_from=source,
            orientation=Qt.Orientation.Vertical,
        )
        if xy:  # the middle half of each main Y axis
            for sub, src_sub in zip(dock.plot.subplots, source.plot.subplots, strict=False):
                y_lo, y_hi = src_sub.view_box.viewRange()[1]
                quarter = (y_hi - y_lo) / 4
                sub.view_box.setYRange(y_lo + quarter, y_hi - quarter, padding=0)
        center, width = (lo + hi) / 2, (hi - lo) / 5  # a fifth of the visible range
        dock.plot.subplots[0].view_box.setXRange(center - width / 2, center + width / 2, padding=0)
        return dock

    def _link_zooms(self) -> None:
        """Create the missing links between zoom graphs and their source graphs."""
        by_id = {d.dock_id: d for d in self.plot_docks}
        for dock in self.plot_docks:
            source = by_id.get(dock.plot.config.zoom_of)
            if source is None or source is dock or dock.dock_id in self.zoom_links:
                continue
            self.zoom_links[dock.dock_id] = ZoomLink(
                source.plot, dock.plot, dock.plot.config.zoom_xy, self
            )

    def _unlink_zooms(self, closed: PlotDock) -> None:
        link = self.zoom_links.pop(closed.dock_id, None)
        if link is not None:
            link.remove()
            link.deleteLater()
        for zoom_id, link in list(self.zoom_links.items()):
            if link.source is closed.plot:  # the zoom graph stays, as an ordinary graph
                del self.zoom_links[zoom_id]
                link.zoom.config.zoom_of = ""
                link.remove()
                link.deleteLater()

    def _split_menu_extension(self, dock: PlotDock) -> Callable[..., None]:
        def extend(menu: QMenu, *_args: object) -> None:
            menu.addAction(
                tr(Msg.MENU_SPLIT_RIGHT),
                partial(self.split_plot, dock, Qt.Orientation.Horizontal),
            )
            menu.addAction(
                tr(Msg.MENU_SPLIT_DOWN), partial(self.split_plot, dock, Qt.Orientation.Vertical)
            )
            menu.addAction(tr(Msg.MENU_ZOOM_PLOT), partial(self.zoom_plot, dock, False))
            menu.addAction(tr(Msg.MENU_ZOOM_XY_PLOT), partial(self.zoom_plot, dock, True))

        return extend

    def _raise_dock(self, dock_id: str) -> None:
        for dock in self.plot_docks:
            if dock.dock_id == dock_id:
                dock.unstash()
                if dock.plot_window is not None:
                    dock.plot_window.raise_()
                    dock.plot_window.activateWindow()
                else:
                    dock.show()
                    dock.raise_()
                self._set_current(dock)

    def _set_current(self, dock: PlotDock | None) -> None:
        if dock is self.current_dock:
            return
        previous = self.current_dock
        if previous is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                previous.plot.subplots[0].view_box.sigXRangeChanged.disconnect(
                    self._update_view_band
                )
        self.current_dock = dock
        if dock is not None:
            dock.plot.subplots[0].view_box.sigXRangeChanged.connect(self._update_view_band)
        self._update_view_band()
        self.measure_panel.set_dock(dock)
        self.toolbox.set_dock(dock)

    def _on_dock_closed(self, dock: PlotDock) -> None:
        self.history.commit()
        if dock in self.plot_docks:
            self.plot_docks.remove(dock)
        self.views.forget_dock(dock.dock_id)
        self._update_shelf()
        self._unlink_zooms(dock)
        self.x_sync.unregister(dock.plot)
        self.annotations.unregister_plot(dock.plot)
        if self.current_dock is dock:
            self._set_current(self._last_shown_plot())
        self.plot_area.removeDockWidget(dock)
        dock.deleteLater()
        self.schedule_modified_check()
        self.history.rebase()

    def close_all_plots(self) -> None:
        for dock in list(self.plot_docks):
            dock.close_plot()
        self.close_indicator_panels()

    def tile_plots(self) -> None:
        """Arrange all graphs in a grid (columns first); stored ones stay in the shelf."""
        docks = [d for d in self.plot_docks if not d.stored]
        if not docks:
            return
        cols = math.ceil(math.sqrt(len(docks)))
        for dock in docks:
            dock.setFloating(False)
            self.plot_area.removeDockWidget(dock)
        columns = [docks[c::cols] for c in range(cols)]
        heads = [col[0] for col in columns]
        self.plot_area.addDockWidget(Qt.DockWidgetArea.TopDockWidgetArea, heads[0])
        for prev, head in itertools.pairwise(heads):
            self.plot_area.splitDockWidget(prev, head, Qt.Orientation.Horizontal)
        for col in columns:
            for prev, dock in itertools.pairwise(col):
                self.plot_area.splitDockWidget(prev, dock, Qt.Orientation.Vertical)
        for dock in docks:
            dock.show()

    def _on_missing_series(self, missing: list[str]) -> None:
        for series_id in missing:
            self.statusBar().showMessage(
                tr(Msg.STATUS_MISSING_SERIES).format(series_id=series_id), 5000
            )

    # -- import ---------------------------------------------------------------------------

    def open_files(self, paths: Iterable[str | Path], interactive: bool = True) -> None:
        """Import CSV files. ``interactive`` shows the import dialog for each file."""
        for path in paths:
            path = Path(path)
            try:
                request = self._import_request(path, interactive)
                if request is None:
                    continue
                settings, alias = request
                alias = self.session.unique_alias(alias)
                dataset = run_with_progress(
                    self,
                    tr(Msg.PROGRESS_IMPORT).format(name=path.name),
                    partial(_load, path, settings, alias),
                )
            except CsvImportCancelled:
                continue
            except CsvImportError as exc:
                self._import_error(path, exc)
                continue
            self.history.commit()  # edits made before opening stay undoable
            self.session.add_dataset(dataset)  # may load its companion annotations…
            self.history.rebase()  # …which are not an undoable edit
            self._push_recent(KEY_RECENT_FILES, path)
            message = tr(Msg.STATUS_LOADED).format(
                alias=dataset.alias,
                count=len(dataset.series),
                points=dataset.point_count,
            )
            if dataset.skipped_rows:
                message += tr(Msg.STATUS_SKIPPED).format(count=dataset.skipped_rows)
            self.statusBar().showMessage(message, 5000)
            if interactive:
                self._warn_skipped_rows(path, dataset)

    def _import_request(
        self, path: Path, interactive: bool
    ) -> tuple[ImportSettings | None, str] | None:
        """Settings and alias for ``path``; ``None`` if the user cancelled the dialog."""
        if not interactive:
            return None, default_alias(path)
        preview = analyze(path)
        dialog = ImportDialog(path, default_alias(path), preview, self)
        if dialog.exec() != ImportDialog.DialogCode.Accepted:
            return None
        return dialog.settings(), dialog.alias() or default_alias(path)

    def _warn_skipped_rows(self, path: Path, dataset: Dataset) -> None:
        """Rows dropped because their time is unreadable: never lose data silently."""
        if dataset.skipped_rows:
            QMessageBox.warning(
                self,
                tr(Msg.IMPORT_SKIPPED_TITLE),
                tr(Msg.IMPORT_SKIPPED_TEXT).format(path=path, count=dataset.skipped_rows),
            )

    def _import_error(self, path: Path, exc: Exception) -> None:
        details = error_details(exc)
        log.error("Import failed for %s: %s\n%s", path, exc, details)
        box = QMessageBox(
            QMessageBox.Icon.Warning,
            tr(Msg.IMPORT_ERROR_TITLE),
            tr(Msg.IMPORT_ERROR_TEXT).format(path=path, error=exc),
            QMessageBox.StandardButton.Ok,
            self,
        )
        box.setDetailedText(details)  # « Afficher les détails… »: what to send with a bug report
        box.exec()

    def reload_all(self) -> None:
        """Re-read every file with its import settings; graphs are kept."""
        count = 0
        for dataset in self.session.datasets:
            if dataset.path is None:
                continue
            try:
                fresh = run_with_progress(
                    self,
                    tr(Msg.PROGRESS_RELOAD).format(name=dataset.path.name),
                    partial(_load, dataset.path, dataset.import_settings, dataset.alias),
                )
            except CsvImportCancelled:
                continue
            except CsvImportError as exc:
                self._import_error(dataset.path, exc)
                continue
            self.session.replace_data(dataset.alias, fresh)
            count += 1
            self._warn_skipped_rows(dataset.path, fresh)
        self.statusBar().showMessage(tr(Msg.STATUS_RELOADED).format(count=count), 5000)

    def _on_series_data_changed(self, _alias: str) -> None:
        for dock in self.plot_docks:
            dock.plot.refresh_data()
        for item in self.shelf.items:
            item.dock.forget_thumbnail()
        self.shelf.refresh_thumbnails()

    def _refresh_all_plots(self) -> None:
        for dock in self.plot_docks:
            dock.plot.apply_config(dock.plot.config)

    def _on_open(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr(Msg.OPEN_DIALOG_TITLE), "", tr(Msg.OPEN_DIALOG_FILTER)
        )
        self.open_files(paths)

    # -- derived series -------------------------------------------------------------------

    def new_derived_series(self, preselected: list[str] | None = None) -> None:
        ids = preselected if preselected is not None else self.series_tree.selected_series_ids()
        dialog = DerivedDialog(self.session, preselected=ids, parent=self)
        if dialog.exec() == DerivedDialog.DialogCode.Accepted:
            self._store_derived(dialog.config())

    def edit_derived_series(self, name: str) -> None:
        config = self.session.derived_config(name)
        if config is None:
            return
        dialog = DerivedDialog(self.session, config, parent=self)
        if dialog.exec() == DerivedDialog.DialogCode.Accepted:
            new = dialog.config()
            if new.name != name:
                self.session.remove_derived(name)
            self._store_derived(new)

    def _store_derived(self, config: DerivedSeriesConfig) -> None:
        try:
            self.session.add_derived(config)
        except FormulaError as exc:
            QMessageBox.warning(self, tr(Msg.DERIVED_TITLE), str(exc))

    def _on_tree_menu(self, series_ids: list[str], global_pos: QPoint) -> None:
        self.build_tree_menu(series_ids).exec(global_pos)

    def build_tree_menu(self, series_ids: list[str]) -> QMenu:
        menu = QMenu(self)
        menu.addAction(
            tr(Msg.ACTION_NEW_DERIVED), partial(self.new_derived_series, list(series_ids))
        )
        if len(series_ids) == 1:
            series_id = series_ids[0]
            menu.addAction(
                tr(Msg.ACTION_RENAME_SERIES), partial(self.series_tree.edit_series, series_id)
            )
            alias, _, name = series_id.partition("/")
            if alias == DERIVED_ALIAS:
                menu.addSeparator()
                menu.addAction(tr(Msg.ACTION_EDIT_DERIVED), partial(self.edit_derived_series, name))
                menu.addAction(
                    tr(Msg.ACTION_DELETE_DERIVED), partial(self.session.remove_derived, name)
                )
        indicators = menu.addMenu(tr(Msg.MENU_ADD_TO_INDICATORS))
        for dock in self.indicator_docks:
            indicators.addAction(
                dock.windowTitle(), partial(self._add_to_indicators, list(series_ids), dock)
            )
        indicators.addAction(
            tr(Msg.ACTION_NEW_INDICATORS_PANEL),
            partial(self._add_to_indicators, list(series_ids), None),
        )
        aliases = dict.fromkeys(sid.partition("/")[0] for sid in series_ids)
        files = [a for a in aliases if a != DERIVED_ALIAS and self.session.dataset(a)]
        if files:
            menu.addSeparator()
            for alias in files:
                menu.addAction(
                    tr(Msg.ACTION_REPLACE_FILE).format(alias=self.session.dataset_label(alias)),
                    partial(self._on_replace_file, alias),
                )
            for alias in files:
                menu.addAction(
                    tr(Msg.ACTION_CLOSE_FILE).format(alias=self.session.dataset_label(alias)),
                    partial(self.close_dataset, alias),
                )
        return menu

    # -- closing files / new project ------------------------------------------------------

    def _fill_close_file_menu(self) -> None:
        menu = self.close_file_menu
        menu.clear()
        for dataset in self.session.file_datasets:
            action = menu.addAction(
                tr(Msg.ACTION_CLOSE_FILE).format(alias=self.session.dataset_label(dataset.alias)),
                partial(self.close_dataset, dataset.alias),
            )
            if dataset.path is not None:
                action.setStatusTip(str(dataset.path))

    def _fill_replace_file_menu(self) -> None:
        menu = self.replace_file_menu
        menu.clear()
        if not self.session.file_datasets:
            menu.addAction(tr(Msg.RECENT_EMPTY)).setEnabled(False)
        for dataset in self.session.file_datasets:
            action = menu.addAction(
                tr(Msg.ACTION_REPLACE_FILE).format(alias=self.session.dataset_label(dataset.alias)),
                partial(self._on_replace_file, dataset.alias),
            )
            if dataset.path is not None:
                action.setStatusTip(str(dataset.path))

    def _on_replace_file(self, alias: str) -> None:
        dataset = self.session.dataset(alias)
        if dataset is None:
            return
        start = str(dataset.path.parent) if dataset.path is not None else ""
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr(Msg.REPLACE_PICK_FILE).format(alias=self.session.dataset_label(alias)),
            start,
            tr(Msg.OPEN_DIALOG_FILTER),
        )
        if path:
            self.replace_file(alias, path)

    def replace_file(self, alias: str, path: str | Path, interactive: bool = True) -> bool:
        """Show another CSV file of the same structure in place of ``alias``.

        Same alias and import settings, so every graph, scale, curve and derived series
        stays as it is; only the displayed name follows the file
        (``dataset_label``), and the annotations follow the files (companion files).
        """
        dataset = self.session.dataset(alias)
        if dataset is None:
            return False
        path = Path(path)
        settings = copy.deepcopy(dataset.import_settings)
        try:
            fresh = run_with_progress(
                self,
                tr(Msg.PROGRESS_IMPORT).format(name=path.name),
                partial(_load, path, settings, alias),
            )
        except CsvImportCancelled:
            return False
        except CsvImportError as exc:
            if interactive:
                self._import_error(path, exc)
            else:
                log.error("Import failed for %s: %s", path, exc)
            return False
        old_label = self.session.dataset_label(alias)
        self.history.commit()
        self._flush_companions()  # the old file keeps its annotations
        self.session.replace_data(alias, fresh)
        self.session.swap_companion(alias)
        self._companion_timer.stop()
        self.history.rebase()  # changing the data cannot be undone
        self._push_recent(KEY_RECENT_FILES, path)
        self.schedule_modified_check()
        self.statusBar().showMessage(
            tr(Msg.STATUS_FILE_REPLACED).format(alias=old_label, name=path.name), 5000
        )
        missing = self.session.missing_series(
            {c.series_id for d in self.plot_docks for c in d.plot.config.all_curves()}
        )
        if missing and interactive:
            QMessageBox.information(
                self,
                tr(Msg.LAYOUT_MISSING_SERIES_TITLE),
                tr(Msg.LAYOUT_MISSING_SERIES_TEXT).format(ids="\n".join(missing)),
            )
        if interactive:
            self._warn_skipped_rows(path, fresh)
        return True

    def _flush_companions(self) -> None:
        """Write pending annotation changes next to the CSV files now."""
        self._companion_timer.stop()
        self.session.save_companions()

    def _drop_dataset(self, alias: str) -> None:
        """Remove ``alias``: its curves, its annotations (kept in the companion file)."""
        prefix = f"{alias}/"
        for dock in self.plot_docks:
            for index, sub in enumerate(dock.plot.config.subplots):
                for curve in list(sub.curves):
                    if curve.series_id.startswith(prefix):
                        dock.plot.remove_curve(curve.series_id, index)
        store = self.session.annotations
        for ann in store.for_dataset(alias):
            store.remove(ann.id)
        self.session.remove_dataset(alias)

    def close_dataset(self, alias: str) -> None:
        """Unload a CSV file (its annotations stay saved next to it)."""
        if self.session.dataset(alias) is None:
            return
        label = self.session.dataset_label(alias)
        self.history.commit()
        self._flush_companions()
        self._drop_dataset(alias)
        self._companion_timer.stop()  # the file is gone: nothing more to write for it
        self.history.rebase()  # unloading data cannot be undone
        self.schedule_modified_check()
        self.statusBar().showMessage(tr(Msg.STATUS_FILE_CLOSED).format(alias=label), 5000)

    def new_project(self) -> bool:
        """Close every file and graph, start an untitled project. False = cancelled.

        The next start opens on this empty project (the last project is no longer reopened).
        """
        if not self.maybe_save():
            return False
        self._clear_project()
        self.settings.remove(KEY_LAST_LAYOUT)
        self.new_plot()
        self.mark_saved()
        self.history.reset()
        return True

    def _clear_project(self) -> None:
        """Close every graph and file; derived series and annotations are forgotten."""
        self._flush_companions()
        for dock in list(self.plot_docks):
            dock.close_plot()
        self.close_indicator_panels()
        self.views.set_views([])
        for dataset in self.session.file_datasets:
            self._drop_dataset(dataset.alias)
        self.session.set_derived([])
        self.session.annotations.clear()
        self._companion_timer.stop()
        self.layout_path = None
        self._plot_counter = 0

    # -- export ---------------------------------------------------------------------------

    def _require_plot(self) -> PlotDock | None:
        if self.current_dock is None:
            QMessageBox.information(self, tr(Msg.EXPORT_ERROR_TITLE), tr(Msg.EXPORT_NO_PLOT))
        return self.current_dock

    def export_plot_image(self, path: str | Path, dock: PlotDock | None = None) -> Path:
        """PNG or SVG (by extension) of a graph, annotations and secondary axes included."""
        dock = dock or self.current_dock
        if dock is None:
            raise ValueError("no graph")
        path = Path(path)
        if path.suffix.lower() == ".svg":
            # pyqtgraph's SVGExporter cannot parse the SVG paths written by recent Qt
            # versions: render the view through Qt's own SVG generator instead.
            _render_svg(dock.plot, path)
        else:
            # The whole scene: secondary ViewBoxes are top-level scene items.
            pyqtgraph.exporters.ImageExporter(dock.plot.scene()).export(str(path))
        return path

    def export_window_image(self, path: str | Path) -> Path:
        """PNG or SVG of the whole graph area."""
        path = Path(path)
        if path.suffix.lower() == ".svg":
            _render_svg(self.plot_area, path)
        else:
            self.plot_area.grab().save(str(path))
        return path

    def copy_plot_image(self) -> None:
        dock = self._require_plot()
        if dock is not None:
            QApplication.clipboard().setImage(dock.plot.grab().toImage())
            self.statusBar().showMessage(tr(Msg.EXPORT_COPIED), 5000)

    def _ask_image_path(self) -> Path | None:
        path, selected = QFileDialog.getSaveFileName(
            self, tr(Msg.ACTION_EXPORT_PLOT_IMAGE), "", tr(Msg.IMAGE_FILTER)
        )
        if not path:
            return None
        result = Path(path)
        if result.suffix.lower() not in (".png", ".svg"):
            result = result.with_suffix(".svg" if "svg" in selected.lower() else ".png")
        return result

    def _on_export_plot_image(self) -> None:
        if self._require_plot() is None or (path := self._ask_image_path()) is None:
            return
        self._report_export(lambda: self.export_plot_image(path))

    def _on_export_window_image(self) -> None:
        path = self._ask_image_path()
        if path is not None:
            self._report_export(lambda: self.export_window_image(path))

    def _report_export(self, action: Callable[[], Path]) -> None:
        try:
            path = action()
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr(Msg.EXPORT_ERROR_TITLE), str(exc))
            return
        self.statusBar().showMessage(tr(Msg.EXPORT_IMAGE_DONE).format(path=path), 5000)

    def export_ranges(self, dock: PlotDock) -> list[tuple[str, float, float]]:
        """Visible range, A/B cursors, selected region: from the least to the most specific."""
        lo, hi = dock.plot.x_range()
        ranges = [(tr(Msg.EXPORT_RANGE_VIEW), lo, hi)]
        if dock.cursors.enabled:
            a, b = sorted((dock.cursors.a, dock.cursors.b))
            ranges.append((tr(Msg.EXPORT_RANGE_AB), a, b))
        layer = dock.plot.annotation_layer
        if layer is not None and layer.selected_id:
            ann = self.session.annotations.get(layer.selected_id)
            if ann is not None and ann.kind == "region":
                ranges.append((f"{tr(Msg.EXPORT_RANGE_REGION)} « {ann.text} »", ann.x, ann.x2))
        return ranges

    def _on_export_csv(self) -> None:
        dock = self._require_plot()
        if dock is None:
            return
        curves = dock.plot.config.all_curves()
        dialog = ExportCsvDialog(
            self.export_ranges(dock),
            [(dock.plot.series_label(c), c.series_id, c.visible) for c in curves],
            self,
        )
        if dialog.exec() != ExportCsvDialog.DialogCode.Accepted:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, tr(Msg.EXPORT_CSV_TITLE), "", tr(Msg.CSV_FILTER)
        )
        if not path:
            return
        series = [s for sid in dialog.series_ids() if (s := self.session.get_series(sid))]
        x0, x1 = dialog.interval()
        try:
            rows = export_csv(path, series, x0, x1, dialog.options())
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, tr(Msg.EXPORT_ERROR_TITLE), str(exc))
            return
        self.statusBar().showMessage(tr(Msg.EXPORT_DONE).format(rows=rows, path=path), 5000)

    # -- recent files ---------------------------------------------------------------------

    def recent(self, key: str) -> list[str]:
        value = self.settings.value(key, [])
        if isinstance(value, str):  # QSettings returns a str for one-element lists
            return [value]
        if isinstance(value, list):
            return [str(v) for v in value]
        return []

    def _push_recent(self, key: str, path: str | Path) -> None:
        path = str(Path(path).resolve())
        items = [path] + [p for p in self.recent(key) if p != path]
        self.settings.setValue(key, items[:MAX_RECENT])

    def _fill_recent(self, menu: QMenu, key: str) -> None:
        menu.clear()
        items = self.recent(key)
        if not items:
            menu.addAction(tr(Msg.RECENT_EMPTY)).setEnabled(False)
        for path in items:
            if key == KEY_RECENT_FILES:
                menu.addAction(path, partial(self.open_files, [path]))
            elif key == KEY_RECENT_TEMPLATES:
                menu.addAction(path, partial(self._on_apply_template, path))
            else:
                menu.addAction(path, partial(self._open_recent_layout, path))

    # -- layouts --------------------------------------------------------------------------

    def current_layout(self) -> Layout:
        """Snapshot of the session: what is on screen is what gets saved."""
        return Layout(
            datasets=[
                DatasetRef(
                    ds.alias,
                    str(ds.path),
                    copy.deepcopy(ds.import_settings),
                    ds.named_after_file,
                )
                for ds in self.session.datasets
                if ds.path is not None and ds.import_settings is not None
            ],
            docks=[
                DockConfig(
                    d.dock_id,
                    d.windowTitle(),
                    copy.deepcopy(d.plot.config),
                    detached=d.detached,
                    window_geometry=(
                        bytes(d.plot_window.saveGeometry().toBase64().data()).decode("ascii")
                        if d.plot_window is not None
                        else ""
                    ),
                    stored=d.stored,
                    zoom_range=(list(d.plot.x_range()) if d.dock_id in self.zoom_links else None),
                    zoom_y_ranges=self._zoom_y_ranges(d),
                )
                for d in self.plot_docks
            ],
            indicator_docks=[
                IndicatorDockConfig(
                    d.dock_id,
                    d.windowTitle(),
                    d.panel.config_copy(),
                    detached=d.detached,
                    window_geometry=(
                        bytes(d.plot_window.saveGeometry().toBase64().data()).decode("ascii")
                        if d.plot_window is not None
                        else ""
                    ),
                    stored=d.stored,
                )
                for d in self.indicator_docks
            ],
            dock_state=bytes(self.plot_area.saveState().toBase64().data()).decode("ascii"),
            window_state=bytes(self.saveState().toBase64().data()).decode("ascii"),
            annotations=self.session.annotations.all(),
            derived=[c.to_dict() for c in self.session.derived],
            views=copy.deepcopy(self.views.views),
        )

    def save_layout(self, path: str | Path) -> Path:
        path = with_layout_suffix(path)
        layout = self.current_layout()
        layout.save(path)
        self.layout_path = path
        self.mark_saved(layout)
        self._push_recent(KEY_RECENT_LAYOUTS, path)
        self.settings.setValue(KEY_LAST_LAYOUT, str(path.resolve()))
        self.statusBar().showMessage(tr(Msg.STATUS_LAYOUT_SAVED).format(path=path), 5000)
        return path

    def load_layout(
        self,
        path: str | Path,
        file_overrides: Iterable[str | Path] = (),
        interactive: bool = True,
    ) -> list[str]:
        """Apply a layout. ``file_overrides`` replace the layout's files, in order.

        Missing files/series never block: they are reported. Returns the missing series ids.
        """
        path = Path(path)
        layout = self._read_layout(path, interactive)
        if layout is None:
            return []
        overrides: list[Path | None] = [Path(p) for p in file_overrides]
        if layout.template:
            if not overrides and interactive:
                chosen = self._ask_template_files(layout)
                if chosen is None:
                    return []
                overrides = chosen
            return self._apply_template_layout(layout, path, overrides, interactive)
        self._apply_layout_content(layout, path.parent, overrides, interactive)
        self.session.annotations.merge(layout.annotations)

        self.layout_path = path
        self.mark_saved()
        self.history.reset()
        self._push_recent(KEY_RECENT_LAYOUTS, path)
        self.settings.setValue(KEY_LAST_LAYOUT, str(path.resolve()))
        return self._report_missing(layout, path, interactive)

    def _read_layout(self, path: Path, interactive: bool) -> Layout | None:
        try:
            return Layout.load(path)
        except LayoutError as exc:
            log.error("Cannot load layout %s: %s", path, exc)
            if interactive:
                QMessageBox.warning(
                    self,
                    tr(Msg.LAYOUT_ERROR_TITLE),
                    tr(Msg.LAYOUT_ERROR_TEXT).format(path=path, error=exc),
                )
            return None

    def _apply_layout_content(
        self,
        layout: Layout,
        layout_dir: Path,
        overrides: list[Path | None],
        interactive: bool,
        ask_missing: bool = True,
    ) -> None:
        """Files, derived series, graphs and companion annotations of ``layout``."""
        self._load_layout_datasets(layout, layout_dir, overrides, interactive, ask_missing)
        extra = [p for p in overrides[len(layout.datasets) :] if p is not None]
        if extra:
            self.open_files(extra, interactive=False)
        self.session.set_derived([DerivedSeriesConfig.from_dict(d) for d in layout.derived])
        self._apply_layout_docks(layout)
        self.session.reload_companions()

    def _report_missing(self, layout: Layout, path: Path, interactive: bool) -> list[str]:
        missing = self.session.missing_series(layout.series_ids())
        if missing:
            log.warning("Layout %s: missing series %s", path, ", ".join(missing))
            self.statusBar().showMessage(
                tr(Msg.STATUS_LAYOUT_MISSING).format(count=len(missing)), 10000
            )
            if interactive:
                QMessageBox.information(
                    self,
                    tr(Msg.LAYOUT_MISSING_SERIES_TITLE),
                    tr(Msg.LAYOUT_MISSING_SERIES_TEXT).format(ids="\n".join(missing)),
                )
        else:
            self.statusBar().showMessage(tr(Msg.STATUS_LAYOUT_LOADED).format(name=path.name), 5000)
        return missing

    def _load_layout_datasets(
        self,
        layout: Layout,
        layout_dir: Path,
        overrides: list[Path | None],
        interactive: bool,
        ask_missing: bool = True,
    ) -> None:
        for i, ref in enumerate(layout.datasets):
            source: Path | None
            if i < len(overrides):
                source = overrides[i]  # None: the user chose no file for this one
            elif self.session.dataset(ref.alias) is not None:
                continue  # already loaded under that alias: keep it
            else:
                source = next((p for p in ref.candidate_paths(layout_dir) if p.is_file()), None)
                if source is None and interactive and ask_missing:
                    source = self._ask_replacement(ref)
            if source is None:
                log.warning("Layout dataset %r: file not found (%s)", ref.alias, ref.path)
                continue
            try:
                fresh = run_with_progress(
                    self,
                    tr(Msg.PROGRESS_IMPORT).format(name=source.name),
                    partial(_load, source, copy.deepcopy(ref.import_settings), ref.alias),
                )
            except CsvImportCancelled:
                continue
            except CsvImportError as exc:
                if interactive:
                    self._import_error(source, exc)
                else:
                    log.error("Import failed for %s: %s", source, exc)
                continue
            fresh.named_after_file = ref.named_after_file
            loaded = self.session.dataset(ref.alias)
            if loaded is not None:
                loaded.named_after_file = ref.named_after_file
                self.session.replace_data(ref.alias, fresh)
            else:
                self.session.add_dataset(fresh)

    def _ask_replacement(self, ref: DatasetRef) -> Path | None:
        answer = QMessageBox.question(
            self,
            tr(Msg.LAYOUT_MISSING_FILE_TITLE),
            tr(Msg.LAYOUT_MISSING_FILE_TEXT).format(alias=ref.alias, path=ref.path),
        )
        if answer != QMessageBox.StandardButton.Yes:
            return None
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr(Msg.LAYOUT_PICK_FILE).format(alias=ref.alias),
            "",
            tr(Msg.OPEN_DIALOG_FILTER),
        )
        return Path(path) if path else None

    def _apply_layout_docks(self, layout: Layout) -> None:
        for dock in list(self.plot_docks):
            dock.close_plot()
        self.close_indicator_panels()
        for dock_cfg in layout.docks:
            self.new_plot(copy.deepcopy(dock_cfg.plot), dock_cfg.dock_id, dock_cfg.title)
        for ind_cfg in layout.indicator_docks:
            self.new_indicator_panel(copy.deepcopy(ind_cfg.panel), ind_cfg.dock_id, ind_cfg.title)
        if layout.dock_state:
            self.plot_area.restoreState(QByteArray.fromBase64(layout.dock_state.encode("ascii")))
        if layout.window_state:
            self.restoreState(QByteArray.fromBase64(layout.window_state.encode("ascii")))
        by_id: dict[str, DetachableDock] = {
            d.dock_id: d for d in [*self.plot_docks, *self.indicator_docks]
        }
        windows = [(d.dock_id, d.detached, d.window_geometry) for d in layout.docks]
        windows += [(d.dock_id, d.detached, d.window_geometry) for d in layout.indicator_docks]
        for dock_id, is_detached, geometry in windows:
            detached = by_id.get(dock_id)
            if detached is not None and is_detached:
                detached.detach()
                if geometry:
                    detached.window_widget().restoreGeometry(
                        QByteArray.fromBase64(geometry.encode("ascii"))
                    )
        for dock in self.plot_docks:
            dock.plot.restore_ranges()  # fixed scales kept, automatic ones fit the new data
        plots = {d.dock_id: d for d in self.plot_docks}
        for dock_cfg in layout.docks:
            zoom = plots.get(dock_cfg.dock_id)
            if zoom is None or zoom.dock_id not in self.zoom_links:
                continue
            for sub, (y_lo, y_hi) in zip(
                zoom.plot.subplots, dock_cfg.zoom_y_ranges or [], strict=False
            ):
                if y_hi > y_lo:
                    sub.view_box.setYRange(y_lo, y_hi, padding=0)
            if dock_cfg.zoom_range:
                lo, hi = dock_cfg.zoom_range
                if hi > lo:
                    zoom.plot.subplots[0].view_box.setXRange(lo, hi, padding=0)
        stored = [d.dock_id for d in layout.docks if d.stored]
        stored += [d.dock_id for d in layout.indicator_docks if d.stored]
        for dock_id in stored:
            if dock_id in by_id:
                by_id[dock_id].stash()
        self.views.set_views(copy.deepcopy(layout.views))

    def _zoom_y_ranges(self, dock: PlotDock) -> list[list[float]] | None:
        link = self.zoom_links.get(dock.dock_id)
        if link is None or not link.xy:
            return None
        return [[float(v) for v in sub.view_box.viewRange()[1]] for sub in dock.plot.subplots]

    def _update_undo_actions(self) -> None:
        history = self.history
        stack = history.stack
        self.undo_action.setEnabled(history.can_undo())
        self.redo_action.setEnabled(stack.canRedo())
        self.undo_action.setText(
            tr(Msg.ACTION_UNDO_TEXT).format(text=stack.undoText())
            if stack.canUndo()
            else tr(Msg.ACTION_UNDO)
        )
        self.redo_action.setText(
            tr(Msg.ACTION_REDO_TEXT).format(text=stack.redoText())
            if stack.canRedo()
            else tr(Msg.ACTION_REDO)
        )

    def _on_edit_menu(self) -> None:
        self.history.commit()  # show the pending edit's text in the menu
        self._update_undo_actions()

    # -- theme ----------------------------------------------------------------------------

    def theme_mode(self) -> str:
        mode = str(self.settings.value(KEY_THEME, "light"))
        return mode if mode in ("light", "dark", "system") else "light"

    def _check_theme_action(self, mode: str) -> None:
        for action in self.theme_actions.actions():
            action.setChecked(action.data() == mode)

    def set_theme(self, mode: str) -> None:
        """Light, dark or system theme: style, palette and every graph."""
        app = QApplication.instance()
        if isinstance(app, QApplication):
            theme.apply_theme(app, mode)
        self.settings.setValue(KEY_THEME, mode)
        self._check_theme_action(mode)
        for dock in self.plot_docks:
            # Same config re-applied: picks the new default colours (background, axes,
            # legend, cursor labels) and rebuilds the items that depend on them.
            dock.plot.update_config(copy.deepcopy(dock.plot.config))
        self.time_bar.timeline.update()
        self.annotation_toolbar.refresh_icons()
        self.toolbox.refresh_icons()

    def set_antialias(self, enabled: bool) -> None:
        """Smooth curves (antialiasing) on every graph; remembered."""
        self.settings.setValue(KEY_ANTIALIAS, enabled)
        pg.setConfigOptions(antialias=enabled)
        for dock in self.plot_docks:
            dock.plot.set_antialias(enabled)
        if self.antialias_action.isChecked() != enabled:
            self.antialias_action.setChecked(enabled)

    def set_smooth_text(self, enabled: bool) -> None:
        """macOS-like text on Windows; remembered."""
        self.settings.setValue(KEY_SMOOTH_TEXT, enabled)
        app = QApplication.instance()
        if isinstance(app, QApplication):
            theme.set_smooth_text(app, enabled)
        if self.smooth_text_action.isChecked() != enabled:
            self.smooth_text_action.setChecked(enabled)

    def _on_system_colors_changed(self, *_args: object) -> None:
        if self.theme_mode() == "system":
            self.set_theme("system")

    def _initial_panel_sizes(self) -> None:
        """Side panels narrow, the measure panel short: most of the room for the graphs."""
        self.resizeDocks(
            [self.series_tree_dock, self.toolbox_dock], [250, 310], Qt.Orientation.Horizontal
        )
        self.resizeDocks([self.measure_dock], [170], Qt.Orientation.Vertical)
        self.resizeDocks(
            [self.series_tree_dock, self.annotation_dock], [380, 220], Qt.Orientation.Vertical
        )

    def detach_current_plot(self) -> None:
        if self.current_dock is not None:
            self.current_dock.detach()

    def full_screen_current_plot(self) -> None:
        if self.current_dock is not None:
            self.current_dock.toggle_full_screen()

    def _open_recent_layout(self, path: str) -> None:
        if self.maybe_save():
            self.load_layout(path)

    def _on_open_layout(self) -> None:
        if not self.maybe_save():
            return
        path, _ = QFileDialog.getOpenFileName(
            self, tr(Msg.LAYOUT_OPEN_TITLE), "", tr(Msg.LAYOUT_FILTER)
        )
        if path:
            self.load_layout(path)

    # -- templates ------------------------------------------------------------------------

    def save_template(self, path: str | Path) -> Path:
        """Save the view without its data (see :meth:`Layout.as_template`)."""
        path = with_layout_suffix(path, TEMPLATE_SUFFIX)
        self.current_layout().as_template().save(path)
        self._push_recent(KEY_RECENT_TEMPLATES, path)
        self.statusBar().showMessage(tr(Msg.STATUS_TEMPLATE_SAVED).format(path=path), 5000)
        return path

    def apply_template(
        self,
        path: str | Path,
        files: Iterable[str | Path | None] | None = None,
        interactive: bool = True,
    ) -> list[str]:
        """Rebuild the template's view on ``files`` (one per template file, in order).

        ``files=None``: the files are asked for (interactive) or none is loaded. The result is
        a new, untitled project. Returns the missing series ids.
        """
        path = Path(path)
        layout = self._read_layout(path, interactive)
        if layout is None:
            return []
        if files is None:
            chosen = self._ask_template_files(layout) if interactive else []
            if chosen is None:
                return []
        else:
            chosen = [Path(p) if p is not None else None for p in files]
        return self._apply_template_layout(layout, path, chosen, interactive)

    def _ask_template_files(self, layout: Layout) -> list[Path | None] | None:
        """One file per dataset of the template; ``None`` if the user chose none at all."""
        chosen: list[Path | None] = []
        count = len(layout.datasets)
        for index, ref in enumerate(layout.datasets, 1):
            path, _ = QFileDialog.getOpenFileName(
                self,
                tr(Msg.TEMPLATE_PICK_FILE).format(alias=ref.alias, index=index, count=count),
                "",
                tr(Msg.OPEN_DIALOG_FILTER),
            )
            chosen.append(Path(path) if path else None)
        if count and not any(chosen):
            return None
        return chosen

    def _apply_template_layout(
        self, layout: Layout, path: Path, files: list[Path | None], interactive: bool
    ) -> list[str]:
        self._clear_project()
        overrides = files + [None] * (len(layout.datasets) - len(files))
        self._apply_layout_content(layout, path.parent, overrides, interactive, ask_missing=False)
        if not self.plot_docks:
            self.new_plot()
        self.layout_path = None  # a new project: saving must not overwrite the template
        self.mark_saved()
        self.history.reset()
        self._push_recent(KEY_RECENT_TEMPLATES, path)
        missing = self._report_missing(layout, path, interactive)
        if not missing:
            self.statusBar().showMessage(
                tr(Msg.STATUS_TEMPLATE_APPLIED).format(name=path.name), 5000
            )
        return missing

    def _on_save_template(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, tr(Msg.TEMPLATE_SAVE_TITLE), "", tr(Msg.TEMPLATE_FILTER)
        )
        if not path:
            return
        try:
            self.save_template(path)
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr(Msg.LAYOUT_ERROR_TITLE),
                tr(Msg.LAYOUT_SAVE_ERROR_TEXT).format(path=path, error=exc),
            )

    def _on_apply_template(self, path: str | None = None) -> None:
        if not self.maybe_save():
            return
        if not path:
            path, _ = QFileDialog.getOpenFileName(
                self, tr(Msg.TEMPLATE_OPEN_TITLE), "", tr(Msg.TEMPLATE_FILTER)
            )
        if path:
            self.apply_template(path)

    def _on_save_layout(self) -> bool:
        if self.layout_path is None:
            return self._on_save_layout_as()
        return self._save_layout_reporting(self.layout_path)

    def _on_save_layout_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(
            self, tr(Msg.LAYOUT_SAVE_TITLE), "", tr(Msg.LAYOUT_FILTER)
        )
        return bool(path) and self._save_layout_reporting(Path(path))

    def _save_layout_reporting(self, path: Path) -> bool:
        try:
            self.save_layout(path)
        except OSError as exc:
            QMessageBox.warning(
                self,
                tr(Msg.LAYOUT_ERROR_TITLE),
                tr(Msg.LAYOUT_SAVE_ERROR_TEXT).format(path=path, error=exc),
            )
            return False
        return True

    # -- unsaved changes ------------------------------------------------------------------

    def _snapshot(self, layout: Layout | None = None) -> str:
        """What a save would write, minus the window geometry (moving docks is not a change)."""
        data = (layout or self.current_layout()).to_dict()
        data.pop("dock_state", None)
        data.pop("window_state", None)
        for dock in [*data.get("docks", []), *data.get("indicator_docks", [])]:
            dock.pop("window_geometry", None)  # moving a detached window is not a change
            dock.pop("zoom_range", None)  # neither is panning a zoom graph
            dock.pop("zoom_y_ranges", None)
        return json.dumps(data, sort_keys=True, default=str)

    def mark_saved(self, layout: Layout | None = None) -> None:
        self._dirty_timer.stop()
        self._saved_snapshot = self._snapshot(layout)
        self.update_modified()

    def schedule_modified_check(self, *_args: object) -> None:
        self._dirty_timer.start()

    def is_modified(self) -> bool:
        return self._snapshot() != self._saved_snapshot

    def update_modified(self) -> None:
        name = self.layout_path.name if self.layout_path else tr(Msg.UNTITLED_PROJECT)
        self.setWindowTitle(tr(Msg.WINDOW_TITLE).format(name=name))
        self.setWindowModified(self.is_modified())

    def maybe_save(self) -> bool:
        """Before closing the project: offer to save it. False = the user cancelled."""
        if not self.confirm_unsaved or not self.is_modified():
            return True
        name = self.layout_path.name if self.layout_path else tr(Msg.UNTITLED_PROJECT)
        buttons = (
            QMessageBox.StandardButton.Save
            | QMessageBox.StandardButton.Discard
            | QMessageBox.StandardButton.Cancel
        )
        answer = QMessageBox.question(
            self,
            tr(Msg.UNSAVED_TITLE),
            tr(Msg.UNSAVED_TEXT).format(name=name),
            buttons,
            QMessageBox.StandardButton.Save,
        )
        if answer == QMessageBox.StandardButton.Save:
            return self._on_save_layout()
        return answer == QMessageBox.StandardButton.Discard

    def restore_last_layout(self) -> bool:
        """Startup: reload the last saved/opened layout, without dialogs."""
        last = self.settings.value(KEY_LAST_LAYOUT, "")
        if last and Path(str(last)).is_file():
            self.load_layout(str(last), interactive=False)
            return True
        return False

    # -- drop of CSV files on the window --------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls() and _csv_paths(event.mimeData().urls()):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = _csv_paths(event.mimeData().urls())
        if paths:
            event.acceptProposedAction()
            self.open_files(paths)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.presentation.stop()  # save the project as it was, not the slide on screen
        if not self.maybe_save():
            event.ignore()
            return
        log.debug("Main window closing")
        if self._companion_timer.isActive():
            self._companion_timer.stop()
            self.session.save_companions()
        for dock in [*self.plot_docks, *self.indicator_docks]:
            dock.hide_window()  # detached graphs close with the main window (else the app lives on)
        super().closeEvent(event)
