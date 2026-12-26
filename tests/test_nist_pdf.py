"""The PDF probe must preserve punctuation, scope and the separate native review."""

import unittest

from cad.checks import clause_hashes


class NistPDFTests(unittest.TestCase):
    def test_wrapped_hyphen_must_be_present_even_if_hash_ignores_whitespace(self):
        from cad.nist_pdf import verify_prose

        clause = "4. NON-RIGID PART.  DIRECTLY-\nTOLERANCED DIMENSIONS"
        page = "NOTES (UNLESS OTHERWISE SPECIFIED):\n" + clause + "\nFeature and Specification Index"
        expected = clause_hashes(clause)
        self.assertEqual(verify_prose("ftc_11", page, expected)["line_end_hyphen"], 4)
        for other in (clause.replace("-\n", ""), clause.replace("-\n", "-"), clause.replace("4.", "2.")):
            with self.assertRaises(ValueError):
                verify_prose("ftc_11", page.replace(clause, other), expected)

    def test_ambiguous_statistical_character_is_reported_separately(self):
        from cad.nist_pdf import verify_prose

        clause = "5. TOLERANCED ? SHALL BE PRODUCED"
        page = "NOTES (UNLESS OTHERWISE SPECIFIED):\n" + clause + "\nFeature and Specification Index"
        expected = clause_hashes(clause.replace("?", "ST"))
        result = verify_prose("ftc_07", page, expected)
        self.assertEqual(result["manual_symbol_clauses"], [5])
        self.assertEqual(result["literal_clauses"], 0)
        for other in (clause.replace("?", "??"), clause.replace("?", ""), clause.replace("?", "ST")):
            with self.assertRaises(ValueError):
                verify_prose("ftc_07", page.replace(clause, other), expected)
        with self.assertRaises(ValueError):
            verify_prose("ftc_09", page, expected)

    def test_ftc_11_native_display_is_not_replaced_by_pdf_reading(self):
        from cad.nist_pdf import compare_graphic

        review = {"display": "1.92±0.08", "TXD3": "1.92", "Sketch1/D4": "1.93", "same_object_verified": False}
        graphic = {"page": 2, "manual_reading": "1.93±0.08"}
        comparison = compare_graphic("ftc_11", graphic, {"native_review": review})
        self.assertFalse(comparison["association_verified"])
        self.assertEqual(comparison["cad_display"], "1.92±0.08")
        self.assertEqual(comparison["manual_reading"], "1.93±0.08")
        for altered in ({"display": "1.93±0.08"}, {"same_object_verified": True}):
            with self.assertRaises(ValueError):
                compare_graphic("ftc_11", graphic, {"native_review": {**review, **altered}})

    def test_datum_order_is_part_of_the_frame_observation(self):
        from cad.nist_pdf import compare_graphic

        graphic = {"page": 1, "manual_reading": "LineProfile 0.25 A B C"}
        frame = {
            "kind": "LineProfile",
            "value": "0.25",
            "datums": ["A", "C", "B"],
            "association_verified": False,
        }
        with self.assertRaises(ValueError):
            compare_graphic("ctc_02", graphic, {"frame_evidence": frame})
