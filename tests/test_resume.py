import io
import unittest
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, get_ident
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import simplejson as json

from backend.concurrency import PageConcurrency
from backend.errors import TemporaryAPIError
from backend.openai_api import OpenAIPageReader
from backend.pipeline import run
from backend.web_jobs import JobStore


def unavailable(status):
    return HTTPError("https://example.test", status, "", {}, io.BytesIO(b"{}"))


def document_runner(recognize_page, create_reader=lambda _records, **_kwargs: None, *, workers=1):
    return partial(
        run,
        open_document=lambda _path: nullcontext(SimpleNamespace(page_count=3)),
        prepare_page=lambda document, _number: document,
        recognize_page=recognize_page,
        create_reader=create_reader,
        workers=workers,
    )


class ResumeTest(unittest.TestCase):
    def test_api_retries_transient_statuses_with_increasing_delays(self):
        reader = OpenAIPageReader(
            model="test", key="test", endpoint="https://example.test",
            usage_records=[], on_wait=(waiting := []).append,
        )
        with (
            patch("backend.openai_api.urlopen", side_effect=[
                unavailable(status) for status in (503, 502, 504, 429, 503)
            ]) as send,
            patch("backend.openai_api.sleep") as sleep,
        ):
            with self.assertRaises(TemporaryAPIError):
                reader._send(object())
        self.assertEqual(send.call_count, 5)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [2, 4, 8, 16])
        self.assertEqual(waiting, [True, False] * 4)

    def test_429_and_503_reduce_parallelism_but_502_does_not(self):
        changes = []
        concurrency = PageConcurrency(8, on_change=changes.append)
        reader = OpenAIPageReader(
            model="test", key="test", endpoint="https://example.test",
            usage_records=[], concurrency=concurrency,
        )
        with (
            patch("backend.openai_api.urlopen", side_effect=[
                unavailable(status) for status in (429, 502, 503, 429, 503)
            ]),
            patch("backend.openai_api.sleep"),
        ):
            with self.assertRaises(TemporaryAPIError):
                reader._send(object())

        self.assertEqual(changes, [4, 2, 1])
        self.assertEqual(concurrency.limit, 1)

    def test_resumed_job_keeps_the_reduced_parallelism(self):
        observed = []

        def create_reader(_records, *, concurrency, **_kwargs):
            observed.append(concurrency.limit)
            if len(observed) == 1:
                concurrency.reduce()
                raise TemporaryAPIError("HTTP 503")

        with TemporaryDirectory() as directory:
            store = JobStore(
                directory,
                document_runner(lambda _document, _page, *_args: {"lines": []}, create_reader),
            )
            try:
                job_id = "e" * 32
                pdf = b"%PDF-"
                store.create(job_id, "test.pdf", len(pdf), "all", 8)
                store.append(job_id, 0, pdf)
                store.start(job_id)
                store.executor.submit(lambda: None).result()
                store.resume(job_id)
                store.executor.submit(lambda: None).result()

                self.assertEqual(observed, [8, 4])
                self.assertEqual(store.get(job_id)["status"], "complete")
                self.assertEqual(store.get(job_id)["effective_workers"], 4)
            finally:
                store.close()

    def test_resumes_saved_job_and_builds_one_result(self):
        def read_page(_pdf, page, *_args):
            if page == 2 and fail:
                raise TemporaryAPIError("HTTP 503")
            return {"lines": [{"line_number": page}]}

        def runner(records, **_kwargs):
            records.append({"input_tokens": 10})

        read = Mock(side_effect=read_page)
        with TemporaryDirectory() as directory:
            job_id = "a" * 32
            pdf = b"%PDF-"
            store = JobStore(directory, document_runner(read, runner))
            self.addCleanup(store.close)
            store.create(job_id, "test.pdf", len(pdf), "all")
            store.append(job_id, 0, pdf)
            fail = True
            store.start(job_id)
            store.executor.submit(lambda: None).result()
            self.assertEqual(store.get(job_id)["status"], "error")
            self.assertFalse(store.get(job_id)["result_available"])

            fail = False
            store.resume(job_id)
            store.executor.submit(lambda: None).result()
            self.assertEqual(store.get(job_id)["status"], "complete")
            self.assertEqual([call.args[1] for call in read.call_args_list], [1, 2, 2, 3])
            job_directory = Path(directory) / job_id
            result = json.loads((job_directory / "result.json").read_bytes())
            self.assertEqual([line["line_number"] for line in result["lines"]], [1, 2, 3])
            report = json.loads((job_directory / "report.json").read_bytes())
            self.assertEqual(report["api_usage"]["input_tokens"], 20)

    def test_cancel_during_page_saves_it_and_stops_before_next_page(self):
        def read_page(_pdf, page, *_args):
            store.cancel(job_id)
            return {"lines": [{"line_number": page}]}

        read = Mock(side_effect=read_page)
        with TemporaryDirectory() as directory:
            job_id = "b" * 32
            pdf = b"%PDF-"
            store = JobStore(directory, document_runner(read))
            try:
                store.create(job_id, "test.pdf", len(pdf), "all")
                store.append(job_id, 0, pdf)
                store.start(job_id)
                store.executor.submit(lambda: None).result()
                job = store.get(job_id)
                self.assertEqual(job["status"], "cancelled")
                self.assertEqual(
                    [page["status"] for page in job["pages"]],
                    ["ready", "pending", "pending"],
                )
                self.assertFalse(job["result_available"])
                read.assert_called_once()
            finally:
                store.close()

    def test_restart_replaces_only_the_requested_page_and_rebuilds_result(self):
        read = Mock()
        with TemporaryDirectory() as directory:
            read.side_effect = [
                {"lines": [{"line_number": number}]} for number in (1, 2, 3, 20)
            ]
            store = JobStore(directory, document_runner(read))
            try:
                job_id = "c" * 32
                pdf = b"%PDF-"
                store.create(job_id, "test.pdf", len(pdf), "all")
                store.append(job_id, 0, pdf)
                store.start(job_id)
                store.executor.submit(lambda: None).result()
                store.restart_page(job_id, 2)
                store.executor.submit(lambda: None).result()

                self.assertEqual(store.get(job_id)["status"], "complete")
                self.assertEqual([call.args[1] for call in read.call_args_list], [1, 2, 3, 2])
                result = json.loads(store.artifact(job_id, "result.json").read_bytes())
                self.assertEqual([line["line_number"] for line in result["lines"]], [1, 20, 3])
                self.assertEqual(store.get(job_id)["pages"][1]["version"], 2)
            finally:
                store.close()

    def test_restart_during_processing_runs_after_failure_without_reading_pending_pages(self):
        def read_page(_pdf, page, *_args):
            if page == 2:
                store.restart_page(job_id, 1)
                raise TemporaryAPIError("HTTP 503")
            return {"lines": [{"line_number": page}]}

        read = Mock(side_effect=read_page)
        with TemporaryDirectory() as directory:
            job_id = "d" * 32
            pdf = b"%PDF-"
            store = JobStore(directory, document_runner(read))
            try:
                store.create(job_id, "test.pdf", len(pdf), "all")
                store.append(job_id, 0, pdf)
                store.start(job_id)
                for _ in range(2):
                    store.executor.submit(lambda: None).result()
                job = store.get(job_id)
                self.assertEqual([call.args[1] for call in read.call_args_list], [1, 2, 1])
                self.assertEqual([page["status"] for page in job["pages"]], ["ready", "error", "pending"])
                self.assertFalse(job["result_available"])
            finally:
                store.close()


    def test_parallel_pages_keep_pdf_order_when_second_page_finishes_first(self):
        second_page_saved = Event()
        saved = []
        prepare_threads = []
        document_thread = get_ident()

        def recognize(_prepared, page, *_args):
            if page == 1:
                self.assertTrue(second_page_saved.wait(timeout=2))
            return {"lines": [{"line_number": page}]}

        def record_page(page, data):
            if data is not None:
                saved.append(page)
                if page == 2:
                    second_page_saved.set()

        with TemporaryDirectory() as directory:
            output = Path(directory)
            runner = document_runner(recognize, workers=2)
            error = runner(
                output / "sample.pdf", output, selection="1-2", on_page=record_page,
                prepare_page=lambda _document, _page: prepare_threads.append(get_ident()),
            )
            self.assertIsNone(error)
            self.assertEqual(prepare_threads, [document_thread, document_thread])
            self.assertEqual(saved, [2, 1])
            result = json.loads((output / "result.json").read_bytes())
            self.assertEqual([line["line_number"] for line in result["lines"]], [1, 2])

    def test_parallel_failure_keeps_successful_in_flight_page(self):
        second_started = Event()
        first_failed = Event()
        saved = []

        def recognize(_prepared, page, *_args):
            if page == 1:
                self.assertTrue(second_started.wait(timeout=2))
                first_failed.set()
                raise TemporaryAPIError("HTTP 503")
            second_started.set()
            self.assertTrue(first_failed.wait(timeout=2))
            return {"lines": [{"line_number": page}]}

        with TemporaryDirectory() as directory:
            output = Path(directory)
            runner = document_runner(recognize, workers=2)
            error = runner(
                output / "sample.pdf", output, selection="1-2",
                on_page=lambda page, data: saved.append(page) if data is not None else None,
            )
            self.assertEqual(error, {"message": "HTTP 503"})
            self.assertEqual(saved, [2])
            self.assertFalse((output / "result.json").exists())
