"""Render PDF pages in memory with PyMuPDF."""

from pathlib import Path

import fitz
import numpy as np

from .errors import PrototypeError


def open_pdf(path: Path) -> fitz.Document:
    try:
        return fitz.open(path)
    except (RuntimeError, ValueError) as error:
        raise PrototypeError("Не удалось открыть PDF.") from error


def render_page(document: fitz.Document, page: int) -> np.ndarray:
    try:
        pixmap = document[page - 1].get_pixmap(dpi=300, colorspace=fitz.csRGB, alpha=False)
    except (RuntimeError, ValueError) as error:
        raise PrototypeError(f"Не удалось отрисовать страницу {page}.") from error

    return np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
        pixmap.height, pixmap.width, 3,
    )


def render_table_start(image):
    return image[:, :max(1, image.shape[1] // 4)]


def render_table_check(image, *, number_only):
    width = image.shape[1]
    return image[:, :max(1, width * 2 // (5 if number_only else 3))]
