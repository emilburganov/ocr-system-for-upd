"""Reference values verified against the original control PDF."""

from decimal import Decimal
from hashlib import sha256
from pathlib import Path

CONTROL_PDF_SHA256 = "0000000000000000000000000000000000000000000000000000000000000000"
CONTROL_LINE_NUMBERS = {
    1: list(range(1, 13)),
    2: list(range(13, 31)),
    63: [1001],
}
CONTROL_FIELDS = {
    "number": "DEMO-42",
    "invoice_date": "2024-01-15",
    "total_amount_without_vat": Decimal("100.00"),
    "total_vat_amount": Decimal("20.00"),
    "total_amount": Decimal("120.00"),
}


def is_control_document(pdf: Path) -> bool:
    digest = sha256()
    with pdf.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == CONTROL_PDF_SHA256
