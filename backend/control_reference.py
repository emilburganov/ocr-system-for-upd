"""Load an optional local reference for a specific PDF."""

import json
import os
import re
from dataclasses import dataclass
from decimal import Decimal
from hashlib import sha256
from pathlib import Path

from .errors import PrototypeError

DEFAULT_REFERENCE = (
    Path(__file__).resolve().parent.parent / "control-reference.local.json"
)
TEXT_FIELDS = {"number", "invoice_date"}
AMOUNT_FIELDS = {"total_amount_without_vat", "total_vat_amount", "total_amount"}


@dataclass(frozen=True)
class ControlReference:
    fields: dict[str, str | int | Decimal]
    line_numbers: dict[int, list[int]]


def _parse_reference(data):
    checksum = data["sha256"]
    if re.fullmatch(r"[a-fA-F0-9]{64}", checksum) is None:
        raise ValueError("Invalid SHA-256")

    fields = data["fields"]
    for field, value in fields.items():
        valid_text = field in TEXT_FIELDS and isinstance(value, str)
        valid_amount = field in AMOUNT_FIELDS and type(value) in (int, Decimal)
        if not (valid_text or valid_amount):
            raise ValueError("Invalid reference field")

    line_numbers = {}
    for page, numbers in data["line_numbers"].items():
        if re.fullmatch(r"[1-9][0-9]*", page) is None or not isinstance(numbers, list):
            raise ValueError("Invalid reference page")
        if any(type(number) is not int or number < 1 for number in numbers):
            raise ValueError("Invalid reference line number")
        line_numbers[int(page)] = numbers
    return checksum.lower(), ControlReference(fields=fields, line_numbers=line_numbers)


def reference_for_pdf(
    pdf: Path, reference_path: Path | None = None
) -> ControlReference | None:
    configured_path = os.environ.get("UPD_CONTROL_REFERENCE")
    path = reference_path or (
        Path(configured_path) if configured_path else DEFAULT_REFERENCE
    )
    if not path.is_file() and reference_path is None and not configured_path:
        return None

    try:
        data = json.loads(path.read_text(encoding="utf-8"), parse_float=Decimal)
        expected_hash, reference = _parse_reference(data)
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as error:
        raise PrototypeError("Не удалось прочитать локальный эталон УПД.") from error

    digest = sha256()
    with pdf.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return reference if digest.hexdigest() == expected_hash else None
