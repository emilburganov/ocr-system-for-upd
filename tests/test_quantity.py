import unittest
from decimal import Decimal

import simplejson as json

from backend.document import normalize_page, page_schema, parse_quantity
from backend.pipeline import SCHEMA_PATH


class QuantityTest(unittest.TestCase):
    def test_comma_is_decimal_separator(self):
        for printed, expected in (
            ("7,000", "7"), ("3 000,000", "3000"), ("1 234,500", "1234.5"),
            ("7,125", "7.125"), ("7000", "7000"),
        ):
            with self.subTest(printed=printed):
                self.assertEqual(parse_quantity(printed), Decimal(expected))

    def test_unreadable_quantity_is_empty(self):
        self.assertIsNone(parse_quantity("7,0,00"))


    def test_quantity_survives_page_normalization_as_number(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        page = normalize_page(
            {"lines": [{"quantity": "7,000"}]},
            page_schema(schema, 2, 3, lines_only=True),
        )
        self.assertEqual(page["lines"][0]["quantity"], Decimal("7"))
