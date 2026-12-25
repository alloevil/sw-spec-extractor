"""Drawing note detection and sheet attribution without external CAD fixtures."""

import struct
import unittest
from unittest.mock import patch

from sw_spec_extractor import Blob, Container, analyze_bytes
from sw_spec_extractor.drawing import extract_drawing_info, is_spec_text, merge_text_paragraphs


def row(text, x=10, y=50, **extra):
    return dict(text=text, x_mm=x, y_mm=y, font_height_mm=3.5, **extra)


def candidates(rows):
    return [b["text"] for b in merge_text_paragraphs(rows) if b["is_spec_candidate"]]


class DrawingNoteTests(unittest.TestCase):
    def test_dimensions_are_not_lists(self):
        for a, b in [("10.00", "12.50"), ("1.25 mm", "2.50 mm"),
                     ("3.20 完全贯穿", "6.80 X 90°"), ("12.5MM, 0.5A", "COLLAR, 5/16 ID")]:
            with self.subTest(a=a):
                self.assertEqual(candidates([row(a), row(b, y=45)]), [])
        self.assertFalse(is_spec_text("未注线性尺寸公差\n>30-120\n0.3"))

    def test_technical_notes_without_heading(self):
        for text in ["阳极氧化，膜厚 10 μm", "表面处理：发黑", "所有锐边倒钝",
                     "需加工螺纹孔", "R0.10 Uniform fillets", "BREAK ALL SHARP EDGES",
                     "1. 装配前清洗\n2. 包装防潮", "（1）试装\n（2）检验"]:
            with self.subTest(text=text):
                self.assertTrue(is_spec_text(text))
        for text in ["COMMENTS:", "NOTES: UNLESS OTHERWISE SPECIFIED", "UNIFORM", "支架（二次加工）"]:
            with self.subTest(text=text):
                self.assertFalse(is_spec_text(text))

    def test_prose_does_not_absorb_dimensions_or_title_fields(self):
        rows = [row("2 x M3 - 6H 完全贯穿", y=55), row("此处要加工螺纹孔"),
                row("2.50 完全贯穿", y=45), row("设计", y=40)]
        self.assertEqual(candidates(rows), ["此处要加工螺纹孔"])
        self.assertEqual(candidates([row("NOTES:"), row("10.00 mm", y=45)]), [])
        self.assertEqual(candidates([row("将锐边清除"), row("毛刺并折断", y=46)]),
                         ["将锐边清除\n毛刺并折断"])

    def test_detached_marker_and_indent_preserve_raw_records(self):
        rows = [row("NOTES:", y=57), row("1."), row("Clean parts", x=20),
                row("before assembly", x=20, y=45), row("DATE", x=20, y=40)]
        original = [r.copy() for r in rows]
        self.assertEqual(candidates(rows), ["NOTES:\n1. Clean parts\nbefore assembly"])
        self.assertEqual(rows, original)

    def test_sheet_grouping_precedes_sorting_and_marker_attachment(self):
        rows = [row("1.", sheet_name="A"), row("技术要求", x=35, sheet_name="A", y=55),
                row("喷砂", x=15, sheet_name="B"), row("退火", x=35, sheet_name="A")]
        self.assertEqual(candidates(rows), ["技术要求\n退火", "喷砂"])


def cstring(s):
    data = s.encode("utf-16le")
    return b"\xff\xfe\xff" + bytes([len(data) // 2]) + data


def text_record(text, y):
    return struct.pack("<II5d", 128, 18, .01, y, 0, 0, 0) + cstring(text)


def trailer(name):
    return struct.pack("<dd", .297, .210) + cstring(name) + struct.pack("<II", 1, 1)


def drawing(data):
    names = struct.pack("<H", 2) + cstring("第一页") + cstring("Sheet2")
    return Container("test.slddrw", "block", [
        Blob("SheetPreviews/SheetNames", names, "block"),
        Blob("Contents/DisplayLists", data, "block"),
    ])


class SheetTests(unittest.TestCase):
    def test_sheet_trailers_and_unassigned_views(self):
        doc = drawing(text_record("Sheet2", .150) + text_record("阳极氧化", .080)
                      + trailer("第一页-Active") + text_record("镀锌", .075)
                      + trailer("Sheet2") + text_record("10.25", .070))
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            result = analyze_bytes(b"", doc.filename)
        raw = result["drawing"]["raw_texts"]
        self.assertEqual([t["sheet_name"] for t in raw], ["第一页", "第一页", "Sheet2", None])
        specs = result["technical_requirements"]
        self.assertEqual([(s["sheet_name"], s["text"]) for s in specs],
                         [("第一页", "阳极氧化"), ("Sheet2", "镀锌")])

    def test_missing_trailer_prevents_speculative_join(self):
        data = text_record("喷砂", .080) + text_record("去毛刺", .075) + trailer("Sheet2")
        result = extract_drawing_info(drawing(data))
        self.assertEqual([b["text"] for b in result["spec_candidates"]], ["喷砂", "去毛刺"])
        self.assertTrue(all(t["sheet_name"] is None for t in result["raw_texts"]))

    def test_drawing_property_placeholders_and_titles_stay_in_properties(self):
        props = [("Description", "--"), ("ProductDescription", "Motor"),
                 ("说明", " "), ("Description2", "阳极氧化"), ("工艺要求", "清洗干燥")]
        xml = '<propertySection name="UserDefinedProperties">' + "".join(
            f'<property pid="{i}" name="{name}"><text>{value}</text></property>'
            for i, (name, value) in enumerate(props, 2)
        ) + "</propertySection>"
        doc = Container("test.slddrw", "block", [Blob("docProps/custom.xml", xml.encode(), "block")])
        with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
            result = analyze_bytes(b"", doc.filename)
        self.assertEqual(len(result["custom_properties"]), len(props))
        self.assertEqual([s["text"] for s in result["technical_requirements"]], ["阳极氧化", "清洗干燥"])
