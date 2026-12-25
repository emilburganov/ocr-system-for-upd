"""Connect the document pipeline to the configured OCR provider."""

from functools import partial

from .config import OpenAISettings
from .document import normalize_page
from .errors import PrototypeError
from .ocr import orient_page, read_text_hint
from .openai_api import OpenAIPageReader, responses_url
from .pdf import open_pdf, render_page, render_table_start
from .pipeline import run
from .recovery import recheck_table_cells


def recognize_page(document, page, schema, reader):
    image = orient_page(render_page(document, page))
    ocr_hint = read_text_hint(image)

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

    def create_reader(usage_records, *, on_wait=None):
        if not settings.key:
            raise PrototypeError("Укажите OPENAI_API_KEY в файле .env или в окружении.")
        return OpenAIPageReader(
            model=model,
            key=settings.key,
            endpoint=responses_url(settings.base_url),
            usage_records=usage_records,
            on_wait=on_wait,
        )

    return partial(
        run, open_document=open_pdf, recognize_page=recognize_page, create_reader=create_reader,
    )
