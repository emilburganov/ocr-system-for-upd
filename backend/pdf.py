"""Render PDF pages in memory with PyMuPDF."""

from pathlib import Path

import fitz
import numpy as np

from .errors import PrototypeError


def pdf_page_count(pdf: Path) -> int:
    try:
        with fitz.open(pdf) as document:
            return document.page_count
    except (RuntimeError, ValueError) as error:
        raise PrototypeError("Не удалось открыть PDF.") from error


def render_page(pdf: Path, page: int) -> np.ndarray:
    try:
        with fitz.open(pdf) as document:
            pixmap = document[page - 1].get_pixmap(dpi=300, colorspace=fitz.csRGB, alpha=False)
            return np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(
                pixmap.height, pixmap.width, 3,
            )
    except (RuntimeError, ValueError) as error:
        raise PrototypeError(f"Не удалось отрисовать страницу {page}.") from error


def render_first_page_table_tail(image):
    return image[image.shape[0] * 3 // 4:]


def render_table_start(image):
    return image[:, :max(1, image.shape[1] // 4)]


def render_table_check(image, *, number_only):
    width = image.shape[1]
    return image[:, :max(1, width * 2 // (5 if number_only else 3))]
