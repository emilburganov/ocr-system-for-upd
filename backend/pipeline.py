"""Recognize PDF pages and write the result and token usage."""

import subprocess
import tempfile
from pathlib import Path

import simplejson as json

from .document import assemble_document, normalize_page, page_schema
from .errors import PrototypeError
from .page_selection import DEFAULT_SELECTION, resolve_pages
from .pdf import pdf_page_count, render_page, render_table_start
from .recovery import (
    reconcile_table_grid,
    recheck_table_cells,
    recover_first_page_tail,
    recover_signer_position,
)
from .storage import write_json

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "docs" / "result.schema.json"
RUN_ERRORS = (PrototypeError, OSError, subprocess.TimeoutExpired, ValueError)


def summarize_usage(records):
    return {
        "input_tokens": sum(usage.get("input_tokens", 0) for usage in records),
        "cached_input_tokens": sum(
            (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
            for usage in records
        ),
        "output_tokens": sum(usage.get("output_tokens", 0) for usage in records),
    }


def _read_page(pdf, page, page_count, directory, schema, reader):
    extraction_schema = page_schema(schema, page, page_count)
    image = render_page(pdf, page, directory)
    table_start = render_table_start(pdf, page, directory, image)
    extracted = reader.read(image, page, extraction_schema, table_start=table_start)
    data = normalize_page(extracted, extraction_schema)
    recover_signer_position(pdf, page, directory, data)
    if page == 1 and page_count > 1:
        recover_first_page_tail(pdf, directory, image, schema, data, reader=reader)
    reconcile_table_grid(pdf, directory, page, data)
    recheck_table_cells(
        pdf, directory, page, image, schema, data, reader=reader, page_count=page_count,
    )
    return data


def run(
    pdf, output, *, create_reader, selection=DEFAULT_SELECTION,
    on_page=None, on_plan=None, on_wait=None,
):
    records = []
    previous_usage = {}
    report_path = output / "report.json"
    error = None
    page = None
    try:
        if report_path.is_file():
            previous_usage = json.loads(report_path.read_bytes())["api_usage"]
        page_count = pdf_page_count(pdf)
        selected_pages = resolve_pages(selection, page_count)
        extracted = (on_plan(selected_pages, page_count) or {}) if on_plan else {}
        reader = create_reader(records, on_wait=on_wait)
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        with tempfile.TemporaryDirectory(prefix="upd-prototype-") as directory:
            work_directory = Path(directory)
            for page in selected_pages:
                if page in extracted:
                    continue
                if on_page:
                    on_page(page, None)
                data = _read_page(pdf, page, page_count, work_directory, schema, reader)
                extracted[page] = data
                if on_page:
                    on_page(page, data)
        page = None
        write_json(output / "result.json", assemble_document(extracted, schema))
    except RUN_ERRORS as failure:
        message = (
            "Получен некорректный JSON."
            if isinstance(failure, json.JSONDecodeError)
            else str(failure)
        )
        error = {"page": page, "message": message}

    usage = summarize_usage(records)
    for key in usage:
        usage[key] += previous_usage.get(key, 0)
    write_json(report_path, {"api_usage": usage})
    return error
