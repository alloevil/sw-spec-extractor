"""Verify every addition to the frozen output contract without editing old hashes."""

from __future__ import annotations

import json
import re
import struct
from collections import Counter
from pathlib import Path

from cad.checks import _read_string, check_pdf
from cad.drawing_checks import check_drawing_sources, expected_drawing
from cad.pdf_labels import selected
from cad.precision import check_boundary, precision_evidence
from cad.preview_audit import audit_previews
from cad.projection_checks import expected_layers
from cad.source_checks import expected_sources
from sw_spec_extractor import parse_container_bytes

LABELS = json.loads(Path(__file__).with_name("lc_labels.json").read_text(encoding="utf-8"))
GTOL = re.compile(b"<\\x00G\\x00T\\x00O\\x00L\\x00-\\x00(?:[A-Z0-9_]\\x00)+>\\x00")


# Inventory supported GD&T names separately from the production classifier.
_DIAGNOSTIC_NAMES = {
    "Line Profile",
    "Surface Profile",
    "Composite Surface Profile",
    "Composite Line Profile",
    "Flatness",
    "Straightness",
    "Parallelism",
    "Position",
    "Perpendicularity",
    "Angularity",
    "Circularity",
    "Cylindricity",
    "Symmetry",
    "Concentricity",
    "Circular Runout",
    "Total Runout",
    "CircularRunout",
    "TotalRunout",
}


def _diagnostics(buf):
    for mark in re.finditer(b"\xff\xfe\xff", buf):
        try:
            end, text = _read_string(buf, mark.start())
        except (ValueError, IndexError, struct.error):
            continue
        name = text.rstrip("0123456789")
        severity, sep, message = text.partition(": ")
        if (name != text and name in _DIAGNOSTIC_NAMES) or (
            severity in ("Warning", "Error") and sep and message
        ):
            yield {"offset": mark.start(), "end": end, "text": text}


def check_frames(data, raw, errors):
    sources = raw["swift_prefix"]
    if [(s["stream"], s["root_offset"]) for s in sources] != [
        (e["stream"], e["offset"]) for e in raw["dimxpert_entities"]
    ]:
        errors.append("SWIFT prefix boundaries differ")
    if not sources:
        return 0
    container = parse_container_bytes(data)
    count = 0
    for source in sources:
        buf = container.get(source["stream"]).data[: source["root_offset"]]
        # Locate literal UTF-16 symbol payloads instead of scanning CString headers.
        expected = [(m.start() - 4, m[0].decode("utf-16le")[6:-1]) for m in GTOL.finditer(buf)]
        if [(f["offset"], f["symbol"]) for f in source["frames"]] != expected:
            errors.append("SWIFT symbol inventory changed")
        if source["diagnostics"] != list(_diagnostics(buf)):
            errors.append("SWIFT diagnostic inventory changed")
        for f in source["frames"]:
            count += 1
            if "error" in f:
                errors.append(f"unsupported SWIFT frame at {f['offset']}")
                continue
            tokens = []
            for v in f["values"]:
                if not 0 < v["offset"] < len(buf) or v["flag"] != buf[v["offset"] - 1]:
                    errors.append(f"wrong SWIFT flag at {v['offset']}")
                tokens.extend([v, v["modifier"]])
                tokens.extend(v[k] for k in ("projected", "unequal") if k in v)
            for d in f["datums"]:
                tokens.extend(d.get("members", [d]))
                tokens.extend(d["modifiers"])
            if len(f["values"]) != 2 or len(f["datums"]) != 3 or f["end"] > len(buf):
                errors.append("incomplete SWIFT frame")
                continue
            # The last datum is followed by a zero modifier count (if none)
            # and four reserved bytes. Check the exact exclusive boundary.
            footer = bytes(4 if f["datums"][-1]["modifiers"] else 6)
            if f["end"] != tokens[-1]["end"] + len(footer) or not buf.startswith(footer, tokens[-1]["end"]):
                errors.append(f"wrong SWIFT frame end at {f['offset']}")
            starts = [m.start() for m in re.compile(b"\xff\xfe\xff").finditer(buf, f["offset"], f["end"])]
            if starts != [f["offset"], *(t["offset"] for t in tokens)]:
                errors.append(f"incomplete SWIFT token inventory at {f['offset']}")
            last = f["offset"]
            for t in tokens:
                if not last < t["offset"] < t["end"] <= f["end"] or (
                    _read_string(buf, t["offset"]) != (t["end"], t["text"])
                ):
                    errors.append(f"changed SWIFT token at {t['offset']}")
                last = t["end"] - 1
    return count


def check_pdf_population(key, raw, reference, errors):
    label = LABELS[key]
    if label["pdf_sha256"] != reference["sha256"] or len(label["pages"]) != reference["pages"]:
        errors.append("LC PDF source changed")
    expected = Counter(
        (f"Sheet{i}", t) for i, p in enumerate(label["pages"], 1) for t in Counter(p).elements()
    )
    actual = Counter(
        (r["sheet_name"], r["text"].strip()) for r in raw["display_records"] if selected(r["text"].strip())
    )
    if expected != actual:
        errors.append(f"PDF subset missing {expected - actual}, extra {actual - expected}")
    return (expected & actual).total()


def expected_dimensions(raw):
    xml = []
    for s in raw["xml_streams"]:
        if s["stream"] != "swXmlContents/KeyWords":
            continue
        for i, n in enumerate(s["nodes"]):
            if n["tag"] == "Dimension":
                attrs = {} if n["parent"] is None else s["nodes"][n["parent"]]["attributes"]
                xml.append(
                    {
                        "stream": s["stream"],
                        "index": i,
                        "parent": n["parent"],
                        "owner": attrs.get("Name"),
                        "name": n["attributes"].get("Name"),
                        "text": n["text"],
                    }
                )
    return {
        "xml": xml,
        "display": [
            {k: r[k] for k in ("stream", "offset", "end", "text")}
            for r in raw["display_records"]
            if "±" in r["text"]
        ],
    }


def check_sheet_evidence(container, raw, errors):
    return audit_previews(None, container, raw, {"errors": errors, "counts": {}})


def check_open_frame(key, raw, reference, result):
    """Match independent display and SWIFT tokens without asserting object identity."""
    kind, symbol, datums, start, frame_offset = {
        "ctc_02": ("LineProfile", "LPROF", ["A", "B", "C"], 172431, 52576),
        "ftc_10": ("Flatness", "FLAT", [], 148333, 11000),
    }[key]
    (value,) = [str(v) for name, v in reference["tolerances"] if name == kind]
    items = sorted(raw["display_records"] + raw["display_symbols"], key=lambda r: r["offset"])
    tokens = [r for r in items if r["offset"] >= start][:2 + len(datums)]
    (prefix,) = raw["swift_prefix"]
    (frame,) = [f for f in prefix["frames"] if f["offset"] == frame_offset]
    if (
        not tokens or tokens[0]["offset"] != start or tokens[0].get("family") != "GTOL"
        or tokens[0].get("symbol") != symbol or [r.get("text") for r in tokens[1:]] != [value, *datums]
        or frame["symbol"] != symbol or "error" in frame
        or [v["text"] for v in frame["values"]] != [value, ""]
        or [d.get("text") for d in frame["datums"]] != (datums or [""] * 3)
    ):
        result["errors"].append("PDF tolerance, display frame or SWIFT evidence differs")
        return
    result["frame_evidence"] = {
        "kind": kind, "value": value, "datums": datums,
        "display_offsets": [r["offset"] for r in tokens],
        "swift_stream": prefix["stream"], "swift_offset": frame_offset,
        "association_verified": False,
    }


def check_current(key, data, raw, analysis, original, legacy, reference, result):
    errors, counts = result["errors"], result["counts"]
    counts["swift_frames"] = check_frames(data, raw, errors)
    if key in ("ctc_02", "ftc_10"):
        check_open_frame(key, raw, reference, result)
    if raw != {**original, "swift_prefix": raw["swift_prefix"]}:
        errors.append("default raw changed outside SWIFT evidence")
    if key in LABELS:
        counts["pdf_subset_hits"] = check_pdf_population(key, raw, reference, errors)
    if raw["doc_type"] == "drawing":
        container = parse_container_bytes(data)
        sizes = audit_previews(key, container, raw, result)
        layers = expected_layers(key, data, raw, result, container=container)
        sources = expected_sources(key, data, raw, result, container=container)
        counts["projection_layers"] = len(layers)
        counts["material_records"] = len(sources["material_records"])
        counts["source_issues"] = len(sources["issues"])
        if layers:
            result["projection_layers"] = layers
        if sources["issues"]:
            result["source_review"] = sources["issues"]
    if raw["doc_type"] == "drawing" and "url" not in (reference or {}):
        result["coverage"] = {
            "external_pdf": False,
            "native_verified": False,
            "sheets": raw["sheet_names"],
            "preview_sizes": sizes,
        }
        counts["internal_only_preview_headers"] = len(sizes)
        counts["internal_png_payloads"] = len(sizes)
    if raw["doc_type"] == "drawing":
        check_drawing_sources(key, raw, result)
    if raw["doc_type"] == "part":
        precision = precision_evidence(data, original, result)
    if key == "ftc_11":
        dims = expected_dimensions(raw)
        (display,) = [x for x in dims["display"] if x["offset"] == 53543]
        values = {(x["owner"], x["name"]): x["text"] for x in dims["xml"]}
        nominal = (display["text"].strip(), values["Annotations", "TXD3"], values["Sketch1", "D4"])
        if nominal != ("1.92±0.08", "1.92", "1.93"):
            errors.append("changed FTC-11 dimension evidence")
        result["native_review"] = {
            "display_offset": 53543,
            "display": nominal[0],
            "TXD3": nominal[1],
            "Sketch1/D4": nominal[2],
            "same_object_verified": False,
        }
        check_boundary(precision, result["native_review"], errors)
    if analysis is None:
        return
    # Build the entire expected default document from the snapshot-checked
    # original and independent reference observations. No filtering actual output.
    expected = {**legacy, "swift_prefix": raw["swift_prefix"]}
    if raw["doc_type"] == "part":
        expected["dimension_evidence"] = {**expected_dimensions(original), **precision}
    if raw["doc_type"] == "drawing":
        expected["drawing"] = expected_drawing(key, raw, legacy, analysis, result)
        expected["drawing"].update(projection_layers=layers, sources=sources)
    resolved = []
    if key in ("ctc_02", "ftc_11"):
        rows = [
            r
            for r in original["feature_strings"]
            if r["stream"] == reference["stream"] and r["offset"] in reference["offsets"]
        ]
        if len(rows) != 2 or rows[0]["text"] != rows[1]["text"]:
            errors.append("general note source mismatch")
            return
        text = rows[0]["text"].strip()
        fields = {"stream": reference["stream"], "text": text, "offsets": reference["offsets"]}
        kind = "3D Note (XML + CString)"
        expected["notes_3d"] = legacy["notes_3d"] + [{**fields, "kind": kind}]
        expected["technical_requirements"] = legacy["technical_requirements"] + [{**fields, "source": kind}]
        resolved.append("analysis.general_notes_absent")
    if key in LABELS or key == "LC35":
        # LC35 has internal evidence only. Never promote it to PDF coverage.
        pair = reference["finish"] if key in LABELS else ["MACHINED SURFACE FINISHES", "125"]
        matches = [
            r
            for r in original["display_records"]
            if r["sheet_name"] == "Sheet1" and r["text"].strip() in pair
        ]
        if [r["text"].strip() for r in matches] != pair:
            errors.append("finish source mismatch")
            return
        expected["technical_requirements"] = legacy["technical_requirements"] + [
            {
                "source": "Drawing finish pair",
                "stream": "Contents/DisplayLists",
                "sheet_name": "Sheet1",
                "text": "\n".join(pair),
                "offsets": [r["offset"] for r in matches],
            }
        ]
        if key in LABELS:
            resolved.append("analysis.finish_pair_absent")
    if expected != analysis:
        changed = sorted(
            k
            for k in expected.keys() | analysis.keys()
            if k not in expected or k not in analysis or expected[k] != analysis[k]
        )
        errors.append(f"default output differs from approved additions: {changed}")
    if not errors:
        result["legacy_review"] = list(result["review"])
        if resolved:
            # Repeat the original PDF checks on the default output itself.
            old_pdf = {"errors": [], "counts": {}, "review": []}
            current = {"errors": [], "counts": {}, "review": []}
            check_pdf(original, legacy, reference, old_pdf)
            check_pdf(raw, analysis, reference, current)
            errors.extend(old_pdf["errors"] + current["errors"])
            prior = set(old_pdf["review"])
            if prior - set(current["review"]) != set(resolved) or set(current["review"]) - prior:
                errors.append("unexpected change in PDF review status")
                return
            # Keep structural discrepancies such as LC9's extra preview.
            result["review"] = [x for x in result["legacy_review"] if x not in prior] + current["review"]
            if "clauses_absent_in_notes_view" in counts:
                counts["legacy_missing_clauses"] = counts.pop("clauses_absent_in_notes_view")
        result["resolved_legacy_issues"] = resolved
        counts["recovered_general_notes"] = int("analysis.general_notes_absent" in resolved)
        counts["verified_pdf_finish_pairs"] = int("analysis.finish_pair_absent" in resolved)
        counts["internal_finish_pairs"] = int(key == "LC35")
