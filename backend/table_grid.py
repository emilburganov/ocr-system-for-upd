"""Read printed position numbers and quantities from the ruled table on a page."""

import csv
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .ocr import read_tesseract


@dataclass(frozen=True)
class TableRow:
    number: int | None
    unit_okei_code: str
    quantity: Decimal | None


def read_table_grid(image):
    # Keep the image processing dependency local to this optional OCR pass.
    try:
        import cv2 as cv
        import numpy as np
    except ImportError:
        return []

    gray = cv.imdecode(np.frombuffer(image, dtype=np.uint8), cv.IMREAD_GRAYSCALE)
    if gray is None:
        return []
    _, ink = cv.threshold(gray, 180, 255, cv.THRESH_BINARY_INV)
    horizontal = cv.morphologyEx(ink, cv.MORPH_OPEN, cv.getStructuringElement(cv.MORPH_RECT, (48, 1)))
    vertical = cv.morphologyEx(ink, cv.MORPH_OPEN, cv.getStructuringElement(cv.MORPH_RECT, (1, 38)))
    grid = cv.morphologyEx(
        cv.bitwise_or(horizontal, vertical), cv.MORPH_CLOSE,
        cv.getStructuringElement(cv.MORPH_RECT, (5, 5)),
    )
    # Remove the surrounding margins before OCR so translating the page does
    # not change the image that the text detector sees.
    left, top, width, height = cv.boundingRect(grid)
    if not width or not height:
        return []
    margin = max(30, width // 16)
    gray = cv.copyMakeBorder(gray[top:top + height, left:left + width],
                             margin, margin, margin, margin, cv.BORDER_CONSTANT, value=255)
    grid = cv.copyMakeBorder(grid[top:top + height, left:left + width],
                             margin, margin, margin, margin, cv.BORDER_CONSTANT, value=0)
    contours, _ = cv.findContours(grid, cv.RETR_LIST, cv.CHAIN_APPROX_SIMPLE)
    cells = []
    for contour in contours:
        x, y, width, height = cv.boundingRect(contour)
        if width > 20 and height > 15 and cv.contourArea(contour) > width * height * 0.7:
            cells.append((x, y, width, height))

    encoded, cropped = cv.imencode(".png", gray)
    tsv = read_tesseract(cropped.tobytes(), "tsv") if encoded else None
    if not tsv:
        return []
    words = []
    for record in csv.DictReader(io.StringIO(tsv), delimiter="\t"):
        text = record["text"].strip()
        if text:
            x, y, width, height = (int(record[key]) for key in ("left", "top", "width", "height"))
            words.append((x + width / 2, y + height / 2, text))
    def read_cell(x, y, width, height):
        left, top = max(0, x + 2), max(0, y + 2)
        right, bottom = x + width - 2, y + height - 2
        patch = gray[top:bottom, left:right].copy()
        if not patch.size:
            return ""
        patch[grid[top:bottom, left:right] != 0] = 255
        patch = cv.resize(patch, None, fx=2, fy=2, interpolation=cv.INTER_CUBIC)
        patch = cv.copyMakeBorder(patch, 10, 10, 10, 10, cv.BORDER_CONSTANT, value=255)
        success, encoded = cv.imencode(".png", patch)
        if not success:
            return ""
        text = read_tesseract(encoded.tobytes(), "-c", "tessedit_char_whitelist=0123456789,.", page_segmentation=6)
        return "".join((text or "").split())

    def row_borders(x, y, width):
        strip = grid[:, x + width // 4:x + width * 3 // 4]
        marked = (strip != 0).sum(axis=1) > strip.shape[1] * 0.6
        return [i for i in np.flatnonzero(marked & ~np.r_[False, marked[:-1]]) if i >= y]

    return _read_rows(cells, words, read_cell, row_borders)


def _read_rows(cells, words, read_cell, row_borders):
    by_cell = defaultdict(list)
    for x, y, word in words:
        containing = [cell for cell in cells
                      if cell[0] <= x < cell[0] + cell[2] and cell[1] <= y < cell[1] + cell[3]]
        if containing:
            by_cell[min(containing, key=lambda cell: cell[2] * cell[3])].append((x, y, word))

    headers = defaultdict(list)
    for cell, tokens in by_cell.items():
        if len(tokens) == 1:
            headers[tokens[0][2].lower().replace("а", "a")].append(cell)
    for quantity in headers["3"]:
        for unit in cells:
            if not _following_cell(unit, quantity):
                continue
            predecessors = [cell for cell in cells if _following_cell(cell, unit)]
            if len(predecessors) != 1:
                continue
            code = predecessors[0]
            if unit in headers["2a"] or code in headers["2"]:
                return _rows_below_header(code, quantity, by_cell, words, read_cell, row_borders)
    return []


def _following_cell(left, right):
    x, y, width, height = left
    return abs(right[0] - x - width) <= 5 and abs(right[1] - y) < height / 3


def _rows_below_header(code_header, quantity_header, by_cell, words, read_cell, row_borders):
    code_x, header_y, code_width, header_height = code_header
    quantity_x, _, quantity_width, _ = quantity_header
    rows = []
    position_cells = []
    for cell, tokens in sorted(by_cell.items(), key=lambda item: item[0][1]):
        x, y, width, height = cell
        if (y < header_y + header_height - 4 or abs(x - code_x) > code_width / 2
                or not code_width / 2 < width < code_width * 1.5 or len(tokens) != 1):
            continue
        _, middle_y, code = tokens[0]
        if not re.fullmatch(r"[0-9]{3}", code):
            continue
        numbers = []
        for (nx, ny, nw, nh), fragments in by_cell.items():
            if nx + nw > x or nw > code_width * 1.4 or not ny <= middle_y < ny + nh:
                continue
            if all(re.fullmatch(r"[0-9]+", text) for _, _, text in fragments):
                number = _join_fragments(fragments, same_line_height=nh / 8)
                if len(number) <= 9 and int(number) > 0:
                    numbers.append((int(number), nx, ny, nw, nh))
        if len(numbers) != 1:
            continue

        # Track drift by the position of the OKEI cell in this particular row.
        quantity_left = quantity_x + x - code_x
        fragments = [(wx, wy, text) for wx, wy, text in words
                     if quantity_left <= wx < quantity_left + quantity_width and y <= wy < y + height]
        raw = _join_fragments(fragments, same_line_height=height / 8).replace(",", ".")
        quantity = Decimal(raw) if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw) else None
        number, nx, ny, nw, nh = numbers[0]
        position_cells.append((nx, ny, nw, nh))
        rows.append(TableRow(number, code, quantity))
    if position_cells:
        rows = _recover_incomplete_rows(
            rows, position_cells, code_header, quantity_header, words, read_cell, row_borders,
        )
    counts = Counter(row.number for row in rows if row.number is not None)
    return [TableRow(None, row.unit_okei_code, row.quantity)
            if counts[row.number] > 1 else row for row in rows]


def _recover_incomplete_rows(rows, position_cells, code_header, quantity_header, words, read_cell, row_borders):
    code_x, header_y, code_width, header_height = code_header
    quantity_x, quantity_y, quantity_width, _ = quantity_header
    positions = list(zip(position_cells, rows, strict=True))
    recovered = []
    border_x = min(cell[0] for cell in position_cells)
    number_width = min(cell[2] for cell in position_cells)
    borders = row_borders(code_x, header_y + header_height - 8, code_width)
    for top, bottom in zip(borders, borders[1:]):
        height = bottom - top
        if height < 18 or height > header_height * 8:
            continue
        codes = [text for wx, wy, text in words if code_x - code_width / 4 <= wx < code_x + code_width
                 and top <= wy < bottom and re.fullmatch(r"[0-9]{3}", text)]
        if len(codes) != 1:
            continue
        anchors = [row for (_, ny, _, nh), row in positions if top <= ny + nh / 2 < bottom]
        if len(anchors) == 1 and anchors[0].quantity is not None:
            recovered.append(anchors[0])
            continue
        number = anchors[0].number if len(anchors) == 1 else None
        if number is None:
            number_top = top + min(0, position_cells[0][1] - borders[0])
            fragments = [(wx, wy, text) for wx, wy, text in words
                         if border_x - number_width / 2 <= wx < border_x + number_width * 1.3
                         and number_top <= wy < number_top + height and re.fullmatch(r"[0-9]+", text)]
            raw_number = _join_fragments(fragments, same_line_height=height / 8)
            if re.fullmatch(r"[0-9]{1,9}", raw_number) and int(raw_number) > 0:
                number = int(raw_number)
        quantity_top = top + quantity_y - header_y
        quantity_left = quantity_x - quantity_width // 8
        quantity_right = quantity_x + quantity_width + 2
        fragments = [(wx, wy, text) for wx, wy, text in words if quantity_left <= wx < quantity_right
                     and quantity_top <= wy < quantity_top + height]
        raw = _join_fragments(fragments, same_line_height=height / 8)
        if not re.fullmatch(r"[0-9]+(?:[.,][0-9]+)?", raw):
            raw = read_cell(quantity_left, quantity_top, quantity_right - quantity_left, height)
        if re.fullmatch(r"[0-9]+[.,][0-9]+[.,]", raw):
            raw = raw[:-1]
        raw = raw.replace(",", ".")
        quantity = Decimal(raw) if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", raw) else None
        recovered.append(TableRow(number, codes[0], quantity))
    return recovered or rows


def _join_fragments(fragments, *, same_line_height):
    baselines = []
    for fragment in sorted(fragments, key=lambda item: item[1]):
        if not baselines or fragment[1] - baselines[-1][0][1] > same_line_height:
            baselines.append([])
        baselines[-1].append(fragment)
    return "".join(text for baseline in baselines for _, _, text in sorted(baseline))
