"""Native XML records and embedded annotation objects, without requirement classification."""

from __future__ import annotations

import re
import struct
import xml.etree.ElementTree as ET
import zlib
from typing import Any

from .container import BLOCK_MARKER, Container
from .notes import read_mfc_cstring


def audit_streams(data: bytes, container: Container) -> dict[str, Any]:
    """Cross-check block offsets, lengths and CRCs against the duplicated directory.

    The observed block format uses offsets relative to byte 12. Other formats
    remain explicitly unchecked rather than assuming an empty directory is valid.
    """
    if container.kind != "block":
        return {"status": "unsupported"}
    totals = [int.from_bytes(m[1], "little") for m in re.finditer(
        rb"(?=\0\0\0\0(..)\1.{8}\0\0)", data[-66:], re.S
    ) if m[1] != b"\0\0"]
    expected = totals[0] if len(totals) == 1 else None
    by_offset = {b.offset: b for b in container.blobs}
    verified = set()
    errors = []
    for m in re.finditer(BLOCK_MARKER, data):
        pos = m.start()
        if pos + 40 > len(data):
            continue
        offset = struct.unpack_from("<I", data, pos + 36)[0] + 12
        if offset >= pos or data[offset:offset+26] != data[pos:pos+26]:
            continue
        crc, _, length, n = struct.unpack_from("<IIII", data, pos + 10)
        if not 0 < n <= 512 or data[offset+26:offset+26+n] != data[pos+40:pos+40+n]:
            continue
        blob = by_offset.get(offset)
        if blob is None or offset in verified:
            errors.append(f"missing or duplicate stream at {offset}")
        elif len(blob.data) != length or zlib.crc32(blob.data) != crc:
            errors.append(f"length or CRC mismatch for {blob.name}")
        else:
            verified.add(offset)
    if expected is None and not verified:
        return {"status": "unsupported"}
    if len(verified) != expected or len(container.blobs) != expected:
        errors.append("directory count differs or could not be verified")
    return {"status": "review" if errors else "verified", "declared": expected,
            "verified": len(verified), "errors": errors}


def xml_inventory(container: Container) -> list[dict[str, Any]]:
    """Keep every element in source order, including repetitions and parent links."""
    streams = []
    for blob in container.blobs:
        if not blob.name.startswith("swXmlContents/"):
            continue
        nodes: list[dict[str, Any]] = []
        record: dict[str, Any] = {"stream": blob.name, "nodes": nodes}
        streams.append(record)
        if not blob.data:
            continue
        data = blob.data
        # SW XML streams can have a binary prefix before the XML declaration.
        start = data.find(b"<")
        if start > 0 and data[start-1:start+1] == b"\0<" and data[start+1:start+2] != b"\0":
            start -= 1
        record["offset"] = start
        try:
            if start < 0:
                raise ValueError("missing XML document")
            root = ET.fromstring(data[start:])
        except (ValueError, ET.ParseError, LookupError) as exc:
            record["error"] = str(exc)
            continue
        pending: list[tuple[ET.Element, int | None]] = [(root, None)]
        while pending:
            node, parent = pending.pop()
            index = len(nodes)
            nodes.append({"parent": parent, "tag": node.tag, "attributes": node.attrib,
                          "text": node.text, "tail": node.tail})
            pending.extend((child, index) for child in reversed(node))
    return streams


def _required_string(data: bytes, pos: int) -> tuple[str, int]:
    value, end = read_mfc_cstring(data, pos)
    if value is None:
        raise ValueError(f"missing CString at {pos}")
    return value, end


def _read_operations(data: bytes, pos: int, count: int, items: list[dict[str, Any]]) -> int:
    """Walk the declared operation count. Stop on unknown layouts instead of scanning ahead."""
    for _ in range(count):
        start = pos
        _, kind = struct.unpack_from("<II", data, start)
        if kind == 12:  # line style
            _, pos = _required_string(data, start + 26)
        elif kind == 10:  # font
            _, pos = _required_string(data, start + 40)
            pos += 16
        elif kind == 100:  # line segment
            pos += 60
        elif kind in (18, 19):
            if struct.unpack_from("<I", data, start + 32)[0] != 0:
                raise ValueError(f"unsupported transformed object item at {start}")
            item: dict[str, Any] = {"offset": start, "type": kind}
            if kind == 19:
                item["family"], pos = _required_string(data, start + 52)
                item["symbol"], pos = _required_string(data, pos)
            else:
                item["text"], pos = _required_string(data, start + 48)
                flag, advances = struct.unpack_from("<HI", data, pos)
                if flag != 1:
                    raise ValueError(f"unsupported text metrics at {pos}")
                pos += 18 + 4 * advances
            item["end"] = pos
            items.append(item)
        else:
            raise ValueError(f"unsupported operation {kind} at {start}")
        if pos > len(data):
            raise ValueError(f"truncated operation at {start}")
    return pos


_LINK = b"\xff\xff\x01\x00\x11\x00moLinkToDispObj_c"
_REFERENCE = b"\xff\xff\x01\x00\x0e\x00moDispObjRef_c"


def _linked_frames(data: bytes) -> list[dict[str, Any]]:
    frames = []
    cursor = 0
    while (start := data.find(_LINK, cursor)) >= 0:
        base = start + len(_LINK)
        cursor = base
        frame: dict[str, Any] = {"offset": start, "items": []}
        frames.append(frame)
        try:
            object_id, = struct.unpack_from("<I", data, base)
            frame["id"] = object_id
            if not data.startswith(_REFERENCE, base + 4):
                raise ValueError("unsupported object reference")
            repeated, kind = struct.unpack_from("<II", data, base + 32)
            if repeated != object_id or kind != 13:
                raise ValueError("object ID or reference type mismatch")
            count, = struct.unpack_from("<H", data, base + 136)
            frame["operation_count"] = count
            frame["end"] = _read_operations(data, base + 138, count, frame["items"])
        except (struct.error, ValueError) as exc:
            frame["error"] = str(exc)
    return frames


def _references(text: str):
    """Read literal SolidWorks object tags without changing the surrounding prose."""
    cursor = 0
    while (start := text.find("<OBJECT ", cursor)) >= 0:
        end = text.find(">", start)
        if end < 0:
            yield start, None
            return
        cursor = end + 1
        try:
            node = ET.fromstring(text[start:end].rstrip("/") + "/>")
            yield start, int(node.attrib["ID"])
        except (ET.ParseError, ValueError, KeyError):
            yield start, None


def embedded_objects(container: Container, strings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Resolve markup only within its own stream and only with a unique matching ID."""
    results = []
    for blob in container.blobs:
        if "ResolvedFeatures" not in blob.name:
            continue
        frames = _linked_frames(blob.data)
        refs = []
        for row in strings:
            if row["stream"] != blob.name:
                continue
            for index, object_id in _references(row.get("text", "")):
                matches = [f for f in frames if f.get("id") == object_id and "error" not in f]
                ref: dict[str, Any] = {
                    "string_offset": row["offset"], "character_index": index, "id": object_id,
                    "frame_offset": matches[0]["offset"] if len(matches) == 1 else None,
                }
                if object_id is None or len(matches) != 1:
                    ref["error"] = "invalid, missing or ambiguous reference"
                refs.append(ref)
        if frames or refs:
            results.append({"stream": blob.name, "frames": frames, "references": refs})
    return results


def dimension_evidence(xml: list[dict], items: list[dict]) -> dict:
    """Preserve the two namespaces without guessing which sketch owns a display."""
    dimensions = []
    for stream in xml:
        if stream["stream"] != "swXmlContents/KeyWords":
            continue
        for index, node in enumerate(stream["nodes"]):
            if node["tag"] != "Dimension":
                continue
            parent = node["parent"]
            owner = stream["nodes"][parent] if parent is not None else None
            dimensions.append({"stream": stream["stream"], "index": index, "parent": parent,
                               "owner": owner["attributes"].get("Name") if owner else None,
                               "name": node["attributes"].get("Name"), "text": node["text"]})
    return {"xml": dimensions, "display": [
        {k: row[k] for k in ("stream", "offset", "end", "text")}
        for row in items if "±" in (row.get("text") or "")
    ]}
