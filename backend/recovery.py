"""Independently read the end of the first page's table."""

import subprocess
from collections import Counter

from .document import normalize_and_validate, normalize_page, object_schema, page_schema, signer_position_from_text
from .errors import PrototypeError
from .ocr import read_text_hint
from .pdf import render_first_page_table_tail, render_page, render_table_check
from .table_grid import read_table_grid


def recover_signer_position(pdf, page, directory, data):
    signer = data.get("invoice", {}).get("signer")
    if not signer or signer["authority_type"] is not None or not signer["last_name"]:
        return
    try:
        text = read_text_hint(render_page(pdf, page, directory, scale=3200))
    except (PrototypeError, OSError, subprocess.TimeoutExpired):
        return
    if text:
        signer["authority_type"] = signer_position_from_text(signer["last_name"], text)


def reconcile_table_grid(pdf, directory, data, page_report):
    """Use local cell readings before requesting another vision pass."""
    lines = data["lines"]
    if not lines:
        return
    page = page_report["page"]
    try:
        rows = read_table_grid(render_page(pdf, page, directory, scale=2400))
        if not rows or (len(lines) == len(rows) == 1 and rows[0].number in (None, 1)):
            rows = read_table_grid(render_page(pdf, page, directory, scale=3200)) or rows
    except (PrototypeError, OSError, subprocess.TimeoutExpired):
        page_report["table_grid"] = {"status": "unavailable"}
        return
    page_report["table_grid"] = {"status": "read" if rows else "not_detected", "rows": len(rows)}
    _apply_local_rows(lines, rows, page_report["table_grid"])


def _apply_local_rows(lines, rows, diagnostics):
    by_number = {row.number: row for row in rows if row.number is not None}
    counts = Counter(line["line_number"] for line in lines)
    aligned = len(rows) == len(lines) and bool(by_number) and all(
        row.number in (None, line["line_number"]) and _compatible_code(line, row)
        for line, row in zip(lines, rows)
    )
    if len(lines) == len(rows) == 1 and _compatible_code(lines[0], rows[0]):
        line, row = lines[0], rows[0]
        printed = line["line_number"]
        if row.number is not None and (printed is None or (printed == 1 and row.number > 1)):
            line["line_number"] = row.number
            diagnostics["corrected_line_number"] = row.number
            counts[row.number] = 1
    quantities = 0
    for index, line in enumerate(lines):
        number = line["line_number"]
        row = rows[index] if aligned else None
        if not aligned and counts[number] == 1:
            row = by_number.get(number)
        if row is not None and row.quantity is not None and _compatible_code(line, row):
            if line["quantity"] != row.quantity:
                quantities += 1
            line["quantity"] = row.quantity
    diagnostics["corrected_quantities"] = quantities


def _compatible_code(line, row):
    return line["unit_okei_code"] in (None, row.unit_okei_code)


def recheck_table_cells(pdf, directory, image, schema, data, page_report, *, reader, page_count):
    page = page_report["page"]
    lines = data["lines"]
    suspicious = []
    for line in lines:
        code = line["unit_okei_code"]
        if code and code.isascii() and code.isdecimal() and line["quantity"] == int(code):
            suspicious.append(line)
    check_quantity = len(suspicious) >= 2
    check_number = (
        page == page_count and page > 1 and len(lines) == 1
        and lines[0]["line_number"] == 1 and bool(lines[0]["description"])
    )
    if not (check_number or check_quantity):
        return

    fields = {"line_number": schema["properties"]["lines"]["items"]["properties"]["line_number"]}
    if check_quantity:
        fields["quantity"] = schema["properties"]["lines"]["items"]["properties"]["quantity"]
    check_schema = {
        **object_schema({"lines": {"type": "array", "items": object_schema(fields)}}),
        "definitions": schema["definitions"],
    }
    retry = {"region": "table_cells"}
    page_report.setdefault("retries", []).append(retry)
    verified = []
    try:
        crop = render_table_check(pdf, page, directory, image, number_only=check_number)
        candidate = reader.read(
            image, page, check_schema, retry, table_start=crop,
            file_name=f"page-{page:02}-table-check.json",
            additional_instruction=(
                "Независимо перечитай только запрошенные ячейки каждой товарной строки. "
                "Найди заголовки и границы граф на этой странице независимо от смещения таблицы. "
                "Строка номеров граф находится над товарами. Номер позиции читай из узкой "
                "ячейки слева от наименования: собери цифры всех печатных строк внутри её границ. "
                "Например, 12 сверху и 34 снизу в одной ячейке дают 1234. "
                "Количество читай только из графы 3 справа от графы 2а с обозначением единицы. "
                "Код ОКЕИ напечатан в графе 2, слева от графы 2а. "
                "Если границы нужной ячейки или её значение не видны, верни null."
            ),
        )
        verified = normalize_and_validate(candidate, check_schema)["lines"]
        retry["status"] = "processed" if len(verified) == len(lines) else "unmatched_rows"
    except (PrototypeError, OSError, subprocess.TimeoutExpired, ValueError):
        retry["status"] = "error"

    if check_number and len(verified) == 1:
        number = verified[0]["line_number"]
        if number is not None and number > 0:
            lines[0]["line_number"] = number
    if check_quantity:
        numbers = Counter(row["line_number"] for row in verified)
        quantities = {row["line_number"]: row["quantity"] for row in verified
                      if row["line_number"] is not None and numbers[row["line_number"]] == 1}
        original_numbers = Counter(row["line_number"] for row in lines)
        for line in suspicious:
            number = line["line_number"]
            line["quantity"] = quantities.get(number) if original_numbers[number] == 1 else None


def recover_first_page_tail(
    pdf, directory, full_page_image, schema, data, page_report, *, reader
):
    lines = data["lines"]
    present = {line["line_number"] for line in lines}
    retry = {"region": "first_page_table_tail"}
    page_report.setdefault("retries", []).append(retry)
    extraction_schema = page_schema(schema, 1, 1, lines_only=True)
    try:
        image = render_first_page_table_tail(pdf, directory, full_page_image)
        candidate = reader.read(
            image,
            1,
            extraction_schema,
            retry,
            file_name="page-01-tail.json",
            additional_instruction=(
                "На изображении нижний фрагмент страницы. Верни все целиком видимые товарные "
                "строки с разборчивыми печатными номерами. Пропусти обрезанную верхнюю строку, "
                "итоги и подписи. Не добавляй номера по порядку и не продолжай нумерацию "
                "по догадке. Если товарных строк нет, верни пустой массив."
            ),
        )
        candidate = normalize_page(candidate, extraction_schema)
    except (PrototypeError, OSError, subprocess.TimeoutExpired, ValueError) as error:
        retry.update(status="error", recovered_line_numbers=[], error=str(error))
        return

    counts = Counter(line["line_number"] for line in candidate["lines"])
    recovered = {
        line["line_number"]: line
        for line in candidate["lines"]
        if line["line_number"] is not None
        and line["line_number"] > 0
        and line["line_number"] not in present
        and counts[line["line_number"]] == 1
        and (
            line["description"]
            or line["quantity"] is not None
            or line["sum_price"] is not None
        )
    }
    for number in sorted(recovered):
        index = next(
            (
                index
                for index, line in enumerate(lines)
                if line["line_number"] is not None and line["line_number"] > number
            ),
            len(lines),
        )
        lines.insert(index, recovered[number])
    retry.update(
        status="processed",
        observed_line_numbers=list(counts),
        recovered_line_numbers=sorted(recovered),
    )
