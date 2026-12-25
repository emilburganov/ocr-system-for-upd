import io
import unittest
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

import simplejson as json

from backend.errors import TemporaryAPIError
from backend.openai_api import OpenAIPageReader
from backend.pipeline import run
from backend.web_jobs import JobStore


def unavailable(status):
    return HTTPError("https://example.test", status, "", {}, io.BytesIO(b"{}"))


class ResumeTest(unittest.TestCase):
    def test_api_retries_transient_statuses_with_increasing_delays(self):
        reader = OpenAIPageReader(
            model="test", key="test", endpoint="https://example.test",
            read_ocr=None, usage_records=[], on_wait=(waiting := []).append,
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

    def test_resumes_saved_job_and_builds_one_result(self):
        def read_page(_pdf, page, *_args):
            if page == 2 and fail:
                raise TemporaryAPIError("HTTP 503")
            return {"lines": [{"line_number": page}]}

        def runner(records, **_kwargs):
            records.append({"input_tokens": 10})

        with (
            TemporaryDirectory() as directory,
            patch("backend.pipeline.pdf_page_count", return_value=3),
            patch("backend.pipeline._read_page", side_effect=read_page) as read,
        ):
            job_id = "a" * 32
            pdf = b"%PDF-"
            store = JobStore(directory, partial(run, create_reader=runner))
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

        with (
            TemporaryDirectory() as directory,
            patch("backend.pipeline.pdf_page_count", return_value=3),
            patch("backend.pipeline._read_page", side_effect=read_page) as read,
        ):
            job_id = "b" * 32
            pdf = b"%PDF-"
            with_store = partial(run, create_reader=lambda _records, **_kwargs: None)
            store = JobStore(directory, with_store)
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
        with (
            TemporaryDirectory() as directory,
            patch("backend.pipeline.pdf_page_count", return_value=3),
            patch("backend.pipeline._read_page") as read,
        ):
            read.side_effect = [
                {"lines": [{"line_number": number}]} for number in (1, 2, 3, 20)
            ]
            store = JobStore(directory, partial(run, create_reader=lambda *_args, **_kw: None))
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

        with (
            TemporaryDirectory() as directory,
            patch("backend.pipeline.pdf_page_count", return_value=3),
            patch("backend.pipeline._read_page", side_effect=read_page) as read,
        ):
            job_id = "d" * 32
            pdf = b"%PDF-"
            store = JobStore(directory, partial(run, create_reader=lambda *_args, **_kw: None))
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
