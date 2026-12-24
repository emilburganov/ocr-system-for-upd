import unittest

from backend.errors import PrototypeError
from backend.page_selection import resolve_pages


class PageSelectionTest(unittest.TestCase):
    def test_presets_use_actual_page_count(self):
        self.assertEqual(resolve_pages("first", 5), [1])
        self.assertEqual(resolve_pages("last", 5), [5])
        self.assertEqual(resolve_pages("interior", 5), [2, 3, 4])
        self.assertEqual(resolve_pages("sample", 1), [1])
        self.assertEqual(resolve_pages("sample", 2), [1, 2])
        self.assertEqual(resolve_pages("all", 4), [1, 2, 3, 4])

    def test_reverse_ranges_and_duplicate_pages(self):
        self.assertEqual(resolve_pages("5, 3-1, 2, 4-5", 5), [5, 3, 2, 1, 4])

    def test_invalid_or_empty_selection(self):
        for selection in ("0", "1,", "6-100000000", "interior"):
            with self.subTest(selection=selection), self.assertRaises(PrototypeError):
                resolve_pages(selection, 2)
