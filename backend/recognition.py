"""Connect the document pipeline to the configured OCR provider."""

from functools import partial

from .config import OpenAISettings
from .errors import PrototypeError
from .ocr import read_text_hint
from .openai_api import OpenAIPageReader, responses_url
from .pipeline import run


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
            read_ocr=read_text_hint,
            on_wait=on_wait,
        )

    return partial(run, create_reader=create_reader)
