import unittest
from decimal import Decimal
from unittest.mock import Mock, patch

import simplejson as json

from backend.pipeline import SCHEMA_PATH
from backend.recovery import _apply_local_rows, recheck_table_cells
from backend.table_grid import TableRow


class QuantityRecoveryTest(unittest.TestCase):
    def setUp(self):
        self.line = {
            "line_number": 2, "unit_okei_code": "796", "quantity": Decimal("3000"),
            "price": Decimal("2.50"), "sum_price": Decimal("7500"),
        }

    def test_local_ocr_does_not_replace_consistent_quantity(self):
        _apply_local_rows([self.line], [TableRow(2, "796", Decimal("3005"))])
        self.assertEqual(self.line["quantity"], 3000)

    def test_inconsistent_quantity_is_read_again_from_scan(self):
        self.line["quantity"] = Decimal("3005")
        reader = Mock()
        reader.read.return_value = {"lines": [{"line_number": 2, "quantity": "3000"}]}
        with patch("backend.recovery.render_table_check", return_value=b"crop"):
            recheck_table_cells(
                None, None, 2, b"page", json.loads(SCHEMA_PATH.read_bytes()),
                {"lines": [self.line]}, reader=reader, page_count=3,
            )
        reader.read.assert_called_once()
        self.assertEqual(self.line["quantity"], 3000)
