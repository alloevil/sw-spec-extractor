"""Exercise native encodings independently from the snapshots."""

import base64
import struct
import unittest
import zlib
from unittest.mock import patch

from sw_spec_extractor import Blob, Container, extract_bytes
from sw_spec_extractor.container import BLOCK_MARKER
from sw_spec_extractor.drawing import iter_display_items
from sw_spec_extractor.evidence import audit_streams, embedded_objects, xml_inventory
from sw_spec_extractor.notes import iter_feature_strings


def string(text):
    data = text.encode("utf-16-le")
    return b"\xff\xfe\xff" + bytes([len(data) // 2]) + data


def operation(value, axes=0, family=None):
    head = struct.pack("<II3dI", 156, 19 if family else 18, .21, .34, .55, bool(axes))
    if axes:
        head += bytes([int(axes == 13)]) + struct.pack(f"<{axes}d", *range(axes)) + b"\0"
    return head + bytes(16 if family else 12) + (string(family) if family else b"") + string(value)


def display(data):
    return Container("test.slddrw", "block", [Blob("Contents/DisplayLists", data, "block")])


def sheet(name):
    return struct.pack("<dd", .297, .210) + string(name) + struct.pack("<II", 1, 1) + bytes(34)


def view(index, value):
    footer = struct.pack("<II", index, 2) + bytes(323) + struct.pack("<I", 1)
    return operation(value) + footer + string("状态 1") + struct.pack("<III", 1, 0, 0xffffffff)


class EvidenceTests(unittest.TestCase):
    def test_text_and_symbol_variants_preserve_order_and_offsets(self):
        for n in (0, 4, 13):
            with self.subTest(transform=n):
                symbol = operation("LPROF", n, "GTOL")
                text = operation("0.25", n)
                a, b = iter_display_items(display(symbol + text), [])
                self.assertEqual((a["family"], a["symbol"]), ("GTOL", "LPROF"))
                self.assertEqual((a["offset"], a["end"]), (0, len(symbol)))
                self.assertEqual((b["offset"], b["end"]), (len(symbol), len(symbol + text)))
                self.assertEqual(b["text"], "0.25")
                self.assertEqual(b.get("transform", []), list(range(n)))
                self.assertEqual(b["z_m"], .55)

    def test_incomplete_symbol_cannot_become_plain_text(self):
        row, = iter_display_items(display(operation("FLAT", 13, "GTOL")[:-1]), [])
        self.assertEqual(row["family"], "GTOL")
        self.assertIsNone(row["end"])
        self.assertIn("error", row)

    def test_view_directory_requires_full_count_and_valid_indices(self):
        def pages(count, indices):
            dl = sheet("First") + sheet("Last") + struct.pack("<I", count)
            dl += b"".join(view(i, "same text") for i in indices)
            return [r["sheet_name"] for r in iter_display_items(display(dl), ["First", "Last"])]

        self.assertEqual(pages(2, [1, 0]), ["Last", "First"])
        self.assertEqual(pages(3, [1, 0]), [None, None])
        self.assertEqual(pages(2, [0, 2]), [None, None])

    def test_reference_is_local_unique_and_validated(self):
        markup = string('4. <OBJECT ID="42">')
        prefix = b"\xff\xff\x01\x00\x11\x00moLinkToDispObj_c"
        obj = struct.pack("<I", 42) + b"\xff\xff\x01\x00\x0e\x00moDispObjRef_c" + bytes(8)
        obj += struct.pack("<II", 42, 13) + bytes(96) + struct.pack("<H", 2)
        obj += operation("SPROF", family="GTOL") + operation("1.5") + struct.pack("<HI", 1, 3) + bytes(24)
        frame = prefix + obj

        def objects(*sources):
            doc = Container("part", "block", [
                Blob(f"Config-{i}-ResolvedFeatures", data, "block") for i, data in enumerate(sources)
            ])
            return embedded_objects(doc, list(iter_feature_strings(doc)))

        stream, = objects(markup + frame)
        self.assertEqual(stream["references"][0]["frame_offset"], len(markup))
        self.assertEqual(stream["frames"][0]["items"][1]["text"], "1.5")
        for sources in [(markup + frame + frame,), (markup + frame[:-1],), (markup, frame)]:
            ref = objects(*sources)[0]["references"][0]
            self.assertIn("error", ref)
            self.assertIsNone(ref["frame_offset"])

    def test_xml_duplicates_and_errors_are_visible(self):
        doc = Container("test", "block", [
            Blob("swXmlContents/KeyWords", b"\x86<K><Note> A </Note><Note> A </Note></K>", "block"),
            Blob("swXmlContents/Tables", b"<Tables>", "block"),
        ])
        a, b = xml_inventory(doc)
        self.assertEqual([(n["parent"], n["text"]) for n in a["nodes"][1:]], [(0, " A "), (0, " A ")])
        self.assertIn("error", b)

    def test_stream_roundtrip_and_corruption(self):
        payload = b"uninterpreted data"
        header = BLOCK_MARKER + struct.pack("<5I", 0, zlib.crc32(payload), len(payload), len(payload), 1)
        data = bytes(12) + header + b"x" + payload + header + bytes(14) + b"x"
        data += bytes(4) + struct.pack("<HHII", 1, 1, 102, 1000) + bytes(18)
        blob = Blob("x", payload, "block", offset=12)
        doc = Container("test", "block", [blob])
        self.assertEqual(audit_streams(data, doc)["status"], "verified")
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            raw = extract_bytes(data, include_streams=True)
            self.assertEqual(base64.b64decode(raw["streams"][0]["base64"]), payload)
            self.assertNotIn("base64", extract_bytes(data)["streams"][0])
        blob.data = b"X" + payload[1:]
        self.assertEqual(audit_streams(data, doc)["status"], "review")
        self.assertEqual(audit_streams(data, Container("empty", "block"))["status"], "review")
