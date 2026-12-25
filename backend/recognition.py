"""Connect the document pipeline to the configured OCR provider."""

from functools import partial
from os import getenv

from .concurrency import MAX_PAGE_WORKERS
from .config import OpenAISettings
from .document import normalize_page
from .errors import PrototypeError
from .ocr import orient_page, read_text_hint
from .openai_api import OpenAIPageReader, responses_url
from .pdf import open_pdf, render_page, render_table_start
from .pipeline import run
from .recovery import recheck_table_cells


def prepare_page(document, page):
    """Keep PyMuPDF and RapidOCR on the document thread."""
    image = orient_page(render_page(document, page))
    return image, read_text_hint(image)


def recognize_page(prepared, page, schema, reader):
    image, ocr_hint = prepared

    extracted = reader.read(
        image, page, schema,
        table_start=render_table_start(image),
        ocr_hint=ocr_hint,
    )
    data = normalize_page(extracted, schema)
    recheck_table_cells(page, image, schema, data, reader=reader, ocr_hint=ocr_hint)
    return data


def create_document_runner(model: str, settings: OpenAISettings):
    """Build the document runner for the web server."""

    def create_reader(usage_records, *, on_wait=None, concurrency):
        if not settings.key:
            raise PrototypeError("Укажите OPENAI_API_KEY в файле .env или в окружении.")
        return OpenAIPageReader(
            model=model,
            key=settings.key,
            endpoint=responses_url(settings.base_url),
            usage_records=usage_records,
            on_wait=on_wait,
            concurrency=concurrency,
        )

    try:
        workers = int(getenv("UPD_PAGE_WORKERS", "2"))
        if not 1 <= workers <= MAX_PAGE_WORKERS:
            raise ValueError
    except ValueError as error:
        raise PrototypeError(f"Укажите UPD_PAGE_WORKERS от 1 до {MAX_PAGE_WORKERS}.") from error

    return partial(
        run, open_document=open_pdf, prepare_page=prepare_page, recognize_page=recognize_page,
        create_reader=create_reader, workers=workers,
    )
