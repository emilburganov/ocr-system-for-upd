"""Recheck quantities and ambiguous position numbers against the scan."""

import subprocess
from collections import Counter
from decimal import Decimal

from .document import normalize_and_validate, object_schema
from .errors import PrototypeError, RecognitionCancelled, TemporaryAPIError
from .pdf import render_table_check


def _quantity_matches_total(line, quantity):
    price, total = line.get("price"), line.get("sum_price")
    if quantity is None or price is None or total is None or price <= 0:
        return None
    quantity, price, total = (Decimal(str(value)) for value in (quantity, price, total))
    return abs(quantity * price - total) <= Decimal("0.01")


def recheck_table_cells(page, image, schema, data, *, reader, ocr_hint=None):
    lines = data["lines"]
    suspicious = []
    for line in lines:
        code = line["unit_okei_code"]
        if code and code.isascii() and code.isdecimal() and line["quantity"] == int(code):
            suspicious.append(line)
    needs_recheck = [
        line for line in lines if _quantity_matches_total(line, line["quantity"]) is False
    ]
    if len(suspicious) >= 2:
        needs_recheck.extend(line for line in suspicious if line not in needs_recheck)
    check_quantity = bool(needs_recheck)
    check_number = len(lines) == 1 and bool(lines[0]["description"])
    if not (check_number or check_quantity):
        return

    fields = {"line_number": schema["properties"]["lines"]["items"]["properties"]["line_number"]}
    if check_quantity:
        fields["quantity"] = schema["properties"]["lines"]["items"]["properties"]["quantity"]
    check_schema = {
        **object_schema({"lines": {"type": "array", "items": object_schema(fields)}}),
        "definitions": schema["definitions"],
    }
    verified = []
    try:
        crop = render_table_check(image, number_only=check_number and not check_quantity)
        candidate = reader.read(
            image, page, check_schema, table_start=crop, ocr_hint=ocr_hint,
            additional_instruction=(
                "Независимо перечитай только запрошенные ячейки каждой товарной строки. "
                "Найди заголовки и границы граф на этой странице независимо от смещения таблицы. "
                "Строка номеров граф находится над товарами. Номер позиции читай из узкой "
                "ячейки слева от наименования: собери цифры всех печатных строк внутри её границ. "
                "Найди графу количества по заголовку. Сверь её положение с графами единицы "
                "измерения и кода ОКЕИ. "
                "Сохрани напечатанные цифры и десятичный разделитель количества. "
                "Если границы нужной ячейки или её значение не видны, верни null."
            ),
        )
        verified = normalize_and_validate(candidate, check_schema)["lines"]
    except (RecognitionCancelled, TemporaryAPIError):
        raise
    except (PrototypeError, OSError, subprocess.TimeoutExpired, ValueError):
        pass

    if check_number and len(verified) == 1:
        number = verified[0]["line_number"]
        if number is not None and number > 0:
            lines[0]["line_number"] = number
    if check_quantity:
        numbers = Counter(row["line_number"] for row in verified)
        quantities = {row["line_number"]: row["quantity"] for row in verified
                      if row["line_number"] is not None and numbers[row["line_number"]] == 1}
        original_numbers = Counter(row["line_number"] for row in lines)
        for line in needs_recheck:
            number = line["line_number"]
            quantity = quantities.get(number) if original_numbers[number] == 1 else None
            line["quantity"] = quantity
