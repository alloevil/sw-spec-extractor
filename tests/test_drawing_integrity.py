"""Exercise the public analysis path and fail closed on damaged evidence."""

import struct
import unittest
import zlib
from unittest.mock import patch

from test_source_evidence import operation, sheet, string, view

from sw_spec_extractor import Blob, Container, analyze_bytes
from sw_spec_extractor.drawing import finish_pairs, read_sheet_names
from sw_spec_extractor.evidence import dimension_evidence


def drawing(names, data):
    return Container(
        "sample.slddrw",
        "block",
        [
            Blob("SheetPreviews/SheetNames", names, "block"),
            Blob("Contents/DisplayLists", data, "block"),
        ],
    )


class IntegrityTests(unittest.TestCase):
    def test_analysis_resolves_view_sheets_without_joining_overlapping_views(self):
        directory = b"\x02\x00" + string("A") + string("B")
        head = sheet("A") + sheet("B") + struct.pack("<I", 3)
        payload = view(1, "喷砂") + view(0, "喷砂") + view(1, "退火")
        doc = drawing(directory, head + payload)
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            result = analyze_bytes(b"", doc.filename)
            old = analyze_bytes(b"", doc.filename, include_recovery=False)
        for name in ("raw_texts", "merged_blocks", "spec_candidates"):
            self.assertEqual([r["sheet_name"] for r in result["drawing"][name]], ["B", "A", "B"])
            self.assertEqual([r["sheet_name"] for r in old["drawing"][name]], [None] * 3)
        self.assertEqual([r["sheet_name"] for r in result["technical_requirements"]], ["B", "A", "B"])

    def test_partial_sheet_directory_does_not_promote_first_sheet(self):
        for names in (
            b"\x02\x00" + string("A"),
            b"\x02\x00" + string("A") + string(""),
            b"\x02\x00" + string("A") * 2,
        ):
            with self.subTest(names=names):
                self.assertEqual(read_sheet_names(drawing(names, operation("anneal"))), [])

    def test_bad_sheet_metadata_keeps_unassigned_text_isolated(self):
        doc = drawing(b"\x02\x00" + string("A"), operation("喷砂") + operation("倒钝"))
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            rows = analyze_bytes(b"", doc.filename)["drawing"]["raw_texts"]
        self.assertEqual([x["sheet_name"] for x in rows], [None, None])

    def test_invalid_display_tokens_do_not_crash_the_analyzer(self):
        bad = {"text": None, "error": "invalid length", "offset": 4}
        self.assertEqual(dimension_evidence([], [bad]), {"xml": [], "display": []})
        self.assertEqual(finish_pairs([bad, bad], set()), [])
        doc = Container(
            "p.sldprt",
            "block",
            [Blob("Contents/DisplayLists", operation("good") + operation("truncated")[:-1], "block")],
        )
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            self.assertEqual(analyze_bytes(b"", "p.sldprt")["dimension_evidence"]["display"], [])

    def test_bad_preview_payload_is_not_accepted_on_header_alone(self):
        from cad.recovery import check_sheet_evidence

        def chunk(tag, data):
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

        head = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        body = chunk(b"IDAT", zlib.compress(b"\0\0"))
        end = chunk(b"IEND", b"")
        for payload, ok in [
            (body + end, True),
            (b"", False),
            (body, False),
            (body[:-1] + bytes([body[-1] ^ 1]) + end, False),
            (end, False),
            (chunk(b"IDAT", b"invalid") + end, False),
        ]:
            doc = Container(
                "p",
                "block",
                [
                    Blob("SheetPreviews/SheetNames", b"\1\0" + string("A"), "block"),
                    Blob("Images/Sheet_0", head + payload, "block"),
                ],
            )
            errors = []
            check_sheet_evidence(
                doc,
                {"sheet_names": ["A"], "display_records": [], "display_symbols": []},
                errors,
            )
            with self.subTest(payload=payload):
                self.assertEqual(not errors, ok)

    def test_material_association_needs_one_unambiguous_xml_note_in_same_view(self):
        from sw_spec_extractor.drawing import drawing_materials

        def row(text, y, i):
            return dict(
                text=text,
                sheet_name="S",
                offset=i,
                x_m=0.1,
                y_m=y,
                z_m=0,
                font_height_mm=2,
            )

        a, b, c = (
            row("MATERIAL", 0.03, 42),
            row("ALUMINUM", 0.026, 61),
            row("6061", 0.022, 81),
        )
        note = {"ALUMINUM\n6061"}
        self.assertEqual(drawing_materials([a, dict(b, z_m=1e-4), c], note), [])
        self.assertEqual(len(drawing_materials([a, dict(b, z_m=3.5e-15), c], note)), 1)
        fields = drawing_materials([a, b, c], note)
        self.assertEqual(fields[0]["offsets"], [42, 61, 81])
        for rows, notes in [
            ([a, b, c], set()),
            ([a, b, dict(c, sheet_name="T")], note),
            ([a, b, dict(c, view_trailer_offset=21)], note),
            ([a, b, dict(c, y_m=0.04)], note),
            ([a, b, dict(c, x_m=0.25)], note),
            ([a, b, c, dict(b, offset=91), dict(c, offset=98)], note),
            ([a, dict(b, text="150")], {"150"}),
            ([a, dict(b, text="REV")], {"REV"}),
        ]:
            self.assertEqual(drawing_materials(rows, notes), [])

    def test_one_value_cannot_resolve_two_overlapping_material_labels(self):
        from sw_spec_extractor.drawing import drawing_materials

        label = dict(text="MATERIAL", sheet_name="S", offset=1, x_m=0.1, y_m=0.03, z_m=0, font_height_mm=2)
        value = dict(label, text="ALUMINUM", offset=3, y_m=0.026)
        self.assertEqual(drawing_materials([label, dict(label, offset=2), value], {"ALUMINUM"}), [])

    def test_material_review_compares_literal_grades_only_with_corroboration(self):
        from sw_spec_extractor.drawing import drawing_materials

        line = "1.材料: 铝合金5052-H32;"

        def row(v, i):
            return dict(text=v, offset=i, sheet_name="A")

        for value, reason in [
            ("6061 合金", "grade"),
            ("5052-32H", "temper"),
            ("5052 铝合金", None),
            ("5052-H32", None),
        ]:
            notes = {"技术要求：\n" + line, value}
            rows = [row(line, 1), row(value, 2)]
            matches = drawing_materials(rows, notes)
            self.assertEqual([m["conflict"] for m in matches], [reason])
            self.assertEqual(drawing_materials(rows, {value}), [])
            self.assertEqual(drawing_materials([rows[0], dict(rows[1], sheet_name="B")], notes), [])


class AcceptanceTests(unittest.TestCase):
    def test_cn_preview_check_detects_missing_or_misattributed_text(self):
        from cad.drawing_checks import check_visual

        rows = [dict(text=t, sheet_name="Sheet1") for t in ("1", "2", "clamp")]
        for selected, ok in [
            (rows, True),
            (rows[1:], False),
            (rows * 2, False),
            ([dict(rows[0], sheet_name="Sheet2"), *rows[1:]], False),
        ]:
            errors = []
            check_visual("CN5", {"display_records": selected, "display_symbols": []}, errors)
            self.assertEqual(not errors, ok)

    def test_dwg_checker_detects_missing_duplicates_wrong_sheet_and_swapped_weight(self):
        from cad.drawing_checks import check_dwg, dwg_lines

        rows = [dict(sheet_name="图纸1", text=t) for t in dwg_lines("DS0")]
        self.assertEqual(len(rows), 62)

        def check(k, items):
            errors = []
            check_dwg(k, {"display_records": items}, errors)
            return errors

        self.assertFalse(check("DS0", rows[::-1]))
        self.assertTrue(check("DS0", rows[:-1]))
        self.assertTrue(check("DS0", rows + [rows[1]]))
        self.assertTrue(check("DS1", rows))
        self.assertTrue(check("DS0", [dict(rows[0], sheet_name="图纸2"), *rows[1:]]))

    def test_missing_independent_drawing_coverage_blocks_strict(self):
        from cad.run import exit_code

        for key in ("without_external_pdf", "material_review"):
            report = {"regression": {"failed": 0}, "review": {}, key: ["HT0"]}
            self.assertEqual(exit_code(report, False), 0)
            self.assertEqual(exit_code(report, True), 1)
