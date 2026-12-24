#!/usr/bin/env python3
"""Command-line entry point for the UPD prototype."""

import argparse
import sys
import tempfile
from pathlib import Path

from backend.config import load_openai_settings
from backend.openai_api import MODEL
from backend.page_selection import DEFAULT_SELECTION
from backend.recognition import create_document_runner


def main():
    parser = argparse.ArgumentParser(description="Распознать выбранные страницы УПД.")
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out-dir", type=Path, required=True, help="Каталог результатов")
    parser.add_argument("--model", default=MODEL, help="Модель OpenAI API")
    parser.add_argument("--pages", default=DEFAULT_SELECTION,
                        help="sample, first, last, interior, all или список, например 63,2,4-6")
    args = parser.parse_args()
    pdf, output = args.pdf.resolve(), args.out_dir.resolve()
    if not pdf.is_file():
        parser.error(f"PDF не найден: {pdf}")
    try:
        settings = load_openai_settings()
        try:
            output.mkdir(parents=True, exist_ok=False)
        except FileExistsError:
            if not output.is_dir():
                parser.exit(1, f"Путь для результатов занят файлом: {output}\n")
            output = Path(tempfile.mkdtemp(prefix="run-", dir=output))
        recognize_document = create_document_runner(args.model, settings)
        report = recognize_document(pdf, output, selection=args.pages)
    except OSError as error:
        parser.exit(1, f"Ошибка файловой системы: {error}\n")
    if report["status"] == "error":
        print(report["error"]["message"], file=sys.stderr)
    print(output / "report.json")
    if report["status"] != "error":
        print(output / "result.json")
    return int(report["status"] == "error")


if __name__ == "__main__":
    sys.exit(main())
