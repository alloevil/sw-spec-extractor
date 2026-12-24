"""SolidWorks summary, custom properties, configurations, materials, and embeddings (MIT)."""

from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
import zlib
from typing import Any

import olefile

from .container import Container

NS_SW = "http://www.solidworks.com/sw2003/schema"


def _parse_xml_bytes(raw: bytes | None) -> ET.Element | None:
    if not raw:
        return None
    idx = raw.find(b"<")
    if idx == -1:
        return None
    try:
        return ET.fromstring(raw[idx:])
    except ET.ParseError:
        return None


def _local_tag(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _parse_property_section_xml(root: ET.Element | None) -> list[dict[str, Any]]:
    """Parse SolidWorks custom.xml / Config-*-Properties.xml UserDefinedProperties."""
    if root is None:
        return []
    user_entries: dict[int, dict[str, Any]] = {}
    linked_exprs: dict[int, str] = {}

    for section in root.iter():
        if _local_tag(section.tag) != "propertySection":
            continue
        sec_name = section.attrib.get("name", "")
        if sec_name != "UserDefinedProperties":
            continue
        for prop in list(section):
            if _local_tag(prop.tag) != "property":
                continue
            pid_str = prop.attrib.get("pid", "")
            if not pid_str.isdigit():
                continue
            pid = int(pid_str)
            if pid == 1:
                continue  # codepage entry
            name = prop.attrib.get("name", "")
            val = ""
            val_type = None
            fp_val = None
            for child in list(prop):
                lt = _local_tag(child.tag)
                if lt == "FPVals":
                    for sub in list(child):
                        if sub.text is not None:
                            fp_val = sub.text
                else:
                    val_type = lt
                    val = child.text or ""
            if name:
                user_entries[pid] = {
                    "name": name,
                    "value": fp_val if fp_val is not None else val,
                    "raw_value": val,
                    "type": val_type,
                    "expression": None,
                }
            elif pid >= (1 << 24):
                linked_exprs[pid - (1 << 24)] = val

    for pid, expr in linked_exprs.items():
        if pid in user_entries:
            user_entries[pid]["expression"] = expr
    return list(user_entries.values())


def _parse_sw_info_xml(container: Container) -> dict[str, str]:
    blob = container.get("docProps/ISolidWorksInformation.xml")
    root = _parse_xml_bytes(blob.data if blob else None)
    if root is None:
        return {}
    out: dict[str, str] = {}
    for prop in root.iter():
        if _local_tag(prop.tag) != "property":
            continue
        name = prop.attrib.get("name", "")
        if not name:
            continue
        for child in list(prop):
            if child.text is not None:
                out[name] = child.text
                break
    return out


def _parse_core_xml(container: Container) -> dict[str, str]:
    blob = container.get("docProps/core.xml")
    root = _parse_xml_bytes(blob.data if blob else None)
    if root is None:
        return {}
    out: dict[str, str] = {}
    for elem in root.iter():
        lt = _local_tag(elem.tag)
        if elem.text and lt in ("created", "modified", "lastModifiedBy", "creator"):
            out[lt] = elem.text.strip()
    return out


def _parse_materials_xml(container: Container) -> dict[str, dict[str, Any]]:
    blob = container.get("swXmlContents/MATERIALTREE")
    if blob is None:
        return {}
    raw = blob.data
    if b"\x00<\x00" in raw[:64] or raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            text = raw.decode("utf-16-le", errors="replace").lstrip("\ufeff")
            idx = text.find("<")
            root = ET.fromstring(text[idx:]) if idx != -1 else None
        except ET.ParseError:
            root = None
    else:
        root = _parse_xml_bytes(raw)
    if root is None:
        return {}

    mat_catalog: dict[str, dict[str, Any]] = {}
    for mat_node in root.iter():
        if _local_tag(mat_node.tag) != "material":
            continue
        raw_name = mat_node.attrib.get("name", "")
        if not raw_name:
            continue
        mat_id = mat_node.attrib.get("matid", "")
        parts = raw_name.split("|")
        db_name = parts[0] if len(parts) >= 2 else mat_node.attrib.get("database", "")
        short_name = parts[-1]
        phys: dict[str, dict[str, str]] = {}
        for p in mat_node.iter():
            tag = _local_tag(p.tag)
            if tag in ("EX", "NUXY", "GXY", "ALPX", "DENS", "KX", "C", "SIGXT", "SIGYLD"):
                phys[tag] = {
                    "display_name": p.attrib.get("displayname", tag),
                    "value": p.attrib.get("value", ""),
                }
        entry = {
            "name": short_name,
            "database": db_name,
            "physical_properties": phys,
        }
        mat_catalog[raw_name] = entry
        if mat_id:
            mat_catalog[f"{raw_name}|{mat_id}"] = entry

    materials: dict[str, dict[str, Any]] = {}
    for cfg_node in root.iter():
        if _local_tag(cfg_node.tag).lower() != "configuration":
            continue
        cfg_name = cfg_node.attrib.get("name") or cfg_node.attrib.get("Name") or ""
        mat_ref = cfg_node.attrib.get("material", "")
        if cfg_name and mat_ref:
            if mat_ref in mat_catalog:
                materials[cfg_name] = mat_catalog[mat_ref]
            else:
                ref_parts = mat_ref.split("|")
                materials[cfg_name] = {
                    "name": ref_parts[1] if len(ref_parts) >= 2 else mat_ref,
                    "database": ref_parts[0] if len(ref_parts) >= 2 else "",
                    "physical_properties": {},
                }
    return materials


def _parse_mass_prop(raw: str | None) -> dict[str, Any] | None:
    if not raw:
        return None
    parts = [p.strip() for p in raw.split(",")]
    try:
        vals = [float(p) for p in parts]
    except ValueError:
        return None
    if len(vals) < 12:
        return None
    return {
        "center_of_gravity_m": vals[0:3],
        "volume_m3": vals[3],
        "surface_area_m2": vals[4],
        "mass_kg": vals[5],
        "inertia_kg_m2": vals[6:12],
    }


def _extract_cfb_extras(raw_bytes: bytes) -> dict[str, Any]:
    """Extract legacy OLE2 summary metadata and embedded Office packages."""
    summary: dict[str, str] = {}
    embeddings: list[dict[str, Any]] = []
    with olefile.OleFileIO(io.BytesIO(raw_bytes)) as ole:
        meta = ole.get_metadata()
        for k in (
            "title",
            "subject",
            "author",
            "keywords",
            "comments",
            "last_saved_by",
            "create_time",
            "last_saved_time",
        ):
            val = getattr(meta, k, None)
            if val not in (None, b"", ""):
                summary[k] = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)

        for entry in ole.listdir(streams=True, storages=False):
            stream_name = "/".join(entry)
            if stream_name.endswith("Package"):
                pkg = ole.openstream(entry).read()
                item: dict[str, Any] = {"stream": stream_name, "size_bytes": len(pkg)}
                if pkg.startswith(b"PK\x03\x04"):
                    with zipfile.ZipFile(io.BytesIO(pkg)) as zf:
                        item["archive_files"] = zf.namelist()
                        if "xl/sharedStrings.xml" in zf.namelist():
                            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
                            item["excel_strings"] = ["".join(si.itertext()) for si in root]
                embeddings.append(item)
    return {"summary": summary, "embeddings": embeddings}


def read_properties(container: Container, raw_bytes: bytes | None = None) -> dict[str, Any]:
    """Read summary, custom properties, configurations, materials, and embeddings."""
    sw_info = _parse_sw_info_xml(container)
    core = _parse_core_xml(container)

    summary_map = {
        "title": "SW-Title",
        "subject": "SW-Subject",
        "author": "SW-Author",
        "keywords": "SW-Keywords",
        "comments": "SW-Comments",
    }
    summary = {k: sw_info[v] for k, v in summary_map.items() if sw_info.get(v)}

    custom_blob = container.get("docProps/custom.xml")
    custom_props = _parse_property_section_xml(_parse_xml_bytes(custom_blob.data if custom_blob else None))

    # Configuration list from swXmlContents/Features (or Features__ZLB in CFB)
    feat_blob = container.get("swXmlContents/Features")
    feat_raw = feat_blob.data if feat_blob else None
    if feat_raw is None:
        zlb_blob = container.get("swXmlContents/Features__ZLB")
        if zlb_blob and len(zlb_blob.data) > 24:
            try:
                feat_raw = zlib.decompress(zlb_blob.data[24:])
            except zlib.error:
                feat_raw = None

    feat_root = _parse_xml_bytes(feat_raw)
    materials = _parse_materials_xml(container)
    configurations: list[dict[str, Any]] = []
    if feat_root is not None:
        for cfg in feat_root.iter(f"{{{NS_SW}}}swConfiguration"):
            cid = cfg.attrib.get("swID", "")
            cname = cfg.attrib.get("swName", "")
            if not cid.isdigit():
                continue
            cfg_blob = container.get(f"docProps/Config-{cid}-Properties.xml")
            cfg_props = _parse_property_section_xml(
                _parse_xml_bytes(cfg_blob.data if cfg_blob else None)
            )
            configurations.append(
                {
                    "id": int(cid),
                    "name": cname,
                    "has_saved_geometry": container.get(f"Contents/Config-{cid}-Partition") is not None,
                    "material": materials.get(cname),
                    "mass": _parse_mass_prop(sw_info.get(f"SW-MassProp-Config-{cid}")),
                    "custom_properties": cfg_props,
                }
            )

    embeddings: list[dict[str, Any]] = []
    if container.kind == "cfb" and raw_bytes is not None:
        cfb = _extract_cfb_extras(raw_bytes)
        if not summary and cfb["summary"]:
            summary = cfb["summary"]
        embeddings = cfb["embeddings"]

    return {
        "summary": summary,
        "dates": core,
        "sw_info": {k: v for k, v in sw_info.items() if not k.startswith("SW-MassProp-")},
        "custom_properties": custom_props,
        "configurations": configurations,
        "embeddings": embeddings,
    }
