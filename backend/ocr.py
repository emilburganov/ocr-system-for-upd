"""Read text from a rendered page with local Tesseract models."""

import os
import subprocess

MAX_HINT_CHARS = 12_000


def read_text_hint(image: bytes) -> str | None:
    """Return OCR text, or None when the engine is unavailable or fails."""
    result = read_tesseract(image)
    if result is None:
        return None
    text = result.strip()
    if len(text) > MAX_HINT_CHARS:
        # Drop the last partial line so a number cannot be cut in the middle.
        text = text[: MAX_HINT_CHARS + 1].rpartition("\n")[0].rstrip()
    return text


def read_tesseract(image: bytes, *options: str, page_segmentation: int = 11) -> str | None:
    child_env = {**os.environ, "OMP_THREAD_LIMIT": "1"}
    child_env.pop("OPENAI_API_KEY", None)
    try:
        result = subprocess.run(
            ["tesseract", "stdin", "stdout", "-l", "rus+eng", "--oem", "1",
             "--psm", str(page_segmentation), *options],
            input=image,
            capture_output=True,
            check=True,
            timeout=15,
            env=child_env,
        )
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None

    return result.stdout.decode("utf-8", errors="replace")
