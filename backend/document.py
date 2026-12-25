"""Document schemas, normalization and control-document checks."""

import re
from datetime import date
from decimal import Decimal

from jsonschema import Draft7Validator, FormatChecker, ValidationError

from .errors import PrototypeError

DECIMAL_FIELDS = {
    "quantity", "price", "sum_price", "sum_price_with_vat", "vat_amount",
    "total_amount_without_vat", "total_vat_amount", "total_amount",
}


RUSSIAN_MONTHS = (
    "января", "февраля", "марта", "апреля", "мая", "июня",
    "июля", "августа", "сентября", "октября", "ноября", "декабря",
)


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
    total_pages = [
        extracted["invoice"] for extracted in extracted_pages.values()
        if extracted.get("totals_from_payment_row")
    ]
    for name in ("total_amount_without_vat", "total_vat_amount", "total_amount"):
        # Earlier saved pages can contain unverified subtotals. Only the
        # detected payment row supplies totals for a newly assembled result.
        values = {page[name] for page in total_pages if page.get(name) is not None}
        invoice[name] = next(iter(values)) if len(values) == 1 else None

    document = normalize_and_validate({"invoice": invoice, "lines": lines}, schema)
    _fill_invoice_details(document["invoice"])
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


def _parse_printed_date(text):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return None

    text = re.sub(r"\s+(?:г\.?|года)$", "", text.strip(), flags=re.IGNORECASE)
    parts = text.casefold().split("." if "." in text else None)
    if len(parts) != 3:
        return None
    day, month, year = parts
    if month in RUSSIAN_MONTHS:
        month = str(RUSSIAN_MONTHS.index(month) + 1)
    if len(year) != 4 or not all(part.isascii() and part.isdecimal() for part in (day, month, year)):
        return None
    try:
        return date(int(year), int(month), int(day)).isoformat()
    except ValueError:
        return None


def _split_shipping_document(document):
    name = document.get("name")
    if not name:
        return

    # Peel off a terminal date only when it is explicitly introduced by «от».
    dated = re.fullmatch(r"(.+?)\s+от\s+(.+)", name.strip(), re.IGNORECASE)
    if dated:
        printed_date = _parse_printed_date(dated[2])
        if printed_date:
            document["date"] = document.get("date") or printed_date
            name = dated[1]

    numbered = re.fullmatch(r"(.+?)\s*,?\s*№\s*([^\s,]+)", name.strip())
    if numbered:
        document["number"] = document.get("number") or numbered[2]
        name = numbered[1]

    document["name"] = name.rstrip(" ,")


def _fill_invoice_details(invoice):
    shipping_document = invoice.get("shipping_document")
    if shipping_document:
        _split_shipping_document(shipping_document)

    consignee = invoice.get("consignee")
    if consignee and consignee.get("name") and consignee.get("address"):
        name = " ".join(consignee["name"].casefold().split())
        address = " ".join(consignee["address"].casefold().split())
        if address == name:
            consignee["address"] = None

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

    if signer and signer["first_name"]:
        first_name = signer["first_name"].strip()
        if re.fullmatch(r"[^Wd_]|(?:[^Wd_].s*)+", first_name):
            signer["first_name"] = None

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
                    if key in DECIMAL_FIELDS and isinstance(fields.get(key), str)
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
