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


def render_page(pdf, page, directory):
    prefix = directory / f"page-{page}"
    run_poppler(
        "pdftoppm",
        "-f",
        str(page),
        "-l",
        str(page),
        "-singlefile",
        "-scale-to",
        "2200",
        "-png",
        str(pdf),
        str(prefix),
    )
    return _take_rendered_image(prefix)


def render_first_page_table_tail(pdf, directory, full_page_image):
    """Render the bottom quarter using the dimensions of the full-page PNG."""
    if len(full_page_image) < 24 or not full_page_image.startswith(
        b"\x89PNG\r\n\x1a\n"
    ):
        raise PrototypeError(
            "Не удалось определить размеры изображения первой страницы."
        )
    width, height = unpack_from(">II", full_page_image, 16)
    longest = max(width, height)
    if not width or not height:
        raise PrototypeError("Некорректные размеры первой страницы.")
    scaled_width = (width * 3200 + longest - 1) // longest
    scaled_height = (height * 3200 + longest - 1) // longest
    top = scaled_height * 3 // 4
    prefix = directory / "page-1-table-tail"
    run_poppler(
        "pdftoppm",
        "-f",
        "1",
        "-l",
        "1",
        "-singlefile",
        "-scale-to",
        "3200",
        "-x",
        "0",
        "-y",
        str(top),
        "-W",
        str(scaled_width),
        "-H",
        str(scaled_height - top),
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
