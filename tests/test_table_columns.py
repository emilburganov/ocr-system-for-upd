import unittest
from decimal import Decimal
from unittest.mock import Mock

import numpy as np
import simplejson as json

from backend.document import normalize_page
from backend.grid_recognition import GridItem
from backend.pipeline import SCHEMA_PATH
from backend.recovery import recheck_table_cells
from backend.table_columns import grid_readings


def scan(shift):
    image = np.full((125, 470, 3), 255, dtype=np.uint8)
    columns = [10, 30, 115, 145, 177, 205, 235, 265, 290, 320, 350, 390]
    for x in columns:
        image[10:111, x + shift] = 0
    for y in (10, 45, 70, 110):
        image[y, 10 + shift:391 + shift] = 0

    def token(text, left, top, right, bottom):
        return ([[left + shift, top], [right + shift, top],
                 [right + shift, bottom], [left + shift, bottom]], text, 0.99)

    records = [
        token("Код", 119, 22, 139, 34),
        token("2а", 153, 49, 171, 63),
        token("Товар", 45, 83, 91, 94),
        token("796", 118, 83, 136, 94),
        token("7,", 181, 75, 196, 85),
        token("000", 181, 91, 199, 101),
        token("10", 210, 83, 224, 94),
        token("70", 240, 83, 254, 94),
        token("20%", 295, 83, 316, 94),
        token("14", 325, 83, 339, 94),
        token("84", 356, 83, 375, 94),
        token("1001", 13, 83, 26, 94),
    ]
    return image, records


class TableColumnsTest(unittest.TestCase):
    def test_reads_the_complete_numeric_row_on_shifted_scan(self):
        image, records = scan(54)
        row = {field: value for _, field, value, _ in grid_readings(image, records, [{"description": "Товар"}])}
        self.assertEqual(row, {
            "line_number": 1001, "unit_okei_code": "796", "quantity": Decimal("7"),
            "price": Decimal("10"), "sum_price": Decimal("70"), "vat_rate": Decimal("20"),
            "vat_amount": Decimal("14"), "sum_price_with_vat": Decimal("84"),
        })

    def test_rechecks_conflicting_okei_in_its_own_cell(self):
        image, records = scan(54)
        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({"lines": [
            {"line_number": 1001, "description": "Товар", "unit_okei_code": "166"},
            {"line_number": 1002, "description": "Ещё товар"},
        ]}, schema)
        reader = Mock()

        def read(crop, _page, check_schema, **_kwargs):
            self.assertLess(crop.shape[1], 50)
            field = next(iter(check_schema["properties"]))
            return {field: "796" if field == "unit_okei_code" else None}

        reader.read.side_effect = read
        recheck_table_cells(17, image, schema, data, reader=reader, records=records)
        self.assertEqual(data["lines"][0]["unit_okei_code"], "796")
        self.assertEqual(data["review_fields"][0]["field"], "quantity")

    def test_scan_grid_rechecks_a_single_different_number_without_guessing_the_sequence(self):
        from backend.recovery import verify_scan_grid

        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({"lines": [
            {"line_number": 8, "description": "Первый товар"},
            {"line_number": 1, "description": "Второй товар"},
            {"line_number": 30, "description": "Третий товар"},
        ]}, schema)
        crop = np.ones((16, 24, 3), dtype=np.uint8)
        readings = [GridItem({"line_number": value}, {"line_number": crop}) for value in (8, 1001, 30)]
        reader = Mock()
        reader.read.return_value = {"line_number": 1001}

        verify_scan_grid(3, crop, schema, data, reader, readings)

        reader.read.assert_called_once()
        self.assertIs(reader.read.call_args.args[0], crop)
        self.assertEqual([line["line_number"] for line in data["lines"]], [8, 1001, 30])


    def test_quantity_agreement_between_two_local_models_overrides_bad_page_read(self):
        from backend.recovery import verify_scan_grid

        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({"lines": [{"line_number": 32, "quantity": 7000}]}, schema)
        crop = np.ones((16, 24, 3), dtype=np.uint8)
        readings = [GridItem({"line_number": 32, "quantity": Decimal("7")}, {"quantity": crop}, {"quantity": Decimal("7")})]
        reader = Mock()

        verify_scan_grid(3, crop, schema, data, reader, readings)

        self.assertEqual(data["lines"][0]["quantity"], Decimal("7"))
        self.assertNotIn("review_fields", data)
        reader.read.assert_not_called()

    def test_quantity_without_local_agreement_stays_null_when_reread_fails(self):
        from backend.recovery import verify_scan_grid

        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({"lines": [{"line_number": 32, "quantity": 7000}]}, schema)
        crop = np.ones((16, 24, 3), dtype=np.uint8)
        readings = [GridItem({"line_number": 32, "quantity": Decimal("7")}, {"quantity": crop}, {"quantity": Decimal("1")})]
        reader = Mock()
        reader.read.return_value = {"quantity": None}

        verify_scan_grid(3, crop, schema, data, reader, readings)

        self.assertIsNone(data["lines"][0]["quantity"])
        self.assertEqual(data["review_fields"][0]["field"], "quantity")
        reader.read.assert_called_once()

    def test_consensus_corrects_transposed_price_and_amount(self):
        from backend.recovery import verify_scan_grid

        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({"lines": [
            {"line_number": 32, "quantity": 7, "price": 7, "sum_price": 170.37},
        ]}, schema)
        crop = np.ones((16, 24, 3), dtype=np.uint8)
        readings = [GridItem(
            {"line_number": 32, "price": Decimal("170.37"), "sum_price": Decimal("1192.62")},
            {"price": crop, "sum_price": crop},
            {"price": Decimal("170.37"), "sum_price": Decimal("1192.62")},
        )]
        reader = Mock()

        verify_scan_grid(3, crop, schema, data, reader, readings)

        self.assertEqual(data["lines"][0]["price"], Decimal("170.37"))
        self.assertEqual(data["lines"][0]["sum_price"], Decimal("1192.62"))
        reader.read.assert_not_called()

    def test_confirmed_gross_comes_from_column_nine_even_if_arithmetic_differs(self):
        from backend.recovery import verify_scan_grid

        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({"lines": [{
            "line_number": 32, "sum_price": 1192.62, "vat_amount": 200,
            "sum_price_with_vat": 1192.62,
        }]}, schema)
        crop = np.ones((16, 24, 3), dtype=np.uint8)
        readings = [GridItem(
            {"line_number": 32, "sum_price_with_vat": Decimal("1431.15")},
            {"sum_price_with_vat": crop},
            {"sum_price_with_vat": Decimal("1431.15")},
        )]
        reader = Mock()

        verify_scan_grid(3, crop, schema, data, reader, readings)

        self.assertEqual(data["lines"][0]["sum_price_with_vat"], Decimal("1431.15"))
        reader.read.assert_not_called()

    def test_unverified_net_copy_is_cleared_instead_of_calculating_gross(self):
        schema = json.loads(SCHEMA_PATH.read_bytes())
        data = normalize_page({"lines": [
            {"line_number": 32, "sum_price": 100, "vat_amount": 20, "sum_price_with_vat": 100},
            {"line_number": 33},
        ]}, schema)
        reader = Mock()
        recheck_table_cells(3, None, schema, data, reader=reader)
        self.assertIsNone(data["lines"][0]["sum_price_with_vat"])
        self.assertEqual(data["review_fields"][0]["field"], "sum_price_with_vat")
        reader.read.assert_not_called()

    def test_recovers_decimal_separator_from_two_rereadings(self):
        from unittest.mock import patch

        from backend.grid_recognition import _reread_money_cells

        cell = (0, 0)
        first = {(0, 0): ("11475", 0.99)}
        checks = {(0, 0): Decimal("11475")}
        primary, secondary = Mock(), Mock()

        def read(_grid, cells, recognize, **_kwargs):
            text = "114,75" if recognize is primary else "114.75"
            return {key: (text, 0.99) for key in cells}

        with (
            patch("backend.grid_recognition._second_number_recognizer", return_value=secondary),
            patch("backend.grid_recognition._read_cells", side_effect=read),
        ):
            _reread_money_cells(None, [cell], first, checks, primary)

        self.assertEqual(first[cell][0], "114,75")
        self.assertEqual(checks[cell], Decimal("114.75"))

    def test_header_locates_quantity_when_ocr_misreads_its_printed_graph_number(self):
        from unittest.mock import patch

        from backend.grid_recognition import _find_header
        from backend.scan_grid import ScanGrid

        image = np.zeros((20, 200, 3), dtype=np.uint8)
        grid = ScanGrid(image, (0, 10), tuple(range(0, 181, 20)))
        header = ["А", "1", "1а", "1б", "2", "2а", "2", "4", ""]
        readings = {(0, index): (value, 0.99) for index, value in enumerate(header)}
        with patch("backend.grid_recognition._read_cells", return_value=readings):
            self.assertEqual(_find_header(grid, None), (0, 5))

    def test_faint_leading_digit_is_included_in_the_reread_crop(self):
        from backend.grid_recognition import _text_lines

        cell = np.full((32, 90, 3), 255, dtype=np.uint8)
        cell[8:24, 35:39] = 190
        cell[8:24, 44:75] = 40
        regular, = _text_lines(cell)
        widened, = _text_lines(cell, include_faint_edges=True)

        self.assertFalse(np.any(regular == 190))
        self.assertTrue(np.any(widened == 190))

    def test_rereads_gross_cell_after_arithmetic_disagreement(self):
        from unittest.mock import patch

        from backend.grid_recognition import _reread_gross_with_faint_edges

        columns = {"sum_price": 0, "vat_amount": 1, "sum_price_with_vat": 2}
        primary = {(0, 0): ("600.72", .99), (0, 1): ("120.14", .99), (0, 2): ("20.86", .99)}
        checks = {key: Decimal(reading[0]) for key, reading in primary.items()}
        first, second = Mock(), Mock()
        with (
            patch("backend.grid_recognition._second_number_recognizer", return_value=second),
            patch("backend.grid_recognition._read_cells", return_value={(0, 2): ("720,86", .98)}) as read,
        ):
            _reread_gross_with_faint_edges(None, [0], columns, primary, checks, first)

        self.assertEqual(primary[(0, 2)][0], "720,86")
        self.assertEqual(checks[(0, 2)], Decimal("720.86"))
        self.assertTrue(all(call.kwargs["include_faint_edges"] for call in read.call_args_list))
