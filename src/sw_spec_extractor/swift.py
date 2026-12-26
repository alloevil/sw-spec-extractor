"""Read saved display tolerance frames before the .NET SWIFT root.

Offsets are stream-relative CString headers. These are presentation records,
not additional DimXpert annotation IDs or verified feature associations.
"""

from __future__ import annotations

import re

from .container import Container
from .notes import DIMXPERT_ROOT_SIG, _cstring_span

# English names found in saved GD&T records. Keep these as unbound strings:
# warnings can relate to a different tolerance from the first one in the stream.
_DIAGNOSTIC = re.compile(
    r"(?:(?:Composite )?(?:Line|Surface) Profile|Flatness|Straightness|Position|"
    r"Perpendicularity|Parallelism|Angularity|Circularity|Cylindricity|"
    r"Concentricity|Symmetry|(?:Circular|Total) ?Runout)[0-9]+|(?:Warning|Error): .+",
    re.DOTALL,
)


def _literal(data: bytes, pos: int) -> dict:
    start, end = _cstring_span(data, pos)
    if start is None:
        raise ValueError(f"invalid CString at {pos}")
    return {"offset": pos, "end": end, "text": data[start:end].decode("utf-16-le")}


def _item(data: bytes, pos: int, name: bytes, classes: dict[int, bytes]) -> int:
    # In these streams the first occurrence can declare its class inline.
    inline = b"\xff\xff\x01\x00" + len(name).to_bytes(2, "little") + name
    if data.startswith(inline, pos):
        return pos + len(inline)
    # The reference numbers vary by archive. A single number cannot identify
    # two different item classes in one frame. Never learn from a broken frame.
    ref = int.from_bytes(data[pos : pos + 2], "little")
    if 0x8000 < ref < 0xFFFF and classes.setdefault(ref, name) == name:
        return pos + 2
    raise ValueError(f"unknown class header at {pos}")


def _frame(data: bytes, token: dict, symbol: str) -> dict:
    classes = {}

    def trailer(pos: int, expected: bytes) -> int:
        if not data.startswith(expected, pos):
            raise ValueError(f"unsupported or truncated trailer at {pos}")
        return pos + len(expected)

    pos = token["end"]
    values, datums = [], []
    for _ in range(2):
        pos = _item(data, pos, b"moGtolItemTol_c", classes)
        if data[pos : pos + 1] not in (b"\0", b"\1", b"\2"):
            raise ValueError(f"unknown tolerance flag at {pos}")
        value = _literal(data, pos + 1)
        modifier = _literal(data, value["end"])
        entry = {**value, "flag": data[pos], "modifier": modifier}
        values.append(entry)
        pos = modifier["end"]
        flags = data[pos : pos + 12]
        if flags == bytes(12):
            pos = trailer(pos + 12, bytes(6))
        elif flags == b"\x01" + bytes(11):
            projected = _literal(data, _item(data, pos + 12, b"moGtolItemProjTol_c", classes))
            entry["projected"] = projected
            pos = trailer(projected["end"], b"\1" + bytes(4))
        elif data[pos : pos + 14] == bytes(4) + b"\x01" + bytes(9):
            unequal = _literal(data, _item(data, pos + 14, b"moGtolItemUButton_c", classes))
            entry["unequal"] = unequal
            pos = trailer(unequal["end"], b"\1" + bytes(2))
        else:
            raise ValueError(f"unknown tolerance extension at {pos}")

    def strings(pos: int, counts: tuple[int, ...]):
        if pos + 2 > len(data):
            raise ValueError(f"missing item count at {pos}")
        count = int.from_bytes(data[pos : pos + 2], "little")
        if count not in counts:
            raise ValueError(f"unknown datum item count {count} at {pos}")
        pos += 2
        entries = []
        for _ in range(count):
            entries.append(_literal(data, pos))
            pos = entries[-1]["end"]
        return entries, pos

    for _ in range(3):
        pos = _item(data, pos, b"moGtolItemDatum_c", classes)
        members, pos = strings(pos, (1, 3))
        modifiers, pos = strings(pos, (0, len(members)))
        datum = members[0].copy() if len(members) == 1 else {"members": members}
        datums.append({**datum, "modifiers": modifiers})
        pos = trailer(pos, bytes(4))
    return {"offset": token["offset"], "end": pos, "symbol": symbol, "values": values, "datums": datums}


def swift_prefix(container: Container) -> list[dict]:
    results = []
    for blob in container.blobs:
        if not blob.name.startswith("SWIFT/"):
            continue
        root = blob.data.find(DIMXPERT_ROOT_SIG)
        if root <= 0:
            continue
        prefix = blob.data[:root]
        frames, diagnostics = [], []
        for m in re.finditer(b"\xff\xfe\xff", prefix):
            try:
                token = _literal(prefix, m.start())
            except ValueError:
                continue  # Binary data can mimic a string header.
            match = re.fullmatch(r"<GTOL-([A-Z0-9_]+)>", token["text"])
            if match:
                try:
                    frames.append(_frame(prefix, token, match[1]))
                except ValueError as exc:
                    frames.append({"offset": m.start(), "symbol": match[1], "error": str(exc)})
            elif _DIAGNOSTIC.fullmatch(token["text"]):
                diagnostics.append(token)
        results.append(
            {"stream": blob.name, "root_offset": root, "frames": frames, "diagnostics": diagnostics}
        )
    return results
