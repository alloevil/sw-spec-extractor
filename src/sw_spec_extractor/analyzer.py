"""Unified SolidWorks specification, property, note, and preview analyzer (MIT)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from .container import parse_container_bytes
from .drawing import extract_drawing_info, is_spec_text
from .images import extract_images
from .notes import extract_3d_notes_and_comments, extract_dimxpert_pmi, extract_pmi_semantic_db
from .properties import read_properties


def _detect_doc_type(filename: str, container_blobs: set[str]) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".slddrw" or "Contents/VBLists" in container_blobs or "SheetPreviews/SheetNames" in container_blobs:
        return "drawing"
    if ext == ".sldasm":
        return "assembly"
    return "part"


def analyze_bytes(
    data: bytes,
    filename: str = "document.sldprt",
    *,
    include_images_base64: bool = False,
) -> dict[str, Any]:
    """Analyze a SolidWorks file from raw bytes and return structured JSON-ready data."""
    container = parse_container_bytes(data, filename=filename)
    blob_names = {b.name for b in container.blobs}
    doc_type = _detect_doc_type(filename, blob_names)

    props = read_properties(container, raw_bytes=data)
    notes_3d = extract_3d_notes_and_comments(container)
    dimxpert = extract_dimxpert_pmi(container)
    pmi_db = extract_pmi_semantic_db(container)
    images = extract_images(container, include_base64=include_images_base64)

    result: dict[str, Any] = {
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
        "notes_3d": notes_3d,
        "dimxpert_pmi": dimxpert,
        "pmi_semantic_db": pmi_db,
        "images": [
            {k: v for k, v in img.items() if k != "bytes"}
            for img in images
        ],
    }

    if doc_type == "drawing":
        result["drawing"] = extract_drawing_info(container)

    # Build a unified "technical_requirements" view across 3D notes, 2D spec blocks, and custom properties
    unified_specs: list[dict[str, str | None]] = []
    for n in notes_3d:
        unified_specs.append({"source": n["kind"], "text": n["text"]})
    for cp in props["custom_properties"]:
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

    return result


def analyze_file(path: str | Path, *, include_images_base64: bool = False) -> dict[str, Any]:
    """Analyze a SolidWorks file on disk."""
    p = Path(path)
    return analyze_bytes(p.read_bytes(), filename=p.name, include_images_base64=include_images_base64)


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = sys.argv[1:]
    if not args:
        print("Usage: sw-spec-cli <file_or_dir> [...]", file=sys.stderr)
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
    reports = [analyze_file(t) for t in unique]
    print(json.dumps(reports, ensure_ascii=False, indent=2))
