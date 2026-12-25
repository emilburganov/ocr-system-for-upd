import unittest
from unittest.mock import Mock

import simplejson as json

from backend.document import assemble_document, normalize_page
from backend.pipeline import SCHEMA_PATH
from backend.recovery import recheck_invoice_fields


class DocumentSourcesTest(unittest.TestCase):
    def test_middle_page_fields_are_preserved_and_inferred_values_are_cleared(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        page = {
            "invoice": {
                "invoice_date": "2025-01-02",
                "shipping_document": {"number": "A-17"},
                "signer": {"authority_type": "Начальник отдела снабжения", "first_name": "Ф."},
            },
            "lines": [{"price_with_vat": 125}],
        }
        result = assemble_document({
            2: {"invoice": {"shipping_document": {"name": "Накладная", "number": None}}, "lines": []},
            4: page,
        }, schema)
        self.assertEqual(result["invoice"]["shipping_document"]["number"], "A-17")
        self.assertIsNone(result["invoice"]["shipping_document"]["date"])
        self.assertEqual(result["invoice"]["signer"]["authority_type"], "Начальник отдела снабжения")
        self.assertIsNone(result["invoice"]["signer"]["first_name"])
        self.assertIsNone(result["lines"][0]["price_with_vat"])


    def test_invoice_recheck_fills_only_missing_fields_from_scan_response(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({
            "invoice": {
                "buyer": {"name": "Покупатель"},
                "consignee": {"address": "Адрес грузополучателя"},
                "signer": {"last_name": "Иванов", "first_name": "И."},
            },
            "lines": [],
        }, schema)
        reader = Mock()
        reader.read.return_value = {"invoice": {
            "consignee": {"name": "Грузополучатель"},
            "signer": {"authority_type": "Руководитель подразделения"},
        }}

        recheck_invoice_fields(1, b"scan", schema, data, reader=reader)

        self.assertEqual(data["invoice"]["consignee"], {
            "name": "Грузополучатель", "address": "Адрес грузополучателя", "inn": None, "kpp": None,
        })
        self.assertEqual(data["invoice"]["signer"]["authority_type"], "Руководитель подразделения")
        self.assertIsNone(data["invoice"]["signer"]["first_name"])
        reader.read.assert_called_once()
        requested = reader.read.call_args.args[2]["properties"]["invoice"]["properties"]
        self.assertNotIn("address", requested["consignee"]["properties"])

    def test_only_confirmed_payment_rows_supply_document_totals(self):
        from decimal import Decimal

        schema = json.loads(SCHEMA_PATH.read_bytes())
        pages = {
            1: {"invoice": {"total_amount": 700, "total_vat_amount": 100}, "lines": []},
            2: {"invoice": {"total_amount": 120, "total_vat_amount": 20},
                "lines": [], "totals_from_payment_row": True},
        }
        invoice = assemble_document(pages, schema)["invoice"]
        self.assertEqual(invoice["total_amount"], Decimal("120"))
        self.assertEqual(invoice["total_vat_amount"], Decimal("20"))
        self.assertIsNone(invoice["total_amount_without_vat"])
        self.assertIsNone(assemble_document({1: pages[1]}, schema)["invoice"]["total_amount"])


    def test_splits_shipping_document_title_number_and_printed_date(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        page = {"invoice": {"shipping_document": {
            "date": None,
            "name": "Универсальный передаточный документ, № УТ-1645 от 4 августа 2025 г.",
            "number": "УТ-1645",
        }}, "lines": []}
        expected = {
            "date": "2025-08-04",
            "name": "Универсальный передаточный документ",
            "number": "УТ-1645",
        }
        self.assertEqual(normalize_page(page, schema)["invoice"]["shipping_document"], expected)
        self.assertEqual(assemble_document({1: page}, schema)["invoice"]["shipping_document"], expected)

    def test_recovers_shipping_number_and_numeric_date_from_title(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        page = {"invoice": {"shipping_document": {
            "name": "Накладная № АБ/17 от 05.02.2026",
        }}, "lines": []}
        self.assertEqual(normalize_page(page, schema)["invoice"]["shipping_document"], {
            "name": "Накладная", "number": "АБ/17", "date": "2026-02-05",
        })


    def test_consignee_name_is_not_stored_as_address_or_filled_from_buyer(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        page = {"invoice": {
            "consignee": {"name": "ООО Пример", "address": " ООО  Пример "},
            "buyer": {"name": "ООО Пример", "inn": "1234567890", "kpp": "123456789"},
        }, "lines": []}
        self.assertEqual(normalize_page(page, schema)["invoice"]["consignee"], {
            "name": "ООО Пример", "address": None, "inn": None, "kpp": None,
        })

    def test_money_preserves_single_decimal_separator_in_ocr_text(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        page = normalize_page({"invoice": {"total_amount": "5 215 237,95"}, "lines": [
            {"price": "303.40", "sum_price_with_vat": "303,40", "sum_price": "1.2.3"},
        ]}, schema)
        self.assertEqual(str(page["invoice"]["total_amount"]), "5215237.95")
        self.assertEqual(str(page["lines"][0]["price"]), "303.40")
        self.assertEqual(str(page["lines"][0]["sum_price_with_vat"]), "303.40")
        self.assertIsNone(page["lines"][0]["sum_price"])
