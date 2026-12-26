"""Independent title-block evidence for the pinned LC drawings only."""

import math
import struct
from collections import Counter

from cad.checks import _read_string
from cad.drawing_checks import MATERIALS
from sw_spec_extractor import parse_container_bytes

LABELS = ("FIRST ANGLE PROJECTION", "THIRD ANGLE PROJECTION")
CONTROLS = ("MATERIAL", "NEXT ASSY", "DO NOT SCALE DRAWING")


def _definition_layers(data, third_mask):
    # The separate Definition stream stores a sequence of named objects and
    # a positional mask vector, unlike the two ID tables in DisplayLists.
    prefix = b"moLayerMgr_c\x05\0\0\0\xff\xff\x01\0\x09\0moLayer_c"
    marker = b"moLayerMask_c"
    if data.count(prefix) != 1 or data.count(marker) != 1:
        raise ValueError("missing or ambiguous Definition layer objects")
    pos = data.index(prefix) + len(prefix)
    names = []
    for _ in range(5):
        pos, name = _read_string(data, pos)
        pos, _ = _read_string(data, pos)  # description
        (number,) = struct.unpack_from("<I", data, pos + 11)
        names.append((number, name))
        pos += 17
    masks = struct.unpack_from("<7I", data, data.index(marker) + len(marker))
    if names[-2:] != [(9, "FirstAngle"), (10, "ThirdAngle")] or masks != (5, 0, 3, 3, 3, 1, third_mask):
        raise ValueError("Definition projection layers or raw masks changed")
    return [(number, name, mask) for (number, name), mask in zip(names[-2:], masks[-2:])]


def expected_layers(key, data, raw, result, *, container=None):
    if key not in MATERIALS:
        return []
    errors = result["errors"]
    third_mask = int(key not in ("LC9", "LC11", "LC14"))
    notes = Counter(
        n["text"]
        for s in raw["xml_streams"]
        if s["stream"] == "swXmlContents/KeyWords"
        for n in s["nodes"]
        if n["tag"] == "Note" and n["text"] in LABELS
    )
    if notes != Counter(LABELS[: 1 + third_mask]):
        errors.append("projection XML note inventory changed")
    rows = [r for r in raw["display_records"] if r["text"] in LABELS]
    if [(r["sheet_name"], r["text"]) for r in rows] != [("Sheet1", t) for t in LABELS]:
        errors.append("missing, duplicated or misplaced projection label")
        return []
    doc = container or parse_container_bytes(data)
    definition = doc.get("Contents/Definition")
    display = doc.get("Contents/DisplayLists")
    if not definition or not display:
        errors.append("missing projection source stream")
        return []
    expected = []
    try:
        layers = _definition_layers(definition.data, third_mask)
        for row, (number, name, mask) in zip(rows, layers):
            # These title blocks use one 50-byte style and three 84-byte Arial Narrow fonts.
            style = row["offset"] - 50 - 3 * 84
            if style < 0 or struct.unpack_from("<II10xI", display.data, style) != (78, 12, number):
                raise ValueError("projection style or layer ID changed")
            expected.append(
                {
                    "sheet_name": "Sheet1",
                    "stream": display.name,
                    "text": row["text"],
                    "offset": row["offset"],
                    "style_offset": style,
                    "layer_id": number,
                    "layer_name": name,
                    "mask": mask,
                }
            )
    except (IndexError, ValueError, struct.error) as exc:
        errors.append(f"projection layer evidence: {exc}")
        return []
    return expected


def _region(dl, row, page_height):
    """Map the original untransformed Sheet1 baseline and glyph advances to PDF points."""
    text = row["text"]
    start = row["offset"]
    end, value = _read_string(dl, start + 48)
    x, y = struct.unpack_from("<dd", dl, start + 8)
    if (
        "transform" in row
        or (value, end, x, y) != (text, row["end"], row["x_m"], row["y_m"])
        or struct.unpack_from("<HI", dl, end) != (1, len(text))
    ):
        raise ValueError(f"{text}: invalid source coordinates or advance count")
    advances = struct.unpack_from(f"<{len(text)}f", dl, end + 6)
    if not all(math.isfinite(a) and a > 0 for a in advances):
        raise ValueError(f"{text}: invalid glyph advances")
    scale = 72 / 0.0254
    x, y = x * scale, page_height - y * scale
    # The last font operation on these five labels is 84 bytes long. Read
    # its original height so the parser cannot shrink the inspection area.
    code, kind, height = struct.unpack_from("<IId", dl, start - 84)
    if (
        (code, kind) != (122, 10)
        or not 0 < height * scale < 20
        or row["font_height_mm"] != round(height * 1000, 2)
    ):
        raise ValueError(f"{text}: invalid font height")
    w, h = sum(advances) * scale, height * scale
    return (x - 1, y - 1.4 * h, x + w + 1, y + 0.4 * h)


def check_pdf_regions(key, data, raw, page):
    """Check the printed location only. The two projection rectangles overlap."""
    import fitz

    if (
        key not in MATERIALS
        or key == "LC35"
        or page.number != 0
        or page.rotation
        or tuple(page.rect) != (0, 0, 1584, 1224)
    ):
        raise ValueError("requires a pinned LC first page with the original coordinate system")
    targets = LABELS + CONTROLS
    rows = [r for r in raw["display_records"] if r["sheet_name"] == "Sheet1" and r["text"] in targets]
    if Counter(r["text"] for r in rows) != Counter(targets):
        raise ValueError("missing or duplicate projection labels or controls")
    dl = parse_container_bytes(data).get("Contents/DisplayLists").data
    regions = []
    for row in rows:
        text = row["text"]
        rect = fitz.Rect(_region(dl, row, page.rect.height))
        if rect.is_empty or not page.rect.contains(rect):
            raise ValueError(f"{text}: invalid or clipped region")
        pixels = page.get_pixmap(dpi=144, colorspace=fitz.csGRAY, clip=rect, alpha=False, annots=True)
        minimum = min(pixels.samples)
        words = page.get_textbox(rect).strip()
        if text in LABELS:
            if minimum != 255 or words:
                raise ValueError(f"{text}: ink or text in projection region")
        elif minimum >= 128 or text not in words.splitlines():
            raise ValueError(f"{text}: positive control failed")
        regions.append(
            {
                "text": text,
                "offset": row["offset"],
                "rect_pt": [round(v, 2) for v in rect],
                "min_gray": minimum,
            }
        )
    return {"dpi": 144, "blank_labels": len(LABELS), "ink_controls": len(CONTROLS), "regions": regions}
