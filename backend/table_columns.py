"""Match numeric fields to the ruled columns of the current UPD page."""

import re

import numpy as np

from .document import parse_quantity
from .table_cells import _bounds, _enclosing_rules, find_row_anchor, position_cell_left_of_description

# The offsets follow the printed graph numbers in the standard UPD layout.
COLUMN_OFFSETS = {
    "unit_okei_code": -1,
    "quantity": 1,
    "price": 2,
    "sum_price": 3,
    "vat_rate": 5,
    "vat_amount": 6,
    "sum_price_with_vat": 7,
}


def _rules(strip):
    pixels = np.flatnonzero((strip < 160).mean(axis=0) >= 0.85)
    if not len(pixels):
        return []
    groups = np.split(pixels, np.flatnonzero(np.diff(pixels) > 4) + 1)
    return [int(np.median(group)) for group in groups]


def _header_columns(image, tokens):
    matches = []
    for (left, top, right, bottom), text, score in tokens:
        if text.casefold().replace("a", "а") != "2а" or score < 0.60:
            continue
        rules = _rules(image[top:bottom, :, 1])
        midpoint = (left + right) // 2
        unit = next((i for i, (x0, x1) in enumerate(zip(rules, rules[1:]))
                     if x0 < midpoint < x1), None)
        if unit is None or unit < 1 or unit + 8 >= len(rules):
            continue

        # A nearby printed «Код» verifies the ОКЕИ column before using offsets.
        if not any(
            token.casefold() == "код" and rules[unit - 1] < (x0 + x1) / 2 < rules[unit]
            and 0 < top - y0 < (bottom - top) * 8
            for (x0, y0, x1, _), token, _score in tokens
        ):
            continue
        columns = {
            name: (rules[unit + offset], rules[unit + offset + 1])
            for name, offset in COLUMN_OFFSETS.items()
        }
        for i in range(unit - 2):
            x0, x1, x2 = rules[i:i + 3]
            if x2 - x1 <= 2 * (x1 - x0):
                continue
            if any(
                token in {"1", "I", "І", "l"}
                and x0 < (left + right) / 2 < x1
                and y0 < bottom and y1 > top
                for (left, y0, right, y1), token, _score in tokens
            ):
                columns["line_number"] = (x0, x1)
                break
        matches.append((bottom, columns))
    return matches[0] if len(matches) == 1 else None


def _read_number(tokens, box, field):
    left, top, right, bottom = box
    parts = [
        (y0, x0, y1, text) for (x0, y0, x1, y1), text, score in tokens
        if left <= x0 < x1 <= right + 1 and top <= y0 < y1 <= bottom + 1 and score >= 0.75
    ]
    rows = []
    for y0, x0, y1, text in sorted(parts):
        if not rows or y0 >= rows[-1][0]:
            rows.append((y1, []))
        rows[-1][1].append((x0, text))

    raw = "".join(text for _, row in rows for _, text in sorted(row)).strip()
    if field == "unit_okei_code":
        return raw if re.fullmatch(r"[0-9]{3,4}", raw) else None
    if field == "vat_rate":
        raw = raw.removesuffix("%")
    return parse_quantity(raw)


def _number_anchor(tokens, column, after_y, number):
    if column is None or number is None:
        return None
    left, right = column
    candidates = []
    for box, text, score in tokens:
        x0, _y0, _, y1 = box
        match = re.match(r"[0-9]+", text)
        if (
            score >= 0.75 and left <= x0 < right and y1 > after_y
            and match and int(match.group()) == number
        ):
            candidates.append(box)
    return candidates[0] if len(candidates) == 1 else None


def grid_readings(image, records, lines):
    """Yield row index, field, local value and RGB cell crop for detected cells."""
    tokens = [(_bounds(box), text.strip(), score) for box, text, score in records]
    header = _header_columns(image, tokens)
    if header is None:
        return

    header_bottom, columns = header

    for index, line in enumerate(lines):
        anchor = find_row_anchor(records, line.get("description"))
        if anchor is None or anchor[1] < header_bottom:
            anchor = _number_anchor(tokens, columns.get("line_number"), header_bottom, line.get("line_number"))
        if anchor is None:
            continue
        _, top, _, bottom = anchor
        midpoint = (top + bottom) // 2
        radius = (bottom - top) * 8
        offset = max(0, header_bottom - (bottom - top), midpoint - radius)
        center = midpoint - offset
        band = max(2, (bottom - top) // 4)
        position = None if "line_number" in columns else position_cell_left_of_description(image, anchor)
        if position is not None:
            x0, top, x1, bottom = position
            number = _read_number(tokens, position, "line_number")
            if number is not None and number > 0 and number == int(number):
                yield index, "line_number", int(number), image[top:bottom + 1, x0:x1 + 1]

        rules = _rules(image[midpoint - band:midpoint + band, :, 1])
        for field, (left, right) in columns.items():
            center_x = (left + right) // 2
            bounds = next(((x0, x1) for x0, x1 in zip(rules, rules[1:]) if x0 < center_x < x1), None)
            if bounds is None:
                continue
            x0, x1 = bounds
            if abs(x0 - left) + abs(x1 - right) > (right - left) / 2:
                continue

            ink = image[offset:midpoint + radius, x0 + 1:x1, 1] < 160
            edges = _enclosing_rules(ink.mean(axis=1) >= 0.60, center, center + 1)
            if edges is None:
                continue
            y0, y1 = (offset + edge for edge in edges)
            if y1 - y0 < 5:
                continue

            value = _read_number(tokens, (x0, y0, x1, y1), field)
            if field == "line_number":
                if value is None or value <= 0 or value != int(value):
                    continue
                value = int(value)
            if value is not None:
                yield index, field, value, image[y0:y1 + 1, x0:x1 + 1]
