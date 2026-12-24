import io
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

import simplejson as json

from backend import openai_api, pipeline
from backend.config import OpenAISettings
from backend.control_reference import ControlReference
from backend.recognition import create_document_runner


class APIResponse(io.BytesIO):
    headers = {"x-request-id": "test-request"}

    def __init__(self, data):
        body = {
            "id": "test-response",
            "model": openai_api.MODEL,
            "status": "completed",
            "usage": {"input_tokens": 10, "output_tokens": 2},
            "output": [{"type": "message", "content": [
                {"type": "output_text", "text": json.dumps(data, use_decimal=True)}
            ]}],
        }
        super().__init__(json.dumps(body).encode("utf-8"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), use_decimal=True)


class PipelineTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.output = Path(self.directory.name)
        self.source = Path("УПД.pdf")
        self.base_url = "https://provider.example/v1/"
        self.first_page = {
            "invoice": {"number": "DEMO-42", "invoice_date": "2024-01-15"},
            "lines": [
                {"line_number": number, "description": f"Товар {number}"}
                for number in range(1, 13) if number not in {3, 10}
            ],
        }
        self.second_page = {
            "lines": [
                {"line_number": number, "unit_okei_code": "055", "quantity": Decimal("0.160")}
                for number in range(13, 31)
            ],
        }
        self.last_page = {
            "invoice": {
                "signer": {"first_name": " ", "last_name": "Тестов"},
                "transfer_info": {"transfer_date": "2025-02-31"},
                "total_amount_without_vat": Decimal("100.00"),
                "total_vat_amount": Decimal("20.00"),
                "total_amount": Decimal("120.00"),
            },
            "lines": [{"line_number": 1001, "description": "—"}],
        }
        image = b"mock page image"
        count = patch.object(pipeline, "pdf_page_count", return_value=63)
        renderer = patch.object(pipeline, "render_page", return_value=image)
        reference = patch.object(pipeline, "reference_for_pdf", return_value=ControlReference(
            fields={
                "number": "DEMO-42", "invoice_date": "2024-01-15",
                "total_amount_without_vat": Decimal("100.00"),
                "total_vat_amount": Decimal("20.00"), "total_amount": Decimal("120.00"),
            },
            line_numbers={1: list(range(1, 13)), 2: list(range(13, 31)), 63: [1001]},
        ))
        tail_renderer = patch("backend.recovery.render_first_page_table_tail", return_value=b"crop")
        count.start()
        reference.start()
        tail_renderer.start()
        self.render_page = renderer.start()
        self.addCleanup(count.stop)
        self.addCleanup(reference.stop)
        self.addCleanup(tail_renderer.stop)
        self.addCleanup(renderer.stop)

    def run_pipeline(self, *responses, selection="sample"):
        with patch.object(openai_api, "urlopen", side_effect=responses) as send:
            recognize_document = create_document_runner(
                openai_api.MODEL, OpenAISettings("test-key", self.base_url),
            )
            report = recognize_document(self.source, self.output, selection=selection)
        return report, send

    def test_partial_run_keeps_readable_values_and_reports_missing_rows(self):
        report, send = self.run_pipeline(*map(APIResponse, (
            self.first_page, {"lines": []}, self.second_page, self.last_page
        )))
        self.assertEqual(report["status"], "partial_result")
        self.assertFalse(report["ready_for_crm"])
        self.assertEqual([call.args[1] for call in self.render_page.call_args_list], [1, 2, 63])
        self.assertEqual(send.call_count, 4)
        for call in send.call_args_list:
            self.assertEqual(call.args[0].full_url, "https://provider.example/v1/responses")

        result = read_json(self.output / "result.json")
        self.assertEqual(len(result["lines"]), 29)
        self.assertEqual(result["lines"][10]["unit_okei_code"], "055")
        self.assertEqual(result["lines"][10]["quantity"], Decimal("0.160"))
        self.assertEqual(result["lines"][-1]["line_number"], 1001)
        self.assertIsNone(result["lines"][-1]["description"])
        self.assertIsNone(result["invoice"]["signer"]["first_name"])
        self.assertIsNone(result["invoice"]["transfer_info"]["transfer_date"])
        first_check = report["line_number_checks"][0]
        self.assertEqual(first_check["status"], "difference")
        self.assertEqual(set(first_check["expected_line_numbers"])
                         - set(first_check["actual_line_numbers"]), {3, 10})
        self.assertEqual(report["api_usage"]["input_tokens"], 40)

        for item, original in zip(report["pages"], (
                self.first_page, self.second_page, self.last_page)):
            self.assertEqual(read_json(self.output / item["response_file"])["extracted"], original)

    def test_schema_failure_leaves_api_responses_available(self):
        bad_page = {**self.last_page, "lines": "not-an-array"}
        report, _ = self.run_pipeline(*map(APIResponse, (
            self.first_page, {"lines": []}, self.second_page, bad_page
        )))
        self.assertEqual(report["error"]["page"], 63)
        self.assertEqual(report["status"], "error")
        self.assertFalse((self.output / "result.json").exists())
        self.assertEqual(read_json(self.output / "responses/page-63.json")["extracted"], bad_page)

    def test_missing_tail_is_recovered_without_overwriting_existing_positions(self):
        primary = {
            **self.first_page,
            "lines": [{"line_number": number, "description": "Первичный ответ"}
                      for number in range(1, 11)],
        }
        retry = {"lines": [
            {"line_number": 10, "description": "Не заменять"},
            {"line_number": 12, "description": "Саморез 12"},
            {"line_number": 11, "description": "Саморез 11"},
        ]}
        report, send = self.run_pipeline(*map(APIResponse,
            (primary, retry, self.second_page, self.last_page)))
        self.assertEqual(report["status"], "partial_result")
        self.assertEqual(send.call_count, 4)
        result = read_json(self.output / "result.json")
        self.assertEqual([line["line_number"] for line in result["lines"][:13]], list(range(1, 14)))
        self.assertEqual(result["lines"][9]["description"], "Первичный ответ")
        self.assertEqual(report["pages"][0]["retries"][0]["recovered_line_numbers"], [11, 12])
        self.assertEqual(report["line_number_checks"][0]["missing_line_numbers"], [])
        self.assertEqual(report["api_usage"]["input_tokens"], 40)
        self.assertEqual(read_json(self.output / "responses/page-01-tail.json")["extracted"], retry)

    def test_unreadable_tail_keeps_partial_export_and_reports_missing_number(self):
        primary = {**self.first_page, "lines": [
            {"line_number": number, "description": "Первичный ответ"} for number in range(1, 12)
        ]}
        retry = {"lines": [{"line_number": 12}]}
        report, _ = self.run_pipeline(*map(APIResponse,
            (primary, retry, self.second_page, self.last_page)))
        self.assertEqual(report["status"], "partial_result")
        self.assertEqual(report["line_number_checks"][0]["missing_line_numbers"], [12])
        self.assertEqual(report["pages"][0]["retries"][0]["recovered_line_numbers"], [])
        self.assertTrue((self.output / "result.json").is_file())

    def test_tail_recovers_rows_beyond_twelve_without_a_reference(self):
        primary = {"lines": [{"line_number": number, "description": "Исходная строка"}
                             for number in range(1, 14)]}
        tail = {"lines": [{"line_number": 14, "description": "Видимая строка"},
                          {"line_number": 15, "description": "Видимая строка"}]}
        with patch.object(pipeline, "reference_for_pdf", return_value=None):
            report, send = self.run_pipeline(*map(APIResponse,
                (primary, tail, {"lines": []}, {"lines": []})))
        self.assertEqual(report["status"], "partial_result")
        self.assertEqual(report["line_number_checks"][0]["actual_line_count"], 15)
        self.assertEqual(report["line_number_checks"][0]["status"], "not_checked")
        self.assertNotIn("expected_line_numbers", report["line_number_checks"][0])
        self.assertEqual(report["control_field_checks"], [])
        self.assertEqual(report["pages"][0]["retries"][0]["recovered_line_numbers"], [14, 15])
        request = json.loads(send.call_args_list[1].args[0].data)
        self.assertIn("все целиком видимые", request["input"][0]["content"][0]["text"])

    def test_api_error_reports_code_without_saving_response_message(self):
        error = HTTPError(
            "https://provider.example/v1/responses", 401, "Unauthorized", {},
            io.BytesIO(b'{"error":{"code":"invalid_api_key","message":"test-key"}}'),
        )
        report, send = self.run_pipeline(error)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(report["status"], "error")
        self.assertFalse((self.output / "result.json").exists())
        saved = read_json(self.output / "responses/page-01.json")
        self.assertEqual(saved["api_error_code"], "invalid_api_key")
        self.assertNotIn("test-key", str(saved))

    def test_only_first_page_leaves_final_fields_null(self):
        primary = {"invoice": {"number": "DEMO-42"}, "lines": [{"line_number": 1}]}
        report, send = self.run_pipeline(APIResponse(primary), APIResponse({"lines": []}), selection="first")
        self.assertEqual(report["selected_pages"], [1])
        self.assertEqual(report["status"], "partial_result")
        self.assertEqual(send.call_count, 2)
        document = read_json(self.output / "result.json")
        self.assertEqual(document["invoice"]["number"], "DEMO-42")
        self.assertIsNone(document["invoice"]["total_amount"])
        self.assertEqual([line["line_number"] for line in document["lines"]], [1])

    def test_only_last_page_without_rows_produces_valid_json(self):
        last = {"invoice": {"total_amount": Decimal("12.34")}, "lines": []}
        report, send = self.run_pipeline(APIResponse(last), selection="last")
        self.assertEqual(report["selected_pages"], [63])
        self.assertEqual(report["status"], "partial_result")
        self.assertTrue(report["schema_valid"])
        self.assertEqual(send.call_count, 1)
        document = read_json(self.output / "result.json")
        self.assertEqual(document["lines"], [])
        self.assertEqual(document["invoice"]["total_amount"], Decimal("12.34"))
        self.assertIsNone(document["invoice"]["vendor_name"])

    def test_intermediate_pages_never_request_the_first_or_last(self):
        with patch.object(pipeline, "pdf_page_count", return_value=4), patch.object(
            pipeline, "reference_for_pdf", return_value=None
        ):
            report, send = self.run_pipeline(
                APIResponse({"invoice": {"number": "УТД-7"}, "lines": [{"line_number": 7}]}),
                APIResponse({"lines": [{"line_number": 8}]}),
                selection="interior",
            )
        self.assertEqual(report["selected_pages"], [2, 3])
        self.assertEqual(send.call_count, 2)
        document = read_json(self.output / "result.json")
        self.assertEqual(document["invoice"]["number"], "УТД-7")
        self.assertIsNone(document["invoice"]["total_amount"])
        self.assertEqual([line["line_number"] for line in document["lines"]], [7, 8])

    def test_requested_order_is_honored_without_reordering_the_export(self):
        first = {"invoice": {"number": "DEMO-42"}, "lines": [{"line_number": 1}]}
        second = {"invoice": {"number": "Другой номер"}, "lines": [{"line_number": 13}]}
        report, _ = self.run_pipeline(*map(APIResponse,
            (self.last_page, second, first, {"lines": []})), selection="63,2,1,2")
        self.assertEqual(report["selected_pages"], [63, 2, 1])
        self.assertEqual([call.args[1] for call in self.render_page.call_args_list], [63, 2, 1])
        document = read_json(self.output / "result.json")
        self.assertEqual([line["line_number"] for line in document["lines"]], [1, 13, 1001])
        self.assertEqual(document["invoice"]["number"], "DEMO-42")

    def test_single_page_can_contain_both_header_and_totals(self):
        data = {"invoice": {"number": "УПД-42", "total_amount": 120}, "lines": []}
        with patch.object(pipeline, "pdf_page_count", return_value=1), patch.object(
            pipeline, "reference_for_pdf", return_value=None
        ):
            report, send = self.run_pipeline(APIResponse(data), selection="last")
        self.assertEqual(report["status"], "complete_result")
        self.assertEqual(report["selected_pages"], [1])
        self.assertEqual(send.call_count, 1)
        self.assertEqual(read_json(self.output / "result.json")["invoice"]["total_amount"], 120)

    def test_out_of_bounds_selection_makes_no_api_requests(self):
        report, send = self.run_pipeline(selection="64")
        self.assertEqual(report["status"], "error")
        self.assertIn("64", report["error"]["message"])
        send.assert_not_called()

    def test_missing_api_key_preserves_the_page_plan_in_the_report(self):
        recognize_document = create_document_runner(
            openai_api.MODEL, OpenAISettings(None, self.base_url),
        )
        report = recognize_document(self.source, self.output, selection="last")
        self.assertEqual(report["status"], "error")
        self.assertEqual(report["selected_pages"], [63])
        self.assertIn("OPENAI_API_KEY", report["error"]["message"])
        self.assertFalse((self.output / "responses").exists())
