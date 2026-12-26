"""Extract 3D Notes, feature comments, PMISemanticDataDB, and DimXpert PMI (MIT)."""

from __future__ import annotations

import re
import struct
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field, replace
from typing import Any

from .container import Container

DIMXPERT_ROOT_SIG = b"\x06Entity%PrizMetrik.GdtAnalysisSupport.GdtPart"
DIMXPERT_LIST_SECTIONS = ("Features", "RelatedObjects", "Annotations")


def _cstring_span(buf: bytes, off: int) -> tuple[int | None, int]:
    """Locate a length-prefixed MFC CArchive UTF-16LE payload."""
    if off + 4 > len(buf) or buf[off : off + 3] != b"\xff\xfe\xff":
        return None, off
    p = off + 3
    first = buf[p]
    p += 1
    if first == 0xFF:
        if p + 2 > len(buf):
            return None, off
        char_count = struct.unpack_from("<H", buf, p)[0]
        p += 2
        if char_count == 0xFFFF:
            if p + 4 > len(buf):
                return None, off
            char_count = struct.unpack_from("<I", buf, p)[0]
            p += 4
    else:
        char_count = first

    end = p + 2 * char_count
    if end > len(buf):
        return None, off
    return p, end


def read_mfc_cstring(buf: bytes, off: int) -> tuple[str | None, int]:
    """Decode an MFC CArchive UTF-16LE CString prefixed by FF FE FF."""
    start, end = _cstring_span(buf, off)
    if start is None:
        return None, off
    return buf[start:end].decode("utf-16-le", errors="replace"), end


def iter_feature_strings(container: Container) -> Iterator[dict[str, Any]]:
    """Inventory possible CStrings, including repeats and untyped class references.

    A prefix can occur in unrelated binary data. Never skip ahead by a speculative
    length or promote a match to a note. Offsets refer to the decoded stream.
    """
    for blob in container.blobs:
        if "ResolvedFeatures" not in blob.name:
            continue
        data = blob.data
        pos = data.find(b"\xff\xfe\xff")
        while pos != -1:
            start, end = _cstring_span(data, pos)
            record: dict[str, Any] = {"stream": blob.name, "offset": pos}
            if start is None:
                record["error"] = "invalid length"
            else:
                record["end"] = end
                try:
                    record["text"] = data[start:end].decode("utf-16-le")
                except UnicodeDecodeError:
                    record["error"] = "invalid UTF-16LE"
            yield record
            pos = data.find(b"\xff\xfe\xff", pos + 1)


def extract_3d_notes_and_comments(container: Container) -> list[dict[str, str]]:
    """Extract 3D Notes (moGenericText_c) and user comments from ResolvedFeatures streams."""
    items: list[dict[str, str]] = []
    seen: set[str] = set()
    ignored_defaults = {"Comments", "收藏", "注释", "Notes", "注解"}

    for blob in container.blobs:
        if "ResolvedFeatures" not in blob.name:
            continue
        data = blob.data

        for match in re.finditer(b"moGenericText_c", data):
            cstr_off = data.find(b"\xff\xfe\xff", match.end(), match.end() + 64)
            if cstr_off == -1:
                continue
            text, _ = read_mfc_cstring(data, cstr_off)
            if text and text.strip() and text.strip() not in seen:
                seen.add(text.strip())
                items.append(
                    {
                        "stream": blob.name,
                        "kind": "3D Note (moGenericText_c)",
                        "text": text.strip(),
                    }
                )

        for match in re.finditer(b"moComment(?!sFolder_c)", data):
            cstr_off = data.find(b"\xff\xfe\xff", match.end(), match.end() + 48)
            if cstr_off == -1:
                continue
            text, _ = read_mfc_cstring(data, cstr_off)
            if (
                text
                and text.strip()
                and text.strip() not in ignored_defaults
                and text.strip() not in seen
            ):
                seen.add(text.strip())
                items.append(
                    {
                        "stream": blob.name,
                        "kind": "Comment (moComment)",
                        "text": text.strip(),
                    }
                )

    return items


def extract_pmi_semantic_db(container: Container) -> list[dict[str, str | None]]:
    """Extract dimension & annotation semantic records from UnQLite PMISemanticDataDB."""
    blob = container.get("Contents/PMISemanticDataDB")
    if blob is None:
        return []
    data = blob.data
    items: list[dict[str, str | None]] = []
    seen: set[tuple[str, str | None, str | None]] = set()

    for m in re.finditer(rb"cadText", data):
        window = data[m.start() : m.start() + 320]
        strs = [
            s.decode("utf-8", errors="ignore")
            for s in re.findall(rb"(?:[\x20-\x7e]|[\xe4-\xe9][\x80-\xbf]{2}){2,}", window)
        ]
        cad_text = None
        dim_sub = None
        dim_text = None
        for i, s in enumerate(strs):
            if s == "cadText" and i + 1 < len(strs):
                cad_text = strs[i + 1]
            elif s == "dimSubType" and i + 1 < len(strs) and strs[i + 1] not in ("isBasic", "isInspection"):
                dim_sub = strs[i + 1]
            elif s == "dimText" and i + 1 < len(strs):
                dim_text = strs[i + 1]
        if cad_text:
            key = (cad_text, dim_sub, dim_text)
            if key not in seen:
                seen.add(key)
                items.append({"cad_text": cad_text, "sub_type": dim_sub, "dim_text": dim_text})
    return items


def matching_assembly(reference: str, type_name: str, assembly: str) -> str | None:
    """Return the known simple assembly name, empty if omitted, or None on conflict."""
    name, _, qualifier = reference.partition(",")
    declared = qualifier.partition(",")[0].strip()
    actual = assembly.partition(",")[0].strip()
    if name.strip() != type_name or (declared and actual and declared.casefold() != actual.casefold()):
        return None
    return actual or declared


@dataclass
class _PmiEntity:
    type_name: str
    assembly: str
    version: int
    strings: dict[str, str] = field(default_factory=dict)
    integers: dict[str, int] = field(default_factory=dict)
    doubles: dict[str, float] = field(default_factory=dict)
    refs: dict[str, list[tuple[str, str]]] = field(default_factory=dict)
    children: dict[str, list[_PmiEntity]] = field(default_factory=dict)

    @property
    def short_kind(self) -> str:
        tail = self.type_name.rsplit(".", 1)[-1]
        return tail[3:] if tail.startswith(("Gdt", "Geo")) else tail

    @property
    def object_name(self) -> str:
        return self.strings.get("ObjectName") or self.strings.get("Name", "")

    def identified_children(self, section: str) -> Iterator[tuple[str, _PmiEntity]]:
        # A complete DimXpert list stores IDs in a parallel table of (ID, type).
        # Partial lists may contain external references, so don't guess their order.
        children = self.children.get(section, [])
        refs = self.refs.get(section, [])
        aligned = len(refs) == len(children) == len({key for key, _ in refs}) and all(
            key and matching_assembly(ref_type, child.type_name, child.assembly) is not None
            and child.strings.get("Id", key) == key
            for (key, ref_type), child in zip(refs, children)
        )
        for index, child in enumerate(children):
            ref_id = refs[index][0] if aligned else ""
            yield ref_id or child.strings.get("Id", ""), child


def _feature_index(root: _PmiEntity) -> dict[str, _PmiEntity | None]:
    """Keep table constraints even when a feature can only be identified by its inline ID."""
    declarations = {}
    for key, ref in root.refs.get("Features", []):
        declarations[key] = ref if key not in declarations else None
    features = {}
    for fid, feature in root.identified_children("Features"):
        if not fid:
            continue
        ref = declarations.get(fid, feature.type_name)
        assembly = matching_assembly(ref, feature.type_name, feature.assembly) if ref else None
        if fid in features or assembly is None:
            features[fid] = None
        else:
            features[fid] = feature if feature.assembly == assembly else replace(feature, assembly=assembly)
    return features


class _DotNetReader:
    """Self-describing .NET BinaryWriter reader for PrizMetrik DimXpert streams."""

    def __init__(self, data: bytes, pos: int) -> None:
        self.data = data
        self.pos = pos

    def _need(self, n: int) -> None:
        if self.pos + n > len(self.data):
            raise ValueError(f"Unexpected EOF at {self.pos}")

    def read_str(self) -> str:
        n = 0
        shift = 0
        while True:
            self._need(1)
            b = self.data[self.pos]
            self.pos += 1
            n |= (b & 0x7F) << shift
            if b < 0x80:
                break
            shift += 7
            if shift > 28:
                raise ValueError("Invalid 7-bit string length")
        self._need(n)
        s = self.data[self.pos : self.pos + n].decode("utf-8", errors="replace")
        self.pos += n
        return s

    def peek_str(self) -> str:
        saved = self.pos
        try:
            return self.read_str()
        finally:
            self.pos = saved

    def read_i32(self) -> int:
        self._need(4)
        v = struct.unpack_from("<i", self.data, self.pos)[0]
        self.pos += 4
        return v

    def read_f64(self) -> float:
        self._need(8)
        v = struct.unpack_from("<d", self.data, self.pos)[0]
        self.pos += 8
        return v

    def read_entity(self) -> _PmiEntity:
        marker = self.read_str()
        if marker != "Entity":
            raise ValueError(f"Expected 'Entity', got {marker!r}")
        ent = _PmiEntity(self.read_str(), self.read_str(), self.read_i32())
        while (sec := self.read_str()) != "EndEntity":
            count = self.read_i32()
            if count < 0:
                raise ValueError(f"Negative count in {sec}")
            if sec == "Strings":
                ent.strings = {self.read_str(): self.read_str() for _ in range(count)}
                if self.read_str() != "EndStrings":
                    raise ValueError("Expected EndStrings")
            elif sec == "Integers":
                ent.integers = {self.read_str(): self.read_i32() for _ in range(count)}
                if self.read_str() != "EndIntegers":
                    raise ValueError("Expected EndIntegers")
            elif sec == "Doubles":
                ent.doubles = {self.read_str(): self.read_f64() for _ in range(count)}
                if self.read_str() != "EndDoubles":
                    raise ValueError("Expected EndDoubles")
            elif sec in DIMXPERT_LIST_SECTIONS:
                ent.refs[sec] = [(self.read_str(), self.read_str()) for _ in range(count)]
                end_tag = f"End{sec}"
                kids: list[_PmiEntity] = []
                while self.peek_str() != end_tag:
                    kids.append(self.read_entity())
                self.read_str()  # consume End<sec>
                ent.children[sec] = kids
            else:
                raise ValueError(f"Unknown DimXpert section {sec!r}")
        return ent


def extract_dimxpert_pmi(
    container: Container, *, entities: list[dict[str, Any]] | None = None
) -> list[dict[str, Any]]:
    """Extract DimXpert PMI features and annotations from SWIFT/Config*-Schema* streams."""
    schemas: list[dict[str, Any]] = []
    for blob in container.blobs:
        if not blob.name.startswith("SWIFT/"):
            continue
        idx = blob.data.find(DIMXPERT_ROOT_SIG)
        if idx == -1:
            continue
        reader = _DotNetReader(blob.data, idx)
        try:
            root = reader.read_entity()
        except ValueError as exc:
            if entities is not None:
                entities.append({"stream": blob.name, "offset": idx, "error": str(exc)})
            continue
        if entities is not None:
            entities.append({"stream": blob.name, "offset": idx, "end": reader.pos, "root": asdict(root)})

        features = _feature_index(root)

        ann_out: list[dict[str, Any]] = []
        for aid, a in root.identified_children("Annotations"):
            target_names = []
            for fid, ref_type in a.refs.get("Features", []):
                target = features.get(fid)
                if target and matching_assembly(ref_type, target.type_name, target.assembly) is not None:
                    target_names.append(target.object_name or fid)
                else:
                    target_names.append(fid)
            ann_out.append(
                {
                    "id": aid,
                    "kind": a.short_kind,
                    "name": a.object_name,
                    "features": target_names,
                    "tolerance": a.doubles.get("Tolerance"),
                    "plus_tol": a.doubles.get("PlusTolerance"),
                    "minus_tol": a.doubles.get("MinusTolerance"),
                    "datum_label": (
                        a.strings.get("DatumIdentifier")
                        or a.strings.get("Label")
                        or a.strings.get("DatumLabel")
                    ),
                }
            )

        schemas.append(
            {
                "stream": blob.name,
                "feature_count": len(root.children.get("Features", [])),
                "annotation_count": len(ann_out),
                "annotations": ann_out,
            }
        )
    return schemas


def _note_key(text: str) -> str:
    # Keep punctuation, including hyphens. Formatting is removed on a comparison copy.
    return " ".join(re.sub(r"</?FONT\b[^>]*>", "", text, flags=re.I).split())


def corroborated_notes(container: Container, xml_notes: set[str], existing: list[dict]) -> list[dict]:
    """Recover numbered general notes stored via MFC class references.

    Require a complete XML Note match. Do not promote arbitrary untyped CStrings or
    try to reconstruct a missing object ID from adjacency.
    """
    keys = {_note_key(t) for t in xml_notes}
    keys.difference_update(_note_key(n["text"]) for n in existing)
    if not keys:
        return []
    found = {}
    for row in iter_feature_strings(container):
        text = row.get("text", "").strip()
        if not text or "\x00" in text:
            continue
        plain = re.sub(r"</?FONT\b[^>]*>", "", text, flags=re.I)
        if not re.match(r"^(?:(?:GENERAL\s+)?NOTES?\b|技术要求|技术说明)", plain, re.I):
            continue
        if not re.search(r"(?m)^\s*1[.、）)](?!\d)\s*\S", plain):
            continue
        key = _note_key(text)
        if key not in keys:
            continue
        item = found.setdefault((row["stream"], text), {
            "stream": row["stream"], "kind": "3D Note (XML + CString)", "text": text, "offsets": [],
        })
        item["offsets"].append(row["offset"])
    return list(found.values())
