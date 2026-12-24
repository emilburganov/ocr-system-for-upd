import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from backend import web_jobs
from backend.storage import write_json


class WebJobTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.job_id = "a" * 32
        self.pdf = b"%PDF-1.4\nexample"
        self.recognize_document = Mock()
        self.jobs = self.open_store()

    def open_store(self):
        store = web_jobs.JobStore(self.root, self.recognize_document)
        self.addCleanup(store.close)
        return store

    def test_existing_upload_resumes_at_saved_offset(self):
        self.jobs.create(self.job_id, "УПД.pdf", len(self.pdf))
        first = self.pdf[:10]
        self.assertEqual(self.jobs.append(self.job_id, 0, first)[1]["received"], len(first))
        store = self.open_store()
        self.assertEqual(store.create(self.job_id, "УПД.pdf", len(self.pdf))["received"], len(first))
        duplicate_accepted, duplicate = store.append(self.job_id, 0, first)
        self.assertFalse(duplicate_accepted)
        self.assertEqual(duplicate["received"], len(first))
        self.assertTrue(store.append(self.job_id, len(first), self.pdf[len(first):])[0])
        self.assertEqual((self.root / self.job_id / "document.pdf").read_bytes(), self.pdf)

    def test_a_page_is_available_before_the_job_finishes(self):
        emitted = threading.Event()
        proceed = threading.Event()
        self.addCleanup(proceed.set)

        def fake_run(pdf, output, *, selection, on_page, on_plan):
            self.assertEqual(selection, "4,1")
            on_plan([4, 1], 6)
            on_page(1, None, None)
            on_page(1, {"lines": [{"line_number": 1}]},
                    {"status": "difference", "missing_line_numbers": list(range(2, 13))})
            emitted.set()
            if not proceed.wait(3):
                raise TimeoutError("Test did not release OCR worker")
            write_json(output / "result.json", {"lines": [{"line_number": 1}]})
            write_json(output / "report.json", {"status": "partial_result"})
            return {"status": "partial_result"}

        self.jobs.create(self.job_id, "УПД.pdf", len(self.pdf), "4,1")
        self.jobs.append(self.job_id, 0, self.pdf)
        self.recognize_document.side_effect = fake_run
        try:
            self.jobs.start(self.job_id)
            self.assertTrue(emitted.wait(3))
            state = self.jobs.get(self.job_id)
            self.assertEqual(state["status"], "processing")
            self.assertEqual([page["number"] for page in state["pages"]], [4, 1])
            self.assertEqual(state["pages"][1]["status"], "ready")
            self.assertEqual(state["pages"][1]["missing_numbers"], list(range(2, 13)))
            self.assertTrue(self.jobs.page_result(self.job_id, 1).exists())
            self.assertFalse(state["result_available"])
            self.jobs.start(self.job_id)
        finally:
            proceed.set()
            self.jobs.close()
        self.assertEqual(self.recognize_document.call_count, 1)
        self.assertTrue(self.jobs.get(self.job_id)["result_available"])
