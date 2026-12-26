"""Fault injection on pinned drawings and an in-memory copy of the LC9 PDF."""

import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]
from cad.pdf_text import _pdf
from cad.projection_checks import check_pdf_regions, expected_layers
from cad.run import load_inputs, verify
from sw_spec_extractor import analyze_bytes, extract_bytes, parse_container_bytes
from sw_spec_extractor.projection import projection_layers


class PinnedProjectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cache = Path(os.environ.get("CAD_CACHE", ROOT / ".cad-cache"))
        manifest, _, refs = load_inputs()
        ref = manifest["cases"]["LC9"]
        cls.data = verify((cache / "LC9.slddrw").read_bytes(), ref)
        cls.raw = extract_bytes(cls.data, ref["filename"])
        cls.pdf = _pdf(cache / "pdf" / "LC9.pdf", refs["LC9"], False)

    def test_layer_evidence_preserves_the_open_projection_review(self):
        drawing = analyze_bytes(self.data, self.raw["file"])["drawing"]
        (review,) = drawing["projection_review"]
        layers = drawing.get("projection_layers", [])
        self.assertEqual([r["offset"] for r in layers], review["offsets"])
        self.assertEqual([r["layer_name"] for r in layers], ["FirstAngle", "ThirdAngle"])

    def test_independent_layer_mask_in_definition_is_required(self):
        doc = parse_container_bytes(self.data)
        result = {"errors": []}
        expected = expected_layers("LC9", self.data, self.raw, result)
        self.assertEqual(result["errors"], [])
        self.assertEqual([row["mask"] for row in expected], [1, 0])
        self.assertEqual(expected, projection_layers(doc, self.raw["display_records"]))
        blob = doc.get("Contents/Definition")
        i = blob.data.index(b"moLayerMask_c") + len(b"moLayerMask_c") + 8 + 4 * 4
        blob.data = blob.data[:i] + b"\1" + blob.data[i + 1 :]
        expected_layers("LC9", self.data, self.raw, result, container=doc)
        self.assertTrue(result["errors"])

    def test_selectable_but_white_control_is_not_positive(self):
        import fitz

        with fitz.open(stream=self.pdf, filetype="pdf") as pdf:
            page = pdf[0]
            page.draw_rect((438, 1103, 484, 1119), color=None, fill=(1, 1, 1))
            self.assertIn("NEXT ASSY", page.get_text())
            with self.assertRaisesRegex(ValueError, "NEXT ASSY"):
                check_pdf_regions("LC9", self.data, self.raw, page)

    def test_shrinking_expected_height_cannot_hide_ink(self):
        import fitz

        with fitz.open(stream=self.pdf, filetype="pdf") as pdf:
            page = pdf[0]
            page.draw_rect((260, 1110, 262, 1112), fill=(0, 0, 0))
            rows = [
                {**r, "font_height_mm": 0.4} if r["text"].endswith("ANGLE PROJECTION") else r
                for r in self.raw["display_records"]
            ]
            with self.assertRaisesRegex(ValueError, "font height"):
                check_pdf_regions("LC9", self.data, {**self.raw, "display_records": rows}, page)

    def test_projection_ink_or_missing_controls_fail_even_with_unchanged_text_layer(self):
        import fitz

        with fitz.open(stream=self.pdf, filetype="pdf") as pdf:
            page = pdf[0]
            report = check_pdf_regions("LC9", self.data, self.raw, page)
            self.assertEqual((report["blank_labels"], report["ink_controls"]), (2, 3))
            rows = self.raw["display_records"]
            for changed in (
                [r for r in rows if r["text"] != "MATERIAL"],
                [{**r, "x_m": 0.02} if r["text"].startswith("FIRST ANGLE") else r for r in rows],
            ):
                with self.assertRaises(ValueError):
                    check_pdf_regions("LC9", self.data, {**self.raw, "display_records": changed}, page)
            page.draw_rect((260, 1110, 262, 1112), fill=(0, 0, 0))
            with self.assertRaises(ValueError):
                check_pdf_regions("LC9", self.data, self.raw, page)


if __name__ == "__main__":
    unittest.main()
