"""Exercise the extraction boundary and demonstrate failures without downloading CAD."""

import hashlib
import io
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cad import checks, run
from sw_spec_extractor import Blob, Container, extract_bytes
from sw_spec_extractor.notes import DIMXPERT_ROOT_SIG


def string(text):
    data = text.encode("utf-16-le")
    return b"\xff\xfe\xff" + bytes([len(data) // 2]) + data


def drawing():
    header = struct.pack("<II5d", 128, 18, 0.012345678, .05, 0, 0, 0)
    texts = ["   ", "125", "125", " TEST\r\n ", "材料", "🔧"]
    data = b"".join(header + string(t) for t in texts)
    return Container("test.slddrw", "block", [
        Blob("Contents/DisplayLists", data, "block"),
        Blob("SheetPreviews/SheetNames", b"\x01\x00" + string("S"), "block"),
        Blob("Images/Sheet_0", b"", "block"),
    ]), texts


class ExtractionTests(unittest.TestCase):
    def test_original_records_without_analysis(self):
        doc, texts = drawing()
        with (patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc),
              patch("sw_spec_extractor.analyzer.extract_drawing_info", side_effect=AssertionError),
              patch("sw_spec_extractor.analyzer.extract_3d_notes_and_comments", side_effect=AssertionError)):
            raw = extract_bytes(b"", doc.filename)
        self.assertNotIn("technical_requirements", raw)
        self.assertNotIn("drawing", raw)
        records = raw["display_records"]
        self.assertEqual([r["text"] for r in records], texts)
        for r in records:
            self.assertEqual(r["x_m"], .012345678)
            self.assertEqual(doc.get(r["stream"]).data[r["offset"]+48:r["end"]], string(r["text"]))

    def test_feature_text_without_literal_class_name_or_deduplication(self):
        data = b"\xf8\x80" + string("  Note\r\n") * 2 + string("") + b"\xff\xfe\xff\x03"
        doc = Container("part.sldprt", "block", [
            Blob("Contents/Config-0-ResolvedFeatures", data, "block"),
            Blob("SWIFT/Schema", DIMXPERT_ROOT_SIG, "block"),
        ])
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            raw = extract_bytes(b"", doc.filename)
        rows = raw["feature_strings"]
        self.assertEqual([r["text"] for r in rows[:-1]], ["  Note\r\n", "  Note\r\n", ""])
        self.assertEqual(rows[0]["offset"], 2)
        self.assertIn("error", rows[-1])
        self.assertIn("error", raw["dimxpert_entities"][0])

    def test_outlying_geometry_and_broken_length_remain_inspectable(self):
        header = struct.pack("<II5d", 7, 18, 51, .05, 0, 0, 0)
        data = header + string("unusual") + header + string("cut")[:-1]
        doc = Container("drawing.slddrw", "block", [Blob("Contents/DisplayLists", data, "block")])
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            rows = extract_bytes(b"", doc.filename)["display_records"]
        self.assertEqual(rows[0]["text"], "unusual")
        self.assertEqual(rows[1]["error"], "invalid length")
        self.assertIsNone(rows[1]["end"])

    def test_source_comparison_catches_equal_counts_and_dropped_duplicates(self):
        doc, _ = drawing()
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            raw = extract_bytes(b"", doc.filename)
        baseline = {"snapshot": checks.snapshot(raw), "review": []}
        with patch("cad.checks.parse_container_bytes", return_value=doc):
            def inspect():
                return checks.check_case(b"", raw, None, baseline, None)["errors"]

            self.assertEqual(inspect(), [])
            raw["display_records"][1]["text"] = "126"
            self.assertIn("changed field group: display_records", inspect())
            self.assertTrue(any("DisplayLists row 1" in e for e in inspect()))
            raw["display_records"].pop(1)
            self.assertTrue(any("DisplayLists" in e for e in inspect()))

    def test_shifted_pmi_value_at_same_count(self):
        original = ["A1", "Flatness", "F", [], 0.1, None, None, None]
        row = dict(zip(checks.FIELDS, original))
        row["tolerance"] = 0.2
        node = {"refs": {}, "strings": {"ObjectName": "F"}, "doubles": {"Tolerance": 0.1}}
        root = {"refs": {"Features": []}, "children": {"Features": [], "Annotations": [node]}}
        raw = {"dimxpert_pmi": [{"annotation_count": 1, "annotations": [row]}],
               "dimxpert_entities": [{"root": root}]}
        errors = []
        checks.check_fields(raw, {"pmi": [original]}, errors)
        self.assertIn("Tolerance mismatch for A1", errors)
        self.assertTrue(any("0.1 -> 0.2" in e for e in errors))

    def test_duplicate_historical_blocks_and_wrong_sheet(self):
        block = {"sheet_name": "B", "text": "test", "source": "2D Drawing Spec Block"}
        base = {"blocks": [{"sheet": "A", "text_sha256": checks.digest("test")}] * 2}
        errors, counts = [], {}
        checks.check_analysis({"drawing": {"spec_candidates": [block, block]},
                               "technical_requirements": [block]}, base, errors, counts)
        self.assertTrue(errors)
        self.assertEqual(counts["historical_blocks_matched"], 0)
        block["sheet_name"] = "A"
        errors.clear()
        checks.check_analysis({"drawing": {"spec_candidates": [block]},
                               "technical_requirements": [block]}, base, errors, counts)
        self.assertTrue(errors)
        self.assertEqual(counts["historical_blocks_matched"], 1)


class CorpusTests(unittest.TestCase):
    def test_missing_or_corrupt_samples_are_errors(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "example.slddrw"
            ref = {"size": 3, "sha256": hashlib.sha256(b"abc").hexdigest(),
                   "url": "https://example.org/file"}
            with self.assertRaises(FileNotFoundError):
                run.cached(path, ref, False)
            with patch("urllib.request.urlopen", return_value=io.BytesIO(b"abd")):
                with self.assertRaises(ValueError):
                    run.cached(path, ref, True)
            self.assertFalse(path.exists())
            with patch("urllib.request.urlopen", return_value=io.BytesIO(b"abc")):
                self.assertEqual(run.cached(path, ref, True), b"abc")
            path.write_bytes(b"bad")
            with self.assertRaises(ValueError):
                run.cached(path, ref, False)

    def test_corpus_inventory_and_strict_exit(self):
        manifest, _, _ = run.load_inputs()
        self.assertEqual(len(manifest["cases"]), 41)
        report = {"regression": {"failed": 0}, "review": {"source.unassigned_sheet": 3}}
        self.assertEqual(run.exit_code(report, False), 0)
        self.assertEqual(run.exit_code(report, True), 1)
        report["regression"]["failed"] = 1
        self.assertEqual(run.exit_code(report, False), 1)
