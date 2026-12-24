import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.storage import write_json
from backend.web_server import create_app


class WebAPITest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.data_dir = root / "jobs"
        static_dir = root / "dist"
        (static_dir / "assets").mkdir(parents=True)
        (static_dir / "index.html").write_text("<h1>УПД</h1>", encoding="utf-8")
        (static_dir / "assets" / "app.js").write_text("console.log('test')", encoding="utf-8")
        self.recognize_document = Mock()
        app = create_app(
            data_dir=self.data_dir,
            static_dir=static_dir,
            recognize_document=self.recognize_document,
        )
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.client = stack.enter_context(TestClient(app))
        self.job_path = "/api/jobs/" + "b" * 32
        self.pdf = b"%PDF-1.6\nexample payload"

    def create_job(self):
        response = self.client.post(self.job_path, json={
            "name": "УПД.pdf", "size": len(self.pdf), "selection": "last",
        })
        self.assertEqual(response.status_code, 200)
        return response.json()

    def put_chunk(self, offset, data):
        return self.client.put(
            self.job_path + "/content",
            content=data,
            headers={"Upload-Offset": str(offset)},
        )

    def test_health_and_built_frontend_are_available(self):
        health = self.client.get("/healthz")
        self.assertEqual(health.json(), {"status": "ok"})
        self.assertEqual(health.headers["X-Content-Type-Options"], "nosniff")
        self.assertIn("УПД", self.client.get("/").text)
        self.assertEqual(self.client.get("/assets/app.js").status_code, 200)

    def test_incomplete_chunk_leaves_the_confirmed_offset_unchanged(self):
        self.create_job()
        response = self.client.put(
            self.job_path + "/content", content=self.pdf[:10],
            headers={"Upload-Offset": "0", "Content-Length": "20"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(self.job_path).json()["received"], 0)

    def test_job_errors_keep_the_http_status_and_message(self):
        missing = self.client.get(self.job_path)
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json(), {"error": "Загрузка не найдена."})
        self.create_job()
        incomplete = self.client.post(self.job_path + "/start", json={})
        self.assertEqual(incomplete.status_code, 409)
        self.assertEqual(incomplete.json(), {"error": "Загрузка файла ещё не завершена."})
        self.recognize_document.assert_not_called()

    def test_upload_resume_and_result_download_keep_the_browser_contract(self):
        def fake_recognition(source, directory, *, selection, on_plan, on_page):
            self.assertEqual(source.read_bytes(), self.pdf)
            self.assertEqual(selection, "last")
            on_plan([5], 5)
            on_page(5, None, None)
            result = {"invoice": {}, "lines": [{"line_number": 27}]}
            on_page(5, result, {"status": "not_checked"})
            write_json(directory / "result.json", result)
            write_json(directory / "report.json", {"status": "partial_result"})
            return {"status": "partial_result"}

        self.assertEqual(self.create_job()["received"], 0)
        self.assertEqual(self.put_chunk(0, self.pdf[:10]).json()["received"], 10)
        duplicate = self.put_chunk(0, self.pdf[:10])
        self.assertEqual(duplicate.status_code, 409)
        self.assertEqual(duplicate.json()["received"], 10)
        self.assertEqual(self.put_chunk(10, self.pdf[10:]).json()["received"], len(self.pdf))

        self.recognize_document.side_effect = fake_recognition
        self.assertEqual(self.client.post(self.job_path + "/start", json={}).status_code, 202)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            status = self.client.get(self.job_path).json()
            if status["status"] in {"complete", "error"}:
                break
            time.sleep(0.01)
        self.assertEqual(status["status"], "complete")

        self.assertEqual(self.client.get(self.job_path + "/pages/5").json()["lines"],
                         [{"line_number": 27}])
        result = self.client.get(self.job_path + "/result.json")
        self.assertIn("attachment", result.headers["Content-Disposition"])
        self.assertEqual(result.json()["lines"], [{"line_number": 27}])
