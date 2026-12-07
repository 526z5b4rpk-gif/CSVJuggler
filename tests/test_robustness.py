"""Regression tests for the issues found by the code review."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from csvjuggler.data.analysis import interval_stats
from csvjuggler.data.derived import DerivedSeriesConfig, FormulaError, evaluate
from csvjuggler.data.export import CsvExportOptions, export_csv
from csvjuggler.data.importer import detect_settings, guess_dayfirst, load_csv
from csvjuggler.data.series import Series
from csvjuggler.model.annotation import write_atomic

# --------------------------------------------------------------------------- derived series


def _resolver(*series: Series):
    by_id = {s.id: s for s in series}
    return by_id.get


def test_extra_argument_cannot_overwrite_another_series() -> None:
    x = np.arange(5.0)
    a = Series("a", x, np.array([1.0, 4, 9, 16, 25]), "d")
    b = Series("b", x, np.zeros(5), "d")
    config = DerivedSeriesConfig("z", "sqrt(a, b)", {"a": "d/a", "b": "d/b"})
    with pytest.raises(FormulaError, match="sqrt attend 1"):
        evaluate(config, _resolver(a, b))
    np.testing.assert_array_equal(b.y, np.zeros(5))


@pytest.mark.parametrize(
    ("formula", "ok"),
    [("minimum(a, 2)", True), ("clip(a, 0, 2)", True), ("clip(a, 0)", False), ("abs()", False)],
)
def test_function_arity(formula: str, ok: bool) -> None:
    a = Series("a", np.arange(3.0), np.array([-1.0, 1.0, 3.0]), "d")
    config = DerivedSeriesConfig("z", formula, {"a": "d/a"})
    if ok:
        evaluate(config, _resolver(a))
    else:
        with pytest.raises(FormulaError):
            evaluate(config, _resolver(a))


@pytest.mark.parametrize("formula", ["a + 1/0", "a + 10**400", "a + 1 % 0"])
def test_arithmetic_errors_become_formula_errors(formula: str) -> None:
    a = Series("a", np.arange(3.0), np.ones(3), "d")
    with pytest.raises(FormulaError):
        evaluate(DerivedSeriesConfig("z", formula, {"a": "d/a"}), _resolver(a))


def test_formula_result_is_read_only() -> None:
    a = Series("a", np.arange(3.0), np.ones(3), "d")
    result = evaluate(DerivedSeriesConfig("z", "a * 2", {"a": "d/a"}), _resolver(a))
    assert not result.y.flags.writeable


def test_no_extrapolation_outside_a_variable_range() -> None:
    a = Series("a", np.arange(5.0), np.ones(5), "d")
    b = Series("b", np.array([1.0, 2.0, 3.0]), np.array([10.0, 20.0, 30.0]), "d")
    result = evaluate(DerivedSeriesConfig("z", "a + b", {"a": "d/a", "b": "d/b"}), _resolver(a, b))
    np.testing.assert_array_equal(result.y, [np.nan, 11.0, 21.0, 31.0, np.nan])


# --------------------------------------------------------------------------- import


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_imported_arrays_are_read_only(data_dir: Path) -> None:
    ds = load_csv(data_dir / "simple_comma.csv")
    speed = ds.series["speed"]
    assert not speed.x.flags.writeable
    assert not speed.y.flags.writeable


def test_french_dates_are_day_first(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "fr.csv",
        "Date;Valeur\n01/02/2024 10:00:00;1\n02/02/2024 10:00:00;2\n13/02/2024 10:00:00;3\n",
    )
    s = detect_settings(path)
    assert (s.time_column, s.time_unit) == ("Date", "datetime")
    ds = load_csv(path, s)
    v = ds.series["Valeur"]
    assert ds.skipped_rows == 0
    np.testing.assert_allclose(v.y, [1, 2, 3])
    day = 86400.0
    np.testing.assert_allclose(np.diff(v.x), [day, 11 * day])


def test_month_first_dates_are_recognised(tmp_path: Path) -> None:
    path = _write(tmp_path, "us.csv", "Date,Value\n02/01/2024 10:00,1\n02/13/2024 10:00,2\n")
    ds = load_csv(path)
    np.testing.assert_allclose(np.diff(ds.series["Value"].x), [12 * 86400.0])


def test_guess_dayfirst() -> None:
    import pandas as pd

    assert guess_dayfirst(pd.Series(["01/02/2024", "13/02/2024"]))
    assert not guess_dayfirst(pd.Series(["01/02/2024", "01/13/2024"]))
    assert guess_dayfirst(pd.Series(["01/02/2024"]))  # ambiguous → French convention
    assert not guess_dayfirst(pd.Series(["2024-03-01"]))  # ISO: never day first


@pytest.mark.parametrize(
    "stamps",
    [
        ("2024-01-01T10:00:00+01:00", "2024-01-01T10:00:01+01:00"),
        ("2024-01-01T10:00:00+01:00", "2024-01-01T10:00:01+02:00"),  # mixed offsets
    ],
)
def test_time_zone_aware_dates(tmp_path: Path, stamps: tuple[str, str]) -> None:
    path = _write(tmp_path, "tz.csv", f"time,v\n{stamps[0]},1\n{stamps[1]},2\n")
    ds = load_csv(path)
    v = ds.series["v"]
    assert len(v) == 2
    assert np.all(np.isfinite(v.x))


def test_unreadable_times_are_counted(tmp_path: Path) -> None:
    path = _write(
        tmp_path,
        "bad.csv",
        "Date;Valeur\n"
        + "".join(f"2024-03-01 12:00:{k:02d};{k}\n" for k in range(6))
        + "31/31/2024 99:99;6\n"  # looks like a date, cannot be one
        + "2024-03-01 12:00:07;7\n",
    )
    settings = detect_settings(path)
    assert (settings.time_column, settings.time_unit) == ("Date", "datetime")
    ds = load_csv(path, settings)
    assert ds.skipped_rows == 1
    v = ds.series["Valeur"]
    np.testing.assert_allclose(v.y, [0, 1, 2, 3, 4, 5, 7])
    assert v.x[0] == pytest.approx(1709294400.0)  # still the 1st of March


# --------------------------------------------------------------------------- export


def test_export_series_named_like_the_time_column(tmp_path: Path) -> None:
    x = np.arange(3.0)
    series = [Series("time", x, np.full(3, 7.0), "d")]
    path = tmp_path / "out.csv"
    export_csv(path, series, 0, 10)
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    assert lines[0] == "time,time_2"
    assert lines[1:] == ["0,7", "1,7", "2,7"]


def test_export_has_a_bom_and_reimports(tmp_path: Path) -> None:
    x = np.arange(3.0)
    path = tmp_path / "out.csv"
    export_csv(path, [Series("Débit", x, x * 2, "d")], 0, 10)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    ds = load_csv(path)
    np.testing.assert_allclose(ds.series["Débit"].y, [0, 2, 4])


def test_export_rejects_same_delimiter_and_decimal(tmp_path: Path) -> None:
    series = [Series("a", np.arange(3.0), np.ones(3), "d")]
    with pytest.raises(ValueError):
        export_csv(tmp_path / "o.csv", series, 0, 2, CsvExportOptions(delimiter=",", decimal=","))


def test_export_dialog_disables_comma_decimal_with_comma_columns(qtbot) -> None:
    from csvjuggler.ui.dialogs.export_dialog import ExportCsvDialog

    dialog = ExportCsvDialog([("Vue", 0.0, 1.0)], [("a", "d/a", True)])
    qtbot.addWidget(dialog)
    dialog.delimiter_combo.setCurrentIndex(dialog.delimiter_combo.findData(";"))
    dialog.decimal_combo.setCurrentIndex(dialog.decimal_combo.findData(","))
    assert dialog.options().decimal == ","
    dialog.delimiter_combo.setCurrentIndex(dialog.delimiter_combo.findData(","))
    assert dialog.options().decimal == "."


# --------------------------------------------------------------------------- analysis / files


def test_interval_stats_with_time_restarting_after_1000_points() -> None:
    x = np.concatenate([np.arange(1000.0), np.arange(10.0)])
    stats = interval_stats(x, np.ones_like(x), 0, 5)
    assert stats.count == 12


def test_write_atomic_removes_temp_file_on_failure(tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.mkdir()  # replacing a directory by a file fails
    (target / "keep").write_text("x")
    with pytest.raises(OSError):
        write_atomic(target, "data")
    assert not (tmp_path / "target.tmp").exists()


def test_text_in_the_time_column_of_a_later_chunk(tmp_path: Path, monkeypatch) -> None:
    """Chunks of different types are joined as ``object``: its rows must still be counted.

    (With pandas 3, ``to_numpy()`` may return a read-only array: « output array is read-only ».)
    """
    from csvjuggler.data import importer

    monkeypatch.setattr(importer, "CHUNK_ROWS", 100)
    rows = importer.SNIFF_LINES + 150  # the trailer is read in a later chunk, after detection
    path = tmp_path / "trailer.csv"
    lines = ["time,a", *(f"{i * 0.5},{i}" for i in range(rows)), "FIN,0"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    dataset = load_csv(path)
    assert dataset.import_settings.time_column == "time"
    assert dataset.skipped_rows == 1
    np.testing.assert_allclose(dataset.series["a"].y, np.arange(rows))


def test_import_error_details_carry_the_original_traceback(tmp_path: Path) -> None:
    import pandas as pd

    from csvjuggler.data.importer import CsvImportError
    from csvjuggler.main_window import error_details

    try:
        try:
            np.zeros(2).view().setflags(write=False)
            raise ValueError("output array is read-only")
        except ValueError as exc:
            raise CsvImportError(str(exc)) from exc
    except CsvImportError as exc:
        details = error_details(exc)
    assert f"pandas {pd.__version__}" in details and "CsvJuggler " in details
    assert "ValueError: output array is read-only" in details  # the cause, with its traceback
    assert "test_import_error_details_carry_the_original_traceback" in details


@pytest.mark.parametrize("trailer", ["EOF", "EOF;", "EOF\x1a"])
def test_eof_trailer_line_with_decimal_comma(tmp_path: Path, trailer: str) -> None:
    """A text line at the end must not make the decimal-comma columns unreadable."""
    path = tmp_path / "eof.csv"
    lines = ["Temps;A", *(f"{i * 0.5};{i},5".replace(".", ",") for i in range(300)), trailer]
    path.write_text("\r\n".join(lines) + "\r\n", encoding="cp1252")
    dataset = load_csv(path)
    assert dataset.import_settings.decimal == ","
    assert dataset.skipped_rows == 1
    np.testing.assert_allclose(dataset.series["A"].x, np.arange(300) * 0.5)
    np.testing.assert_allclose(dataset.series["A"].y, np.arange(300) + 0.5)
