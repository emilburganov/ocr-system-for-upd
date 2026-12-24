import io
import tempfile
import unittest
from base64 import b64encode
from decimal import Decimal
from pathlib import Path
from unittest.mock import call, patch
from urllib.error import HTTPError

import simplejson as json

from backend import openai_api, pipeline
from backend.config import OpenAISettings
from backend.control_reference import ControlReference
from backend.recognition import create_document_runner
from backend.table_grid import TableRow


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
                "signer": {"first_name": " ", "last_name": "Тестов-Петров Ф. И."},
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
        table_start_renderer = patch.object(pipeline, "render_table_start")
        count.start()
        reference.start()
        tail_renderer.start()
        self.render_page = renderer.start()
        self.render_table_start = table_start_renderer.start()
        self.render_table_start.return_value = b"table start crop"
        self.addCleanup(table_start_renderer.stop)
        ocr_reader = patch("backend.recognition.read_text_hint", return_value=None)
        self.read_ocr = ocr_reader.start()
        self.addCleanup(ocr_reader.stop)
        grid_renderer = patch("backend.recovery.render_page", return_value=b"grid image")
        grid_renderer.start()
        self.addCleanup(grid_renderer.stop)
        grid_reader = patch("backend.recovery.read_table_grid", return_value=[])
        self.grid_reader = grid_reader.start()
        self.addCleanup(grid_reader.stop)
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

    def test_reads_wrapped_printed_number_using_crop_of_the_selected_page(self):
        encoded_crop = b64encode(self.render_table_start.return_value).decode("ascii")

        def respond(request, *, timeout):
            body = json.loads(request.data)
            images = [item["image_url"] for item in body["input"][0]["content"]
                      if item["type"] == "input_image"]
            # The full page alone reproduced the truncated value in the saved run.
            has_table_start = f"data:image/png;base64,{encoded_crop}" in images
            data = {"lines": [{"line_number": 1001 if has_table_start else 1}]}
            return APIResponse(data)

        runner = create_document_runner(
            openai_api.MODEL, OpenAISettings("test-key", self.base_url),
        )
        with patch.object(openai_api, "urlopen", side_effect=respond) as send:
            report = runner(self.source, self.output, selection="63")
        self.assertEqual(report["status"], "partial_result")
        result = read_json(self.output / "result.json")
        self.assertEqual([line["line_number"] for line in result["lines"]], [1001])
        self.assertEqual(self.render_table_start.call_args.args[1], 63)
        self.assertEqual(send.call_count, 1)

    def test_local_grid_repairs_quantity_and_wrapped_number_before_api_retry(self):
        primary = {"lines": [
            {"line_number": n, "unit_okei_code": "796", "quantity": 796} for n in (31, 32, 33)
        ]}
        last = {"lines": [{"line_number": 1, "unit_okei_code": "796", "description": "Товар"}]}
        self.grid_reader.side_effect = [
            [TableRow(31, "796", Decimal(13)), TableRow(None, "796", Decimal(7)),
             TableRow(33, "796", Decimal(24))],
            [TableRow(1001, "796", Decimal(35))],
        ]
        report, send = self.run_pipeline(APIResponse(primary), APIResponse(last), selection="3,63")
        self.assertEqual(send.call_count, 2)
        result = read_json(self.output / "result.json")["lines"]
        self.assertEqual([line["line_number"] for line in result], [31, 32, 33, 1001])
        self.assertEqual([line["quantity"] for line in result], [13, 7, 24, 35])
        self.assertEqual(report["pages"][0]["table_grid"]["corrected_quantities"], 3)
        self.assertEqual(report["pages"][1]["table_grid"]["corrected_line_number"], 1001)

    @patch("backend.recovery.render_table_check", return_value=b"enlarged table")
    def test_rechecks_wrapped_number_on_sparse_last_page(self, render):
        primary = {"lines": [{"line_number": 1, "description": "Товар"}]}
        retry = {"lines": [{"line_number": 1001}]}
        report, send = self.run_pipeline(APIResponse(primary), APIResponse(retry), selection="63")
        self.assertEqual(send.call_count, 2)
        self.assertEqual(render.call_args.args[1], 63)
        self.assertTrue(render.call_args.kwargs["number_only"])
        self.assertEqual(report["pages"][0]["retries"][0]["status"], "processed")
        self.assertEqual(read_json(self.output / "result.json")["lines"][0]["line_number"], 1001)

    @patch("backend.recovery.render_table_check", return_value=b"enlarged table")
    def test_rechecks_quantity_in_current_page_and_matches_by_line_number(self, render):
        primary = {"lines": [
            {"line_number": number, "quantity": 796, "unit_okei_code": "796"}
            for number in (31, 32, 33)
        ]}
        retry = {"lines": [
            {"line_number": 33, "quantity": None},
            {"line_number": 31, "quantity": 2},
            {"line_number": 32, "quantity": 5},
        ]}
        report, send = self.run_pipeline(APIResponse(primary), APIResponse(retry), selection="3")
        self.assertEqual(send.call_count, 2)
        self.assertEqual(render.call_args.args[1], 3)
        self.assertFalse(render.call_args.kwargs["number_only"])
        self.assertEqual(report["pages"][0]["retries"][0]["status"], "processed")
        lines = read_json(self.output / "result.json")["lines"]
        self.assertEqual([line["quantity"] for line in lines], [2, 5, None])
        self.assertEqual([line["unit_okei_code"] for line in lines], ["796"] * 3)

    def test_unit_price_with_vat_stays_null_in_streamed_page_and_export(self):
        price = Decimal("10.833")
        primary = {"invoice": {"vat_rate": "10,5 %"}, "lines": [
            {"line_number": 1, "price": price, "vat_rate": "20%", "price_with_vat": 999},
            {"line_number": 2, "price": price, "vat_rate": 0},
            {"line_number": 3, "price": price, "vat_rate": "Без НДС"},
            {"line_number": 4, "vat_rate": 20},
            {"line_number": 5, "price": price},
        ]}
        tail = {"lines": [
            {"line_number": 6, "price": -price, "vat_rate": 20, "description": "Возврат"},
        ]}
        expected = [None] * 6
        runner = create_document_runner(
            openai_api.MODEL, OpenAISettings("test-key", self.base_url),
        )
        streamed = []

        def capture_page(page, data, check):
            if data is not None:
                streamed.extend(line["price_with_vat"] for line in data["lines"])

        with patch.object(openai_api, "urlopen", side_effect=[APIResponse(primary), APIResponse(tail)]):
            report = runner(self.source, self.output, selection="first", on_page=capture_page)

        self.assertEqual(report["status"], "partial_result")
        self.assertEqual(streamed, expected)
        result = read_json(self.output / "result.json")
        self.assertEqual([line["price_with_vat"] for line in result["lines"]], expected)
        self.assertEqual(result["invoice"]["vat_rate"], Decimal("10.5"))
        self.assertEqual([line["vat_rate"] for line in result["lines"]], [20, 0, None, 20, None, 20])

    def test_invoice_defaults_appear_in_streamed_page_and_export(self):
        data = {"invoice": {
            "invoice_date": "2025-03-04",
            "vendor_name": "Продавец ДЕМО",
            "vendor_inn": "0000000000",
            "vendor_address": "Адрес продавца",
            "shipper": {"same_as_vendor": True, "name": "Ошибка OCR", "kpp": "000000000"},
        }, "lines": []}
        runner = create_document_runner(
            openai_api.MODEL, OpenAISettings("test-key", self.base_url),
        )
        streamed = []

        def capture_page(page, data, check):
            if data is not None:
                streamed.append(data["invoice"])

        with patch.object(pipeline, "pdf_page_count", return_value=1), patch.object(
            openai_api, "urlopen", return_value=APIResponse(data)
        ):
            report = runner(self.source, self.output, selection="first", on_page=capture_page)

        self.assertEqual(report["status"], "complete_result")
        exported = read_json(self.output / "result.json")["invoice"]
        for invoice in (streamed[0], exported):
            self.assertEqual(invoice["shipping_document"]["date"], "2025-03-04")
            self.assertEqual(invoice["shipper"], {
                "same_as_vendor": True, "name": "Продавец ДЕМО", "inn": "0000000000",
                "kpp": "000000000", "address": "Адрес продавца",
            })

    def test_explicit_shipping_date_and_distinct_shipper_are_preserved(self):
        data = {"invoice": {
            "invoice_date": "2025-03-04",
            "shipping_document": {"date": "2025-03-06"},
            "vendor_name": "Продавец ДЕМО",
            "vendor_inn": "0000000000",
            "shipper": {"same_as_vendor": False, "name": "Другой грузоотправитель"},
        }, "lines": []}
        with patch.object(pipeline, "pdf_page_count", return_value=1):
            report, _ = self.run_pipeline(APIResponse(data), selection="first")

        self.assertEqual(report["status"], "complete_result")
        invoice = read_json(self.output / "result.json")["invoice"]
        self.assertEqual(invoice["shipping_document"]["date"], "2025-03-06")
        self.assertEqual(invoice["shipper"]["name"], "Другой грузоотправитель")
        self.assertIsNone(invoice["shipper"]["inn"])

    def test_local_ocr_supplies_separate_hints_for_page_and_crop(self):
        hints = ["Накладная ДЕМО-42", "1 Товар"]
        self.read_ocr.side_effect = hints
        report, send = self.run_pipeline(
            APIResponse(self.first_page), APIResponse({"lines": []}), selection="first"
        )
        page = report["pages"][0]
        self.assertEqual(page["local_ocr"], "included")
        self.assertEqual(page["retries"][0]["local_ocr"], "included")
        self.assertEqual(self.read_ocr.call_args_list, [call(b"mock page image"), call(b"crop")])
        self.assertEqual(send.call_count, len(hints))
        for request, hint in zip(send.call_args_list, hints):
            body = json.loads(request.args[0].data)
            content = body["input"][0]["content"]
            self.assertEqual(content[1]["type"], "input_image")
            self.assertIn(hint, content[-1]["text"])
            self.assertIn("сверяй с изображением", body["instructions"])

    def test_empty_or_unavailable_local_ocr_keeps_image_extraction(self):
        self.read_ocr.side_effect = [None, ""]
        report, send = self.run_pipeline(
            APIResponse(self.first_page), APIResponse({"lines": []}), selection="first"
        )
        self.assertEqual(report["status"], "partial_result")
        page = report["pages"][0]
        self.assertEqual(page["local_ocr"], "unavailable")
        self.assertEqual(page["retries"][0]["local_ocr"], "empty")
        for request, image_count in zip(send.call_args_list, (2, 1)):
            body = json.loads(request.args[0].data)
            content_types = [part["type"] for part in body["input"][0]["content"]]
            self.assertEqual(content_types, ["input_text", "input_image"] * image_count)
            self.assertEqual(body["instructions"], openai_api.INSTRUCTIONS)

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
        self.assertEqual(result["invoice"]["signer"]["last_name"], "Тестов-Петров")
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
        last = {
            "invoice": {"total_amount": Decimal("12.34"), "invoice_date": "2025-03-04"},
            "lines": [],
        }
        report, send = self.run_pipeline(APIResponse(last), selection="last")
        self.assertEqual(report["selected_pages"], [63])
        self.assertEqual(report["status"], "partial_result")
        self.assertTrue(report["schema_valid"])
        self.assertEqual(send.call_count, 1)
        document = read_json(self.output / "result.json")
        self.assertEqual(document["lines"], [])
        self.assertEqual(document["invoice"]["total_amount"], Decimal("12.34"))
        self.assertEqual(document["invoice"]["shipping_document"]["date"], "2025-03-04")
        self.assertIsNone(document["invoice"]["vendor_name"])

    def test_missing_net_total_is_calculated_from_gross_and_vat(self):
        data = {"invoice": {
            "total_amount": Decimal("100.20"),
            "total_vat_amount": Decimal("20.75"),
        }, "lines": []}
        report, _ = self.run_pipeline(APIResponse(data), selection="last")
        invoice = read_json(self.output / "result.json")["invoice"]
        self.assertEqual(invoice["total_amount_without_vat"], Decimal("79.45"))
        check = next(c for c in report["arithmetic_checks"] if c["rule"] == "document_net_plus_vat")
        self.assertEqual(check["reason"], "derived_net_total")

    @patch("backend.recovery.read_text_hint", return_value="Генеральный директор\nТестов Ф. И., Устав № 2 от")
    def test_missing_position_is_read_next_to_signer_surname(self, read_text):
        data = {"invoice": {"signer": {"last_name": "Тестов", "authority_type": "Устав"}}, "lines": []}
        self.run_pipeline(APIResponse(data), selection="last")
        result = read_json(self.output / "result.json")
        self.assertEqual(result["invoice"]["signer"]["authority_type"], "Генеральный директор")

    def test_basis_document_without_number_keeps_name_and_date(self):
        basis = {"name": "Договор поставки бн", "date": "2025-01-01", "number": "№ Б/Н"}
        data = {"invoice": {"transfer_info": {"basis_document": basis}}, "lines": []}
        self.run_pipeline(APIResponse(data), selection="last")
        exported = read_json(self.output / "result.json")["invoice"]["transfer_info"]["basis_document"]
        self.assertEqual(exported, {**basis, "number": None})

    def test_missing_line_total_is_exported_as_null(self):
        data = {"lines": [{"line_number": 1, "sum_price": Decimal("10.01"), "vat_amount": Decimal("2.00")}]}
        report, _ = self.run_pipeline(APIResponse(data), selection="2")
        self.assertIsNone(read_json(self.output / "result.json")["lines"][0]["sum_price_with_vat"])
        check = next(c for c in report["arithmetic_checks"] if c["rule"] == "net_plus_vat")
        self.assertEqual(check["reason"], "missing_value")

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
