"""Connect the document pipeline to the configured OCR provider."""

from functools import partial
from os import getenv

from .concurrency import MAX_PAGE_WORKERS
from .config import OpenAISettings
from .document import normalize_page
from .errors import PrototypeError
from .grid_recognition import read_scan_table
from .ocr import orient_page, read_ocr, text_hint
from .openai_api import OpenAIPageReader, responses_url
from .page_sources import locate_sources, page_preview
from .pdf import open_pdf, render_page, render_table_start
from .pipeline import run
from .recovery import (
    recheck_invoice_fields, recheck_table_cells, recover_missing_rows,
    verify_payment_totals, verify_scan_grid,
)


def prepare_page(document, page):
    """Keep PyMuPDF and RapidOCR on the document thread."""
    image = orient_page(render_page(document, page))
    return image, read_ocr(image), read_scan_table(image)


def recognize_page(prepared, page, schema, reader):
    image, records, scan_table = prepared
    ocr_hint = text_hint(records)

    extracted = reader.read(
        image, page, schema,
        table_start=render_table_start(image),
        ocr_hint=ocr_hint,
    )
    data = normalize_page(extracted, schema)
    recover_missing_rows(page, schema, data, reader, scan_table.items)
    checked = verify_scan_grid(page, image, schema, data, reader, scan_table.items)
    recheck_table_cells(
        page, image, schema, data, reader=reader, ocr_hint=ocr_hint, records=records, checked=checked,
    )
    recheck_invoice_fields(page, image, schema, data, reader=reader, ocr_hint=ocr_hint)
    verify_payment_totals(page, schema, data, reader, scan_table.totals)
    review_fields = data.pop("review_fields", [])
    totals_from_payment_row = data.pop("totals_from_payment_row", False)
    data = normalize_page(data, schema)
    if totals_from_payment_row:
        data["totals_from_payment_row"] = True
    if review_fields:
        data["review_fields"] = review_fields
    if scan_table.items:
        data["grid_line_numbers"] = [item.values["line_number"] for item in scan_table.items]
    sources = locate_sources(page, data, records, image.shape)
    if sources:
        data["sources"] = sources
        data["_preview"] = page_preview(image)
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
