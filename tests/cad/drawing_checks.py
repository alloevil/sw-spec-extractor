"""Independent checks for visible text, source conflicts and view owners."""

import json
import re
import struct
import zlib
from collections import Counter
from pathlib import Path

DWG = json.loads(Path(__file__).with_name("dwg_text.json").read_text(encoding="utf-8"))

# Individually checked in companion PDFs, except LC35 (internal only).
BOM = "SEE BILL OF MATERIALS"
PLA = "POLYLACTIDE THERMOPLASTIC\n(PLA)"
ACRYLIC = "ACRYLIC SHEET, BLACK, 85% OPACITY\nOR GREATER, .1875 (3/16) THK"
MATERIALS = {
    "LC1": BOM,
    "LC2": BOM,
    "LC30": ACRYLIC,
    "LC35": ACRYLIC,
    **dict.fromkeys(("LC8", "LC9", "LC11", "LC14", "LC17", "LC20", "LC26"), PLA),
}
# Locations of the two independent text fields. A missing temper is not a mismatch.
ALLOYS = {
    "HT0": (9164, 38817, "grade"),
    "HT4": (9180, 39149, None),
    "HT9": (9140, 38781, None),
    "HT14": (9192, 39041, None),
    "HT18": (9366, 37960, None),
    "HT20": (9138, 38381, "temper"),
    "HT22": (9128, 39071, None),
    "HT29": (9190, 41929, None),
}


def dwg_lines(key):
    return DWG["common"] + DWG["sources"][key]["extra"]


def check_dwg(key, raw, errors):
    expected = Counter(("图纸1", text) for text in dwg_lines(key))
    actual = Counter(
        (r["sheet_name"], r["text"].strip()) for r in raw["display_records"] if r["text"].strip()
    )
    if expected.total() != 62 or expected != actual:
        errors.append(f"DWG text missing {expected - actual}, extra {actual - expected}")
    return (expected & actual).total()


# Manually read from the pinned 640x480 previews. CN3 is a negative control
# for visible text only. The absence of visible labels says nothing about hidden notes.
VISUAL = {
    "CN0": ("61.842", "64.06", "92.141", "106.565", "3x", "3x", "10", "10", "13", "13"),
    "CN1": ("HOLEPLATE-2", "SCALE: 1:1", "SHEET 1 OF 1"),
    "CN3": (),
    "CN5": ("clamp", "2", "1"),
    "CN8": ("40", "150", "170", "235", "135", "剖面", "A-A"),
}


def check_visual(key, raw, errors):
    target = VISUAL[key]
    actual = Counter(
        (r["sheet_name"], r["text"].strip())
        for r in raw["display_records"]
        if r["text"].strip() and (key in ("CN3", "CN5") or r["text"].strip() in target)
    )
    expected = Counter(("Sheet1", t) for t in target)
    if actual != expected:
        errors.append("preview text or page differs")
    if key in ("CN0", "CN8"):
        diameters = [
            s["sheet_name"] for s in raw["display_symbols"] if (s["family"], s["symbol"]) == ("MOD", "DIAM")
        ]
        if diameters != ["Sheet1"] * {"CN0": 4, "CN8": 3}[key]:
            errors.append("preview diameter symbol count differs")
    return (expected & actual).total()


def check_drawing_sources(key, raw, result):
    errors, counts = result["errors"], result["counts"]
    if key in MATERIALS:
        # On these pinned LC drawings the two labels occupy the same title block location.
        records = [r for r in raw["display_records"] if r["text"].strip() in
                   ("FIRST ANGLE PROJECTION", "THIRD ANGLE PROJECTION")]
        if ([r["text"] for r in records] != ["FIRST ANGLE PROJECTION", "THIRD ANGLE PROJECTION"]
                or any(r["sheet_name"] != "Sheet1" for r in records)
                or any(abs(records[0][axis] - records[1][axis]) > 0.0005 for axis in ("x_m", "y_m"))):
            errors.append("projection label sources differ")
        else:
            result["projection_review"] = [{
                "sheet_name": "Sheet1", "stream": "Contents/DisplayLists",
                "offsets": [r["offset"] for r in records], "labels": [r["text"] for r in records],
            }]
    if key in VISUAL:
        counts["preview_text_hits"] = check_visual(key, raw, errors)
        result["coverage"]["visual_probe"] = "negative control" if key == "CN3" else "selected labels"
    if key in DWG["sources"]:
        counts["dwg_text_hits"] = check_dwg(key, raw, errors)
        result["coverage"]["dwg_text_sha256"] = DWG["sources"][key]["sha256"]
    if key in ALLOYS:
        a, b, conflict = ALLOYS[key]
        if conflict:
            rows = {r["offset"]: r["text"] for r in raw["display_records"]}
            result["material_review"] = {
                "reason": conflict,
                "sources": [{"offset": i, "text": rows[i]} for i in (a, b)],
            }


def expected_materials(key, raw, errors):
    rows = raw["display_records"]
    conflict = None
    if key in MATERIALS:
        tokens = ["MATERIAL", *MATERIALS[key].splitlines()]
        matches = [r for r in rows if r["sheet_name"] == "Sheet1" and r["text"].strip() in tokens]
        if [r["text"].strip() for r in matches] != tokens:
            errors.append("material label or text changed")
            return []
    elif key in ALLOYS:
        a, b, conflict = ALLOYS[key]
        matches = [r for r in rows if r["offset"] in (a, b)]
        if [r["offset"] for r in matches] != [a, b] or any(r["sheet_name"] != "图纸1" for r in matches):
            errors.append("alloy source changed")
            return []
    else:
        return []
    return [
        dict(
            sheet_name=matches[0]["sheet_name"],
            stream="Contents/DisplayLists",
            offsets=[r["offset"] for r in matches],
            text="\n".join(r["text"].strip() for r in matches),
            conflict=conflict,
        )
    ]


def expected_drawing(key, raw, legacy, analysis, result):
    errors, counts = result["errors"], result["counts"]
    drawing = legacy["drawing"].copy()
    views = [r for r in raw["display_records"] if "sheet_index_offset" in r]
    if views:
        # The replay contract keeps each formerly unassigned annotation isolated.
        # Compare every slot, including repeated strings on different sheets.
        for name in ("raw_texts", "merged_blocks"):
            targets = iter(views)
            rows = []
            for row in drawing[name]:
                if row["sheet_name"] is None:
                    ref = next(targets)
                    if (row["text"], row["x_mm"], row["y_mm"]) != (
                        ref["text"].strip(),
                        round(ref["x_m"] * 1000, 2),
                        round(ref["y_m"] * 1000, 2),
                    ):
                        errors.append("view identity changed")
                    row = {
                        **row,
                        **{
                            k: ref[k]
                            for k in ("sheet_name", "offset", "sheet_index_offset", "view_trailer_offset")
                        },
                    }
                rows.append(row)
            if next(targets, None) is not None:
                errors.append("missing view in replay")
            drawing[name] = rows
        counts["analysis_view_owners"] = len(views)
    drawing["projection_review"] = result.get("projection_review", [])
    drawing["display_symbols"] = raw["display_symbols"]
    counts["analysis_symbols"] = len(raw["display_symbols"])
    drawing["material_evidence"] = expected_materials(key, raw, errors)
    if drawing["material_evidence"]:
        counts["material_pairs"] = 1
    if key.startswith("HT"):
        notes = [
            n["text"].strip()
            for s in raw["xml_streams"]
            if s["stream"] == "swXmlContents/KeyWords"
            for n in s["nodes"]
            if n["tag"] == "Note" and (n["text"] or "").startswith("技术要求")
        ]
        specs = [s["text"] for s in analysis["technical_requirements"] if s.get("sheet_name") == "图纸1"]
        if len(notes) != 1 or specs.count(notes[0]) != 1:
            errors.append("full engineering note differs from XML")
        else:
            counts["internal_note_clauses"] = len(re.findall(r"(?m)^\d+\.", notes[0]))
    return drawing


def preview_size(png):
    """Check the pinned non-interlaced 8-bit PNG layouts, including scanlines."""
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("signature")
    i = 8
    compressed = bytearray()
    width = height = stride = 0
    while i + 12 <= len(png):
        length, tag = struct.unpack_from(">I4s", png, i)
        end = i + 8 + length
        if end + 4 > len(png) or zlib.crc32(png[i + 4 : end]) != int.from_bytes(png[end : end + 4], "big"):
            raise ValueError("chunk length or CRC")
        payload = png[i + 8 : end]
        if i == 8:
            if tag != b"IHDR" or length != 13:
                raise ValueError("IHDR")
            width, height, depth, color, method, filtering, interlace = struct.unpack(">IIBBBBB", payload)
            if (
                not width
                or not height
                or depth != 8
                or color not in (0, 2, 6)
                or method
                or filtering
                or interlace
            ):
                raise ValueError("unsupported header")
            stride = width * {0: 1, 2: 3, 6: 4}[color] + 1
            if stride * height > 32 * 1024 * 1024:
                raise ValueError("preview size")
        elif tag == b"IDAT":
            compressed.extend(payload)
        elif tag == b"IEND":
            if length or end + 4 != len(png) or not compressed:
                raise ValueError("incomplete image")
            decoder = zlib.decompressobj()
            pixels = decoder.decompress(compressed, stride * height + 1)
            if (
                not decoder.eof
                or decoder.unused_data
                or len(pixels) != stride * height
                or max(pixels[::stride]) > 4
            ):
                raise ValueError("scanlines")
            return width, height
        elif tag[:1].isupper():
            raise ValueError("unexpected critical chunk")
        i = end + 4
    raise ValueError("missing IEND")
