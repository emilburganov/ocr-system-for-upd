"""Document schemas, normalization and control-document checks."""

import re
from decimal import Decimal

from jsonschema import Draft7Validator, FormatChecker, ValidationError

from .errors import PrototypeError

def object_schema(properties):
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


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
    return page


def assemble_document(extracted_pages, schema):
    """Combine the extracted pages in PDF order, regardless of recognition order."""
    invoice = {}
    lines = []
    for page in sorted(extracted_pages):
        extracted = extracted_pages[page]
        _merge_printed_fields(invoice, extracted.get("invoice", {}))
        lines.extend(extracted["lines"])
    document = normalize_and_validate({"invoice": invoice, "lines": lines}, schema)
    totals = document["invoice"]
    _fill_invoice_details(totals)
    gross, vat = totals["total_amount"], totals["total_vat_amount"]
    if totals["total_amount_without_vat"] is None and gross is not None and vat is not None:
        totals["total_amount_without_vat"] = gross - vat
    return document


def _merge_printed_fields(target, source):
    for name, value in source.items():
        current = target.get(name)
        if isinstance(current, dict) and isinstance(value, dict):
            _merge_printed_fields(current, value)
        elif current is None:
            target[name] = {} if isinstance(value, dict) else value
            if isinstance(value, dict):
                _merge_printed_fields(target[name], value)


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
