"""Read saved display tolerance frames before the .NET SWIFT root.

Offsets are stream-relative CString headers. These are presentation records,
not additional DimXpert annotation IDs or verified feature associations.
"""

from __future__ import annotations

import re

from .container import Container
from .notes import DIMXPERT_ROOT_SIG, _cstring_span


def _literal(data: bytes, pos: int) -> dict:
    start, end = _cstring_span(data, pos)
    if start is None:
        raise ValueError(f"invalid CString at {pos}")
    return {"offset": pos, "end": end, "text": data[start:end].decode("utf-16-le")}


def _item(data: bytes, pos: int, name: bytes) -> int:
    # In these streams the first occurrence can declare its class inline.
    inline = b"\xff\xff\x01\x00" + len(name).to_bytes(2, "little") + name
    if data.startswith(inline, pos):
        return pos + len(inline)
    if pos + 2 <= len(data) and data[pos + 1] & 0x80 and data[pos : pos + 2] != b"\xff\xff":
        return pos + 2
    raise ValueError(f"unknown class header at {pos}")


def _frame(data: bytes, token: dict, symbol: str) -> dict:
    pos = token["end"]
    values, datums = [], []
    for _ in range(2):
        pos = _item(data, pos, b"moGtolItemTol_c")
        if data[pos : pos + 1] not in (b"\0", b"\1", b"\2"):
            raise ValueError(f"unknown tolerance flag at {pos}")
        value = _literal(data, pos + 1)
        modifier = _literal(data, value["end"])
        entry = {**value, "flag": data[pos], "modifier": modifier}
        values.append(entry)
        pos = modifier["end"]
        flags = data[pos : pos + 12]
        if flags == bytes(12):
            pos += 18
        elif flags == b"\x01" + bytes(11):
            projected = _literal(data, _item(data, pos + 12, b"moGtolItemProjTol_c"))
            entry["projected"] = projected
            pos = projected["end"] + 5
        elif flags == bytes(4) + b"\x01" + bytes(7):
            unequal = _literal(data, _item(data, pos + 14, b"moGtolItemUButton_c"))
            entry["unequal"] = unequal
            pos = unequal["end"] + 3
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
        pos = _item(data, pos, b"moGtolItemDatum_c")
        members, pos = strings(pos, (1, 3))
        modifiers, pos = strings(pos, (0, len(members)))
        datum = members[0].copy() if len(members) == 1 else {"members": members}
        datums.append({**datum, "modifiers": modifiers})
        pos += 4
    if pos > len(data):
        raise ValueError("truncated datum trailer")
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
            elif re.fullmatch(
                r"(?:Line Profile|Flatness)\d+|(?:Warning|Error): .+", token["text"], re.DOTALL
            ):
                diagnostics.append(token)
        results.append(
            {"stream": blob.name, "root_offset": root, "frames": frames, "diagnostics": diagnostics}
        )
    return results
