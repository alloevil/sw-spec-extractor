"""Verify seven NIST note sets and three manually read graphic probes against pinned PDFs."""

from __future__ import annotations

import argparse
import io
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

from cad.checks import clause_hashes
from cad.pdf_text import _pdf
from cad.run import check_document, load_inputs, verify

GRAPHICS = ("ctc_02", "ftc_10", "ftc_11")


def verify_prose(key, text, expected):
    # Preserve PDF line breaks until the hyphen probe has run. Stop before
    # unrelated prose or the separately positioned control frame on FTC-06.
    start = "NOTES (UNLESS OTHERWISE SPECIFIED):"
    end = {
        "ctc_02": "These notes shall be placed",
        "ftc_06": ".05 A B C\nFeature and Specification Index",
    }.get(key, "Feature and Specification Index")
    if text.count(start) != 1 or text.count(end) != 1:
        raise ValueError("ambiguous PDF note boundaries")
    note = text.split(start)[1].partition(end)[0]
    manual = []
    if key == "ftc_07":
        # The text layer has a question mark where the reviewer read an ST symbol.
        token = "TOLERANCED ? SHALL BE PRODUCED"
        if note.count("?") != 1 or note.count(token) != 1:
            raise ValueError("changed statistical symbol in clause 5")
        note = note.replace(token, token.replace("?", "ST"))
        manual = [5]
    if clause_hashes(note) != expected:
        raise ValueError("PDF prose, order or punctuation differs from the reviewed reference")
    result = {"literal_clauses": len(expected) - len(manual), "manual_symbol_clauses": manual}
    if key == "ftc_11":
        if note.count("4. NON-RIGID PART.  DIRECTLY-\nTOLERANCED") != 1:
            raise ValueError("clause 4 hyphen is no longer at the line break")
        result["line_end_hyphen"] = 4
    return result


def compare_graphic(key, graphic, case):
    if key == "ftc_11":
        review = case["native_review"]
        if (
            (graphic["page"], graphic["manual_reading"]) != (2, "1.93±0.08")
            or (review["display"], review["TXD3"], review["Sketch1/D4"]) != ("1.92±0.08", "1.92", "1.93")
            or review["same_object_verified"] is not False
        ):
            raise ValueError("FTC-11 dimension disagreement changed")
        return {**graphic, "cad_display": review["display"], "association_verified": False}
    frame = case["frame_evidence"]
    label = " ".join([frame["kind"], frame["value"], *frame["datums"]])
    if (graphic["page"], graphic["manual_reading"]) != (1, label) or frame[
        "association_verified"
    ] is not False:
        raise ValueError("PDF observation and CAD frame disagree")
    return {**graphic, "cad_display": label, "association_verified": False}


def run(cache, pdfs, fetch):
    import fitz

    from cad.nist_graphics import check_graphic

    manifest, baseline, refs = load_inputs()
    cases, errors = {}, []
    try:
        archive = verify((cache / "nist-cad.zip").read_bytes(), manifest["archive"])
    except (OSError, ValueError) as exc:
        return {
            "errors": [f"NIST archive {exc}"],
            "cases": {},
            "native_review": [],
            "corpus_recall": None,
            "totals": None,
        }
    with zipfile.ZipFile(io.BytesIO(archive)) as parts:
        for key, ref in refs.items():
            if "clauses" not in ref:
                continue
            try:
                pdf = _pdf(pdfs / (key + ".pdf"), ref, fetch)
                clauses = list(enumerate(ref["clauses"], 1))
                with fitz.open(stream=pdf, filetype="pdf") as doc:
                    prose = verify_prose(key, doc[0].get_text(), clauses)
                    graphic = check_graphic(key, doc) if key in GRAPHICS else None
                source = manifest["cases"][key]
                data = verify(parts.read(source["member"]), source)
                case = check_document(key, data, Path(source["member"]).name, baseline[key], ref, False)
                if case["errors"]:
                    raise ValueError(case["errors"])
                matched = case["counts"]["pdf_matching_prose"]
                if matched != len(clauses) - int(key == "ftc_11"):
                    raise ValueError("native clause comparison changed")
                result = {
                    "pdf_sha256": ref["sha256"],
                    "cad_sha256": source["sha256"],
                    "pdf_prose": prose,
                    "native_matches_reviewed": matched,
                    "review": case["review"],
                }
                if key in GRAPHICS:
                    result["graphic"] = compare_graphic(key, graphic, case)
                cases[key] = result
            except (OSError, ValueError, KeyError, IndexError, RuntimeError, zipfile.BadZipFile) as exc:
                errors.append(f"{key}: {type(exc).__name__}: {exc}")
    if len(cases) != 7 or not set(GRAPHICS) <= cases.keys():
        errors.append("incomplete NIST PDF subset")
    return {
        "scope": "NIST page-one notes and three manually transcribed graphic regions",
        "errors": errors,
        "cases": cases,
        "corpus_recall": None,
        "native_review": [k for k, c in cases.items() if "graphic" in c],
        "totals": None
        if errors
        else {
            "reviewed_clauses": 37,
            "pdf_text_matches_reviewed": sum(c["pdf_prose"]["literal_clauses"] for c in cases.values()),
            "native_matches_reviewed": sum(c["native_matches_reviewed"] for c in cases.values()),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, default=ROOT / ".cad-cache")
    parser.add_argument("--pdfs", type=Path)
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--report", type=Path, default=ROOT / ".cad-cache" / "nist-pdf.json")
    args = parser.parse_args()
    report = run(args.cache, args.pdfs or args.cache / "pdf", args.fetch)
    report["exit_code"] = int(bool(report["errors"] or (args.strict and report["native_review"])))
    args.report.parent.mkdir(exist_ok=True, parents=True)
    args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "cases"}, indent=2))
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
