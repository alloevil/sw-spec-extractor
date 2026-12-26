"""Check the physical preview inventory separately from the sheet directory."""

import hashlib
import struct
import unittest
import zlib

from cad.preview_audit import audit_previews

from sw_spec_extractor import Blob, Container


def png(pixel):
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))

    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes([0, pixel])))
        + chunk(b"IEND", b"")
    )


class PreviewTests(unittest.TestCase):
    def check(self, indices, key="LC9", names=("Sheet1",), mutate=None):
        directory = struct.pack("<H", len(names)) + b"".join(
            b"\xff\xfe\xff" + bytes([len(name)]) + name.encode("utf-16le") for name in names
        )
        blobs = [Blob("SheetPreviews/SheetNames", directory, "block")]
        blobs.extend(Blob(f"Images/Sheet_{index}", png(i), "block") for i, index in enumerate(indices))
        raw = {
            "sheet_names": list(names),
            "display_symbols": [],
            "display_records": [],
            "streams": [],
            "images": [],
        }
        for b in blobs[1:]:
            raw["streams"].append({"name": b.name, "sha256": hashlib.sha256(b.data).hexdigest()})
            raw["images"].append({"stream": b.name, "size_bytes": len(b.data)})
        if mutate:
            mutate(blobs, raw)
        result = {"errors": [], "counts": {}, "review": ["source.sheet_preview_count"]}
        sizes = audit_previews(key, Container("sample", "block", blobs), raw, result)
        return result, sizes

    def test_lc9_extra_stream_is_validated_but_not_a_second_sheet(self):
        result, sizes = self.check([1, 0])
        self.assertEqual(result["errors"], [])
        self.assertEqual(sizes, [(1, 1)])
        self.assertEqual(result["counts"]["verified_preview_payloads"], 2)
        self.assertEqual(result["counts"]["unassigned_previews"], 1)
        self.assertEqual(result["preview_audit"]["unassigned"], ["Images/Sheet_1"])
        self.assertEqual(result["review"], ["source.sheet_preview_count"])

    def test_other_drawings_require_distinct_contiguous_indices(self):
        names = ("A", "B")
        self.assertFalse(self.check([0, 1], "CN6", names)[0]["errors"])
        for indices in ([0], [1], [0, 0], [0, 2], [0, "01"], [0, 1, 2]):
            with self.subTest(indices=indices):
                self.assertTrue(self.check(indices, "CN6", names)[0]["errors"])

    def test_lc9_extra_stream_must_not_disappear_or_mask_a_missing_sheet(self):
        for indices in ([0], [1], [0, 2], [0, 0, 1]):
            with self.subTest(indices=indices):
                self.assertTrue(self.check(indices)[0]["errors"])

    def test_bad_extra_payload_and_dropped_image_are_rejected(self):
        for change in (
            lambda b, r: setattr(b[2], "data", b[2].data[:-1]),
            lambda b, r: setattr(b[2], "data", png(2)),
            lambda b, r: r.pop("images"),
            lambda b, r: r.pop("streams"),
            lambda b, r: r["images"].pop(),
            lambda b, r: r["streams"].pop(),
            lambda b, r: b.append(b[0]),
            lambda b, r: setattr(b[0], "data", b[0].data[:-2]),
        ):
            with self.subTest(change=change):
                self.assertTrue(self.check([0, 1], mutate=change)[0]["errors"])
