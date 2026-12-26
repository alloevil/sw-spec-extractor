"""Unbound drawing evidence must never select a material or resolve a link."""

import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET

from test_source_evidence import operation, string

from sw_spec_extractor import Blob, Container, analyze_bytes


def sources(line="", *, vb=b"", xml=True, links=(), definition=b""):
    props = ET.Element("DisplayItems")
    for link in links:
        ET.SubElement(props, "Text_Element", Text=link)
    notes = ET.Element("KeyWords")
    if xml:
        ET.SubElement(notes, "Note").text = "技术要求：\n" + line
    doc = Container(
        "sample.slddrw",
        "block",
        [
            Blob("Contents/VBLists", vb, "block"),
            Blob("Contents/Definition", definition, "block"),
            Blob("Contents/DisplayLists", operation(line), "block"),
            Blob("SheetPreviews/SheetNames", b"\1\0" + string("A"), "block"),
            Blob("swXmlContents/CustomProperties", ET.tostring(props), "block"),
            Blob("swXmlContents/KeyWords", ET.tostring(notes), "block"),
        ],
    )
    with patch("sw_spec_extractor.analyzer.parse_container_bytes", return_value=doc):
        result = analyze_bytes(b"", doc.filename)
    return result["drawing"].get("sources", {})


GRADE = "solidworks materials|6061 合金|21"
TEMPER = "solidworks materials|5052-H32|148"
CLAUSE = "1.材料: 铝合金5052-32H;"
MODEL = r"<model_name>C:\private\Hub V3.1.SLDPRT</model_name>"
LINK = MODEL + "<stream_name>Config-4-Properties</stream_name><cache_string></cache_string>"


class DrawingSourceTests(unittest.TestCase):
    def test_keep_repeated_cstrings_in_order_exclude_malformed_and_unframed_text(self):
        a, b = string(GRADE), string(TEMPER)
        noise = (
            a[4:]
            + string(GRADE + "|1")
            + string("solidworks materials|C:\\private|1")
            + string(GRADE[:-2] + "id")
            + string(GRADE).replace(b"6\0", b"\0\xdc", 1)
        )
        result = sources(vb=a + a + b + noise + a[:-1])
        self.assertEqual(
            result.get("material_records"),
            [
                {"stream": "Contents/VBLists", "text": t, "offset": off}
                for off, t in [(0, GRADE), (len(a), GRADE), (2 * len(a), TEMPER)]
            ],
        )
        self.assertEqual(result["issues"], [])

    def test_cache_mismatch_reports_both_sources_without_reordering_temper(self):
        for text, code in ((GRADE, "cache_grade"), (TEMPER, "cache_temper")):
            with self.subTest(code=code):
                vb = string(text)
                self.assertEqual(
                    sources(CLAUSE, vb=vb * 2).get("issues"),
                    [
                        {
                            "code": code,
                            "sheet_name": "A",
                            "stream": "Contents/DisplayLists",
                            "offset": 0,
                            "text": CLAUSE,
                            "material_offsets": [0, len(vb)],
                            "material": text.split("|")[1],
                        }
                    ],
                )

    def test_no_inference_from_ambiguous_materials_missing_temper_or_missing_xml(self):
        for line, vb, xml in (
            (CLAUSE, string(GRADE) + string("solidworks materials|ABS|33"), True),
            (CLAUSE.replace("5052-32H", "6061-T6"), string(GRADE), True),
            (CLAUSE.replace("-32H", ""), string(TEMPER), True),
            (CLAUSE, string(GRADE), False),
            (CLAUSE, string(GRADE)[:-1], True),
        ):
            self.assertEqual(sources(line, vb=vb, xml=xml).get("issues"), [])

    def test_empty_heat_treatment_requires_matching_definition_xml_and_display(self):
        token = string('$PRPSHEET:"热处理"')
        link = "6.热处理:$-热处理-$" + LINK + "；"
        line = "6.热处理:；"
        self.assertEqual(
            sources(line, links=[link], definition=b"x" + token).get("issues"),
            [
                {
                    "code": "empty_link",
                    "sheet_name": "A",
                    "stream": "Contents/DisplayLists",
                    "offset": 0,
                    "text": line,
                    "property": "热处理",
                    "xml_node": 1,
                    "definition_offset": 1,
                }
            ],
        )
        for l, d, x in (
            (link, token[:-1], True),
            (link, token, False),
            (link.replace("</cache", "退火</cache"), token, True),
            (link.replace("$-热处理-$", "$-材料-$"), token, True),
            (link.replace("6.", "5."), token, True),
        ):
            self.assertEqual(sources(line, links=[l], definition=d, xml=x).get("issues"), [])

    def test_step_version_check_requires_unique_matching_model_and_omits_paths(self):
        ref = "Hub V3.0.stp"
        line = f'"D:\\private\\{ref}"'
        self.assertEqual(
            sources(line, links=[LINK, LINK]).get("issues"),
            [
                {
                    "code": "reference_version",
                    "sheet_name": "A",
                    "stream": "Contents/DisplayLists",
                    "offset": 0,
                    "text": ref,
                    "reference": ref,
                    "model": "Hub V3.1.SLDPRT",
                    "xml_node": 1,
                }
            ],
        )
        for links in (
            [LINK.replace("Hub", "Rim")],
            [LINK.replace("3.1", "3.0")],
            [LINK, LINK.replace("3.1", "3.2")],
            [LINK.replace("</model_name>", "")],
        ):
            self.assertEqual(sources(line, links=links).get("issues"), [])

    def test_distinct_model_paths_and_incomplete_links_do_not_choose_a_model(self):
        for links in ([LINK, LINK.replace("private", "archive")], [MODEL], [LINK[:-1]]):
            with self.subTest(links=links):
                self.assertEqual(sources('"Hub V3.0.stp"', links=links)["issues"], [])

    def test_pinned_oracle_reports_damaged_material_evidence(self):
        from cad.source_checks import expected_sources

        for payload in (string(GRADE)[:-1], string(GRADE), b""):
            doc = Container("sample.slddrw", "block", [Blob("Contents/VBLists", payload, "block")])
            result = {"errors": []}
            expected_sources("HT12", b"", {}, result, container=doc)
            self.assertTrue(result["errors"])
