"""Compare the complete selectable text layers of the pinned LC PDFs to drawing text."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from cad.projection_checks import check_pdf_regions
from cad.run import load_inputs, verify
from sw_spec_extractor import analyze_bytes, extract_bytes

PROJECTION = ("FIRST ANGLE PROJECTION", "THIRD ANGLE PROJECTION")


def _counts(lines, split):
    # Only standalone pairs are split. Preserve ±, decimals, signs on numbers,
    # case and punctuation. Do not join or discard any other tokens.
    return Counter(
        word
        for line in lines
        for t in line.split()
        for word in (list(t) if split and t in ("+-", "-+") else [t])
    )


def _metrics(tp, fn, fp):
    return dict(
        tp=tp,
        fn=fn,
        fp=fp,
        recall=tp / (tp + fn) if tp + fn else None,
        precision=tp / (tp + fp) if tp + fp else None,
    )


def compare_page(pdf, records):
    result = {}
    for key, split in [("literal", False), ("split_signs", True)]:
        expected = _counts(pdf, split)
        actual = _counts(records, split)
        missing, extra = expected - actual, actual - expected
        result[key] = {
            **_metrics((actual & expected).total(), missing.total(), extra.total()),
            "missing": dict(missing),
            "extra": dict(extra),
        }
    return result


def audit_page(pdf, records, page):
    diff = compare_page(pdf, records)
    errors = []
    if not _counts(pdf, False):
        errors.append("empty PDF text layer")
    # Two mutually exclusive source labels occur in each pinned first sheet.
    # Require both as distinct, complete lines. They still count as extras.
    expected = PROJECTION if page == 1 else ()
    actual = [s.strip() for s in records if s.strip() in PROJECTION]
    if (
        Counter(expected) != Counter(actual)
        or diff["split_signs"]["extra"] != _counts(expected, True)
        or diff["split_signs"]["fn"]
    ):
        errors.append("new or changed page discrepancy")
    return {**diff, "errors": errors, "projection_labels": actual}


def _pdf(path, ref, fetch):
    def checked(data):
        if hashlib.sha256(data).hexdigest() != ref["sha256"]:
            raise ValueError(f"{path.name} PDF SHA-256 mismatch")
        return data

    if path.exists():
        return checked(path.read_bytes())
    if not fetch:
        raise FileNotFoundError(path.name)
    request = urllib.request.Request(ref["url"], headers={"User-Agent": "sw-spec-extractor-regression/1"})
    for attempt in range(5):
        try:
            with urllib.request.urlopen(request, timeout=45) as response:
                data = checked(response.read(4 * 1024 * 1024))
            break
        except OSError:
            if attempt == 4:
                raise
            time.sleep(2**attempt)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as f:
        f.write(data)
    return data


def audit_document(pages, raw, doc):
    labels = [f"Sheet{i + 1}" for i in range(len(pages))]
    if raw["sheet_names"] != labels or doc["drawing"]["sheet_names"] != labels:
        raise ValueError("sheet directory differs from PDF")
    rows = raw["display_records"]
    original = [(r["sheet_name"], r["text"].strip()) for r in rows if r["text"].strip()]
    current = [(r["sheet_name"], r["text"].strip()) for r in doc["drawing"]["raw_texts"]]
    if original != current or any(page not in labels for page, _ in original):
        raise ValueError("unassigned, missing or reordered normalized text")
    return {
        label: audit_page(page, [s for name, s in current if name == label], i)
        for i, (label, page) in enumerate(zip(labels, pages), 1)
    }


def run(cache, pdfs, fetch):
    import fitz

    manifest, _, refs = load_inputs()
    cases = {}
    errors = []
    totals = {key: Counter() for key in ("literal", "split_signs")}
    for k, reference in refs.items():
        if not k.startswith("LC"):
            continue
        try:
            pinned = manifest["cases"][k]
            data = verify((cache / (k + ".slddrw")).read_bytes(), pinned)
            pdf = _pdf(pdfs / (k + ".pdf"), reference, fetch)
            raw = extract_bytes(data, pinned["filename"])
            with fitz.open(stream=pdf, filetype="pdf") as source:
                if len(source) != reference["pages"]:
                    raise ValueError("PDF page count changed")
                pages = [page.get_text().splitlines() for page in source]
                regions = check_pdf_regions(k, data, raw, source[0])
            result = audit_document(pages, raw, analyze_bytes(data, pinned["filename"]))
            cases[k] = {
                "pdf_sha256": reference["sha256"], "cad_sha256": pinned["sha256"],
                "pages": result, "projection_regions": regions,
            }
            for label, page in result.items():
                errors.extend(f"{k} {label}: {e}" for e in page["errors"])
                for key in totals:
                    totals[key].update({name: page[key][name] for name in ("tp", "fn", "fp")})
        except Exception as exc:
            errors.append(f"{k}: {type(exc).__name__}: {exc}")
    count = sum(len(item["pages"]) for item in cases.values())
    if len(cases) != 10 or count != 12:
        errors.append("incomplete LC PDF coverage")
    return {
        "scope": "LC selectable text, page-local token multiplicity",
        "pages": count,
        "projection_regions": {
            name: sum(case["projection_regions"][name] for case in cases.values())
            for name in ("blank_labels", "ink_controls")
        },
        "corpus_recall": None,
        "reader": fitz.VersionBind,
        "errors": errors,
        "totals": {k: _metrics(v["tp"], v["fn"], v["fp"]) for k, v in totals.items()}
        if count == 12
        else None,
        "cases": cases,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".cad-cache")
    parser.add_argument("--pdfs", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--strict", action="store_true", help="fail on known extra source words as well")
    parser.add_argument("--report", type=Path, default=ROOT / ".cad-cache" / "pdf-text.json")
    args = parser.parse_args()
    report = run(args.cache, args.pdfs or args.cache / "pdf", args.fetch)
    report["exit_code"] = int(
        bool(report["errors"] or (args.strict and report["totals"]["split_signs"]["fp"]))
    )
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
