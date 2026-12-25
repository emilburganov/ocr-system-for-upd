import unittest

import numpy as np

from backend.table_cells import locate_table_cell


def sample_cell():
    image = np.full((100, 240, 3), 255, dtype=np.uint8)
    image[15:60, 12] = image[15:60, 42] = 0
    image[15, 12:43] = image[59, 12:43] = 0

    def token(text, left, top, right, bottom):
        return ([[left, top], [right, top], [right, bottom], [left, bottom]], text, 0.99)

    records = [
        token("Товар", 55, 24, 97, 39),
        token("100", 16, 23, 36, 34),
        token("1", 23, 40, 28, 50),
    ]
    return image, records


class TableCellsTest(unittest.TestCase):
    def test_selects_both_printed_lines_within_one_cell(self):
        image, records = sample_cell()
        cell, joined = locate_table_cell(image, records, "Товар", "line_number", {1})
        self.assertEqual(cell.shape, (45, 31, 3))
        self.assertEqual(joined, 1001)

    def test_wrapped_number_is_rechecked_on_a_page_with_multiple_items(self):
        from unittest.mock import Mock

        import simplejson as json

        from backend.document import normalize_page
        from backend.pipeline import SCHEMA_PATH
        from backend.recovery import recheck_table_cells

        image, records = sample_cell()
        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({"lines": [
            {"line_number": 1, "description": "Товар"},
            {"line_number": 1002, "description": "Другая строка"},
        ]}, schema)
        reader = Mock()
        reader.read.return_value = {"line_number": 1001}

        recheck_table_cells(17, image, schema, data, reader=reader, records=records)

        reader.read.assert_called_once()
        self.assertEqual(reader.read.call_args.args[0].shape, (45, 31, 3))
        self.assertEqual([line["line_number"] for line in data["lines"]], [1001, 1002])
