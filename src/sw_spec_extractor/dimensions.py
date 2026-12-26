"""Preserve saved scalar values without guessing units or XML object identity."""

from __future__ import annotations

import math
import re
import struct

from .container import Container
from .notes import DIMXPERT_ROOT_SIG, matching_assembly, read_mfc_cstring

_HEADER = bytes.fromhex("0000000000000040ffffffff00000000fffeff000000")
_WIDTH = "PrizMetrik.GdtAnalysis.GdtWidth"
_COMPOUND = "PrizMetrik.GdtAnalysis.GdtCompoundWidth"
_SLOT = "PrizMetrik.Geometry.GeoOpenSlot"


def binary_dimensions(container: Container) -> list[dict]:
    """Read the observed name/header/double layout. Equal names may be unrelated."""
    records = []
    for blob in container.blobs:
        data = blob.data
        if blob.name.startswith("SWIFT/"):
            root = data.find(DIMXPERT_ROOT_SIG)
            if root < 0:
                continue
            data = data[:root]
            pattern = r"TXD[0-9]+"
        elif blob.name.endswith("-ResolvedFeatures"):
            pattern = r"D[0-9]+"
        else:
            continue
        for match in re.finditer(b"\xff\xfe\xff", data):
            offset = match.start()
            name, end = read_mfc_cstring(data, offset)
            if not name or not re.fullmatch(pattern, name) or not data.startswith(_HEADER, end):
                continue
            pos = end + len(_HEADER)
            if pos + 8 > len(data):
                continue
            (value,) = struct.unpack_from("<d", data, pos)
            if math.isfinite(value):
                records.append(
                    dict(
                        stream=blob.name,
                        name=name,
                        offset=offset,
                        value_offset=pos,
                        end=pos + 8,
                        raw_value=value,
                    )
                )
    return records


def _table(node: dict, section: str) -> dict:
    """Require a complete, type-aligned table with unique identifiers."""
    refs = node["refs"].get(section, [])
    children = node["children"].get(section, [])
    if len(refs) != len(children):
        return {}
    result = {}
    for (identifier, typename), child in zip(refs, children):
        assembly = matching_assembly(typename, child["type_name"], child.get("assembly", ""))
        if (
            not identifier
            or identifier in result
            or assembly is None
            or child["strings"].get("Id", identifier) != identifier
        ):
            return {}
        # Keep the table qualifier for subsequent lookups without changing the raw entity.
        result[identifier] = child if child.get("assembly") == assembly else {**child, "assembly": assembly}
    return result


_GEOMETRY = {
    _COMPOUND: ("NomCompoundWidth", _SLOT),
    "PrizMetrik.GdtAnalysis.GdtCompoundClosedSlot3D": ("NomClosedSlot", "PrizMetrik.Geometry.GeoClosedSlot"),
}
_PATTERN = "PrizMetrik.GdtAnalysis.GdtPattern"


def _resolve(node, features):
    refs = node["refs"].get("Features", [])
    if len(refs) == 1:
        ((fid, typename),) = refs
        feature = features.get(fid)
        if feature and matching_assembly(typename, feature["type_name"], feature.get("assembly", "")) is not None:
            return fid, feature
    return None, None


def _members(fid, feature, features):
    if feature["type_name"] != _PATTERN:
        return {fid: feature}
    group = _table(feature, "RelatedObjects").get("SubFeatures")
    if not group or group["type_name"] != "PrizMetrik.GdtAnalysis.GdtAppliedFeatureCollection":
        return {}
    result = {}
    for i, (key, applied) in enumerate(_table(group, "RelatedObjects").items()):
        if key != f"SubFeature{i}" or applied["type_name"] != "PrizMetrik.GdtAnalysis.GdtAppliedFeature":
            return {}
        child_id, child = _resolve(applied, features)
        if not child or child_id in result:
            return {}
        result[child_id] = child
    return result


def compound_widths(entities: list[dict]) -> list[dict]:
    """Follow explicit width links. Reject incomplete patterns as a group."""
    results = []
    for entry in entities:
        root = entry.get("root")
        if not root:
            continue
        features = _table(root, "Features")
        for aid, annotation in _table(root, "Annotations").items():
            if annotation["type_name"] != _WIDTH:
                continue
            fid, feature = _resolve(annotation, features)
            if not feature:
                continue
            rows = []
            for member_id, member in _members(fid, feature, features).items():
                layout = _GEOMETRY.get(member["type_name"])
                if not layout:
                    break
                key, kind = layout
                slot = _table(member, "RelatedObjects").get(key)
                if not slot or slot["type_name"] != kind:
                    break
                width = slot["doubles"].get("Width")
                if width is None or not math.isfinite(width) or width <= 0:
                    break
                rows.append(
                    dict(
                        stream=entry["stream"],
                        annotation_id=aid,
                        feature_id=member_id,
                        annotation=annotation["strings"].get("ObjectName"),
                        feature=member["strings"].get("ObjectName"),
                        width=width,
                        **({"pattern_id": fid} if fid != member_id else {}),
                    )
                )
            else:
                results.extend(rows)
    return results
