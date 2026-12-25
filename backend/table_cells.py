"""Locate a ruled table cell around an OCR match for a targeted reread."""

import re

import numpy as np

from .document import parse_quantity


def _bounds(polygon):
    x, y = zip(*polygon)
    return int(min(x)), int(min(y)), int(max(x)) + 1, int(max(y)) + 1


def _enclosing_rules(dark, start, end):
    before = np.flatnonzero(dark[:start])
    after = np.flatnonzero(dark[end:])
    if len(before) and len(after):
        return int(before[-1]), int(end + after[0])
    return None


def _ruled_cell(image, box):
    left, top, right, bottom = box
    height = bottom - top
    if height < 2:
        return None

    # Detect only long rules around the OCR match. The reread uses the original RGB.
    strip = image[top:bottom, :, 1] < 160
    columns = _enclosing_rules(strip.mean(axis=0) >= 0.85, left, right)
    if columns is None:
        return None
    x0, x1 = columns
    if x1 - x0 <= right - left or x1 - x0 > image.shape[1] // 4:
        return None

    y_start = max(0, top - 4 * height)
    y_end = min(image.shape[0], bottom + 4 * height)
    strip = image[y_start:y_end, x0 + 1:x1, 1] < 160
    rows = _enclosing_rules(strip.mean(axis=1) >= 0.85, top - y_start, bottom - y_start)
    if rows is None:
        return None
    y0, y1 = (row + y_start for row in rows)
    return x0, y0, x1, y1


def _words(text):
    lookalikes = str.maketrans("aceopxyk", "асеорхук")
    return set(re.findall(r"[^\W\d_]{4,}", text.casefold().translate(lookalikes)))


def position_cell_left_of_description(image, anchor):
    left, top, right, bottom = anchor
    # The description box can start inside the number cell when OCR merges text.
    midpoint = (left + right) // 2
    rules = np.flatnonzero((image[top:bottom, :, 1] < 160).mean(axis=0) >= 0.85)
    if not len(rules):
        return None
    groups = np.split(rules, np.flatnonzero(np.diff(rules) > 4) + 1)
    columns = [int(np.median(group)) for group in groups]
    for x0, x1, x2 in zip(columns, columns[1:], columns[2:]):
        if not (x1 < midpoint < right <= x2 and 0 < x1 - x0 < (x2 - x1) / 2):
            continue
        y_start = max(0, top - 4 * (bottom - top))
        y_end = min(image.shape[0], bottom + 4 * (bottom - top))
        y_mid = (top + bottom) // 2 - y_start
        ink = image[y_start:y_end, x0 + 1:x2, 1] < 160
        rows = _enclosing_rules(ink.mean(axis=1) >= 0.85, y_mid, y_mid + 1)
        if rows is not None:
            y0, y1 = (row + y_start for row in rows)
            return x0, y0, x1, y1
    return None


def find_row_anchor(records, description):
    if not description:
        return None

    text_key = " ".join(description.casefold().split())
    anchors = [
        _bounds(box) for box, text, confidence in records
        if confidence >= 0.75 and " ".join(text.casefold().split()) == text_key
    ]
    if not anchors:
        expected = _words(description)
        anchors = [
            _bounds(box) for box, text, confidence in records
            if confidence >= 0.75 and len(expected & _words(text)) >= 2
        ]
    return anchors[0] if len(anchors) == 1 else None


def locate_table_cell(image, records, description, field, candidates):
    anchor = find_row_anchor(records, description)
    if anchor is None:
        return None

    left, top, right, bottom = anchor
    cells = set()
    for polygon, text, _confidence in records:
        x0, y0, x1, y1 = _bounds(polygon)
        if y1 < top - (bottom - top) or y0 > bottom + (bottom - top):
            continue
        if (field == "line_number" and x1 > left) or (field == "quantity" and x0 < right):
            continue
        value = parse_quantity(text)
        if value not in candidates:
            # A position number can be split across multiple lines in the same cell.
            if field != "line_number" or not text.isascii() or not text.isdigit():
                continue
            if not any(text in str(candidate) for candidate in candidates):
                continue
        cell = _ruled_cell(image, (x0, y0, x1, y1))
        if cell and cell[1] < bottom and cell[3] > top:
            cells.add(cell)

    if not cells and field == "line_number":
        cell = position_cell_left_of_description(image, anchor)
        if cell:
            cells.add(cell)
    if len(cells) != 1:
        return None
    x0, y0, x1, y1 = cells.pop()
    crop = image[y0:y1 + 1, x0:x1 + 1]
    if field != "line_number":
        return crop, None

    parts = []
    for polygon, text, confidence in records:
        left, top, right, bottom = _bounds(polygon)
        if (
            x0 <= left < right <= x1 + 1 and y0 <= top < bottom <= y1 + 1
            and confidence >= 0.75 and text.isascii() and text.isdigit()
        ):
            parts.append((top, left, bottom, text))

    rows = []
    for top, left, bottom, text in sorted(parts):
        if not rows or top >= rows[-1][0]:
            rows.append((bottom, []))
        rows[-1][1].append((left, text))
    digits = "".join(text for _, row in rows for _, text in sorted(row))
    joined = int(digits) if len(parts) > 1 and len(digits) <= 9 else None
    return crop, joined
