import unittest
from unittest.mock import Mock

import numpy as np
import simplejson as json

from backend.document import assemble_document, normalize_page
from backend.grid_recognition import GridItem
from backend.pipeline import SCHEMA_PATH
from backend.recovery import recover_missing_rows
from backend.validation import validate_document

SCHEMA = json.loads(SCHEMA_PATH.read_bytes())


def item(number):
    return {
        "line_number": number, "description": "Товар", "quantity": 2, "price": 10,
        "sum_price": 20, "vat_amount": 4, "sum_price_with_vat": 24,
    }


class ValidationTest(unittest.TestCase):
    def test_partial_run_compares_rows_but_not_document_totals_or_page_gaps(self):
        pages = {3: normalize_page({"lines": [item(47)]}, SCHEMA),
                 63: normalize_page({"lines": [item(1001)]}, SCHEMA)}
        result = validate_document(assemble_document(pages, SCHEMA), pages, 63)
        self.assertEqual(result["status"], "partial")
        self.assertFalse(result["document_totals_check_applicable"])
        self.assertEqual(result["issues"], [])

    def test_full_run_detects_missing_grid_line_and_totals_mismatch(self):
        page = normalize_page({"lines": [item(1), item(3)], "invoice": {
            "number": "УПД-1", "invoice_date": "2025-08-04",
            "vendor_name": "Продавец", "vendor_inn": "1234567890",
            "total_amount_without_vat": 60, "total_vat_amount": 12, "total_amount": 72,
        }}, SCHEMA)
        page.update(grid_line_numbers=[1, 2, 3], totals_from_payment_row=True)
        pages = {1: page}
        result = validate_document(assemble_document(pages, SCHEMA), pages, 1)
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual({issue["code"] for issue in result["issues"]}, {
            "grid_line_missing", "line_number_gap", "document_total_mismatch",
        })

    def test_recovers_a_missing_middle_row_in_physical_scan_order(self):
        page = normalize_page({"lines": [item(1), item(3)]}, SCHEMA)
        image = np.zeros((20, 200, 3), dtype=np.uint8)
        grid = [GridItem({"line_number": n}, {}, row_image=image) for n in (1, 2, 3)]
        reader = Mock()
        reader.read.return_value = {"lines": [item(2)]}

        recover_missing_rows(1, SCHEMA, page, reader, grid)

        self.assertEqual([line["line_number"] for line in page["lines"]], [1, 2, 3])
        reader.read.assert_called_once()
        self.assertIs(reader.read.call_args.args[0], image)
