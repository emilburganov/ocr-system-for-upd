"""Recognize PDF pages and write the result and token usage."""

from pathlib import Path

import simplejson as json

from .document import assemble_document
from .errors import PrototypeError
from .page_selection import DEFAULT_SELECTION, resolve_pages
from .storage import write_json

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "docs" / "result.schema.json"
RUN_ERRORS = (PrototypeError, OSError, ValueError)


def summarize_usage(records):
    return {
        "input_tokens": sum(usage.get("input_tokens", 0) for usage in records),
        "cached_input_tokens": sum(
            (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
            for usage in records
        ),
        "output_tokens": sum(usage.get("output_tokens", 0) for usage in records),
    }


def run(
    pdf, output, *, open_document, recognize_page, create_reader,
    selection=DEFAULT_SELECTION,
    on_page=None, on_plan=None, on_wait=None, only_page=None,
):
    records = []
    previous_usage = {}
    report_path = output / "report.json"
    error = None
    try:
        if report_path.is_file():
            previous_usage = json.loads(report_path.read_bytes())["api_usage"]
        with open_document(pdf) as document:
            page_count = document.page_count
            selected_pages = resolve_pages(selection, page_count)
            extracted = {}
            if on_plan:
                extracted = on_plan(selected_pages, page_count)

            reader = create_reader(records, on_wait=on_wait)
            schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

            for page in selected_pages:
                if page in extracted or (only_page is not None and page != only_page):
                    continue
                if on_page:
                    on_page(page, None)

                data = recognize_page(document, page, schema, reader)
                extracted[page] = data
                if on_page:
                    on_page(page, data)
        if len(extracted) == len(selected_pages):
            write_json(output / "result.json", assemble_document(extracted, schema))
    except RUN_ERRORS as failure:
        message = (
            "Получен некорректный JSON."
            if isinstance(failure, json.JSONDecodeError)
            else str(failure)
        )
        error = {"message": message}

    usage = summarize_usage(records)
    for key in usage:
        usage[key] += previous_usage.get(key, 0)
    write_json(report_path, {"api_usage": usage})
    return error
