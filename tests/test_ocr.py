import subprocess
import unittest
from unittest.mock import patch

from backend.ocr import MAX_HINT_CHARS, read_text_hint


class LocalOCRTest(unittest.TestCase):
    @patch("backend.ocr.subprocess.run")
    def test_reads_cyrillic_and_limits_hint_to_complete_lines(self, run):
        run.return_value.stdout = ("Товар 12\n" + "7" * MAX_HINT_CHARS).encode()
        with patch.dict("os.environ", {"OPENAI_API_KEY": "test-key"}):
            self.assertEqual(read_text_hint(b"page"), "Товар 12")

        self.assertEqual(run.call_args.kwargs["input"], b"page")
        self.assertNotIn("OPENAI_API_KEY", run.call_args.kwargs["env"])

    @patch("backend.ocr.subprocess.run")
    def test_engine_failure_or_timeout_leaves_no_hint(self, run):
        for error in (
            FileNotFoundError(),
            subprocess.CalledProcessError(1, "tesseract"),
            subprocess.TimeoutExpired("tesseract", 15),
        ):
            with self.subTest(error=type(error).__name__):
                run.side_effect = error
                self.assertIsNone(read_text_hint(b"page"))
