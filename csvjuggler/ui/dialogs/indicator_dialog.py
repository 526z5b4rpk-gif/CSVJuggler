"""Settings of one indicator (label, kind, scale, ON/OFF, alarms)."""

from __future__ import annotations

import copy

import numpy as np
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from csvjuggler.data.series import Series
from csvjuggler.i18n import Msg, tr
from csvjuggler.model.indicator import INDICATOR_KINDS, IndicatorConfig
from csvjuggler.ui.indicators import KIND_NAMES
from csvjuggler.ui.widgets import ColorButton, DisposableDialog

BIG = 1e300


def _spin(value: float, parent: QWidget) -> QDoubleSpinBox:
    spin = QDoubleSpinBox(parent)
    spin.setRange(-BIG, BIG)
    spin.setDecimals(6)
    spin.setValue(value)
    return spin


class IndicatorDialog(DisposableDialog):
    def __init__(
        self, config: IndicatorConfig, series: Series | None, parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr(Msg.INDICATOR_DIALOG_TITLE))
        self._config = copy.deepcopy(config)
        self._series = series
        default_name = series.label if series is not None else config.series_id

        self.label_edit = QLineEdit(config.label or "", self)
        self.label_edit.setPlaceholderText(default_name)
        self.kind_combo = QComboBox(self)
        for kind in INDICATOR_KINDS:
            self.kind_combo.addItem(tr(KIND_NAMES[kind]), kind)
        self.kind_combo.setCurrentIndex(max(0, self.kind_combo.findData(config.kind)))
        self.color_button = ColorButton(config.color, allow_none=True, parent=self)
        same = QPushButton(tr(Msg.INDICATOR_SAME_AS_GRAPH), self)
        same.setToolTip(tr(Msg.TIP_INDICATOR_SAME_AS_GRAPH))
        same.clicked.connect(lambda: self.color_button.set_color(None))
        color_row = QHBoxLayout()
        color_row.addWidget(self.color_button)
        color_row.addWidget(same)
        self.decimals_spin = QSpinBox(self)
        self.decimals_spin.setRange(-1, 12)
        self.decimals_spin.setSpecialValueText(tr(Msg.INDICATOR_AUTO))
        self.decimals_spin.setValue(-1 if config.decimals is None else config.decimals)

        self.min_spin = _spin(config.min, self)
        self.max_spin = _spin(config.max, self)
        fit = QPushButton(tr(Msg.INDICATOR_FIT_SCALE), self)
        fit.clicked.connect(self._fit_scale)
        fit.setEnabled(series is not None and len(series) > 0)
        scale_row = QHBoxLayout()
        scale_row.addWidget(self.min_spin)
        scale_row.addWidget(self.max_spin)
        scale_row.addWidget(fit)

        self.threshold_spin = _spin(config.threshold, self)
        self.on_edit = QLineEdit(config.on_text, self)
        self.off_edit = QLineEdit(config.off_text, self)
        self.on_color = ColorButton(config.on_color, parent=self)
        self.off_color = ColorButton(config.off_color, parent=self)
        on_row = QHBoxLayout()
        on_row.addWidget(self.on_edit)
        on_row.addWidget(self.on_color)
        off_row = QHBoxLayout()
        off_row.addWidget(self.off_edit)
        off_row.addWidget(self.off_color)

        self.low_check = QCheckBox(self)
        self.low_check.setChecked(config.alarm_low is not None)
        self.low_spin = _spin(
            config.alarm_low if config.alarm_low is not None else config.min, self
        )
        self.high_check = QCheckBox(self)
        self.high_check.setChecked(config.alarm_high is not None)
        self.high_spin = _spin(
            config.alarm_high if config.alarm_high is not None else config.max, self
        )
        low_row = QHBoxLayout()
        low_row.addWidget(self.low_check)
        low_row.addWidget(self.low_spin, 1)
        high_row = QHBoxLayout()
        high_row.addWidget(self.high_check)
        high_row.addWidget(self.high_spin, 1)
        self.alarm_color = ColorButton(config.alarm_color, parent=self)

        form = QFormLayout()
        form.addRow(tr(Msg.INDICATOR_LBL_LABEL), self.label_edit)
        form.addRow(tr(Msg.INDICATOR_LBL_KIND), self.kind_combo)
        form.addRow(tr(Msg.INDICATOR_LBL_COLOR), color_row)
        form.addRow(tr(Msg.INDICATOR_LBL_DECIMALS), self.decimals_spin)
        form.addRow(tr(Msg.INDICATOR_LBL_SCALE), scale_row)
        form.addRow(tr(Msg.INDICATOR_LBL_THRESHOLD), self.threshold_spin)
        form.addRow(tr(Msg.INDICATOR_LBL_ON), on_row)
        form.addRow(tr(Msg.INDICATOR_LBL_OFF), off_row)
        form.addRow(tr(Msg.INDICATOR_LBL_ALARM_LOW), low_row)
        form.addRow(tr(Msg.INDICATOR_LBL_ALARM_HIGH), high_row)
        form.addRow(tr(Msg.INDICATOR_LBL_ALARM_COLOR), self.alarm_color)
        self.form = form
        self.scale_row, self.on_row, self.off_row = scale_row, on_row, off_row
        self.low_row, self.high_row = low_row, high_row

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        self.kind_combo.currentIndexChanged.connect(self._update_rows)
        self.low_check.toggled.connect(self.low_spin.setEnabled)
        self.high_check.toggled.connect(self.high_spin.setEnabled)
        self.low_spin.setEnabled(self.low_check.isChecked())
        self.high_spin.setEnabled(self.high_check.isChecked())
        self._update_rows()

    def _update_rows(self) -> None:
        """Show only the settings of the chosen kind."""
        kind = self.kind_combo.currentData()
        switch = kind == "switch"
        scaled = kind in ("gauge", "bar")
        for field, visible in (
            (self.decimals_spin, not switch),
            (self.scale_row, scaled),
            (self.threshold_spin, switch),
            (self.on_row, switch),
            (self.off_row, switch),
            (self.low_row, not switch),
            (self.high_row, not switch),
            (self.alarm_color, not switch),
        ):
            self.form.setRowVisible(field, visible)
        self.adjustSize()

    def _fit_scale(self) -> None:
        if self._series is None:
            return
        y = np.asarray(self._series.y, dtype=float)
        y = y[np.isfinite(y)]
        if len(y):
            self.min_spin.setValue(float(y.min()))
            self.max_spin.setValue(float(y.max()))

    def result_config(self) -> IndicatorConfig:
        cfg = self._config
        cfg.label = self.label_edit.text().strip() or None
        cfg.kind = self.kind_combo.currentData()
        cfg.color = self.color_button.color  # None = as in the graphs
        decimals = self.decimals_spin.value()
        cfg.decimals = None if decimals < 0 else decimals
        cfg.min, cfg.max = self.min_spin.value(), self.max_spin.value()
        if cfg.max <= cfg.min:
            cfg.max = cfg.min + 1.0
        cfg.threshold = self.threshold_spin.value()
        cfg.on_text = self.on_edit.text() or "ON"
        cfg.off_text = self.off_edit.text() or "OFF"
        cfg.on_color = self.on_color.color or cfg.on_color
        cfg.off_color = self.off_color.color or cfg.off_color
        cfg.alarm_low = self.low_spin.value() if self.low_check.isChecked() else None
        cfg.alarm_high = self.high_spin.value() if self.high_check.isChecked() else None
        cfg.alarm_color = self.alarm_color.color or cfg.alarm_color
        return cfg


def edit_indicator(
    parent: QWidget, config: IndicatorConfig, series: Series | None
) -> IndicatorConfig | None:
    dialog = IndicatorDialog(config, series, parent)
    if dialog.exec():
        return dialog.result_config()
    return None
