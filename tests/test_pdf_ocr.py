import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import fitz
import numpy as np
import simplejson as json

from backend.grid_recognition import ScanTable
from backend.ocr import orient_page
from backend.openai_api import OpenAIPageReader
from backend.pdf import open_pdf, render_page
from backend.pipeline import SCHEMA_PATH
from backend.recognition import recognize_page
from test_table_cells import sample_cell


class PdfOcrTest(unittest.TestCase):
    def test_pdf_renders_in_memory_at_300_dpi(self):
        with TemporaryDirectory() as directory:
            pdf = Path(directory) / "sample.pdf"
            with fitz.open() as document:
                document.new_page(width=72, height=144)
                document.save(pdf)
            with open_pdf(pdf) as document:
                self.assertEqual(render_page(document, 1).shape, (600, 300, 3))
            self.assertEqual(list(pdf.parent.iterdir()), [pdf])

    def test_classifier_selects_direction_of_quarter_turn(self):
        image = np.arange(60, dtype=np.uint8).reshape(4, 5, 3)
        engine = Mock()
        vertical = np.array([[[0, 0], [1, 0], [1, 4], [0, 4]]] * 3)
        horizontal = vertical[:, :, ::-1]
        engine.text_det.side_effect = [(vertical, 0), (horizontal, 0)]
        engine.text_cls.return_value = ([], [("180", 0.99)] * 3, 0)
        with patch("backend.ocr._engine", return_value=engine):
            np.testing.assert_array_equal(orient_page(image), np.rot90(image, 3))

    def test_api_recheck_reuses_encoding_only_for_the_same_page_image(self):
        reader = OpenAIPageReader(
            model="test", key="test", endpoint="https://example.test", usage_records=[],
        )
        image = np.zeros((8, 8, 3), dtype=np.uint8)
        next_image = np.full((8, 8, 3), 255, dtype=np.uint8)
        first = reader._page_image_input(image)
        self.assertIs(reader._page_image_input(image), first)
        self.assertNotEqual(reader._page_image_input(next_image), first)

    def test_table_fragment_is_sent_for_initial_read_and_recheck(self):
        image, records = sample_cell()
        reader = OpenAIPageReader(
            model="test", key="test", endpoint="https://example.test", usage_records=[],
        )
        schema = json.loads(SCHEMA_PATH.read_bytes())

        def response(lines):
            return {
                "status": "completed",
                "output": [{
                    "type": "message",
                    "content": [{"type": "output_text", "text": json.dumps({"lines": lines})}],
                }],
            }

        with patch.object(reader, "_send", side_effect=[
            response([{"line_number": 1, "description": "Товар"}]),
            response([{"line_number": 1}]),
            {"status": "completed", "output": [{
                "type": "message",
                "content": [{"type": "output_text", "text": '{"line_number":1001}'}],
            }]},
        ]) as send:
            result = recognize_page((image, records, ScanTable()), 63, schema, reader)

        image_counts = []
        for call in send.call_args_list:
            request = json.loads(call.args[0].data)
            images = [item for item in request["input"][0]["content"] if item["type"] == "input_image"]
            image_counts.append(len(images))
        self.assertEqual(image_counts, [2, 2, 1])
        self.assertEqual(result["lines"][0]["line_number"], 1001)
