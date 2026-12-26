"""Offline by default. Run python tests/cad/run.py --fetch to populate the cache."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import sys
import time
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(HERE.parent)]

from cad.checks import check_case
from cad.recovery import LABELS, check_current
from sw_spec_extractor import analyze_bytes, extract_bytes


def verify(data, ref):
    if len(data) != ref["size"] or hashlib.sha256(data).hexdigest() != ref["sha256"]:
        raise ValueError("size or SHA-256 mismatch")
    return data


def cached(path, ref, fetch):
    if path.exists():
        return verify(path.read_bytes(), ref)
    if not fetch:
        raise FileNotFoundError(f"{path.name} missing, use --fetch")
    request = urllib.request.Request(ref["url"], headers={"User-Agent": "sw-spec-extractor-regression/1"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=90) as response:
                data = verify(response.read(ref["size"] + 1), ref)
            break
        except OSError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)
    return data


def load_inputs():
    manifest, baseline, references = [
        json.loads((HERE / f"{name}.json").read_text(encoding="utf-8"))
        for name in ("manifest", "baseline", "references")
    ]
    cases = manifest["cases"]
    if (set(LABELS) != {key for key in references if key.startswith("LC") and "url" in references[key]}
            or sum(sum(p.values()) for v in LABELS.values() for p in v["pages"]) != 180
            or len(cases) != 41 or len({v["sha256"] for v in cases.values()}) != 41
            or sum("member" in v for v in cases.values()) != 11 or cases.keys() != baseline.keys()
            or not references.keys() <= cases.keys()
            or sum("url" in r for r in references.values()) != 21
            or sum("embedded_frame" in r for r in references.values()) != 4
            or sum(n for r in references.values() for n, _ in r.get("views", {}).values()) != 57
            or sum(len(b.get("blocks", [])) for b in baseline.values()) != 66
            or sum(len(b.get("pmi", [])) for b in baseline.values()) != 423
            or sum(len(r.get("clauses", [])) for r in references.values()) != 37):
        raise ValueError("incomplete corpus or reference inventory")
    return manifest, baseline, references


def check_document(key, data, filename, baseline, reference, raw_only):
    original = extract_bytes(data, filename, include_recovery=False)
    if original["sha256"] != hashlib.sha256(data).hexdigest() or original["file"] != filename:
        raise ValueError("source identity mismatch")
    legacy = None if raw_only else analyze_bytes(data, filename, include_recovery=False)
    report = check_case(data, original, legacy, baseline, reference)
    raw = extract_bytes(data, filename)
    current = None if raw_only else analyze_bytes(data, filename)
    check_current(key, data, raw, current, original, legacy, reference, report)
    return report


def run(cache, fetch=False, raw_only=False):
    manifest, baseline, references = load_inputs()
    results = {}
    totals, issues = Counter(), Counter()
    try:
        archive = cached(cache / "nist-cad.zip", manifest["archive"], fetch)
        parts = zipfile.ZipFile(io.BytesIO(archive))
    except Exception as exc:
        # Still exercise the drawings if the archive is unavailable.
        parts, archive_error = None, str(exc)
    for name, ref in manifest["cases"].items():
        filename = Path(ref["member"]).name if "member" in ref else ref["filename"]
        try:
            if "member" in ref:
                if parts is None:
                    raise ValueError(f"NIST archive: {archive_error}")
                data = verify(parts.read(ref["member"]), ref)
            else:
                data = cached(cache / (name + ".slddrw"), ref, fetch)
            case = check_document(name, data, filename, baseline[name], references.get(name), raw_only)
        except Exception as exc:
            case = {"errors": [f"{type(exc).__name__}: {exc}"], "review": [], "counts": {}}
        totals.update(case["counts"])
        issues.update(case["review"])
        results[name] = {
            "filename": filename,
            "expected_sha256": ref["sha256"],
            "reference": ("PDF spot check" if "url" in references.get(name, {}) else
                          "DWG text" if case.get("counts", {}).get("dwg_text_hits") else
                          "sheet preview" if name in references or case.get("coverage", {}).get("visual_probe")
                          else "internal checks only"),
            **case,
        }
        for err in case["errors"]:
            print(f"FAIL {name} {err}", file=sys.stderr)
        if case["review"]:
            print(f"REVIEW {name} {', '.join(case['review'])}")
    if parts is not None:
        parts.close()
    failed = sum(bool(c["errors"]) for c in results.values())
    return {
        "scope": "extraction" if raw_only else "extraction + legacy and current analysis",
        "regression": {"passed": len(results) - failed, "failed": failed},
        "completeness": "unverified",
        "without_external_pdf": sorted(k for k, ref in manifest["cases"].items()
                                       if "member" not in ref and "url" not in references.get(k, {})),
        "projection_review": [k for k, result in results.items() if result.get("projection_review")],
        "material_review": [k for k, result in results.items() if result.get("material_review")],
        "source_review": [k for k, result in results.items() if result.get("source_review")],
        "native_review": [k for k, result in results.items() if result.get("native_review")],
        "counts": dict(totals),
        "review": dict(issues),
        "cases": results,
    }


def exit_code(report, strict):
    gates = ("review", "native_review", "material_review", "projection_review", "source_review", "without_external_pdf")
    reviews = any(report.get(field) for field in gates)
    return int(bool(report["regression"]["failed"] or (strict and reviews)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".cad-cache")
    parser.add_argument("--fetch", action="store_true", help="download missing pinned fixtures")
    parser.add_argument("--raw-only", action="store_true", help="do not invoke legacy analysis")
    parser.add_argument("--strict", action="store_true", help="fail on known open reviews, too")
    parser.add_argument("--report", type=Path, default=ROOT / "cad-report.json")
    args = parser.parse_args()
    report = run(args.cache, args.fetch, args.raw_only)
    report["strict"] = args.strict
    report["exit_code"] = exit_code(report, args.strict)
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
