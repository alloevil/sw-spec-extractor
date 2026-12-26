"""Regression tests for evidence that the original analysis missed."""

import struct
import unittest
from unittest.mock import patch

from sw_spec_extractor import Blob, Container, analyze_bytes, extract_bytes
from sw_spec_extractor.notes import DIMXPERT_ROOT_SIG


def string(text):
    payload = text.encode("utf-16-le")
    return b"\xff\xfe\xff" + bytes([len(payload) // 2]) + payload


def analyze(blobs, filename="part.sldprt", raw=False):
    doc = Container(filename, "block", [Blob(name, value, "block") for name, value in blobs])
    with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
        return (extract_bytes if raw else analyze_bytes)(b"", filename)


class GeneralNoteTests(unittest.TestCase):
    body = "NOTES (UNLESS OTHERWISE SPECIFIED):\n1. NON-RIGID PART.\n2. DIRECTLYTOLERANCED"
    formatted = "<FONT color=0x00ff0000>" + body.replace("\n", "\r\n")
    stream = "Contents/Config-0-ResolvedFeatures"

    def recover(self, value, xml):
        return analyze([(self.stream, value), ("swXmlContents/KeyWords", xml.encode())])

    def test_unmarked_note_preserves_original_and_both_occurrences(self):
        encoded = string(self.formatted)
        result = self.recover(b"\xf8\x80" + encoded * 2, "<K><Note>" + self.body + "</Note></K>")
        self.assertEqual(len(result["notes_3d"]), 1)
        (note,) = result["notes_3d"]
        self.assertEqual(note["text"], self.formatted)
        self.assertEqual(note["offsets"], [2, 2 + len(encoded)])
        self.assertEqual(note["stream"], self.stream)
        self.assertEqual([s["text"] for s in result["technical_requirements"]], [self.formatted])

    def test_no_promotion_from_unconfirmed_text_or_dimensions(self):
        for xml in (
            "<K/>",
            "<K><Note>other</Note></K>",
            "<K><Note>",
            "<K><Dimension>" + self.body + "</Dimension></K>",
        ):
            self.assertFalse(self.recover(string(self.formatted), xml)["notes_3d"])
        for text in ["125", "A", "1.25\n2.35", "NOTES:", "Title\n1.5 mm"]:
            self.assertFalse(self.recover(string(text), "<K><Note>" + text + "</Note></K>")["notes_3d"])

    def test_existing_literal_is_not_repeated(self):
        data = b"moGenericText_c" + string(self.formatted) * 2
        result = self.recover(data, "<K><Note>" + self.body + "</Note></K>")
        self.assertEqual(len(result["notes_3d"]), 1)


def item(text, x=0.1, y=0.1):
    return struct.pack("<II5d", 128, 18, x, y, 0, 0, 0) + string(text)


def drawing(items, xml, names=("A",)):
    xml = "<K>" + "".join("<Note>" + x + "</Note>" for x in xml) + "</K>"
    header = struct.pack("<II", 1, 10) + struct.pack("<d", 0.002)
    return analyze(
        [
            ("Contents/DisplayLists", b"".join(header + x for x in items)),
            ("SheetPreviews/SheetNames", struct.pack("<H", len(names)) + b"".join(map(string, names))),
            ("swXmlContents/KeyWords", xml.encode()),
        ],
        "x.slddrw",
    )


class FinishTests(unittest.TestCase):
    label = "MACHINED SURFACE FINISHES"

    def test_link_by_geometry_and_xml_preserve_raw(self):
        doc = drawing([item(self.label), item("63", 0.14, 0.1016)], [self.label, "63"])
        (pair,) = doc["technical_requirements"]
        self.assertEqual(pair["text"], self.label + "\n63")
        self.assertEqual(pair["sheet_name"], "A")
        self.assertEqual(pair["offsets"], [16, 32 + len(item(self.label))])
        self.assertEqual([t["text"] for t in doc["drawing"]["raw_texts"]], [self.label, "63"])

    def test_singular_label_and_invalid_spelling(self):
        for title, count in [("MACHINED SURFACE FINISH", 1), ("MACHINED SURFACE FINISHE", 0)]:
            with self.subTest(title=title):
                doc = drawing([item(title), item("63", 0.14, 0.1016)], [title, "63"])
                pairs = [r for r in doc["technical_requirements"] if r["source"] == "Drawing finish pair"]
                self.assertEqual(len(pairs), count)

    def test_reject_other_column_unknown_sheet_and_ambiguous_number(self):
        label, num = item(self.label), item("63", 0.14, 0.1016)
        for items, names, xml in [
            ([label, num], ("A", "B"), [self.label, "63"]),
            ([label, num], ("A",), [self.label]),
            ([label, item("63", 0.35)], ("A",), [self.label, "63"]),
            ([label, item("63", 0.14, 0.16)], ("A",), [self.label, "63"]),
            ([label, num, item("125", 0.141, 0.1016)], ("A",), [self.label, "63", "125"]),
            ([label, item("DATE", 0.12), num], ("A",), [self.label, "63"]),
        ]:
            self.assertFalse(drawing(items, xml, names)["technical_requirements"])

    def test_no_cross_sheet_or_view_join(self):
        from sw_spec_extractor.drawing import finish_pairs

        def r(t, x, s):
            return {
                "text": t,
                "sheet_name": s,
                "offset": x,
                "x_m": x / 1000,
                "y_m": 0.1,
                "z_m": 0,
                "font_height_mm": 2,
            }

        a, b = r(self.label, 100, "A"), r("63", 140, "B")
        self.assertFalse(finish_pairs([a, b], {self.label, "63"}))
        self.assertFalse(
            finish_pairs([a, dict(b, sheet_name="A", view_trailer_offset=40)], {self.label, "63"})
        )


def frame(typ, value, datums, literal=False):
    tol = b"\xff\xff\x01\x00\x0f\x00moGtolItemTol_c" if literal else b"\x36\x80"
    datum = b"\xff\xff\x01\x00\x11\x00moGtolItemDatum_c" if literal else b"\x39\x80"
    return (
        string("<GTOL-" + typ + ">")
        + tol
        + b"\x00"
        + string(value)
        + string("")
        + bytes(18)
        + b"\x36\x80\x00"
        + string("") * 2
        + bytes(18)
        + b"".join(
            (datum if i == 0 else b"\x39\x80") + b"\x01\x00" + string(x) + bytes(6)
            for i, x in enumerate(datums)
        )
    )


class PrefixTests(unittest.TestCase):
    def test_inline_reference_and_truncated_frames_never_create_typed_rows(self):
        for literal in (False, True):
            buf = frame("LPROF", "0.25", "ABC", literal)
            data = buf + string("Line Profile6") + string("Warning: invalid target") + DIMXPERT_ROOT_SIG
            for raw in (True, False):
                doc = analyze([("SWIFT/Config0-Schema1", data)], raw=raw)
                self.assertEqual(doc["dimxpert_pmi"], [])
                (entry,) = doc["swift_prefix"]
                (f,) = entry["frames"]
                self.assertEqual((f["symbol"], f["values"][0]["text"]), ("LPROF", "0.25"))
                self.assertEqual([d["text"] for d in f["datums"]], list("ABC"))
                self.assertEqual((f["offset"], f["end"]), (0, len(buf)))
                self.assertEqual(
                    [s["text"] for s in entry["diagnostics"]], ["Line Profile6", "Warning: invalid target"]
                )
                self.assertNotIn("features", f)

    def test_no_speculation_or_cross_root_recovery(self):
        data = (
            string("<GTOL-FLAT>")
            + b"bad"
            + string("0.2")
            + DIMXPERT_ROOT_SIG
            + frame("FLAT", "0.2", [""] * 3)
        )
        out = analyze([("SWIFT/A", data), ("SWIFT/B", frame("FLAT", "0.2", [""] * 3))], raw=True)
        (stream,) = out["swift_prefix"]
        (record,) = stream["frames"]
        self.assertIn("error", record)
        self.assertNotIn("values", record)


class DimensionEvidenceTests(unittest.TestCase):
    def test_preserve_nominals_without_guessing_a_feature_link(self):
        xml = (
            b'<K><Feature Name="Annotations"><Dimension Name="TXD8">1.92</Dimension></Feature>'
            b'<Sketch Name="S"><Dimension Name="D4">1.93</Dimension></Sketch></K>'
        )
        doc = analyze([("swXmlContents/KeyWords", xml), ("Contents/DisplayLists", item(" 1.92±0.08 "))])
        evidence = doc["dimension_evidence"]
        self.assertEqual(
            [(d["owner"], d["name"], d["text"]) for d in evidence["xml"]],
            [("Annotations", "TXD8", "1.92"), ("S", "D4", "1.93")],
        )
        self.assertEqual(evidence["display"][0]["text"], " 1.92±0.08 ")
        self.assertNotIn("features", evidence["display"][0])


class MalformedFrameTests(unittest.TestCase):
    def test_unsupported_counts_and_short_trailers_are_explicit(self):
        valid = frame("LPROF", ".25", "ABC")
        for buf in (
            valid[:-1],
            valid.replace(b"\x39\x80\x01\x00", b"\x39\x80\xff\xff", 1),
            valid.replace(bytes(18), b"\x03" + bytes(17), 1),
        ):
            broken = buf + DIMXPERT_ROOT_SIG
            result = analyze([("SWIFT/X", broken)], raw=True)["swift_prefix"][0]["frames"][0]
            self.assertIn("error", result)
            self.assertNotIn("values", result)


class IndependentChecks(unittest.TestCase):
    def test_no_cross_page_credit_or_dropped_duplicates(self):
        from cad.recovery import LABELS, check_pdf_population

        label = LABELS["LC9"]
        raw = {
            "display_records": [
                {"sheet_name": "Sheet1", "text": text}
                for text, n in label["pages"][0].items()
                for _ in range(n)
            ]
        }
        reference = {"sha256": label["pdf_sha256"], "pages": 1}
        errors = []
        check_pdf_population("LC9", raw, reference, errors)
        self.assertFalse(errors)
        raw["display_records"][0]["sheet_name"] = "Sheet2"
        check_pdf_population("LC9", raw, reference, errors)
        self.assertTrue(errors)

    def test_new_dimension_review_blocks_strict_even_alone(self):
        from cad.run import exit_code

        self.assertEqual(
            exit_code({"regression": {"failed": 0}, "review": {}, "native_review": ["ftc_11"]}, True), 1
        )

    def test_invalid_png_is_not_sheet_evidence(self):
        from cad.recovery import check_sheet_evidence

        doc = Container(
            "d",
            "block",
            [
                Blob("SheetPreviews/SheetNames", b"\x01\x00" + string("A"), "block"),
                Blob("Images/Sheet_0", b"not png", "block"),
            ],
        )
        errors = []
        check_sheet_evidence(
            doc, {"sheet_names": ["A"], "display_records": [], "display_symbols": []}, errors
        )
        self.assertTrue(errors)
