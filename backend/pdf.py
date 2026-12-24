"""Read and render PDF pages with Poppler."""

import os
import re
import subprocess
from struct import unpack_from

from .errors import PrototypeError


def run_poppler(*args):
    child_env = {**os.environ, "LC_ALL": "C"}
    child_env.pop("OPENAI_API_KEY", None)
    try:
        return subprocess.run(
            args, check=True, capture_output=True, timeout=60, env=child_env
        ).stdout
    except FileNotFoundError as error:
        raise PrototypeError(f"Не найден {args[0]}. Установите Poppler.") from error
    except subprocess.CalledProcessError as error:
        message = error.stderr.decode("utf-8", errors="replace").strip()
        raise PrototypeError(f"{args[0]} завершился с ошибкой. {message}") from error


def pdf_page_count(pdf):
    metadata = run_poppler("pdfinfo", str(pdf)).decode("utf-8", errors="replace")
    match = re.search(r"^Pages:\s+(\d+)", metadata, re.MULTILINE)
    if match is None:
        raise PrototypeError("Не удалось определить число страниц PDF.")
    return int(match[1])


def render_page(pdf, page, directory, *, scale=2200):
    prefix = directory / f"page-{page}-{scale}"
    run_poppler(
        "pdftoppm",
        "-f",
        str(page),
        "-l",
        str(page),
        "-singlefile",
        "-scale-to",
        str(scale),
        "-png",
        str(pdf),
        str(prefix),
    )
    return _take_rendered_image(prefix)


def render_first_page_table_tail(pdf, directory, full_page_image):
    """Render the bottom quarter using the dimensions of the full-page PNG."""
    width, height = _scaled_page_size(full_page_image, 3200)
    top = height * 3 // 4
    return _render_crop(pdf, 1, directory / "page-1-table-tail", 3200, top, width, height - top)


def render_table_start(pdf, page, directory, full_page_image):
    """Enlarge the left edge so narrow number cells and row borders are visible."""
    width, height = _scaled_page_size(full_page_image, 4200)
    return _render_crop(
        pdf, page, directory / f"page-{page}-table-start", 4200, 0, max(1, width // 4), height
    )


def render_table_check(pdf, page, directory, full_page_image, *, number_only):
    width, height = _scaled_page_size(full_page_image, 5000)
    if number_only:
        width = width * 2 // 5
    else:
        width = width * 2 // 3
    return _render_crop(
        pdf, page, directory / f"page-{page}-table-check", 5000, 0, max(1, width), max(1, height)
    )


def _scaled_page_size(image, scale):
    if len(image) < 24 or not image.startswith(b"\x89PNG\r\n\x1a\n"):
        raise PrototypeError("Не удалось определить размеры изображения страницы.")
    width, height = unpack_from(">II", image, 16)
    longest = max(width, height)
    if not width or not height:
        raise PrototypeError("Некорректные размеры изображения страницы.")
    return ((width * scale + longest - 1) // longest,
            (height * scale + longest - 1) // longest)


def _render_crop(pdf, page, prefix, scale, top, width, height):
    run_poppler(
        "pdftoppm",
        "-f",
        str(page),
        "-l",
        str(page),
        "-singlefile",
        "-scale-to",
        str(scale),
        "-x",
        "0",
        "-y",
        str(top),
        "-W",
        str(width),
        "-H",
        str(height),
        "-png",
        str(pdf),
        str(prefix),
    )
    return _take_rendered_image(prefix)


def _take_rendered_image(prefix):
    image = prefix.with_suffix(".png")
    try:
        return image.read_bytes()
    finally:
        image.unlink(missing_ok=True)
