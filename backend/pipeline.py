"""Orchestrate one run and produce its verification report."""

import subprocess
import tempfile
import time
from pathlib import Path

import simplejson as json

from .control_reference import reference_for_pdf
from .document import (
    assemble_document,
    check_page_numbers,
    normalize_page,
    page_schema,
    verify,
)
from .errors import PrototypeError
from .page_selection import DEFAULT_SELECTION, resolve_pages
from .pdf import pdf_page_count, render_page, render_table_start
from .recovery import reconcile_table_grid, recheck_table_cells, recover_first_page_tail, recover_signer_position
from .storage import write_json

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "result.schema.json"
RUN_ERRORS = (PrototypeError, OSError, subprocess.TimeoutExpired, ValueError)


def summarize_usage(pages):
    observed = [
        attempt["usage"]
        for page in pages
        for attempt in (page, *page.get("retries", []))
        if attempt.get("usage") is not None
    ]
    return {
        "responses_with_usage": len(observed),
        "input_tokens": sum(usage.get("input_tokens", 0) for usage in observed),
        "cached_input_tokens": sum(
            (usage.get("input_tokens_details") or {}).get("cached_tokens", 0)
            for usage in observed
        ),
        "output_tokens": sum(usage.get("output_tokens", 0) for usage in observed),
    }


def _read_pages(pdf, schema, reader, report, on_page, *, reference):
    extracted_pages = {}
    with tempfile.TemporaryDirectory(prefix="upd-prototype-") as directory:
        work_directory = Path(directory)
        for page in report["selected_pages"]:
            page_report = {"page": page, "status": "started"}
            report["pages"].append(page_report)
            try:
                if on_page:
                    on_page(page, None, None)
                extraction_schema = page_schema(
                    schema, page, report["document_page_count"]
                )
                image = render_page(pdf, page, work_directory)
                table_start = render_table_start(pdf, page, work_directory, image)
                extracted = reader.read(
                    image, page, extraction_schema, page_report, table_start=table_start
                )
                data = normalize_page(extracted, extraction_schema)
                recover_signer_position(pdf, page, work_directory, data)
                if page == 1 and report["document_page_count"] > 1:
                    recover_first_page_tail(
                        pdf,
                        work_directory,
                        image,
                        schema,
                        data,
                        page_report,
                        reader=reader,
                    )
                reconcile_table_grid(pdf, work_directory, data, page_report)
                recheck_table_cells(
                    pdf, work_directory, image, schema, data, page_report,
                    reader=reader, page_count=report["document_page_count"],
                )
                extracted_pages[page] = data
                page_report.update(status="processed", line_count=len(data["lines"]))
                if on_page:
                    check = check_page_numbers(
                        page,
                        data["lines"],
                        reference=reference,
                    )
                    on_page(page, data, check)
            except RUN_ERRORS:
                page_report["status"] = "error"
                raise
    return extracted_pages


def run(
    pdf,
    output,
    *,
    model,
    create_reader,
    selection=DEFAULT_SELECTION,
    on_page=None,
    on_plan=None,
):
    """Recognize selected PDF pages and write the result and verification report."""
    report = {
        "document": pdf.name,
        "model": model,
        "page_selection": selection,
        "selected_pages": [],
        "coverage": "unknown",
        "ready_for_crm": False,
        "pages": [],
    }
    start = time.monotonic()
    try:
        page_count = pdf_page_count(pdf)
        report["document_page_count"] = page_count
        selected_pages = resolve_pages(selection, page_count)
        coverage = "complete" if len(selected_pages) == page_count else "partial"
        report.update(selected_pages=selected_pages, coverage=coverage)
        if on_plan:
            on_plan(selected_pages, page_count)
        responses_dir = output / "responses"
        reader = create_reader(responses_dir)
        reference = reference_for_pdf(pdf)
        report["control_document"] = reference is not None
        schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
        responses_dir.mkdir()
        extracted = _read_pages(pdf, schema, reader, report, on_page, reference=reference)
        result = assemble_document(extracted, schema)
        report.update(
            status="complete_result" if coverage == "complete" else "partial_result",
            schema_valid=True,
            result_file="result.json",
            line_count=len(result["lines"]),
            **verify(
                result,
                extracted,
                reference=reference,
                page_count=page_count,
            ),
        )
        write_json(output / "result.json", result)
    except RUN_ERRORS as error:
        failed_page = next(
            (page["page"] for page in report["pages"] if page["status"] == "error"),
            None,
        )
        report.pop("result_file", None)
        message = (
            "Получен некорректный JSON."
            if isinstance(error, json.JSONDecodeError)
            else str(error)
        )
        report.update(status="error", error={"page": failed_page, "message": message})
    report["elapsed_seconds"] = round(time.monotonic() - start, 3)
    report["api_usage"] = summarize_usage(report["pages"])
    write_json(output / "report.json", report)
    return report
