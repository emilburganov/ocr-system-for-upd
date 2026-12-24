import hashlib
import json
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from backend import control_reference


class ControlReferenceTest(unittest.TestCase):
    def test_reference_is_optional(self):
        with tempfile.TemporaryDirectory() as work:
            missing = Path(work) / "missing.json"
            with patch.object(control_reference, "DEFAULT_REFERENCE", missing), patch.dict(
                os.environ, {"UPD_CONTROL_REFERENCE": ""}
            ):
                self.assertIsNone(control_reference.reference_for_pdf(Path("unused.pdf")))

    def test_reference_applies_only_to_the_matching_pdf(self):
        with tempfile.TemporaryDirectory() as work:
            directory = Path(work)
            pdf = directory / "demo.pdf"
            pdf.write_bytes(b"synthetic pdf fixture")
            local = directory / "reference.json"
            local.write_text(json.dumps({
                "sha256": hashlib.sha256(pdf.read_bytes()).hexdigest(),
                "line_numbers": {"1": [2, 4]},
                "fields": {"number": "DEMO-42", "total_amount": 120.25},
            }), encoding="utf-8")
            reference = control_reference.reference_for_pdf(pdf, local)
            self.assertIsNotNone(reference)
            self.assertEqual(reference.line_numbers, {1: [2, 4]})
            self.assertEqual(reference.fields["total_amount"], Decimal("120.25"))
            pdf.write_bytes(b"a different fixture")
            self.assertIsNone(control_reference.reference_for_pdf(pdf, local))
