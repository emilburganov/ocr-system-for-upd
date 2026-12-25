"""Recognize PDF pages and write the result and token usage."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path
from time import perf_counter

import simplejson as json

from .concurrency import PageConcurrency
from .document import assemble_document
from .errors import PrototypeError
from .page_selection import DEFAULT_SELECTION, resolve_pages
from .storage import write_json
from .validation import validate_document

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


def _recognize_pages(document, pages, *, prepare_page, recognize_page, on_page, concurrency):
    def prepare(number):
        if on_page:
            on_page(number, None)
        return prepare_page(document, number)

    def recognize(prepared, number):
        data = recognize_page(prepared, number)
        if on_page:
            on_page(number, data)
        return data

    workers = min(concurrency.limit, len(pages))
    if workers <= 1:
        return {number: recognize(prepare(number), number) for number in pages}

    results = {}
    remaining = iter(pages)
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="upd-page") as executor:
        pending = {}

        while True:
            while len(pending) < concurrency.limit:
                number = next(remaining, None)
                if number is None:
                    break
                prepared = prepare(number)
                pending[executor.submit(recognize, prepared, number)] = number

            if not pending:
                break

            finished, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in finished:
                number = pending.pop(future)
                results[number] = future.result()

    return results


def run(
    pdf, output, *, open_document, prepare_page, recognize_page, create_reader,
    selection=DEFAULT_SELECTION,
    on_page=None, on_plan=None, on_wait=None, only_page=None, workers=1, worker_limit=None, on_limit=None,
):
    started = perf_counter()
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

            concurrency = PageConcurrency(worker_limit or workers, on_change=on_limit)
            if on_limit:
                on_limit(concurrency.limit)
            reader = create_reader(records, on_wait=on_wait, concurrency=concurrency)
            schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

            pending_pages = [
                page for page in selected_pages
                if page not in extracted and (only_page is None or page == only_page)
            ]
            extracted.update(_recognize_pages(
                document, pending_pages,
                prepare_page=prepare_page,
                recognize_page=lambda prepared, page: recognize_page(prepared, page, schema, reader),
                on_page=on_page, concurrency=concurrency,
            ))
        if len(extracted) == len(selected_pages):
            result = assemble_document(extracted, schema)
            validation = validate_document(result, extracted, page_count)
            validation.update(
                run_seconds=round(perf_counter() - started, 2),
                pages_recognized_this_run=pending_pages,
            )
            write_json(output / "validation.json", validation)
            write_json(output / "result.json", result)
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
