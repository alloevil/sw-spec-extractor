"""Unit and integration tests for sw-spec-extractor (MIT)."""

from __future__ import annotations

import json
import os
import struct
import threading
import unittest
import urllib.request
from pathlib import Path

from sw_spec_extractor.analyzer import analyze_bytes, analyze_file
from sw_spec_extractor.container import ContainerError, parse_container_bytes
from sw_spec_extractor.drawing import merge_text_paragraphs
from sw_spec_extractor.notes import read_mfc_cstring
from sw_spec_extractor.webui import create_server

DEFAULT_SAMPLES = Path(
    os.environ.get(
        "SW_SAMPLES_DIR",
        str(Path(__file__).resolve().parents[1] / "samples"),
    )
)


class UnitTests(unittest.TestCase):
    def test_read_mfc_cstring_short_and_long(self) -> None:
        short_text = "技术要求"
        short_buf = b"\xff\xfe\xff" + bytes([len(short_text)]) + short_text.encode("utf-16-le")
        decoded, end = read_mfc_cstring(short_buf, 0)
        self.assertEqual(decoded, short_text)
        self.assertEqual(end, len(short_buf))

        long_text = "A" * 300
        long_buf = (
            b"\xff\xfe\xff\xff" + struct.pack("<H", len(long_text)) + long_text.encode("utf-16-le")
        )
        decoded_long, end_long = read_mfc_cstring(long_buf, 0)
        self.assertEqual(decoded_long, long_text)
        self.assertEqual(end_long, len(long_buf))

    def test_merge_text_paragraphs_groups_spec_lines(self) -> None:
        items = [
            {"x_mm": 20.0, "y_mm": 80.0, "font_height_mm": 3.5, "text": "技术要求："},
            {"x_mm": 20.2, "y_mm": 74.0, "font_height_mm": 3.5, "text": "1. 未注倒角 C0.5。"},
            {"x_mm": 20.1, "y_mm": 68.0, "font_height_mm": 3.5, "text": "2. 表面去毛刺。"},
            {"x_mm": 180.0, "y_mm": 20.0, "font_height_mm": 3.5, "text": "材料：6061"},
        ]
        blocks = merge_text_paragraphs(items)
        self.assertEqual(len(blocks), 2)
        spec_block = blocks[0]
        self.assertTrue(spec_block["is_spec_candidate"])
        self.assertIn("1. 未注倒角 C0.5。", spec_block["text"])
        self.assertIn("2. 表面去毛刺。", spec_block["text"])

    def test_invalid_container_raises(self) -> None:
        with self.assertRaises(ContainerError):
            parse_container_bytes(b"not a solidworks file", "bad.sldprt")


@unittest.skipUnless(DEFAULT_SAMPLES.is_dir(), "Real SolidWorks sample directory not present")
class SampleIntegrationTests(unittest.TestCase):
    def test_2d_drawing_lego_brick(self) -> None:
        res = analyze_file(DEFAULT_SAMPLES / "lego_brick.slddrw", include_images_base64=True)
        self.assertEqual(res["doc_type"], "drawing")
        self.assertEqual(res["container_kind"], "block")
        self.assertGreaterEqual(res["drawing"]["text_count"], 80)
        all_text = "\n".join(t["text"] for t in res["drawing"]["raw_texts"])
        self.assertIn("2x4 LEGO brick", all_text)
        self.assertIn("R0.10 Uniform fillets", all_text)
        self.assertGreaterEqual(len(res["technical_requirements"]), 1)
        self.assertGreaterEqual(len(res["images"]), 2)
        self.assertTrue(res["images"][0]["data_url"].startswith("data:image/png;base64,"))

    def test_3d_part_nist_notes_and_dimxpert(self) -> None:
        res = analyze_file(DEFAULT_SAMPLES / "nist_ftc_08.sldprt")
        self.assertEqual(res["doc_type"], "part")
        self.assertEqual(res["container_kind"], "block")
        self.assertTrue(any("NOTES (UNLESS OTHERWISE SPECIFIED):" in n["text"] for n in res["notes_3d"]))
        self.assertTrue(any(p["name"] == "Part Number" and p["value"] == "NIST PMI FTC 08 ASME1" for p in res["custom_properties"]))
        self.assertEqual(res["configurations"][0]["material"]["name"], "ABS")
        self.assertEqual(res["dimxpert_pmi"][0]["annotation_count"], 54)

    def test_3d_part_chinese_2025_and_pre2015_ole2(self) -> None:
        arm = analyze_file(DEFAULT_SAMPLES / "arm_outer.sldprt")
        self.assertEqual(arm["container_kind"], "block")
        self.assertEqual(arm["configurations"][0]["name"], "默认")
        self.assertTrue(any("通孔孔直径" in x["cad_text"] for x in arm["pmi_semantic_db"]))

        tutor = analyze_file(DEFAULT_SAMPLES / "tutor3.sldprt")
        self.assertEqual(tutor["container_kind"], "cfb")
        self.assertTrue(any("Design Table for: tutor3" in e.get("excel_strings", []) for e in tutor["embeddings"]))

    def test_webui_http_upload_and_scan(self) -> None:
        server = create_server("127.0.0.1", 0)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/") as r:
                html = r.read().decode("utf-8")
                self.assertIn("SolidWorks", html)

            raw = (DEFAULT_SAMPLES / "lego_brick.slddrw").read_bytes()
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/analyze-upload",
                data=raw,
                headers={"X-Filename": "lego_brick.slddrw"},
                method="POST",
            )
            with urllib.request.urlopen(req) as r:
                payload = json.loads(r.read().decode("utf-8"))
                self.assertEqual(payload["doc_type"], "drawing")
                self.assertGreaterEqual(payload["drawing"]["text_count"], 80)

            scan_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/scan-path",
                data=json.dumps({"path": str(DEFAULT_SAMPLES / "bracket.sldprt")}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(scan_req) as r:
                scan_payload = json.loads(r.read().decode("utf-8"))
                self.assertEqual(len(scan_payload["results"]), 1)
                self.assertEqual(scan_payload["results"][0]["custom_properties"][0]["value"], "6.7 page 6-38")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
