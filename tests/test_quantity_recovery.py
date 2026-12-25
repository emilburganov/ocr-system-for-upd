import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

import simplejson as json

from backend.pipeline import SCHEMA_PATH
from backend.recovery import recheck_table_cells


class QuantityRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.line = {
            "line_number": 2, "unit_okei_code": "796", "quantity": Decimal("3000"),
            "description": "Товар", "price": Decimal("2.50"), "sum_price": Decimal("7500"),
        }

    def test_inconsistent_quantity_without_a_located_cell_requires_review(self):
        self.line["quantity"] = Decimal("3005")
        reader = Mock()
        reader.read.return_value = {"lines": [{"line_number": 2, "quantity": "3000"}]}
        data = {"lines": [self.line]}
        with (
            patch("backend.recovery.render_table_check", return_value=b"crop"),
            patch("backend.recovery.locate_table_cell", return_value=None),
        ):
            recheck_table_cells(
                2, b"page", json.loads(SCHEMA_PATH.read_bytes()),
                data, reader=reader,
            )
        reader.read.assert_called_once()
        self.assertIsNone(self.line["quantity"])
        self.assertEqual(data["review_fields"][0]["reason"], "cell_not_located")

    def test_conflicting_confirmation_leaves_position_number_empty(self):
        reader = Mock()
        reader.read.side_effect = [
            {"lines": [{"line_number": 1001}]},
            {"line_number": 1},
        ]
        self.line.update(line_number=1, quantity=3000)
        data = {"lines": [self.line]}
        with (
            patch("backend.recovery.render_table_check", return_value=b"crop"),
            patch("backend.recovery.locate_table_cell", return_value=(b"cell", 1001)),
        ):
            recheck_table_cells(63, b"page", json.loads(SCHEMA_PATH.read_bytes()), data, reader=reader)

        self.assertIsNone(self.line["line_number"])
        self.assertEqual(data["review_fields"], [{
            "page": 63, "row": 1, "field": "line_number", "reason": "value_not_confirmed",
        }])
