"""Document schemas, normalization and control-document checks."""

import re
from decimal import Decimal

from jsonschema import Draft7Validator, FormatChecker, ValidationError

from .errors import PrototypeError

TOTAL_COLUMNS = {
    "sum_price": "total_amount_without_vat",
    "vat_amount": "total_vat_amount",
    "sum_price_with_vat": "total_amount",
}


FINAL_FIELDS = (*TOTAL_COLUMNS.values(), "transfer_info", "signer")


def object_schema(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def page_schema(document_schema, page, page_count, *, lines_only=False):
    invoice = document_schema["properties"]["invoice"]["properties"]
    fields = ["number", "invoice_date"]
    if page == 1:
        fields.extend(
            name for name in invoice if name not in FINAL_FIELDS and name not in fields
        )
    if page == page_count:
        fields.extend(FINAL_FIELDS)
    properties = {
        "lines": {
            "type": "array",
            "items": document_schema["properties"]["lines"]["items"],
        },
    }
    if fields and not lines_only:
        properties["invoice"] = object_schema({name: invoice[name] for name in fields})
    return {**object_schema(properties), "definitions": document_schema["definitions"]}


def normalize_and_validate(value, schema):
    """Convert unreadable fields to null and check the remaining structure."""
    validator = Draft7Validator(schema, format_checker=FormatChecker())
    normalized = normalize_unreadable(value, validator)
    try:
        validator.validate(normalized)
    except ValidationError as error:
        raise PrototypeError(
            f"Данные не прошли проверку схемы. Путь {error.json_path}, правило {error.validator}."
        ) from error
    return normalized


def normalize_page(value, schema):
    page = normalize_and_validate(value, schema)
    _fill_invoice_details(page.get("invoice", {}))
    for line in page["lines"]:
        line["price_with_vat"] = None
    return page


def assemble_document(extracted_pages, schema):
    """Combine the extracted pages in PDF order, regardless of recognition order."""
    invoice = {}
    lines = []
    for page in sorted(extracted_pages):
        extracted = extracted_pages[page]
        for name, value in extracted.get("invoice", {}).items():
            if invoice.get(name) is None:
                invoice[name] = value
        lines.extend(extracted["lines"])
    document = normalize_and_validate({"invoice": invoice, "lines": lines}, schema)
    totals = document["invoice"]
    _fill_invoice_details(totals)
    gross, vat = totals["total_amount"], totals["total_vat_amount"]
    if totals["total_amount_without_vat"] is None and gross is not None and vat is not None:
        totals["total_amount_without_vat"] = gross - vat
    return document


def signer_position_from_text(surname, text):
    """Use a clearly printed position near the recognized signer."""
    position = re.compile(
        r"(?:(?:генеральный|исполнительный|коммерческий|финансовый) директор"
        r"|директор|главный бухгалтер|индивидуальный предприниматель)", re.IGNORECASE,
    )
    surname_pattern = re.compile(rf"\b{re.escape(surname)}\b", re.IGNORECASE)
    lines = [" ".join(line.split()) for line in text.splitlines() if line.strip()]
    candidates = []
    for index, line in enumerate(lines):
        if surname_pattern.search(line):
            start = max(0, index - 3)
            for other_index, other in enumerate(lines[start:index + 4], start=start):
                if position.fullmatch(other):
                    candidates.append((abs(index - other_index), other.casefold()))
    if not candidates:
        return None
    distance = min(distance for distance, _ in candidates)
    nearest = {title for offset, title in candidates if offset == distance}
    return next(iter(nearest)).capitalize() if len(nearest) == 1 else None


def _fill_invoice_details(invoice):
    basis = invoice.get("transfer_info", {}).get("basis_document")
    if basis and basis["number"]:
        no_number = r"(?:б\s*[/.-]?\s*н\.?|без\s+номера)"
        marker = basis["number"].strip().removeprefix("№").strip()
        if re.fullmatch(no_number, marker, re.IGNORECASE):
            name = basis["name"]
            if name and not re.search(rf"\b{no_number}(?!\w)", name, re.IGNORECASE):
                basis["name"] = f"{name.rstrip()} {marker}"
            basis["number"] = None

    signer = invoice.get("signer")
    if signer and signer["authority_type"] and re.match(
        r"^(?:устав|доверенность|приказ|распоряжение)\b",
        signer["authority_type"].strip(), re.IGNORECASE,
    ):
        signer["authority_type"] = None
    if signer and signer["last_name"]:
        surname = re.sub(r"\s+(?:[^\W\d_]\.\s*)+$", "", signer["last_name"]).strip()
        signer["last_name"] = surname or None

    shipping_document = invoice.get("shipping_document")
    if shipping_document is not None and shipping_document["date"] is None:
        shipping_document["date"] = invoice.get("invoice_date")

    shipper = invoice.get("shipper")
    if shipper is not None and shipper["same_as_vendor"] is True:
        for field in ("name", "inn", "kpp", "address"):
            vendor_value = invoice.get(f"vendor_{field}")
            if vendor_value is not None:
                shipper[field] = vendor_value


def parse_quantity(text):
    number = re.sub(r"[ \u00a0\u202f]", "", text.strip()).replace(",", ".")
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", number):
        return Decimal(number)
    return None


def normalize_unreadable(value, validator):
    """Keep the output shape and replace unreadable nullable fields with null."""
    schema = validator.schema
    if schema.get("type") == "object":
        if value is not None and not isinstance(value, dict):
            return value
        fields = {} if value is None else value
        rate = fields.get("vat_rate")
        if "vat_rate" in schema["properties"] and isinstance(rate, str):
            number = rate.strip().removesuffix("%").strip().replace(",", ".")
            fields = {
                **fields,
                "vat_rate": Decimal(number) if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", number) else None,
            }
        return {
            **fields,
            **{
                key: normalize_unreadable(
                    parse_quantity(fields[key])
                    if key == "quantity" and isinstance(fields.get(key), str)
                    else fields.get(key),
                    validator.evolve(schema=child),
                )
                for key, child in schema["properties"].items()
            },
        }
    if schema.get("type") == "array":
        if not isinstance(value, list):
            return value
        item_validator = validator.evolve(schema=schema["items"])
        # A missing row is a coverage issue, not an empty row to add to the output.
        return [
            normalize_unreadable(item, item_validator) if item is not None else item
            for item in value
        ]

    if value is None or not validator.is_valid(None):
        return value
    if isinstance(value, str) and value.strip() in {"", "-", "--", "–", "—"}:
        return None
    return value if validator.is_valid(value) else None
