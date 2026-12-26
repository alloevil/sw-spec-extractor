"""Negative controls for dimension identity and page-local PDF matching."""

import struct
import unittest
from copy import deepcopy

from sw_spec_extractor import Blob, Container


def entity(kind):
    return {"type_name": "PrizMetrik." + kind, "strings": {}, "children": {}, "doubles": {}, "refs": {}}


def attach(parent, section, identifier, node):
    parent["refs"][section] = [(identifier, node["type_name"])]
    parent["children"][section] = [node]


def width_root():
    root = entity("GdtAnalysisSupport.GdtPart")
    annotation = entity("GdtAnalysis.GdtWidth")
    feature = entity("GdtAnalysis.GdtCompoundWidth")
    slot = entity("Geometry.GeoOpenSlot")
    slot["doubles"]["Width"] = 1.924996912
    attach(root, "Annotations", "A1", annotation)
    attach(root, "Features", "F1", feature)
    annotation["refs"]["Features"] = [("F1", feature["type_name"] + ",gdtanalysis.net")]
    attach(feature, "RelatedObjects", "NomCompoundWidth", slot)
    return root


class DimensionTests(unittest.TestCase):
    def test_incomplete_wrong_type_or_ambiguous_tables_do_not_link(self):
        from sw_spec_extractor.dimensions import compound_widths

        def read(root):
            return compound_widths([{"stream": "SWIFT/A", "root": root}])

        (width,) = read(width_root())
        self.assertEqual(
            (width["annotation_id"], width["feature_id"], width["width"]), ("A1", "F1", 1.924996912)
        )
        self.assertNotIn("display", width)
        for change in (
            "wrong_ref",
            "bad_slot",
            "unrelated",
            "missing",
            "duplicate",
            "nan",
            "wrong_class",
            "cross_stream",
        ):
            root = width_root()
            f = root["children"]["Features"][0]
            a = root["children"]["Annotations"][0]
            rel = f["children"]["RelatedObjects"][0]
            if change == "wrong_ref":
                a["refs"]["Features"][0] = ("F1", "Other")
            elif change == "bad_slot":
                rel["type_name"] = "Other"
            elif change == "unrelated":
                f["refs"]["RelatedObjects"][0] = ("Other", rel["type_name"])
            elif change == "missing":
                f["refs"]["RelatedObjects"] = []
            elif change == "duplicate":
                root["refs"]["Features"] *= 2
                root["children"]["Features"] *= 2
            elif change == "nan":
                rel["doubles"]["Width"] = float("nan")
            elif change == "wrong_class":
                rel["type_name"] = "NotGeometry.GeoOpenSlot"
                f["refs"]["RelatedObjects"][0] = ("NomCompoundWidth", rel["type_name"])
            else:
                other = deepcopy(root)
                root["children"]["Features"] = []
                other["children"]["Annotations"] = []
                self.assertEqual(
                    compound_widths(
                        [{"stream": "SWIFT/A", "root": root}, {"stream": "SWIFT/B", "root": other}]
                    ),
                    [],
                )
            with self.subTest(change=change):
                self.assertEqual(read(root), [])

    def test_dimension_records_preserve_duplicates_and_exclude_invalid_layouts(self):
        from sw_spec_extractor.dimensions import binary_dimensions

        header = bytes.fromhex("0000000000000040ffffffff00000000fffeff000000")

        def record(name, value):
            return (
                b"\xff\xfe\xff"
                + bytes([len(name)])
                + name.encode("utf-16le")
                + header
                + struct.pack("<d", value)
            )

        data = record("D4", 0.001925) + record("D4", 0.001924996912)
        bad = (
            record("D4", 1).replace(header, bytes(len(header)))
            + record("D4", float("nan"))
            + record("D4", 1)[:-1]
        )
        c = Container(
            "p",
            "block",
            [Blob("Contents/Config-0-ResolvedFeatures", data + bad, "block"), Blob("Other", data, "block")],
        )
        rows = binary_dimensions(c)
        self.assertEqual([x["value_offset"] for x in rows], [30, 68])
        self.assertEqual([x["raw_value"] for x in rows], [0.001925, 0.001924996912])
        self.assertFalse(any("owner" in r or "unit" in r for r in rows))


class PdfTests(unittest.TestCase):
    def test_sign_normalization_is_narrow_and_reports_both_populations(self):
        from cad.pdf_text import compare_page

        r = compare_page(["A +- 2", "-+", "±3", "-1"], ["A + - 2", "- +", "±3", "-1"])
        self.assertEqual(r["literal"]["tp"], 4)
        self.assertEqual(r["split_signs"]["tp"], 8)
        self.assertEqual(r["split_signs"]["fn"], 0)
        self.assertEqual(r["split_signs"]["fp"], 0)
        changed = compare_page(["-1 +0.2 ±3"], ["1 0.2 3"])
        self.assertEqual(changed["split_signs"]["tp"], 0)

    def test_duplicates_cross_page_extra_and_missing_have_no_credit(self):
        from cad.pdf_text import compare_page

        for pdf, records, expected in [
            (["1 1", "A"], ["1", "B"], (1, 2, 1)),
            (["A"], [], (0, 1, 0)),
            ([], ["A"], (0, 0, 1)),
        ]:
            result = compare_page(pdf, records)["split_signs"]
            self.assertEqual((result["tp"], result["fn"], result["fp"]), expected)
        self.assertIsNone(compare_page([], [])["literal"]["recall"])
        self.assertIsNone(compare_page(["A"], [])["literal"]["precision"])

    def test_projection_difference_remains_visible_and_narrow(self):
        from cad.pdf_text import audit_page

        pdf = ["part +-"]
        extra = ["FIRST ANGLE PROJECTION", "THIRD ANGLE PROJECTION"]
        rows = ["part", "+", "-", *extra]
        self.assertFalse(audit_page(pdf, rows, 1)["errors"])
        self.assertEqual(audit_page(pdf, rows, 1)["split_signs"]["fp"], 6)
        for change in [rows[:-1], rows + ["copy"], rows[1:], rows + ["FIRST ANGLE PROJECTION"]]:
            self.assertTrue(audit_page(pdf, change, 1)["errors"])
        self.assertTrue(audit_page(pdf, rows, 2)["errors"])


class ProjectionTests(unittest.TestCase):
    def test_conflicting_labels_need_the_same_known_view_and_location(self):
        from sw_spec_extractor.drawing import projection_review

        a = dict(
            sheet_name="A",
            offset=1,
            x_m=0.01,
            y_m=0.02,
            z_m=0,
            font_height_mm=2,
            text="FIRST ANGLE PROJECTION",
        )
        b = dict(a, offset=2, x_m=0.0103, text="THIRD ANGLE PROJECTION")
        (issue,) = projection_review([a, b])
        self.assertEqual(issue["offsets"], [1, 2])
        self.assertNotIn("selected", issue)
        for other in (
            a,
            dict(b, sheet_name="B"),
            dict(b, x_m=0.12),
            dict(b, view_trailer_offset=18),
            dict(b, transform=[1]),
            dict(b, text=None),
            dict(b, y_m=None),
        ):
            self.assertEqual(projection_review([a, other]), [])
        self.assertEqual(projection_review([dict(a, sheet_name=None), dict(b, sheet_name=None)]), [])

    def test_strict_rejects_projection_conflicts_on_their_own(self):
        from cad.run import exit_code

        report = {"regression": {"failed": 0}, "projection_review": ["LC9"]}
        self.assertEqual(exit_code(report, True), 1)
