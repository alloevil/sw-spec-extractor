"""Audit every drawing preview, including streams outside the declared sheets."""

import hashlib
import struct
import zlib
from collections import Counter

from cad.checks import _read_string
from cad.drawing_checks import preview_size

PREFIX = "Images/Sheet_"


def _directory(container):
    directories = [b.data for b in container.blobs if b.name == "SheetPreviews/SheetNames"]
    if len(directories) != 1:
        raise ValueError("missing or duplicate sheet directory")
    data = directories[0]
    (count,) = struct.unpack_from("<H", data)
    pos, names = 2, []
    for _ in range(count):
        pos, text = _read_string(data, pos)
        if not text.strip() or text in names:
            raise ValueError("empty or duplicate sheet name")
        names.append(text)
    return names


def audit_previews(key, container, raw, result):
    """Return declared preview sizes only. Extra streams cannot create pages."""
    errors, counts = result["errors"], result["counts"]
    try:
        names = _directory(container)
    except (IndexError, struct.error, ValueError) as exc:
        errors.append(f"invalid sheet directory: {exc}")
        return []
    if not names or names != raw["sheet_names"]:
        errors.append("sheet directory disagrees with extraction")
    for row in raw["display_records"] + raw["display_symbols"]:
        if row["sheet_name"] not in names and (row.get("symbol") or (row.get("text") or "").strip()):
            errors.append(f"unassigned display item at {row['offset']}")

    declared = [PREFIX + str(i) for i in range(len(names))]
    # The pinned LC9 has one PDF page and an additional unassigned template.
    expected = declared + ([PREFIX + "1"] if key == "LC9" else [])
    blobs = [b for b in container.blobs if b.name.startswith(PREFIX)]
    if Counter(b.name for b in blobs) != Counter(expected) or (key == "LC9" and names != ["Sheet1"]):
        errors.append("missing, duplicate or unexpected preview index")
    if key is not None:
        exported = Counter(
            (r["stream"], r["size_bytes"]) for r in raw.get("images", []) if r["stream"].startswith(PREFIX)
        )
        if exported != Counter((b.name, len(b.data)) for b in blobs):
            errors.append("preview image inventory differs")
        streams = Counter(
            (r["name"], r["sha256"]) for r in raw.get("streams", []) if r["name"].startswith(PREFIX)
        )
        if streams != Counter((b.name, hashlib.sha256(b.data).hexdigest()) for b in blobs):
            errors.append("preview stream content differs")

    sizes = {}
    for blob in blobs:
        try:
            sizes[blob.name] = preview_size(blob.data)
        except (ValueError, zlib.error) as exc:
            errors.append(f"invalid PNG {blob.name}: {exc}")
    unassigned = sorted(b.name for b in blobs if b.name not in declared)
    counts["verified_preview_payloads"] = len(sizes)
    counts["unassigned_previews"] = len(unassigned)
    result["preview_audit"] = {"sizes": sizes, "unassigned": unassigned}
    return [sizes[name] for name in declared if name in sizes]
