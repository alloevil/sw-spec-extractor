"""Unbound drawing caches and source discrepancies. Never select an effective value."""

from __future__ import annotations

import re
from pathlib import PureWindowsPath

from .container import Container
from .drawing import _ALLOY_CLAUSE, _ALLOY_ENTRY, _HEADING
from .notes import read_mfc_cstring

_MATERIAL = re.compile(r"solidworks materials\|[^|/\\:\x00-\x1f\ufffd]+\|[0-9]+", re.IGNORECASE)
_MODEL = re.compile(
    r"<model_name>([^<>]+)</model_name><stream_name>[^<>]+</stream_name>"
    r"<cache_string>[^<>]*</cache_string>"
)
_VERSION = re.compile(r"(.+?)[ _-]v([0-9]+(?:\.[0-9]+)*)\.(sldprt|sldasm|stp|step)", re.IGNORECASE)
_HEAT_LINK = re.compile(
    r"(\d+[.、]\s*热处理\s*[:：]\s*)\$-热处理-\$<model_name>[^<>]+</model_name>"
    r"<stream_name>[^<>]+</stream_name><cache_string>\s*</cache_string>(\s*[;；]?)"
)


def _materials(container):
    blob = container.get("Contents/VBLists")
    if blob:
        for marker in re.finditer(b"\xff\xfe\xff", blob.data):
            text, _ = read_mfc_cstring(blob.data, marker.start())
            if text and _MATERIAL.fullmatch(text) and text.split("|")[1].strip():
                yield {"stream": blob.name, "offset": marker.start(), "text": text}


def _source_notes(xml):
    lines, models, blank = set(), {}, {}
    for source in xml:
        for i, node in enumerate(source.get("nodes", [])):
            if source["stream"] == "swXmlContents/KeyWords" and node["tag"] == "Note":
                note = (node["text"] or "").strip().splitlines()
                if note and _HEADING.fullmatch(note[0]):
                    lines.update(line.strip() for line in note[1:])
            elif source["stream"] == "swXmlContents/CustomProperties" and node["tag"] == "Text_Element":
                text = node["attributes"].get("Text", "")
                for model in _MODEL.findall(text):
                    # Distinguish homonyms, but strip directories before reporting.
                    models.setdefault(PureWindowsPath(model), i)
                if link := _HEAT_LINK.fullmatch(text):
                    blank.setdefault((link[1] + link[2]).strip(), []).append(i)
    return lines, models, blank


def _compare_material(line, records):
    spec = _ALLOY_CLAUSE.match(line)
    if not spec or "/" in line or "\\" in line:
        return
    names = {r["text"].split("|")[1] for r in records}
    if len(names) != 1:
        return
    name = names.pop()
    cached = _ALLOY_ENTRY.fullmatch(name)
    if not cached or not (cached["temper"] or "合金" in name):
        return
    if spec["grade"] != cached["grade"]:
        code = "cache_grade"
    elif spec["temper"] and cached["temper"] and spec["temper"] != cached["temper"]:
        code = "cache_temper"
    else:
        return
    return {"code": code, "material": name, "material_offsets": [r["offset"] for r in records]}


def _compare_reference(line, models):
    quoted = re.fullmatch(r'["“]([^"“”]+)["”]', line)
    if not quoted or len(models) != 1:
        return
    reference = PureWindowsPath(quoted[1]).name
    path, index = next(iter(models.items()))
    model = path.name
    part, step = _VERSION.fullmatch(model), _VERSION.fullmatch(reference)
    if (
        part
        and step
        and part[3].lower() in ("sldprt", "sldasm")
        and step[3].lower() in ("stp", "step")
        and part[1].casefold() == step[1].casefold()
        and part[2] != step[2]
    ):
        return {
            "code": "reference_version",
            "model": model,
            "reference": reference,
            "xml_node": index,
            "text": line if quoted[1] == reference else reference,
        }


def _empty_heat_link(container, nodes):
    definition = container.get("Contents/Definition")
    if not definition or len(nodes) != 1:
        return
    # Require a complete CString, not a matching substring in a longer expression.
    token = '$PRPSHEET:"热处理"'
    payload = b"\xff\xfe\xff" + bytes([len(token)]) + token.encode("utf-16le")
    offset = definition.data.find(payload)
    if offset >= 0:
        return {"code": "empty_link", "property": "热处理", "xml_node": nodes[0], "definition_offset": offset}


def drawing_sources(container: Container, xml: list[dict], records: list[dict]) -> dict:
    """Compare only XML-backed note lines. Cached materials have no known sheet or part."""
    materials = list(_materials(container))
    lines, models, blank = _source_notes(xml)
    issues = []
    for row in records:
        line = (row.get("text") or "").strip()
        if not row.get("sheet_name") or line not in lines or "error" in row:
            continue
        if line in blank:
            detail = _empty_heat_link(container, blank[line])
        elif line.startswith(('"', "“")):
            detail = _compare_reference(line, models)
        else:
            detail = _compare_material(line, materials)
        if detail:
            issues.append(
                {
                    "stream": "Contents/DisplayLists",
                    "offset": row["offset"],
                    "sheet_name": row["sheet_name"],
                    "text": line,
                    **detail,
                }
            )
    return {"material_records": materials, "issues": issues}
