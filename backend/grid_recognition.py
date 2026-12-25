"""Read numeric cells after the scan grid has located their boundaries."""

import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from functools import lru_cache
from os import getenv
from pathlib import Path

import cv2 as cv
import numpy as np
from rapidocr_onnxruntime.ch_ppocr_rec import TextRecognizer
from rapidocr_onnxruntime.main import DEFAULT_CFG_PATH
from rapidocr_onnxruntime.utils import read_yaml
from rapidocr_onnxruntime.utils.parse_parameters import update_model_path

from .document import parse_quantity
from .ocr import _engine
from .scan_grid import _groups, detect_scan_grids

# Offsets in relation to printed column 2а on the standard UPD grid.
FIELDS = {
    "line_number": -4,
    "unit_okei_code": -1,
    "quantity": 1,
    "price": 2,
    "sum_price": 3,
    "vat_amount": 6,
    "sum_price_with_vat": 7,
}
TOTALS = {"total_amount_without_vat": 3, "total_vat_amount": 6, "total_amount": 7}
AMOUNTS = ("quantity", "price", "sum_price", "vat_amount", "sum_price_with_vat")


@dataclass(frozen=True)
class GridItem:
    values: dict
    crops: dict
    checks: dict[str, Decimal | None] = field(default_factory=dict)
    row_image: np.ndarray | None = None


@dataclass(frozen=True)
class ScanTable:
    items: list[GridItem] = field(default_factory=list)
    totals: GridItem | None = None


@lru_cache(maxsize=1)
def _number_recognizer():
    config = update_model_path(read_yaml(DEFAULT_CFG_PATH))["Rec"]
    config.update(intra_op_num_threads=2, inter_op_num_threads=1)
    return TextRecognizer(config)


@lru_cache(maxsize=1)
def _second_number_recognizer():
    model = Path(getenv("UPD_OCR_MODEL_DIR", "/app/models")) / "en_PP-OCRv4_rec.onnx"
    if not model.is_file():
        return None

    config = read_yaml(DEFAULT_CFG_PATH)["Rec"]
    config.update(model_path=str(model), intra_op_num_threads=2, inter_op_num_threads=1)
    return TextRecognizer(config)


def _text_lines(cell, *, include_faint_edges=False):
    if min(cell.shape[:2]) < 8:
        return []
    margin_x = 2
    cell = cell[2:-2, margin_x:-margin_x]
    dark = cell[:, :, 1] < 155
    counts = dark.sum(axis=1)
    rows = np.flatnonzero((counts >= 2) & (counts < dark.shape[1] * 0.75))
    crops = []
    for group in _groups(rows, gap=3):
        if len(group) < 4:
            continue
        top, bottom = group[0], group[-1] + 1
        columns = np.flatnonzero(dark[top:bottom].sum(axis=0) >= 2)
        if not len(columns):
            continue
        # The projection finds the crop. The recognizer gets the original colors.
        margin = (bottom - top) // 2 + 2 if include_faint_edges else 0
        left = max(0, columns[0] - margin)
        right = columns[-1] + margin + 1
        crop = cell[top:bottom, left:right, ::-1]
        crops.append(cv.copyMakeBorder(crop, 2, 2, 2, 2, cv.BORDER_CONSTANT, value=(255, 255, 255)))
    return crops


def _tight_money_crop(crop):
    dark = crop[:, :, 1] < 165
    columns = np.flatnonzero(dark.sum(axis=0) >= 2)
    groups = _groups(columns, gap=crop.shape[0])
    if len(groups) > 1 and sum(len(group) for group in groups[:-1]) <= 3:
        left, right = groups[-1][0], groups[-1][-1] + 1
        rows = np.flatnonzero(dark[:, left:right].any(axis=1))
        crop = crop[max(0, rows[0] - 1):rows[-1] + 2, max(0, left - 1):right + 1]
    return crop


def _read_cells(
    grid, cells, recognize, *, padding=0, horizontal_scale=1, tight=False, include_faint_edges=False,
):
    batches = [
        _text_lines(grid.cell(row, column), include_faint_edges=include_faint_edges)
        for row, column in cells
    ]
    if tight:
        batches = [[_tight_money_crop(crop) for crop in batch] for batch in batches]
    if horizontal_scale != 1:
        batches = [[cv.resize(crop, None, fx=horizontal_scale, fy=1, interpolation=cv.INTER_CUBIC)
                    for crop in batch] for batch in batches]
    if padding:
        batches = [[cv.copyMakeBorder(
            crop, padding, padding, padding, padding, cv.BORDER_CONSTANT, value=(255, 255, 255),
        ) for crop in batch] for batch in batches]
    flat = [image for batch in batches for image in batch]
    if not flat:
        return {key: ("", 0.0) for key in cells}
    results, _ = recognize(flat)
    parts = iter(results)
    read = {}
    for key, batch in zip(cells, batches):
        pieces = [next(parts) for _ in batch]
        text = "".join(text.strip() for text, _ in pieces)
        read[key] = (text, min((float(score) for _, score in pieces), default=0.0))
    return read


def _find_header(grid, recognize):
    cells = [(row, column) for row in range(min(3, len(grid.rows) - 1))
             for column in range(len(grid.columns) - 1)]
    values = _read_cells(grid, cells, recognize)
    for row, unit in cells:
        if unit < 4 or unit + 3 >= len(grid.columns) - 1:
            continue
        text = {
            offset: values[row, unit + offset][0].casefold().replace("a", "а")
            for offset in (-4, -3, -1, 0, 1, 2, 3)
        }
        if text[-1] != "2":
            continue
        if text[1] == "3" and (text[0] == "2а" or text[-4] == "1"):
            return row, unit
        if (text[-4], text[0], text[2]) == ("1", "2а", "4"):
            if text[3] == "5" or text[-3] == "1а":
                return row, unit
    return None


def _parse_reading(reading):
    text, score = reading
    return parse_quantity(text) if score >= 0.75 else None


def _check_numeric_cells(grid, cells, primary):
    recognize = _second_number_recognizer()
    if recognize is None:
        return {}

    secondary = _read_cells(grid, cells, recognize)
    checks = {cell: _parse_reading(reading) for cell, reading in secondary.items()}
    retry = [cell for cell in cells if checks[cell] != _parse_reading(primary[cell])]
    # Extra margin makes a tiny decimal separator easier to see.
    for cell, reading in _read_cells(grid, retry, recognize, padding=4).items():
        value = _parse_reading(reading)
        if value is not None and value == _parse_reading(primary[cell]):
            checks[cell] = value
    return checks


def _reread_money_cells(grid, cells, primary, checks, recognize):
    second_recognizer = _second_number_recognizer()
    if second_recognizer is None:
        return

    # Widen disputed crops, including OCR readings with no visible separator.
    # A new decimal value must be read by both models from the cell itself.
    for scale in (1.15, 1.25):
        disputed = [
            cell for cell in cells
            if checks.get(cell) != _parse_reading(primary[cell])
            or re.fullmatch(r"[0-9 ]+", primary[cell][0].strip())
        ]
        second = _read_cells(grid, disputed, second_recognizer, horizontal_scale=scale)
        retry = []
        for cell, reading in second.items():
            value = _parse_reading(reading)
            original = _parse_reading(primary[cell])
            if value is not None and value == original:
                checks[cell] = value
            elif value is not None:
                retry.append(cell)

        for cell, reading in _read_cells(grid, retry, recognize, horizontal_scale=scale).items():
            value = _parse_reading(reading)
            if value is not None and value == _parse_reading(second[cell]):
                primary[cell] = reading
                checks[cell] = value

    without_separator = [
        cell for cell in cells if re.fullmatch(r"[0-9 ]+", primary[cell][0].strip())
    ]
    if not without_separator:
        return

    options = {"tight": True, "horizontal_scale": 2, "padding": 4}
    alternate = _read_cells(grid, without_separator, recognize, **options)
    secondary = _read_cells(grid, without_separator, second_recognizer, **options)
    for cell, reading in alternate.items():
        value = _parse_reading(reading)
        if (
            value is not None and value == _parse_reading(secondary[cell])
            and all(re.search(r"[.,]", text) for text in (reading[0], secondary[cell][0]))
        ):
            primary[cell] = reading
            checks[cell] = value


def _reread_gross_with_faint_edges(grid, rows, columns, primary, checks, recognize):
    required = ("sum_price", "vat_amount", "sum_price_with_vat")
    secondary = _second_number_recognizer()
    if secondary is None or any(field not in columns for field in required):
        return

    disputed = {}
    for row in rows:
        net_cell, vat_cell, gross_cell = ((row, columns[field]) for field in required)
        net, vat, gross = (_parse_reading(primary[cell]) for cell in (net_cell, vat_cell, gross_cell))
        if net is None or vat is None or net != checks.get(net_cell) or vat != checks.get(vat_cell):
            continue
        if gross is None or abs(gross - net - vat) > Decimal("0.01"):
            disputed[gross_cell] = net + vat

    cells = list(disputed)
    first = _read_cells(grid, cells, recognize, include_faint_edges=True)
    second = _read_cells(grid, cells, secondary, include_faint_edges=True)
    for cell, reading in first.items():
        value = _parse_reading(reading)
        if (
            value is not None and value == _parse_reading(second[cell])
            and abs(value - disputed[cell]) <= Decimal("0.01")
        ):
            primary[cell] = reading
            checks[cell] = value


def _find_payment_row(grid, rows, unit):
    lookalikes = str.maketrans("bceorkat", "всеогкат")
    matches = []
    left, right = grid.columns[0], grid.columns[unit + 3]
    for row in rows:
        top, bottom = grid.rows[row:row + 2]
        crops = _text_lines(grid.image[top + 2:bottom - 2, left + 2:right - 2])
        if not crops:
            continue
        readings, _ = _engine().text_rec(crops)
        for text, score in readings:
            folded = re.sub(r"\s+", "", text.casefold().translate(lookalikes))
            if score >= 0.65 and folded.startswith("всегокоплате"):
                matches.append(row)
                break
    return matches[0] if len(matches) == 1 else None


def _read_totals(grid, row, unit, recognize):
    columns = {name: unit + offset for name, offset in TOTALS.items()
               if unit + offset < len(grid.columns) - 1}
    cells = [(row, column) for column in columns.values()]
    primary = _read_cells(grid, cells, recognize)
    checks = _check_numeric_cells(grid, cells, primary)
    return GridItem(
        {name: _parse_reading(primary[row, column]) for name, column in columns.items()},
        {name: grid.cell(row, column) for name, column in columns.items()},
        {name: checks.get((row, column)) for name, column in columns.items()},
    )


def read_scan_table(image, recognize=None):
    """Read item cells and the labeled document total from a ruled scan."""
    longest_side = max(image.shape[:2])
    if longest_side > 2400:
        scale = 2400 / longest_side
        image = cv.resize(image, None, fx=scale, fy=scale, interpolation=cv.INTER_AREA)
    grids = detect_scan_grids(image)
    if not grids:
        return ScanTable()
    recognize = recognize or _number_recognizer()
    tables = [_read_table(grid, recognize) for grid in grids]

    def row_score(table):
        numbers = [item.values["line_number"] for item in table.items]
        return sum(b == a + 1 for a, b in zip(numbers, numbers[1:])), len(numbers)

    def totals_score(table):
        if table.totals is None:
            return 0
        return sum(
            value is not None and table.totals.checks.get(name) == value
            for name, value in table.totals.values.items()
        )

    rows = max(tables, key=row_score).items
    totals = max(tables, key=totals_score).totals
    return ScanTable(rows, totals)


def _read_table(grid, recognize):
    header = _find_header(grid, recognize)
    if header is None:
        return ScanTable()
    header_row, unit = header

    rows = range(header_row + 1, len(grid.rows) - 1)
    columns = {name: unit + offset for name, offset in FIELDS.items()
               if unit + offset < len(grid.columns) - 1}
    cells = [(row, column) for row in rows for column in columns.values()]
    values = _read_cells(grid, cells, recognize)
    numeric_cells = [(row, columns[name]) for row in rows for name in AMOUNTS if name in columns]
    checks = _check_numeric_cells(grid, numeric_cells, values)
    money_cells = [
        (row, columns[name]) for row in rows
        for name in ("price", "sum_price", "sum_price_with_vat") if name in columns
    ]
    _reread_money_cells(grid, money_cells, values, checks, recognize)
    _reread_gross_with_faint_edges(grid, rows, columns, values, checks, recognize)
    found = []
    unnumbered = []
    for row in rows:
        number, score = values[row, columns["line_number"]]
        if score < 0.75 or not re.fullmatch(r"[0-9]{1,9}", number) or int(number) < 1:
            unnumbered.append(row)
            continue

        item = {"line_number": int(number)}
        code, score = values[row, columns["unit_okei_code"]]
        if score >= 0.75 and re.fullmatch(r"[0-9]{3,4}", code):
            item["unit_okei_code"] = code
        for name in AMOUNTS:
            if name in columns:
                value = _parse_reading(values[row, columns[name]])
                if value is not None:
                    item[name] = value

        crops = {name: grid.cell(row, column) for name, column in columns.items() if name in item}
        item_checks = {name: checks.get((row, columns[name])) for name in AMOUNTS if name in item}
        top, bottom = grid.rows[row:row + 2]
        row_image = grid.image[top:bottom + 1, grid.columns[0]:grid.columns[-1] + 1]
        found.append(GridItem(item, crops, item_checks, row_image))

    counts = Counter(item.values["line_number"] for item in found)
    items = [item for item in found if counts[item.values["line_number"]] == 1]
    payment_row = _find_payment_row(grid, unnumbered, unit)
    totals = _read_totals(grid, payment_row, unit, recognize) if payment_row is not None else None
    return ScanTable(items, totals)
