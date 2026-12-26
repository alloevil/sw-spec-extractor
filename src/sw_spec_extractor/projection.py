"""Raw layer evidence for projection labels, without interpreting visibility or print state."""

from __future__ import annotations

import re
import struct

from .container import Container
from .notes import read_mfc_cstring

_MANAGER = b"\xff\xff\x01\x00\x0c\x00uiLayerMgr_c"
_LABELS = {"FIRST ANGLE PROJECTION", "THIRD ANGLE PROJECTION"}


def _layers(data: bytes) -> dict[int, tuple[str, int]]:
    """Require one complete pair of name and mask tables with matching, unique IDs."""
    if data.count(_MANAGER) != 1:
        return {}
    pos = data.index(_MANAGER) + len(_MANAGER)
    names = {}
    layers = {}
    try:
        (count,) = struct.unpack_from("<I", data, pos)
        pos += 4
        if count > (len(data) - pos) // 16:
            return {}
        for _ in range(count):
            (number,) = struct.unpack_from("<I", data, pos)
            name, pos = read_mfc_cstring(data, pos + 4)
            if not name or "\ufffd" in name or number in names:
                return {}
            names[number] = name
        (masks,) = struct.unpack_from("<I", data, pos)
        pos += 4
        if masks != count:
            return {}
        for _ in range(masks):
            number, mask = struct.unpack_from("<II", data, pos)
            pos += 8
            if number not in names or number in layers:
                return {}
            layers[number] = (names[number], mask)
    except struct.error:
        return {}
    return layers


def _styles(data: bytes) -> dict[int, tuple[int, int]]:
    """Follow only contiguous style (12), font (10) and text (18) operations."""
    links = {}
    for match in re.finditer(b"\x0c\0\0\0", data):
        start = match.start() - 4
        if start < 0:
            continue
        line, pos = read_mfc_cstring(data, start + 26)
        # In this layout the stored codes exceed serialized lengths by 28
        # (style) and 38 (font). Fonts have 16 more bytes after the family.
        if not line or "\ufffd" in line or struct.unpack_from("<I", data, start)[0] != pos - start + 28:
            continue
        while pos + 8 <= len(data):
            code, kind = struct.unpack_from("<II", data, pos)
            if kind != 10:
                break
            font, end = read_mfc_cstring(data, pos + 40)
            if not font or "\ufffd" in font or code != end + 16 - pos + 38:
                break
            pos = end + 16
            if data.startswith(b"\x12\0\0\0", pos + 4):
                (number,) = struct.unpack_from("<I", data, start + 18)
                links[pos] = (start, number)
                break
    return links


def projection_layers(container: Container, records: list[dict]) -> list[dict]:
    """Leave unlinked labels in the original display records and projection review."""
    labels = [r for r in records if (r.get("text") or "").strip().upper() in _LABELS]
    blob = container.get("Contents/DisplayLists")
    if not labels or not blob or not (layers := _layers(blob.data)):
        return []
    styles = _styles(blob.data)
    result = []
    for row in labels:
        offset = row["offset"]
        if offset not in styles:
            continue
        style, number = styles[offset]
        if number in layers:
            name, mask = layers[number]
            result.append(
                {
                    "sheet_name": row["sheet_name"],
                    "stream": blob.name,
                    "offset": offset,
                    "text": row["text"],
                    "style_offset": style,
                    "layer_id": number,
                    "layer_name": name,
                    "mask": mask,
                }
            )
    return result
