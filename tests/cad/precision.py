"""Cross-check analysis with raw entity tables and literal little-endian fields."""

from __future__ import annotations

import math
import re
import struct

from sw_spec_extractor import parse_container_bytes

# Scan the whole typed byte pattern rather than calling the CString parser.
_RECORD = re.compile(
    rb"\xff\xfe\xff(?P<n>.)(?P<name>(?:T\0X\0)?D\0(?:[0-9]\0)+)"
    rb"\x00{7}@\xff{4}\x00{4}\xff\xfe\xff\x00{3}(?P<f>.{8})",
    re.DOTALL,
)


def _records(container, roots):
    for blob in container.blobs:
        prefix = blob.name in roots
        if not prefix and not blob.name.endswith("-ResolvedFeatures"):
            continue
        for m in _RECORD.finditer(blob.data, 0, roots.get(blob.name, len(blob.data))):
            name = m["name"].decode("utf-16le")
            (value,) = struct.unpack("<d", m["f"])
            if m["n"][0] != len(name) or name.startswith("TXD") != prefix or not math.isfinite(value):
                continue
            yield dict(
                stream=blob.name,
                offset=m.start(),
                name=name,
                value_offset=m.start("f"),
                end=m.end(),
                raw_value=value,
            )


def _widths(raw, container):
    # Start from the already fingerprinted PMI rows. Re-find the feature and
    # inspect its parallel reference table and serialized Width field.
    trees = {s["stream"]: s["root"] for s in raw["dimxpert_entities"]}
    for schema in raw["dimxpert_pmi"]:
        stream = schema["stream"]
        root = trees[stream]
        for row in schema["annotations"]:
            if row["kind"] != "Width":
                continue
            aid = row["id"]
            (ai,) = [i for i, (key, _) in enumerate(root["refs"]["Annotations"]) if key == aid]
            annotation = root["children"]["Annotations"][ai]
            ((fid, _),) = annotation["refs"]["Features"]
            by_id = {key: f for (key, _), f in zip(root["refs"]["Features"], root["children"]["Features"])}
            feature = by_id[fid]
            targets = [fid]
            if feature["type_name"].endswith(".GdtPattern"):
                (collection,) = [
                    x
                    for x in feature["children"]["RelatedObjects"]
                    if x["type_name"].endswith(".GdtAppliedFeatureCollection")
                ]
                targets = [r["refs"]["Features"][0][0] for r in collection["children"]["RelatedObjects"]]
            for identifier in targets:
                member = by_id[identifier]
                (geo,) = [
                    g
                    for g in member["children"]["RelatedObjects"]
                    if g["type_name"]
                    in ("PrizMetrik.Geometry.GeoOpenSlot", "PrizMetrik.Geometry.GeoClosedSlot")
                ]
                width = geo["doubles"]["Width"]
                if b"\x05Width" + struct.pack("<d", width) not in container.get(stream).data:
                    raise ValueError("missing serialized geometry width")
                yield dict(
                    stream=stream,
                    annotation_id=aid,
                    feature_id=identifier,
                    annotation=row["name"],
                    feature=member["strings"]["ObjectName"],
                    width=width,
                    **({"pattern_id": fid} if identifier != fid else {}),
                )


def precision_evidence(data, raw, result):
    container = parse_container_bytes(data)
    roots = {t["stream"]: t["offset"] for t in raw["dimxpert_entities"]}
    records = list(_records(container, roots))
    widths = list(_widths(raw, container))
    result["counts"].update(binary_dimension_records=len(records), compound_widths=len(widths))
    return dict(binary_values=records, compound_widths=widths)


def check_boundary(evidence, review, errors):
    """Check this metric fixture only. No conversion rule for generic scalar fields."""
    (width,) = evidence["compound_widths"]
    (txd,) = [v for v in evidence["binary_values"] if v["name"] == "TXD3"]
    d4 = [v for v in evidence["binary_values"] if v["name"] == "D4"]
    indexed = {v["value_offset"]: v["raw_value"] for v in d4}
    if (
        width["annotation_id"] != "A1733200408"
        or width["feature_id"] != "F1733201176"
        or txd["value_offset"] != 23891
        or len(d4) != 6
        or not math.isclose(width["width"], txd["raw_value"] * 1000, rel_tol=0, abs_tol=1e-12)
        or not math.isclose(indexed[58126] * 1000, width["width"], rel_tol=0, abs_tol=1e-12)
        or not 1.92499 < width["width"] < 1.925
        or indexed[58267] != 0.001925
    ):
        errors.append("FTC-11 width boundary evidence differs")
    review.update(geometry=width, txd3_scalar=txd, d4_candidates=d4)
