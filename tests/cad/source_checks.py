"""Check native cache strings and six reviewed discrepancies against the pinned bytes."""

import re
import struct
from xml.etree import ElementTree as ET

from cad.checks import _read_string
from sw_spec_extractor import parse_container_bytes

A = "solidworks materials|6061 合金|21"
B = "solidworks materials|5052-H32|148"
ABS = "solidworks materials|ABS|33"
# Expected occurrence order, including a drawing with two different materials.
MATERIALS = {
    "HT0": [A] * 2,
    "HT4": [A] * 3,
    "HT9": [B] * 2,
    "HT12": [A, ABS, ABS, A],
    "HT14": [A] * 2,
    "HT18": [A] * 8,
    "HT20": [B] * 4,
    "HT22": [B] * 6,
    "HT29": [A] * 11,
    "HT33": [A] * 2,
}
CLAUSES = {
    "HT0": (9164, "1.材料及成型工艺: 铝合金5052-H32+钣金;", "cache_grade"),
    "HT18": (9366, "1.材料及成型工艺: 铝合金5052-H32+二次加工;", "cache_grade"),
    "HT20": (9138, "1.材料: 铝合金5052-32H;", "cache_temper"),
    "HT22": (9128, "1.材料: 铝合金5052-32H;", "cache_temper"),
    "HT33": (10144, "6.热处理:；", "empty_link"),
    "HT4": (11622, '"6056Stator-Link_Connect_A V3.0.stp"', "reference_version"),
}


def expected_sources(key, data, raw, result, *, container=None):
    errors = result["errors"]
    doc = container or parse_container_bytes(data)
    blob = doc.get("Contents/VBLists")
    records = []
    if blob:
        # Locate the literal library name. Every pinned record has a four-byte header.
        for m in re.finditer("solidworks materials".encode("utf-16le"), blob.data):
            pos = m.start() - 4
            try:
                _, text = _read_string(blob.data, pos)
            except (ValueError, IndexError, struct.error):
                errors.append(f"invalid material CString at {pos}")
                continue
            records.append({"stream": blob.name, "offset": pos, "text": text})
    if [r["text"] for r in records] != MATERIALS.get(key, []):
        errors.append("VBLists material order, count or content changed")
    expected = {"material_records": records, "issues": []}
    if key not in CLAUSES:
        return expected

    offset, text, code = CLAUSES[key]
    rows = [r for r in raw["display_records"] if r["offset"] == offset]
    if len(rows) != 1 or rows[0]["sheet_name"] != "图纸1" or rows[0]["text"] != text:
        errors.append("reviewed display source changed")
    notes = ET.fromstring(doc.get("swXmlContents/KeyWords").data.removeprefix(b"\x86"))
    if not any(text in (n.text or "").splitlines() for n in notes.iter("Note")):
        errors.append("reviewed XML note changed")
    issue = {
        "code": code,
        "stream": "Contents/DisplayLists",
        "offset": offset,
        "sheet_name": "图纸1",
        "text": text,
    }
    if key in ("HT4", "HT33"):
        nodes = list(ET.fromstring(doc.get("swXmlContents/CustomProperties").data).iter())
        if key == "HT4":
            model = "6056Stator-Link_Connect_A V3.1.SLDPRT"
            if model + "</model_name>" not in nodes[13].get("Text", ""):
                errors.append("STEP comparison model changed")
            issue.update(xml_node=13, model=model, reference=text.strip('"'))
        else:
            link = nodes[30].get("Text", "")
            tail = (
                "</model_name><stream_name>Config-4-Properties</stream_name><cache_string></cache_string>；"
            )
            if not (link.startswith("6.热处理:$-热处理-$<model_name>") and link.endswith(tail)):
                errors.append("heat treatment cache changed")
            _, token = _read_string(doc.get("Contents/Definition").data, 20611)
            if token != '$PRPSHEET:"热处理"':
                errors.append("heat treatment definition changed")
            issue.update(xml_node=30, definition_offset=20611, property="热处理")
    else:
        issue.update(
            material=MATERIALS[key][0].split("|")[1], material_offsets=[r["offset"] for r in records]
        )
    expected["issues"].append(issue)
    return expected
