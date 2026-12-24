"""Independently read the end of the first page's table."""

import subprocess
from collections import Counter

from .document import normalize_and_validate, page_schema
from .errors import PrototypeError
from .pdf import render_first_page_table_tail


def recover_first_page_tail(
    pdf, directory, full_page_image, schema, data, page_report, *, reader
):
    lines = data["lines"]
    present = {line["line_number"] for line in lines}
    retry = {"region": "first_page_table_tail"}
    page_report["retries"] = [retry]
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
        candidate = normalize_and_validate(candidate, extraction_schema)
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
