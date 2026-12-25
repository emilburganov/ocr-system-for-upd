"""Document checks kept separate from the CRM JSON contract."""

from collections import Counter
from decimal import Decimal

CENT = Decimal("0.01")
TOTAL_COLUMNS = {
    "total_amount_without_vat": "sum_price",
    "total_vat_amount": "vat_amount",
    "total_amount": "sum_price_with_vat",
}


def _decimal(value):
    return Decimal(str(value))


def validate_document(result, pages, page_count):
    issues = []
    numbers = []
    for page, data in sorted(pages.items()):
        page_numbers = []
        for index, line in enumerate(data["lines"], 1):
            number = line.get("line_number")
            where = {"page": page, "row": index, "line_number": number}
            if number is None:
                issues.append({"code": "missing_line_number", **where})
            else:
                numbers.append(number)
                page_numbers.append(number)

            for field in ("description", "quantity", "price", *TOTAL_COLUMNS.values()):
                if line.get(field) is None:
                    issues.append({"code": "missing_line_field", "field": field, **where})

            net, vat, gross = (line.get(key) for key in ("sum_price", "vat_amount", "sum_price_with_vat"))
            if None not in (net, vat, gross):
                difference = _decimal(gross) - _decimal(net) - _decimal(vat)
                if abs(difference) > CENT:
                    issues.append({"code": "line_vat_mismatch", "difference": difference, **where})

            quantity, price = line.get("quantity"), line.get("price")
            if None not in (quantity, price, net):
                quantity = _decimal(quantity)
                difference = quantity * _decimal(price) - _decimal(net)
                # The printed unit price may already be rounded to cents.
                tolerance = abs(quantity) * CENT / 2 + CENT
                if abs(difference) > tolerance:
                    issues.append({"code": "line_price_mismatch", "difference": difference, **where})

        observed = set(data.get("grid_line_numbers", ()))
        for number in sorted(observed.difference(page_numbers)):
            issues.append({"code": "grid_line_missing", "page": page, "line_number": number})
        for item in data.get("review_fields", ()):
            issues.append({"code": "field_needs_review", **item})

    full_document = len(pages) == page_count
    for number, count in sorted(Counter(numbers).items()):
        if count > 1:
            issues.append({"code": "duplicate_line_number", "line_number": number, "count": count})
    if any(b < a for a, b in zip(numbers, numbers[1:])):
        issues.append({"code": "line_numbers_out_of_order"})

    if full_document:
        if not result["lines"]:
            issues.append({"code": "no_product_lines"})
        for a, b in zip(numbers, numbers[1:]):
            if b > a + 1:
                issues.append({"code": "line_number_gap", "after": a, "before": b})
        _check_totals(result, issues)

    return {
        "status": "needs_review" if issues else ("passed" if full_document else "partial"),
        "page_count": page_count,
        "checked_pages": sorted(pages),
        "line_count": len(result["lines"]),
        "document_totals_check_applicable": full_document,
        "issues": issues,
    }


def _check_totals(result, issues):
    invoice = result["invoice"]
    for field in ("number", "invoice_date", "vendor_name", "vendor_inn"):
        if invoice[field] is None:
            issues.append({"code": "missing_invoice_field", "field": field})

    for field, column in TOTAL_COLUMNS.items():
        total = invoice[field]
        if total is None:
            issues.append({"code": "missing_document_total", "field": field})
            continue
        values = [line[column] for line in result["lines"]]
        if any(value is None for value in values):
            issues.append({"code": "incomplete_total_column", "field": column})
            continue
        difference = _decimal(total) - sum(map(_decimal, values))
        if abs(difference) > CENT:
            issues.append({"code": "document_total_mismatch", "field": field, "difference": difference})
