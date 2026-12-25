"""Checks for the pinned corpus. No network access or reference updates here."""

from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import xml.etree.ElementTree as ET
from collections import Counter

from sw_spec_extractor import parse_container_bytes

FIELDS = ("id", "kind", "name", "features", "tolerance", "plus_tol", "minus_tol", "datum_label")


def digest(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()


def snapshot(raw, analysis=None):
    """Each field group has a separate fingerprint. Changes require a reviewed diff."""
    result = {key: digest(value) for key, value in raw.items() if key not in ("file", "sha256")}
    if analysis is not None:
        for key in ("notes_3d", "technical_requirements", "pmi_semantic_db", "drawing"):
            if key in analysis:
                result["analysis." + key] = digest(analysis[key])
    return result


def _read_string(data, p):
    if not data.startswith(b"\xff\xfe\xff", p):
        raise ValueError(f"missing string at {p}")
    p += 3
    n = data[p]
    p += 1
    if n == 255:
        n, = struct.unpack_from("<H", data, p)
        p += 2
        if n == 65535:
            n, = struct.unpack_from("<I", data, p)
            p += 4
    end = p + 2 * n
    if end > len(data):
        raise ValueError(f"truncated string at {p}")
    return end, data[p:end].decode("utf-16-le")


def display_index(data):
    """Start at operation headers. Locate the next string without assuming a fixed offset."""
    for m in re.finditer(rb"[\x12\x13]\0\0\0", data):
        start = m.start() - 4
        if start < 0 or start + 36 >= len(data):
            continue
        kind = data[start + 4]
        marker = data.find(b"\xff\xfe\xff", start + 36, start + 200)
        if marker < 0:
            continue
        flag, = struct.unpack_from("<I", data, start + 32)
        if flag not in (0, 1):
            continue
        if marker - start not in ((48, 82, 154) if kind == 18 else (52, 86, 158)):
            # A novel layout with a plausible opcode must trigger review.
            code, = struct.unpack_from("<I", data, start)
            if 120 <= code < 10000:
                raise ValueError(f"unrecognized display layout at {start}, header size {marker-start}")
            continue
        xyz = struct.unpack_from("<ddd", data, start + 8)
        end, first = _read_string(data, marker)
        if kind == 19:
            end, second = _read_string(data, end)
            yield (start, end, *xyz, first, second)
        else:
            yield (start, end, *xyz, first)


def check_xml(doc, raw, errors, counts):
    keywords = doc.get("swXmlContents/KeyWords")
    if not keywords:
        return
    for stream in raw["xml_streams"]:
        if stream.get("error"):
            errors.append(f"XML decode failure in {stream['stream']}")
    source = ET.fromstring(keywords.data[keywords.data.index(b"<"):])
    stream, = [s for s in raw["xml_streams"] if s["stream"] == keywords.name]
    for tag in ("Note", "Dimension", "Cell"):
        values = [(n.attrib, n.text) for n in source.iter(tag)]
        observed = [(n["attributes"], n["text"]) for n in stream["nodes"] if n["tag"] == tag]
        if values != observed:
            errors.append(f"XML {tag} inventory differs")
        counts["xml_" + tag.lower() + "s"] = len(values)


def annotation_index(data):
    """The 11 NIST models use short ASCII IDs and types in a parallel SWIFT table."""
    p = data.index(b"\x0bAnnotations") + 12
    count, = struct.unpack_from("<I", data, p)
    p += 4

    def token():
        nonlocal p
        n = data[p]
        if not 0 < n < 128:
            raise ValueError(f"unexpected SWIFT token at {p}")
        p += 1 + n
        return data[p-n:p].decode("ascii")

    return [(token(), token().split(",")[0].split(".")[-1].removeprefix("Gdt")) for _ in range(count)]


def check_properties(doc, raw, errors, counts):
    """Cross-check XML values and the separate property name dictionary."""
    blob = doc.get("docProps/custom.xml")
    section = None
    if blob:
        root = ET.fromstring(blob.data)
        section = root.find(".//propertySection[@name='UserDefinedProperties']")
    props = raw["custom_properties"]
    if section is None:
        if props:
            errors.append("custom properties without a matching XML section")
        return
    values = [(p.get("name"), p[0].text or "") for p in section.findall("property")
              if p.get("name") and p.get("pid") != "1"]
    names = [p.get("name") for p in section.findall("propertyNameDictionaryElement") if p.get("name")]
    if Counter(names) != Counter(p["name"] for p in props):
        errors.append("custom property name dictionary differs")
    if values != [(p["name"], p["raw_value"]) for p in props]:
        errors.append("custom property raw values differ")
    counts["custom_properties"] = len(props)


def check_structure(data, raw, errors, counts, review):
    # The scanners share container decoding. The separate directory checks decoded bytes.
    doc = parse_container_bytes(data)
    if data:
        audit = raw["stream_audit"]
        if audit["status"] != "verified" or audit.get("verified") != len(raw["streams"]):
            errors.append("unverified stream inventory")
        counts["verified_streams"] = audit.get("verified", 0)
    check_xml(doc, raw, errors, counts)
    check_properties(doc, raw, errors, counts)
    display = doc.get("Contents/DisplayLists").data
    records = list(display_index(display))
    expected = [r for r in records if len(r) == 6]
    symbols = [(s["offset"], s["end"], s["x_m"], s["y_m"], s["z_m"], s["family"], s["symbol"])
               for s in raw["display_symbols"]]
    if symbols != [r for r in records if len(r) == 7]:
        errors.append("display symbol mismatch")
    counts["display_symbols"] = len(symbols)
    rows = raw["display_records"]
    if any(r["stream"] != "Contents/DisplayLists" for r in rows):
        errors.append("display record stream differs")
    actual = [(r["offset"], r["end"], r["x_m"], r["y_m"], r["z_m"], r["text"]) for r in rows]
    if actual != expected:
        first = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                     min(len(expected), len(actual)))
        errors.append(f"DisplayLists row {first} differs (found {len(actual)}, expected {len(expected)})")
    if raw["doc_type"] == "drawing":
        counts["view_texts_assigned"] = sum("sheet_index_offset" in r for r in rows)
        sheets = len(raw["sheet_names"])
        previews = sum(bool(re.fullmatch(r"Images/Sheet_\d+", b.name)) for b in doc.blobs)
        if sheets != previews:
            review.append("source.sheet_preview_count")
        visible = [r for r in rows if r["text"].strip()]
        counts.update(drawings=1, sheets=sheets, sheet_previews=previews, drawing_records=len(rows),
                      nonblank_drawing_records=len(visible),
                      unassigned=sum(r["sheet_name"] is None for r in visible))
    else:
        schema, = raw["dimxpert_pmi"]
        annotations = schema["annotations"]
        swift, = [b for b in doc.blobs if b.name.startswith("SWIFT/") and b"\x0bAnnotations" in b.data]
        if annotation_index(swift.data) != [(a["id"], a["kind"]) for a in annotations]:
            errors.append("SWIFT annotation ID/type table differs")
        labels = re.findall(rb"DatumIdentifier\x01([A-Z])", swift.data)
        if [s.decode() for s in labels] != [a["datum_label"] for a in annotations if a["datum_label"]]:
            errors.append("SWIFT datum identifiers differ")
        counts.update(parts=1, annotations=len(annotations), datums=len(labels),
                      feature_links=sum(len(a["features"]) for a in annotations),
                      part_display_records=len(rows),
                      transformed_texts=sum("transform" in r for r in rows),
                      undecodable_string_prefixes=sum("error" in r for r in raw["feature_strings"]))
    if any("error" in s for s in raw["dimxpert_entities"]):
        errors.append("unreadable DimXpert entity")
    for stream in raw["embedded_objects"]:
        if any("error" in obj for obj in stream["frames"] + stream["references"]):
            errors.append("incomplete object reference")


def check_fields(raw, baseline, errors):
    for schema in raw["dimxpert_pmi"]:
        rows = schema["annotations"]
        # Check projection against the parsed tree before applying the historical snapshot.
        root = raw["dimxpert_entities"][0]["root"]
        features = {fid: child["strings"]["ObjectName"] for (fid, _), child in zip(
            root["refs"]["Features"], root["children"]["Features"], strict=True)}
        for row, node in zip(rows, root["children"]["Annotations"], strict=True):
            if row["features"] != [features[fid] for fid, _ in node["refs"].get("Features", [])]:
                errors.append(f"feature link mismatch for {row['id']}")
            if row["name"] != node["strings"]["ObjectName"]:
                errors.append(f"object name mismatch for {row['id']}")
            for key, field in (("tolerance", "Tolerance"), ("plus_tol", "PlusTolerance"),
                               ("minus_tol", "MinusTolerance")):
                if row[key] != node["doubles"].get(field):
                    errors.append(f"{field} mismatch for {row['id']}")
        expected = baseline["pmi"]
        if schema["annotation_count"] != len(rows) or len(rows) != len(expected):
            errors.append("PMI annotation count changed")
        for i, (row, values) in enumerate(zip(rows, expected)):
            for k, v in zip(FIELDS, values, strict=True):
                if row[k] != v:
                    errors.append(f"PMI row {i} ({values[0]}) {k}: {v!r} -> {row[k]!r}")


def check_analysis(analysis, baseline, errors, counts):
    if "drawing" not in analysis:
        return
    drawing = analysis["drawing"]
    # The 66 historical selections are regression examples, not a complete label set.
    expected = Counter((r["sheet"], r["text_sha256"]) for r in baseline["blocks"])
    actual = Counter((r["sheet_name"], digest(r["text"])) for r in drawing["spec_candidates"])
    unified = Counter((r["sheet_name"], digest(r["text"])) for r in analysis["technical_requirements"]
                      if r["source"] == "2D Drawing Spec Block")
    counts["historical_blocks_matched"] = sum((actual & expected).values())
    if actual != expected or unified != expected:
        errors.append("historical block text, sheet or multiplicity changed")


def clause_hashes(text):
    """Compare prose against numbered PDF clauses. Never change the extraction output."""
    plain = re.sub(r"<[^>]+>", "", text)
    chunks = re.split(r"(?m)^\s*(\d+)\.(?!\d)", plain)
    return [(int(n), digest("".join(body.split()))) for n, body in zip(chunks[1::2], chunks[2::2])]


def check_view_pages(raw, ref, report):
    """PDF page prefixes for LC1/2 and independently read sheet images for CN6."""
    for page, (count, expected) in ref["views"].items():
        rows = [r for r in raw["display_records"] if r["sheet_name"] == page and "sheet_index_offset" in r]
        if len(rows) != count or "".join("".join(r["text"].split()) for r in rows) != expected:
            report["errors"].append(f"view text differs on {page}")
        report.setdefault("view_text_counts", {})[page] = len(rows)


def check_frame(raw, ref, report):
    frames = ref["embedded_frame"]
    stream, = [s for s in raw["embedded_objects"] if s["stream"] == ref["stream"]]
    obj, = [f for f in stream["frames"] if f["id"] == frames["id"]]
    links = [link["string_offset"] for link in stream["references"] if link["frame_offset"] == obj["offset"]]
    items = [[item["family"], item["symbol"]] if item["type"] == 19 else item["text"]
             for item in obj["items"]]
    if items != frames["items"] or links != ref["offsets"]:
        report["errors"].append("embedded frame contents or source references differ")
    else:
        report["counts"]["verified_frames"] = 1
        report["counts"]["verified_object_refs"] = len(links)
        report["frame"] = {"id": obj["id"], "offset": obj["offset"], "items": items}


def check_pdf(raw, analysis, ref, report):
    counts, errors, review = report["counts"], report["errors"], report["review"]
    counts["pdf_spot_checks"] = 1
    report["pdf"] = ref["url"]
    if raw["doc_type"] == "drawing":
        rows = [r for r in raw["display_records"] if r["sheet_name"] == "Sheet1"]
        if len(raw["sheet_names"]) != ref["pages"]:
            errors.append("PDF page count differs")
        # Verify the two records separately. The observed relation is a human reference.
        texts = [r["text"].strip() for r in rows]
        for phrase in ref["phrases"]:
            if phrase not in texts:
                errors.append(f"PDF Sheet1 text missing: {phrase!r}")
        report["finish_offsets"] = [r["offset"] for r in rows if r["text"].strip() in ref["finish"]]
        if analysis is not None:
            if not any(r.get("sheet_name") == "Sheet1" and
                       all(s in r["text"].splitlines() for s in ref["finish"])
                       for r in analysis["technical_requirements"]):
                review.append("analysis.finish_pair_absent")
        return

    rows = raw["dimxpert_pmi"][0]["annotations"]
    counts["pdf_tolerances_checked"] = len(ref["tolerances"])
    items = sorted(raw["display_records"] + raw["display_symbols"], key=lambda t: t["offset"])
    for label in ref["datums"]:
        if not any(a["datum_label"] == label for a in rows):
            errors.append(f"PDF datum {label} missing")
    for kind, value in ref["tolerances"]:
        mm = value * (25.4 if ref["unit"] == "in" else 1)
        if not any(a["kind"] == kind and a["tolerance"] is not None and
                   math.isclose(a["tolerance"], mm, abs_tol=1e-9) for a in rows):
            # Keep visible evidence distinct from a missing structured PMI association.
            code = {"LineProfile": "LPROF", "Flatness": "FLAT"}.get(kind)
            hits = [(a["offset"], b["offset"]) for a, b in zip(items, items[1:])
                    if a.get("family") == "GTOL" and a.get("symbol") == code
                    and b.get("text") == str(value)]
            if not code or not hits:
                errors.append(f"missing PDF tolerance {kind} {value} in both representations")
            else:
                counts["pdf_display_only"] = counts.get("pdf_display_only", 0) + 1
                report.setdefault("display_only", []).append({"kind": kind, "value": value, "offsets": hits})
            review.append(f"pmi.{kind}_{value}")
        else:
            counts["pdf_tolerances_found"] = counts.get("pdf_tolerances_found", 0) + 1
    if "clauses" not in ref:
        return
    # Offsets were located in the native files, clause digests came from the PDF.
    records = [r for r in raw["feature_strings"]
               if r["stream"] == ref["stream"] and r["offset"] in ref["offsets"]]
    report["note_offsets"] = [r["offset"] for r in records]
    if report["note_offsets"] != ref["offsets"]:
        errors.append("native note occurrences missing")
        return
    expected = list(enumerate(ref["clauses"], 1))
    for rec in records:
        observed = clause_hashes(rec["text"])
        if [i for i, _ in observed] != [i for i, _ in expected]:
            errors.append(f"PDF clause numbering differs at {rec['offset']}")
            return
        for a, b in zip(observed, expected):
            if a != b and f"source.clause_{a[0]}" not in review:
                review.append(f"source.clause_{a[0]}")
    counts["pdf_numbered_clauses"] = len(expected)
    counts["pdf_matching_prose"] = len(expected) - sum(s.startswith("source.clause_") for s in review)
    if "embedded_frame" in ref:
        check_frame(raw, ref, report)
    if analysis is not None and not any(
        n["text"] == records[0]["text"].strip() for n in analysis["notes_3d"]
    ):
        review.append("analysis.general_notes_absent")
        counts["clauses_absent_in_notes_view"] = len(expected)


def check_case(data, raw, analysis, baseline, reference):
    report = {"errors": [], "review": [], "counts": {}}
    errors, review, counts = report["errors"], report["review"], report["counts"]
    if "technical_requirements" in raw or "drawing" in raw:
        errors.append("candidate output leaked into extraction")
    check_structure(data, raw, errors, counts, review)
    check_fields(raw, baseline, errors)
    actual = snapshot(raw, analysis)
    expected = {k: v for k, v in baseline["snapshot"].items()
                if analysis is not None or not k.startswith("analysis.")}
    for k in sorted(actual.keys() | expected.keys()):
        if actual.get(k) != expected.get(k):
            errors.append(f"changed field group: {k}")
            report.setdefault("changed_groups", {})[k] = {
                "baseline": expected.get(k), "observed": actual.get(k),
            }
    if analysis is not None:
        for field in ("custom_properties", "configurations", "dimxpert_pmi"):
            if analysis[field] != raw[field]:
                errors.append(f"analysis changed {field}")
        check_analysis(analysis, baseline, errors, counts)
    if counts.get("unassigned"):
        review.append("source.unassigned_sheet")
    if reference and "views" in reference:
        check_view_pages(raw, reference, report)
    if reference and "url" in reference:
        check_pdf(raw, analysis, reference, report)
    else:
        counts["without_pdf_reference"] = 1
    known = {k for k in baseline["review"] if analysis is not None or not k.startswith("analysis.")}
    for issue in sorted(set(review) - known):
        errors.append(f"new discrepancy: {issue}")
    for issue in sorted(known - set(review)):
        errors.append(f"recheck resolved discrepancy: {issue}")
    return report
