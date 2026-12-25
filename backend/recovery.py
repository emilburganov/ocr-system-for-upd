"""Recheck ambiguous fields against the scan."""

from collections import Counter
from decimal import Decimal

from .document import normalize_and_validate, object_schema
from .errors import PrototypeError, RecognitionCancelled, TemporaryAPIError
from .pdf import render_table_check
from .table_cells import locate_table_cell
from .table_columns import grid_readings


def recheck_invoice_fields(page, image, schema, data, *, reader, ocr_hint=None):
    invoice = data["invoice"]
    properties = schema["properties"]["invoice"]["properties"]
    fields = {}

    consignee = invoice["consignee"]
    if (consignee["name"] is None or consignee["address"] is None) and (
        any(consignee.values()) or any(invoice["buyer"].values())
    ):
        missing = {name: field for name, field in properties["consignee"]["properties"].items()
                   if consignee[name] is None}
        fields["consignee"] = object_schema(missing)

    signer = invoice["signer"]
    if signer["last_name"] and signer["authority_type"] is None:
        fields["signer"] = object_schema({
            "authority_type": properties["signer"]["properties"]["authority_type"],
        })

    if not fields:
        return

    check_schema = {
        **object_schema({"invoice": object_schema(fields)}),
        "definitions": schema["definitions"],
    }
    instructions = []
    if "consignee" in fields:
        instructions.append(
            "Перечитай строку «Грузополучатель и его адрес». Заполни запрошенные поля "
            "по этой строке. Реквизиты другой стороны используй только при явной отсылке к ней."
        )
    if "signer" in fields:
        instructions.append(
            f"Найди в блоке подписей подписанта с фамилией {signer['last_name']}. "
            "Перепиши должность, явно связанную с этим подписантом. "
            "Ищи её рядом с подписью и в связанных строках. Если должность не видна, верни null."
        )

    try:
        candidate = reader.read(
            image, page, check_schema, ocr_hint=ocr_hint,
            additional_instruction=" ".join(instructions),
        )
        verified = normalize_and_validate(candidate, check_schema)["invoice"]
    except (RecognitionCancelled, TemporaryAPIError):
        raise
    except (PrototypeError, OSError, ValueError):
        return

    for block, values in verified.items():
        invoice[block].update({name: value for name, value in values.items() if value is not None})


def _quantity_matches_total(line, quantity):
    price, total = line.get("price"), line.get("sum_price")
    if quantity is None or price is None or total is None or price <= 0:
        return None
    quantity, price, total = (Decimal(str(value)) for value in (quantity, price, total))
    return abs(quantity * price - total) <= Decimal("0.01")


def verify_payment_totals(page, schema, data, reader, totals):
    """Use only the cells of the printed payment-total row for invoice totals."""
    invoice = data["invoice"]
    properties = schema["properties"]["invoice"]["properties"]
    names = ("total_amount_without_vat", "total_vat_amount", "total_amount")
    for name in names:
        invoice[name] = None
    if totals is None:
        return

    data["totals_from_payment_row"] = True
    for name in names:
        first = totals.values.get(name)
        second = totals.checks.get(name)
        if first is not None and first == second:
            invoice[name] = first
            continue

        candidates = {value for value in (first, second) if value is not None}
        if not candidates or name not in totals.crops:
            continue
        check_schema = {
            **object_schema({name: properties[name]}),
            "definitions": schema["definitions"],
        }
        try:
            answer = reader.read(
                totals.crops[name], page, check_schema,
                additional_instruction=(
                    "Изображение содержит одну ячейку строки «Всего к оплате». "
                    "Перепиши только напечатанную сумму. Если она не читается, верни null."
                ),
            )
            value = normalize_and_validate(answer, check_schema)[name]
        except (RecognitionCancelled, TemporaryAPIError):
            raise
        except (PrototypeError, OSError, ValueError):
            continue
        if value in candidates:
            invoice[name] = value


def recover_missing_rows(page, schema, data, reader, grid_items):
    """Read a missing row only when its position in the scan is established."""
    lines = data["lines"]
    if len(grid_items) <= len(lines) or not lines:
        return

    model_numbers = [line["line_number"] for line in lines]
    scan_numbers = [item.values["line_number"] for item in grid_items]
    existing = set(model_numbers)
    if [number for number in scan_numbers if number in existing] != model_numbers:
        return

    line_schema = schema["properties"]["lines"]["items"]
    check_schema = {
        **object_schema({"lines": {"type": "array", "items": line_schema}}),
        "definitions": schema["definitions"],
    }
    by_number = {line["line_number"]: line for line in lines}
    for item in grid_items:
        number = item.values["line_number"]
        if number in existing or item.row_image is None:
            continue
        try:
            candidate = reader.read(
                item.row_image, page, check_schema,
                additional_instruction=(
                    "На изображении ровно одна товарная строка. Перепиши её из ячеек. "
                    "Если номер или наименование не читаются, верни пустой массив."
                ),
            )
            recovered = normalize_and_validate(candidate, check_schema)["lines"]
        except (RecognitionCancelled, TemporaryAPIError):
            raise
        except (PrototypeError, OSError, ValueError):
            continue
        if len(recovered) == 1 and recovered[0]["line_number"] == number and recovered[0]["description"]:
            by_number[number] = recovered[0]
    data["lines"] = [by_number[number] for number in scan_numbers if number in by_number]


def verify_scan_grid(page, image, schema, data, reader, grid_items):
    """Compare physically separated cells with the model's page extraction."""
    lines = data["lines"]
    fields = schema["properties"]["lines"]["items"]["properties"]
    by_number = {item.values["line_number"]: item for item in grid_items}
    counts = Counter(line["line_number"] for line in lines)
    checked = set()
    unmatched_indices = [
        index for index, (line, item) in enumerate(zip(lines, grid_items))
        if line["line_number"] != item.values["line_number"]
    ] if len(lines) == len(grid_items) else []
    single_mismatch = unmatched_indices[0] if len(unmatched_indices) == 1 else None

    for index, line in enumerate(lines):
        number = line["line_number"]
        matched = by_number.get(number) if counts[number] == 1 else None
        if index == single_mismatch:
            matched = grid_items[index]
        if matched is None:
            continue

        for field, local_value in matched.values.items():
            checked.add((index, field))
            if field in matched.checks and matched.checks[field] == local_value:
                line[field] = local_value
                continue
            if line[field] != local_value:
                # A position is accepted only if the crop confirms the digits
                # read inside physical boundaries by the local recognizer.
                expected = local_value if field == "line_number" else None
                _resolve_cell(
                    page, image, (), data, index, field, local_value,
                    fields, schema["definitions"], reader, cell=(matched.crops[field], expected),
                )

    return checked


def recheck_table_cells(page, image, schema, data, *, reader, ocr_hint=None, records=(), checked=()):
    _recheck_table_values(
        page, image, schema, data, reader=reader, ocr_hint=ocr_hint, records=records, checked=checked,
    )
    if len(data["lines"]) > 1:
        _recheck_wrapped_numbers(page, image, schema, data, reader, records, checked)
    _verify_grid_readings(page, image, schema, data, reader, records, checked)
    _reject_unverified_net_copy(page, data, checked)


def _reject_unverified_net_copy(page, data, checked):
    field = "sum_price_with_vat"
    for index, line in enumerate(data["lines"]):
        if (index, field) in checked:
            continue
        gross, vat = line.get(field), line.get("vat_amount")
        # A copied net amount is a known OCR error when tax is printed.
        # Without a verified cell, keep the field empty instead of calculating it.
        if gross is not None and gross == line.get("sum_price") and vat not in (None, 0):
            line[field] = None
            data.setdefault("review_fields", []).append({
                "page": page, "row": index + 1, "field": field, "reason": "value_not_confirmed",
            })


def _verify_grid_readings(page, image, schema, data, reader, records, checked):
    fields = schema["properties"]["lines"]["items"]["properties"]
    flagged = {(item["row"], item["field"]) for item in data.get("review_fields", ())}

    for index, field, local_value, crop in grid_readings(image, records, data["lines"]):
        if (index, field) in checked or (index + 1, field) in flagged:
            continue
        model_value = data["lines"][index][field]
        if model_value != local_value:
            _resolve_cell(
                page, image, records, data, index, field, local_value,
                fields, schema["definitions"], reader, cell=(crop, None),
            )


def _recheck_wrapped_numbers(page, image, schema, data, reader, records, checked):
    properties = schema["properties"]["lines"]["items"]["properties"]
    for index, line in enumerate(data["lines"]):
        if (index, "line_number") in checked:
            continue
        number = line["line_number"]
        cell = locate_table_cell(
            image, records, line.get("description"), "line_number",
            {number} if number is not None else set(),
        )
        if cell is None:
            continue
        _, joined = cell
        if joined is not None and joined != number:
            _resolve_cell(
                page, image, records, data, index, "line_number", joined,
                properties, schema["definitions"], reader, cell=cell,
            )


def _recheck_table_values(page, image, schema, data, *, reader, ocr_hint, records, checked):
    lines = data["lines"]
    suspicious = []
    for index, line in enumerate(lines):
        if (index, "quantity") in checked:
            continue
        code = line["unit_okei_code"]
        if code and code.isascii() and code.isdecimal() and line["quantity"] == int(code):
            suspicious.append(line)
    needs_recheck = [
        line for index, line in enumerate(lines)
        if (index, "quantity") not in checked and _quantity_matches_total(line, line["quantity"]) is False
    ]
    if len(suspicious) >= 2:
        needs_recheck.extend(line for line in suspicious if line not in needs_recheck)
    check_quantity = bool(needs_recheck)
    check_number = len(lines) == 1 and bool(lines[0]["description"]) and (0, "line_number") not in checked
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
    except (PrototypeError, OSError, ValueError):
        pass

    if check_number:
        number = verified[0]["line_number"] if len(verified) == 1 else None
        _resolve_cell(page, image, records, data, 0, "line_number", number, fields, schema["definitions"], reader)
    if check_quantity:
        numbers = Counter(row["line_number"] for row in verified)
        quantities = {
            row["line_number"]: row["quantity"]
            for row in verified
            if row["line_number"] is not None and numbers[row["line_number"]] == 1
        }
        original_numbers = Counter(row["line_number"] for row in lines)
        recheck_ids = {id(line) for line in needs_recheck}
        for index, line in enumerate(lines):
            if id(line) not in recheck_ids:
                continue
            number = line["line_number"]
            quantity = quantities.get(number) if original_numbers[number] == 1 else None
            if check_number and len(verified) == 1:
                quantity = verified[0]["quantity"]
            _resolve_cell(page, image, records, data, index, "quantity", quantity, fields, schema["definitions"], reader)


def _resolve_cell(
    page, image, records, data, index, field, second, fields, definitions, reader, *, cell=None,
):
    line = data["lines"][index]
    first = line[field]
    if field != "line_number" and first is not None and first == second:
        return

    candidates = {value for value in (first, second) if value is not None}
    if cell is None:
        cell = locate_table_cell(image, records, line.get("description"), field, candidates)
    confirmed = None
    reason = "cell_not_located"
    if cell is not None:
        crop, joined = cell
        reason = "value_not_confirmed"
        check_schema = {**object_schema({field: fields[field]}), "definitions": definitions}
        try:
            answer = reader.read(
                crop, page, check_schema,
                additional_instruction=(
                    "Изображение содержит одну ячейку с видимыми границами. Прочитай только "
                    "значение внутри неё. Учти все перенесённые части числа сверху вниз. "
                    "Если целиком прочитать значение нельзя, верни null."
                ),
            )
            value = normalize_and_validate(answer, check_schema)[field]
            if joined is not None:
                if value == joined:
                    confirmed = value
            elif value is not None and value in candidates:
                confirmed = value
            elif field == "line_number" and value is not None and value > 0:
                confirmation = reader.read(
                    crop, page, check_schema,
                    additional_instruction=(
                        "Проверь номер по каждой печатной строке внутри этой ячейки. "
                        "Соедини прочитанные группы цифр сверху вниз без пробелов. "
                        "Если хотя бы одна группа не читается, верни null."
                    ),
                )
                if normalize_and_validate(confirmation, check_schema)[field] == value:
                    confirmed = value
        except (RecognitionCancelled, TemporaryAPIError):
            raise
        except (PrototypeError, OSError, ValueError):
            pass

    if field == "line_number" and confirmed is not None and confirmed <= 0:
        confirmed = None
    line[field] = confirmed
    if confirmed is None:
        data.setdefault("review_fields", []).append({
            "page": page, "row": index + 1, "field": field, "reason": reason,
        })
