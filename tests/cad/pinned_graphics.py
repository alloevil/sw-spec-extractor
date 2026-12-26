"""Verify manually read NIST marks and reject damaged vector evidence."""

import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import fitz

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from cad.pdf_text import _pdf
from cad.run import load_inputs


class GraphicTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cache = Path(os.environ.get("CAD_CACHE", ROOT / ".cad-cache")) / "pdf"
        _, _, refs = load_inputs()
        cls.docs = {}
        for key in ("ctc_02", "ftc_10", "ftc_11"):
            data = _pdf(cache / f"{key}.pdf", refs[key], False)
            cls.docs[key] = fitz.open(stream=data, filetype="pdf")
            cls.addClassCleanup(cls.docs[key].close)

    def test_independent_readings(self):
        from cad.nist_graphics import check_graphic

        for key, page, label, groups in (
            ("ctc_02", 1, "LineProfile 0.25 A B C", 7),
            ("ftc_10", 1, "Flatness 0.2", 3),
            ("ftc_11", 2, "1.93±0.08", 9),
        ):
            with self.subTest(key=key):
                report = check_graphic(key, self.docs[key])
                self.assertEqual(
                    (report["page"], report["manual_reading"], report["glyph_groups"]),
                    (page, label, groups),
                )

    def test_missing_symbol_separator_or_digit(self):
        from cad.nist_graphics import check_graphic

        # Remove a small set of paths inside the mark while retaining its surroundings.
        for key, page, x0, x1 in (
            ("ctc_02", 0, 608, 621),  # open profile arc
            ("ctc_02", 0, 655, 656),  # datum cell divider
            ("ftc_10", 0, 603, 616),  # flatness parallelogram
            ("ftc_10", 0, 626, 628),  # decimal point
            ("ftc_11", 1, 583.5, 590),  # final nominal digit
        ):
            with self.subTest(key=key, x=x0):
                doc = self.docs[key]
                matrix = doc[page].rotation_matrix
                paths = [
                    o
                    for o in doc[page].get_drawings()
                    if not x0 <= (o["rect"] * matrix).x0 <= (o["rect"] * matrix).x1 <= x1
                ]
                with (
                    patch.object(fitz.Page, "get_drawings", return_value=paths),
                    self.assertRaises(ValueError),
                ):
                    check_graphic(key, doc)

    def test_closed_curve_is_not_line_profile(self):
        from cad.nist_graphics import check_graphic

        doc = self.docs["ctc_02"]
        paths = doc[0].get_drawings()
        for path in paths:
            if path["type"] == "s" and any(item[0] == "c" for item in path["items"]):
                path["closePath"] = True
        with patch.object(fitz.Page, "get_drawings", return_value=paths), self.assertRaises(ValueError):
            check_graphic("ctc_02", doc)

    def test_plus_without_minus_is_not_a_symmetric_tolerance(self):
        from cad.nist_graphics import check_graphic

        doc = self.docs["ftc_11"]
        page = doc[1]
        bar = fitz.Rect(593, 277.4, 599, 278.6)
        paths = [p for p in page.get_drawings() if not bar.contains(p["rect"] * page.rotation_matrix)]
        with patch.object(fitz.Page, "get_drawings", return_value=paths), self.assertRaises(ValueError):
            check_graphic("ftc_11", doc)


if __name__ == "__main__":
    unittest.main()
