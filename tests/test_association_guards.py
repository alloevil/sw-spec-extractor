"""A nearby number or a shared type name alone cannot establish identity."""

import unittest

from test_reference_integrity import width_root

from sw_spec_extractor.dimensions import compound_widths
from sw_spec_extractor.drawing import drawing_materials, finish_pairs


class DrawingAssociationTests(unittest.TestCase):
    def setUp(self):
        self.label = {
            "text": "SURFACE FINISH",
            "offset": 1,
            "sheet_name": "A",
            "x_m": 0.1,
            "y_m": 0.03,
            "z_m": 0,
            "font_height_mm": 2,
        }
        self.value = dict(self.label, text="63", offset=2, x_m=0.12)
        self.notes = {"SURFACE FINISH", "63"}

    def test_finish_tolerates_only_roundoff_in_the_drawing_plane(self):
        for delta, expected in [(3.5e-15, [[1, 2]]), (1e-5, [])]:
            with self.subTest(delta=delta):
                pairs = finish_pairs([self.label, dict(self.value, z_m=delta)], self.notes)
                self.assertEqual([p["offsets"] for p in pairs], expected)

    def test_two_unknown_planes_do_not_match(self):
        rows = [dict(r, z_m=None) for r in (self.label, self.value)]
        self.assertEqual(finish_pairs(rows, self.notes), [])

    def test_adjacency_cannot_choose_between_overlapping_finish_labels(self):
        other = dict(self.label, offset=3, x_m=0.101)
        for rows in ([other, self.label, self.value], [self.label, self.value, other]):
            with self.subTest(rows=rows):
                self.assertEqual(finish_pairs(rows, self.notes), [])
        for change in ({"sheet_name": "B"}, {"view_trailer_offset": 12}, {"x_m": 0.4}):
            pairs = finish_pairs([self.label, self.value, dict(other, **change)], self.notes)
            self.assertEqual([p["offsets"] for p in pairs], [[1, 2]])

    def test_one_grade_note_cannot_resolve_competing_alloy_instructions(self):
        a = dict(self.label, text="1.材料: 铝合金5052-H32;")
        b = dict(self.label, offset=3, text="2.材料: 铝合金6061-T6;")
        grade = dict(self.value, text="6061-T6")
        notes = {"技术要求：\n" + a["text"] + "\n" + b["text"], grade["text"]}
        for other in (dict(b, sheet_name="B"), dict(b, view_trailer_offset=12)):
            (match,) = drawing_materials([a, other, grade], notes)
            self.assertEqual((match["offsets"], match["conflict"]), ([1, 2], "grade"))
        self.assertEqual(drawing_materials([a, b, grade], notes), [])


class AssemblyTests(unittest.TestCase):
    def test_omitted_child_assembly_cannot_bridge_conflicting_width_references(self):
        for assembly, count in [("Other", 0), ("GdtAnalysis.net, Version=1", 1)]:
            with self.subTest(assembly=assembly):
                root = width_root()
                feature = root["children"]["Features"][0]
                root["refs"]["Features"] = [("F1", feature["type_name"] + ", " + assembly)]
                widths = compound_widths([{"stream": "SWIFT/A", "root": root}])
                self.assertEqual(len(widths), count)
                self.assertNotIn("assembly", feature)

    def test_explicit_assembly_mismatch_in_table_or_annotation_rejects_width(self):
        for section in ("table", "annotation"):
            for ref, child, expected in [
                ("other.net", "gdtanalysis.net", 0),
                ("gdtanalysis.net", "gdtanalysis.net", 1),
                ("", "gdtanalysis.net", 1),
                ("gdtanalysis.net", "", 1),
            ]:
                with self.subTest(section=section, ref=ref, child=child):
                    root = width_root()
                    feature = root["children"]["Features"][0]
                    feature["assembly"] = child
                    owner = root if section == "table" else root["children"]["Annotations"][0]
                    typename = feature["type_name"] + (", " + ref if ref else "")
                    owner["refs"]["Features"] = [("F1", typename)]
                    widths = compound_widths([{"stream": "SWIFT/A", "root": root}])
                    self.assertEqual(len(widths), expected)
