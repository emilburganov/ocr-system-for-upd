"""Shared configuration for the CLI and the web server."""

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import dotenv_values

from .openai_api import DEFAULT_BASE_URL

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class OpenAISettings:
    key: str | None = field(repr=False)
    base_url: str


def load_openai_settings():
    file_settings = dotenv_values(PROJECT_ROOT / ".env", interpolate=False)
    return OpenAISettings(
        key=os.getenv("OPENAI_API_KEY") or file_settings.get("OPENAI_API_KEY"),
        base_url=os.getenv("OPENAI_BASE_URL")
        or file_settings.get("OPENAI_BASE_URL")
        or DEFAULT_BASE_URL,
    )
