"""Disk-backed upload sessions and background OCR jobs for the web app."""

import logging
import os
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path
from threading import Lock
from typing import Literal

import simplejson as json

from .concurrency import MAX_PAGE_WORKERS
from .errors import PrototypeError, RecognitionCancelled
from .page_sources import source_crop
from .page_selection import DEFAULT_SELECTION, selection_tokens
from .storage import write_json

CHUNK_SIZE = 1024 * 1024
MAX_FILE_SIZE = 150 * CHUNK_SIZE
ACTIVE_JOB_STATUSES = {"queued", "processing"}
LOGGER = logging.getLogger(__name__)


class JobError(Exception):
    def __init__(
        self, reason: Literal["invalid_request", "not_found", "conflict"], message: str
    ):
        super().__init__(message)
        self.reason = reason


def _page_result_name(page_number: int) -> str:
    return f"pages/page-{page_number:02}.json"


class JobStore:
    def __init__(self, root, recognize_document):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.recognize_document = recognize_document
        self.lock = Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="upd-ocr")
        for path in self.root.glob("*/job.json"):
            job = json.loads(path.read_text(encoding="utf-8"))
            if job["status"] in ACTIVE_JOB_STATUSES:
                cancelled = job.get("cancel_requested", False)
                job.pop("queued_restart_page", None)
                job.update(
                    status="cancelled" if cancelled else "error",
                    current_page=None,
                    waiting_for_api=False,
                    cancel_requested=False,
                    error=None if cancelled else "Сервер остановился во время распознавания.",
                )
                write_json(path, job)

    def close(self):
        self.executor.shutdown(wait=True, cancel_futures=True)

    def _read(self, job_id):
        path = self.root / job_id / "job.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise JobError("not_found", "Загрузка не найдена.") from error

    def _write(self, job):
        write_json(self.root / job["id"] / "job.json", job)

    def _snapshot(self, job):
        path = self.root / job["id"] / "document.pdf"
        return {**job, "received": path.stat().st_size if path.exists() else 0}

    def create(self, job_id, name, size, selection=DEFAULT_SELECTION, workers=None):
        if (
            not isinstance(name, str)
            or not name.lower().endswith(".pdf")
            or len(name) > 255
        ):
            raise JobError("invalid_request", "Выберите PDF-файл.")
        if type(size) is not int or not 0 < size <= MAX_FILE_SIZE:
            raise JobError("invalid_request", "Допустимый размер файла — до 150 МБ.")
        if workers is not None and (type(workers) is not int or not 1 <= workers <= MAX_PAGE_WORKERS):
            raise JobError("invalid_request", f"Выберите от 1 до {MAX_PAGE_WORKERS} потоков.")
        try:
            selection, _ = selection_tokens(selection)
        except PrototypeError as error:
            raise JobError("invalid_request", str(error)) from error
        with self.lock:
            directory = self.root / job_id
            directory.mkdir(exist_ok=True, mode=0o700)
            if (directory / "job.json").exists():
                job = self._read(job_id)
                if (
                    job["name"] != name
                    or job["size"] != size
                    or job.get("selection", DEFAULT_SELECTION) != selection
                    or job.get("requested_workers") != workers
                ):
                    raise JobError(
                        "conflict",
                        "Эта загрузка относится к другому файлу или выбору страниц.",
                    )
                return self._snapshot(job)
            job = {
                "id": job_id,
                "name": name,
                "size": size,
                "status": "uploading",
                "current_page": None,
                "waiting_for_api": False,
                "pages": [],
                "selection": selection,
                "requested_workers": workers,
                "result_available": False,
                "report_available": False,
                "error": None,
            }
            self._write(job)
            return self._snapshot(job)

    def get(self, job_id):
        with self.lock:
            return self._snapshot(self._read(job_id))

    def append(self, job_id, offset, chunk):
        """Return whether the chunk was accepted and the current upload state."""
        with self.lock:
            job = self._read(job_id)
            position = self._snapshot(job)["received"]
            if offset != position or job["status"] != "uploading":
                return False, self._snapshot(job)
            if (
                not chunk
                or len(chunk) > CHUNK_SIZE
                or offset + len(chunk) > job["size"]
            ):
                raise JobError("invalid_request", "Некорректный размер части файла.")
            if offset == 0 and b"%PDF-" not in chunk[:1024]:
                raise JobError("invalid_request", "Файл не распознан как PDF.")
            with (self.root / job_id / "document.pdf").open("ab") as stream:
                stream.write(chunk)
                stream.flush()
                os.fsync(stream.fileno())
            return True, self._snapshot(job)

    def start(self, job_id, *, resume=False):
        with self.lock:
            job = self._read(job_id)
            snapshot = self._snapshot(job)
            expected_statuses = {"error", "cancelled"} if resume else {"uploading"}
            if job["status"] not in expected_statuses:
                return snapshot
            if snapshot["received"] != job["size"]:
                raise JobError("conflict", "Загрузка файла ещё не завершена.")
            job.pop("only_page", None)
            self._enqueue(job)
            return self._snapshot(job)

    def resume(self, job_id):
        return self.start(job_id, resume=True)

    def restart_page(self, job_id, number):
        with self.lock:
            job = self._read(job_id)
            page = next((page for page in job["pages"] if page["number"] == number), None)
            if page is None or page["status"] != "ready":
                raise JobError("not_found", "Готовая страница не найдена.")
            if job["status"] in ACTIVE_JOB_STATUSES:
                if job.get("queued_restart_page") not in (None, number):
                    raise JobError("conflict", "Другая страница уже ожидает перераспознавания.")
                job["queued_restart_page"] = number
                self._write(job)
            else:
                self._queue_page_restart(job, page)
            return self._snapshot(job)

    def _queue_page_restart(self, job, page):
        number = page["number"]
        job.update(restart_page=number, only_page=number, result_available=False)
        page["status"] = "pending"
        self._enqueue(job)

    def _enqueue(self, job):
        job.update(status="queued", error=None, waiting_for_api=False, cancel_requested=False)
        self._write(job)
        self.executor.submit(self._process, job["id"])

    def cancel(self, job_id):
        with self.lock:
            job = self._read(job_id)
            if job["status"] in ACTIVE_JOB_STATUSES:
                job.update(cancel_requested=True, waiting_for_api=False)
                job.pop("queued_restart_page", None)
                self._write(job)
            return self._snapshot(job)

    @staticmethod
    def _check_cancelled(job):
        if job.get("cancel_requested"):
            raise RecognitionCancelled("Распознавание отменено.")

    def artifact(self, job_id, filename):
        job = self._read(job_id)
        if filename in {"result.json", "validation.json"} and not job["result_available"]:
            raise JobError("not_found", "Итоговый JSON обновляется.")
        path = self.root / job_id / filename
        if not path.is_file():
            raise JobError("not_found", "Результат ещё не готов.")
        return path

    def page_result(self, job_id, page_number):
        return self.artifact(job_id, _page_result_name(page_number))

    def page_source(self, job_id, page_number, source_index):
        with self.lock:
            path = self.page_result(job_id, page_number)
            page = json.loads(path.read_bytes())
            sources = page.get("sources", [])
            if not 0 <= source_index < len(sources):
                raise JobError("not_found", "Область источника не найдена.")
            try:
                preview = path.with_suffix(".jpg").read_bytes()
            except FileNotFoundError as error:
                raise JobError("not_found", "Изображение источника не найдено.") from error
            box = sources[source_index]["box"]
        return source_crop(preview, box)

    def _process(self, job_id):
        directory = self.root / job_id
        with self.lock:
            job = self._read(job_id)
            job.update(status="processing", api_wait_count=0)
            self._write(job)
        (directory / "pages").mkdir(exist_ok=True)
        try:
            error = self.recognize_document(
                directory / "document.pdf",
                directory,
                selection=job.get("selection", DEFAULT_SELECTION),
                only_page=job.get("only_page"),
                worker_limit=job.get("effective_workers") or job.get("requested_workers"),
                on_limit=partial(self._record_worker_limit, job_id),
                on_page=partial(self._record_page, job_id),
                on_plan=partial(self._record_plan, job_id),
                on_wait=partial(self._record_wait, job_id),
            )
        except Exception:
            LOGGER.exception("OCR job failed")
            error = {"message": "Сервер не смог завершить распознавание."}
        self._finish_job(job_id, error)

    def _record_plan(self, job_id, pages, page_count):
        with self.lock:
            job = self._read(job_id)
            self._check_cancelled(job)
            saved = {}
            planned = []
            previous = {page["number"]: page for page in job["pages"]}
            only_page = job.get("only_page")
            restart_page = job.get("restart_page")

            for number in pages:
                old_page = previous.get(number, {})
                status = "pending"
                if only_page not in (None, number):
                    old_status = old_page.get("status", "pending")
                    if old_status != "processing":
                        status = old_status

                page = {
                    "number": number,
                    "status": status,
                    "version": old_page.get("version", 0),
                }
                path = self.root / job_id / _page_result_name(number)
                if path.is_file() and number != restart_page:
                    saved[number] = json.loads(path.read_bytes(), use_decimal=True)
                    page.update(status="ready", line_count=len(saved[number]["lines"]))
                planned.append(page)

            job.update(document_page_count=page_count, pages=planned)
            self._write(job)
            return saved

    def _record_worker_limit(self, job_id, limit):
        with self.lock:
            job = self._read(job_id)
            job["effective_workers"] = limit
            self._write(job)

    def _record_wait(self, job_id, waiting):
        with self.lock:
            job = self._read(job_id)
            self._check_cancelled(job)
            count = job.get("api_wait_count", 0) + (1 if waiting else -1)
            job.update(api_wait_count=count, waiting_for_api=count > 0)
            self._write(job)

    def _record_page(self, job_id, number, data):
        with self.lock:
            job = self._read(job_id)
            page = next(item for item in job["pages"] if item["number"] == number)
            if data is None:
                self._check_cancelled(job)
                job["current_page"] = number
                page["status"] = "processing"
                self._write(job)
                return

            path = self.root / job_id / _page_result_name(number)
            preview = data.pop("_preview", None)
            if preview is not None:
                preview_path = path.with_suffix(".jpg")
                temporary = preview_path.with_suffix(".jpg.tmp")
                temporary.write_bytes(preview)
                temporary.replace(preview_path)
            write_json(path, data)
            page.update(
                status="ready",
                line_count=len(data["lines"]),
                version=page.get("version", 0) + 1,
            )
            job["current_page"] = next(
                (item["number"] for item in job["pages"] if item["status"] == "processing"), None,
            )
            self._write(job)
            self._check_cancelled(job)

    def _finish_job(self, job_id, error):
        directory = self.root / job_id
        with self.lock:
            job = self._read(job_id)
            cancelled = bool(job.get("cancel_requested")) and bool(error)
            complete = not error and all(page["status"] == "ready" for page in job["pages"])
            if not error:
                job.pop("restart_page", None)
                job.pop("only_page", None)
            status = "cancelled"
            if complete:
                status = "complete"
            elif error and not cancelled:
                status = "error"

            validation_path = directory / "validation.json"
            validation_status = None
            if complete and validation_path.is_file():
                validation_status = json.loads(validation_path.read_bytes())["status"]

            job.update(
                status=status,
                validation_status=validation_status,
                cancel_requested=False,
                current_page=None,
                waiting_for_api=False,
                api_wait_count=0,
                result_available=complete and (directory / "result.json").is_file(),
                report_available=(directory / "report.json").is_file(),
                error=error["message"] if error and not cancelled else None,
            )
            for page in job["pages"]:
                if page["status"] == "processing":
                    page["status"] = "pending" if cancelled else "error"
            queued_page = job.pop("queued_restart_page", None)
            if queued_page is not None:
                page = next(page for page in job["pages"] if page["number"] == queued_page)
                self._queue_page_restart(job, page)
                return
            self._write(job)
