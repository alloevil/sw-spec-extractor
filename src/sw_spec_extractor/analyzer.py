"""Unified SolidWorks specification, property, note, and preview analyzer (MIT)."""

from __future__ import annotations

import base64
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

from .container import Container, parse_container_bytes
from .dimensions import binary_dimensions, compound_widths
from .drawing import (
    drawing_materials, extract_drawing_info, finish_pairs, is_spec_text, iter_display_items,
    projection_review, read_sheet_names,
)
from .drawing_sources import drawing_sources
from .evidence import audit_streams, dimension_evidence, embedded_objects, xml_inventory
from .images import extract_images
from .notes import (
    corroborated_notes, extract_3d_notes_and_comments, extract_dimxpert_pmi, extract_pmi_semantic_db, iter_feature_strings,
)
from .projection import projection_layers
from .properties import read_properties
from .swift import swift_prefix


def _detect_doc_type(filename: str, container_blobs: set[str]) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".slddrw" or "Contents/VBLists" in container_blobs or "SheetPreviews/SheetNames" in container_blobs:
        return "drawing"
    if ext == ".sldasm":
        return "assembly"
    return "part"


def _document(
    container: Container, data: bytes, filename: str, include_images_base64: bool,
    entities: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    blob_names = {b.name for b in container.blobs}
    doc_type = _detect_doc_type(filename, blob_names)

    props = read_properties(container, raw_bytes=data)
    dimxpert = extract_dimxpert_pmi(container, entities=entities)
    images = extract_images(container, include_base64=include_images_base64)

    return {
        "file": filename,
        "doc_type": doc_type,
        "size_bytes": len(data),
        "container_kind": container.kind,
        "stream_count": len(container.blobs),
        "summary": props["summary"],
        "dates": props["dates"],
        "custom_properties": props["custom_properties"],
        "configurations": props["configurations"],
        "embeddings": props["embeddings"],
        "dimxpert_pmi": dimxpert,
        "images": [
            {k: v for k, v in img.items() if k != "bytes"}
            for img in images
        ],
    }


def extract_bytes(
    data: bytes, filename: str = "document.sldprt", *, include_streams: bool = False, include_recovery: bool = True
) -> dict[str, Any]:
    """Collect source evidence without merging text, selecting notes or inferring requirements."""
    container = parse_container_bytes(data, filename=filename)
    entities: list[dict[str, Any]] = []
    result = _document(container, data, filename, False, entities)
    if include_recovery:
        result["swift_prefix"] = swift_prefix(container)
    sheets = read_sheet_names(container)
    items = list(iter_display_items(container, sheets))
    strings = list(iter_feature_strings(container))
    result.update(
        sha256=hashlib.sha256(data).hexdigest(),
        stream_audit=audit_streams(data, container),
        streams=[
            {"name": b.name, "size": len(b.data), "sha256": hashlib.sha256(b.data).hexdigest(),
             **({"base64": base64.b64encode(b.data).decode("ascii")} if include_streams else {})}
            for b in container.blobs
        ],
        sheet_names=sheets,
        display_records=[item for item in items if "text" in item],
        display_symbols=[item for item in items if "symbol" in item],
        feature_strings=strings,
        embedded_objects=embedded_objects(container, strings),
        xml_streams=xml_inventory(container),
        dimxpert_entities=entities,
    )
    return result


def analyze_bytes(
    data: bytes,
    filename: str = "document.sldprt",
    *,
    include_images_base64: bool = False,
    include_recovery: bool = True,
) -> dict[str, Any]:
    """Analyze a SolidWorks file from raw bytes and return structured JSON-ready data."""
    container = parse_container_bytes(data, filename=filename)
    entities = [] if include_recovery else None
    result = _document(container, data, filename, include_images_base64, entities)
    doc_type = result["doc_type"]
    notes_3d = extract_3d_notes_and_comments(container)
    result["notes_3d"] = notes_3d
    result["pmi_semantic_db"] = extract_pmi_semantic_db(container)
    if doc_type == "drawing":
        result["drawing"] = extract_drawing_info(container, resolve_views=include_recovery)

    # Build a unified "technical_requirements" view across 3D notes, 2D spec blocks, and custom properties
    unified_specs: list[dict[str, Any]] = []
    for n in notes_3d:
        unified_specs.append({"source": n["kind"], "text": n["text"]})
    for cp in result["custom_properties"]:
        name, value = cp["name"].lower(), cp["value"]
        explicit = any(k in name for k in ("技术", "说明", "要求", "note", "spec", "remark", "备注"))
        if not value or not (explicit or "desc" in name or "描述" in name):
            continue
        # Drawing templates often use Description for the part title or a placeholder.
        if doc_type == "drawing":
            if not value.strip(" \t\r\n-—") or (not explicit and not is_spec_text(value)):
                continue
        unified_specs.append({"source": f"CustomProperty:{cp['name']}", "text": value})
    if doc_type == "drawing":
        for blk in result["drawing"]["spec_candidates"]:
            unified_specs.append({
                "source": "2D Drawing Spec Block",
                "sheet_name": blk.get("sheet_name"),
                "text": blk["text"],
            })
    result["technical_requirements"] = unified_specs
    if not include_recovery:
        return result

    result["swift_prefix"] = swift_prefix(container)
    xml = xml_inventory(container)
    xml_notes = {(n["text"] or "").strip() for s in xml if s["stream"] == "swXmlContents/KeyWords"
                 for n in s["nodes"] if n["tag"] == "Note"}
    if doc_type == "drawing":
        records = list(iter_display_items(container, result["drawing"]["sheet_names"]))
        result["drawing"]["display_symbols"] = [r for r in records if "symbol" in r]
        unified_specs.extend(finish_pairs(records, xml_notes))
        result["drawing"]["projection_review"] = projection_review(records)
        result["drawing"]["material_evidence"] = drawing_materials(records, xml_notes)
        result["drawing"]["projection_layers"] = projection_layers(container, records)
        result["drawing"]["sources"] = drawing_sources(container, xml, records)
    elif doc_type == "part":
        for note in corroborated_notes(container, xml_notes, notes_3d):
            notes_3d.append(note)
            unified_specs.append({"source": note["kind"], "text": note["text"],
                                  "stream": note["stream"], "offsets": note["offsets"]})
        result["dimension_evidence"] = {
            **dimension_evidence(xml, list(iter_display_items(container, []))),
            "binary_values": binary_dimensions(container),
            "compound_widths": compound_widths(entities or []),
        }
    return result


def analyze_file(path: str | Path, *, include_images_base64: bool = False) -> dict[str, Any]:
    """Analyze a SolidWorks file on disk."""
    p = Path(path)
    return analyze_bytes(p.read_bytes(), filename=p.name, include_images_base64=include_images_base64)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    raw_only = "--raw" in args
    if raw_only:
        args.remove("--raw")
    include_streams = "--include-streams" in args
    if include_streams:
        args.remove("--include-streams")
    if not args or (include_streams and not raw_only):
        print("Usage: sw-spec-cli [--raw [--include-streams]] <file_or_dir> [...]", file=sys.stderr)
        raise SystemExit(2)

    targets: list[Path] = []
    for a in args:
        p = Path(a)
        if p.is_dir():
            for ext in ("*.sldprt", "*.SLDPRT", "*.slddrw", "*.SLDDRW"):
                targets.extend(sorted(p.glob(ext)))
        else:
            targets.append(p)
    unique = list({str(t.resolve()).lower(): t for t in targets}.values())
    # Write one document at a time. The optional full-stream output can be large.
    print("[")
    for index, target in enumerate(unique):
        if index:
            print(",")
        report = (extract_bytes(target.read_bytes(), target.name, include_streams=include_streams)
                  if raw_only else analyze_file(target))
        json.dump(report, sys.stdout, ensure_ascii=False, indent=2)
    print("]")
