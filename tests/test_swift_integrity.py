"""Reject corrupt SWIFT evidence even when raw and normalized output agree."""

import unittest
from unittest.mock import patch

from cad.recovery import check_frames
from test_offline_recovery import frame, string

from sw_spec_extractor import Blob, Container
from sw_spec_extractor.notes import DIMXPERT_ROOT_SIG
from sw_spec_extractor.swift import swift_prefix


def document(prefix):
    return Container("p", "block", [Blob("SWIFT/X", prefix + DIMXPERT_ROOT_SIG, "block")])


class SwiftIntegrityTests(unittest.TestCase):
    def test_diagnostics_retain_separate_names_warnings_and_duplicates(self):
        texts = [
            "Flatness1",
            "Straightness1",
            "Warning: invalid straightness",
            "Position39",
            "Error: missing target",
            "Straightness1",
        ]
        prefix = string("Unrelated1") + b"".join(map(string, texts))
        (stream,) = swift_prefix(document(prefix))
        self.assertEqual([d["text"] for d in stream["diagnostics"]], texts)
        for entry in stream["diagnostics"]:
            self.assertEqual(prefix[entry["offset"] : entry["end"]], string(entry["text"]))

    def test_unknown_headers_padding_and_trailers_do_not_produce_clean_frames(self):
        valid = frame("LPROF", "0.25", "ABC")
        for invalid in (
            valid.replace(b"\x36\x80", b"\x00\x80", 1),
            valid.replace(b"\x36\x80", b"\x39\x80", 1),
            valid.replace(string("") + bytes(18), string("") + bytes(17) + b"\x03", 1),
            valid[:-4] + b"ABCD",
        ):
            with self.subTest(invalid=invalid):
                (bad, good) = swift_prefix(document(invalid + valid))[0]["frames"]
                self.assertIn("error", bad)
                self.assertNotIn("values", bad)
                self.assertEqual(good["offset"], len(invalid))
                self.assertNotIn("error", good)

    def test_extension_footers_are_checked(self):
        valid = frame("POSI", "0.4", "ABC")
        for flags, trailer in [
            (b"\x01" + bytes(11), b"\x01" + bytes(4)),
            (bytes(4) + b"\x01" + bytes(9), b"\x01" + bytes(2)),
        ]:
            extension = flags + b"\x47\x80" + string("0.5") + trailer
            good = valid.replace(string("") + bytes(18), string("") + extension, 1)
            bad = good.replace(extension, extension[:-1] + b"\x22", 1)
            first, second = swift_prefix(document(good + bad))[0]["frames"]
            self.assertNotIn("error", first)
            self.assertIn("error", second)

    def test_checker_catches_shared_parser_mutations(self):
        prefix = frame("FLAT", "0.2", [""] * 3) + string("Flatness1") + string("Warning: test")
        source = document(prefix)

        def check(mutate):
            records = swift_prefix(source)
            stream = records[0]
            mutate(stream, stream["frames"][0])
            raw = {
                "swift_prefix": records,
                "dimxpert_entities": [{"stream": "SWIFT/X", "offset": len(prefix)}],
            }
            errors = []
            with patch("cad.recovery.parse_container_bytes", return_value=source):
                check_frames(b"", raw, errors)
            return errors

        self.assertFalse(check(lambda s, f: None))
        for mutate in (
            lambda s, f: s["diagnostics"].clear(),
            lambda s, f: s["diagnostics"].reverse(),
            lambda s, f: s["diagnostics"].append(s["diagnostics"][0]),
            lambda s, f: f["values"][0].update(flag=1),
            lambda s, f: f.update(end=len(prefix)),
            lambda s, f: f.update(end=f["end"] - 1),
        ):
            with self.subTest(mutate=mutate):
                self.assertTrue(check(mutate))
