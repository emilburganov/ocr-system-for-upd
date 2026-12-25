import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import fitz
import numpy as np

from backend.ocr import orient_page
from backend.pdf import render_page


class PdfOcrTest(unittest.TestCase):
    def test_pdf_renders_in_memory_at_300_dpi(self):
        with TemporaryDirectory() as directory:
            pdf = Path(directory) / "sample.pdf"
            with fitz.open() as document:
                document.new_page(width=72, height=144)
                document.save(pdf)
            self.assertEqual(render_page(pdf, 1).shape, (600, 300, 3))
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
