import unittest

import simplejson as json

from backend.document import assemble_document
from backend.pipeline import SCHEMA_PATH


class DocumentSourcesTest(unittest.TestCase):
    def test_middle_page_fields_and_printed_price_are_preserved(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        page = {
            "invoice": {
                "invoice_date": "2025-01-02",
                "shipping_document": {"number": "A-17"},
                "signer": {"authority_type": "Начальник отдела снабжения"},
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
        self.assertEqual(result["lines"][0]["price_with_vat"], 125)
