import unittest
from io import BytesIO

import numpy as np
from PIL import Image

from backend.document import assemble_document
from backend.page_sources import locate_sources, page_preview, source_crop
from backend.pipeline import SCHEMA_PATH

import simplejson as json


def box(text, x, y):
    return ([[x, y], [x + 12, y], [x + 12, y + 10], [x, y + 10]], text, 0.99)


class PageSourcesTest(unittest.TestCase):
    def test_row_evidence_is_local_and_ambiguous_values_are_skipped(self):
        image = np.zeros((100, 200, 3), dtype=np.uint8)
        data = {"invoice": {"vendor_name": "Поставщик"}, "lines": [
            {"description": "Товар", "quantity": 7, "unit_okei_code": "796", "sum_price": 123},
        ]}
        records = [
            box("Поставщик", 20, 2), box("Товар", 30, 20),
            box("7,000", 100, 20), box("7,000", 100, 50),
            box("796", 73, 20), box("123", 150, 20), box("123", 175, 20),
        ]
        data["sources"] = locate_sources(3, data, records, image.shape)
        self.assertEqual([source["field"] for source in data["sources"]], [
            "invoice.vendor_name", "lines[0].quantity", "lines[0].unit_okei_code",
        ])
        quantity = data["sources"][1]
        self.assertEqual(quantity["page"], 3)
        self.assertEqual(quantity["box"], (0.5, 0.2, 0.56, 0.3))

        with Image.open(BytesIO(source_crop(page_preview(image), quantity["box"]))) as crop:
            self.assertLess(crop.width, image.shape[1])
            self.assertLess(crop.height, image.shape[0])

        result = assemble_document({3: data}, json.loads(SCHEMA_PATH.read_bytes()))
        self.assertNotIn("sources", result)
