"""Connect the document pipeline to the configured OCR provider."""

from functools import partial
from pathlib import Path

from .config import OpenAISettings
from .errors import PrototypeError
from .ocr import read_text_hint
from .openai_api import OpenAIPageReader, responses_url
from .pipeline import run


def create_document_runner(model: str, settings: OpenAISettings):
    """Build the same document runner for the CLI and the web server."""

    def create_reader(responses_dir: Path):
        if not settings.key:
            raise PrototypeError("Укажите OPENAI_API_KEY в файле .env или в окружении.")
        return OpenAIPageReader(
            model=model,
            key=settings.key,
            endpoint=responses_url(settings.base_url),
            responses_dir=responses_dir,
            read_ocr=read_text_hint,
        )

    return partial(run, model=model, create_reader=create_reader)
