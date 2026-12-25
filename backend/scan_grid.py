"""Detect a ruled table directly from scan geometry."""

from dataclasses import dataclass

import cv2 as cv
import numpy as np


@dataclass(frozen=True)
class ScanGrid:
    image: np.ndarray
    rows: tuple[int, ...]
    columns: tuple[int, ...]

    def cell(self, row, column):
        top, bottom = self.rows[row:row + 2]
        left, right = self.columns[column:column + 2]
        # Leave out the printed rules while retaining the text near them.
        return self.image[top + 2:bottom - 2, left + 2:right - 2]


def _groups(points, gap=4):
    return [group for group in np.split(points, np.flatnonzero(np.diff(points) > gap) + 1) if len(group)]


def _deskew(image, gray):
    height, width = gray.shape
    segments = cv.HoughLinesP(
        cv.Canny(gray, 50, 150), 1, np.pi / 1800, max(40, width // 18),
        minLineLength=max(120, width // 7), maxLineGap=max(8, width // 90),
    )
    if segments is None:
        return image, gray
    slopes = []
    for x0, y0, x1, y1 in segments.reshape(-1, 4):
        dx, dy = int(x1) - int(x0), int(y1) - int(y0)
        if abs(dx) >= width / 7 and abs(dy) < abs(dx) * 0.06:
            slopes.append((abs(dx), np.degrees(np.arctan(dy / dx))))
    if len(slopes) < 3:
        return image, gray

    angle = float(np.median([slope for _, slope in sorted(slopes, reverse=True)[:30]]))
    if abs(angle) < 0.1:
        return image, gray
    matrix = cv.getRotationMatrix2D((width / 2, height / 2), angle, 1)
    aligned = cv.warpAffine(image, matrix, (width, height), borderValue=(255, 255, 255))
    return aligned, cv.cvtColor(aligned, cv.COLOR_RGB2GRAY)


def detect_scan_grids(image):
    gray = cv.cvtColor(image, cv.COLOR_RGB2GRAY)
    image, gray = _deskew(image, gray)
    height, width = gray.shape
    ink = (gray < 180).astype(np.uint8)

    horizontal = cv.morphologyEx(
        ink, cv.MORPH_OPEN, cv.getStructuringElement(cv.MORPH_RECT, (max(40, width // 37), 1)),
    )
    strength = np.count_nonzero(horizontal, axis=1)
    # A photocopied rule can drift a few pixels over the width of the page.
    # Measure support in a narrow band while keeping the original peak as its center.
    nearby = cv.dilate(horizontal, cv.getStructuringElement(cv.MORPH_RECT, (1, 5)))
    band_strength = np.count_nonzero(nearby, axis=1)
    candidates = []
    for support in (strength, band_strength):
        grid = _build_grid(image, ink, horizontal, strength, support)
        if grid is not None and not any(
            old.rows == grid.rows and old.columns == grid.columns for old in candidates
        ):
            candidates.append(grid)
    return candidates


def _build_grid(image, ink, horizontal, strength, support):
    height, width = ink.shape
    groups = _groups(np.flatnonzero(support >= width * 0.50))
    row_edges = np.array([group[np.argmax(strength[group])] for group in groups], dtype=int)
    runs = _groups(row_edges, gap=max(25, int(height * 0.145)))
    if not runs:
        return None
    rows = max(runs, key=len)
    if len(rows) < 4:
        return None

    # Count vertical rules inside each horizontal band. Repeated positions are
    # more reliable than an uninterrupted line across a warped scan.
    votes = np.zeros(width, dtype=int)
    for top, bottom in zip(rows, rows[1:]):
        if bottom - top < 8:
            continue
        band = ink[top + 3:bottom - 3]
        strong = np.flatnonzero(band.mean(axis=0) >= 0.80)
        for group in _groups(strong):
            if len(group) < width * 0.012:
                center = int(np.median(group))
                votes[max(0, center - 3):center + 4] += 1

    groups = _groups(np.flatnonzero(votes >= max(2, (len(rows) - 1) // 4)), gap=5)
    columns = tuple(int(np.median(group[votes[group] == votes[group].max()])) for group in groups)
    if len(columns) < 10:
        return None
    # Keep only axes that meet the horizontal rules of the selected table.
    columns = tuple(
        x for x in columns
        if sum(bool(horizontal[max(0, y - 6):y + 7, max(0, x - 5):x + 6].any()) for y in rows)
        >= len(rows) * 0.55
    )
    if len(columns) < 10:
        return None
    return ScanGrid(image, tuple(map(int, rows)), columns)
