"""Document schemas, normalization and control-document checks."""

from decimal import Decimal

from jsonschema import Draft7Validator, FormatChecker, ValidationError

from .control_reference import CONTROL_FIELDS, CONTROL_LINE_NUMBERS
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
    return normalize_and_validate({"invoice": invoice, "lines": lines}, schema)


def normalize_unreadable(value, validator):
    """Keep the output shape and replace unreadable nullable fields with null."""
    schema = validator.schema
    if schema.get("type") == "object":
        if value is not None and not isinstance(value, dict):
            return value
        fields = {} if value is None else value
        return {
            **fields,
            **{
                key: normalize_unreadable(
                    fields.get(key), validator.evolve(schema=child)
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


def check_amount(rule, expected, printed, **location):
    check = {"rule": rule, **location}
    if expected is None or printed is None:
        return {**check, "status": "not_checked", "reason": "missing_value"}
    difference = printed - expected
    return {
        **check,
        "status": "match" if difference == 0 else "difference",
        "calculated": expected,
        "printed": printed,
        "printed_minus_calculated": difference,
    }


def check_line(line, page):
    location = {"page": page, "line_number": line["line_number"]}
    quantity, price, net = line["quantity"], line["price"], line["sum_price"]
    vat, gross, rate = line["vat_amount"], line["sum_price_with_vat"], line["vat_rate"]
    return [
        check_amount(
            "quantity_times_price",
            quantity * price if None not in (quantity, price) else None,
            net,
            **location,
        ),
        check_amount(
            "net_plus_vat",
            net + vat if None not in (net, vat) else None,
            gross,
            **location,
        ),
        check_amount(
            "vat_at_printed_rate",
            net * rate / Decimal(100)
            if net is not None and type(rate) in (int, Decimal)
            else None,
            vat,
            **location,
        ),
    ]


def check_page_numbers(page, lines, *, control_document):
    actual = [line["line_number"] for line in lines]
    check = {
        "page": page,
        "actual_line_numbers": actual,
        "actual_line_count": len(actual),
    }
    expected = CONTROL_LINE_NUMBERS.get(page) if control_document else None
    if expected is None:
        return {
            **check,
            "status": "not_checked",
            "reason": "no_reference_for_page"
            if control_document
            else "no_reference_for_document",
        }
    return {
        **check,
        "expected_line_numbers": expected,
        "expected_line_count": len(expected),
        "missing_line_numbers": [number for number in expected if number not in actual],
        "status": "match" if actual == expected else "difference",
    }


def verify(result, pages, *, control_document, page_count):
    invoice = result["invoice"]
    field_checks = [
        {
            "field": f"invoice.{field}",
            "expected": expected,
            "actual": invoice[field],
            "status": "match" if invoice[field] == expected else "difference",
        }
        for field, expected in (CONTROL_FIELDS.items() if control_document else ())
        if (field not in FINAL_FIELDS and invoice[field] is not None)
        or (page_count if field in FINAL_FIELDS else 1) in pages
    ]
    page_checks = []
    arithmetic = []
    for page, data in pages.items():
        page_checks.append(
            check_page_numbers(page, data["lines"], control_document=control_document)
        )
        for line in data["lines"]:
            arithmetic.extend(check_line(line, page))
    net, vat = invoice["total_amount_without_vat"], invoice["total_vat_amount"]
    arithmetic.append(
        check_amount(
            "document_net_plus_vat",
            net + vat if None not in (net, vat) else None,
            invoice["total_amount"],
            page=page_count,
        )
    )
    for column, total in TOTAL_COLUMNS.items():
        amounts = [line[column] for line in result["lines"]]
        subtotal = (
            sum(amounts) if amounts and all(x is not None for x in amounts) else None
        )
        if len(pages) == page_count:
            arithmetic.append(
                check_amount(
                    "column_sum_vs_document_total",
                    subtotal,
                    invoice[total],
                    column=column,
                    total_field=total,
                )
            )
        else:
            arithmetic.append(
                {
                    "rule": "column_sum_vs_document_total",
                    "column": column,
                    "total_field": total,
                    "status": "not_checked",
                    "reason": "partial_page_selection",
                    "selected_pages_sum": subtotal,
                    "printed_document_total": invoice[total],
                }
            )
    return {
        "control_field_checks": field_checks,
        "line_number_checks": page_checks,
        "arithmetic_checks": arithmetic,
    }
