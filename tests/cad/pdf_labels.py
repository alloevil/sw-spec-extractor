"""Rebuild the LC probe selection from publisher PDF bytes alone, never from CAD."""

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
LC_PATTERN = re.compile(r"LC[A-Z]*-\d+(?:\.SLDDRW)?")
FINISH = ("MACHINED SURFACE FINISHES", "125")
SEE = "SEE SHEET 1 FOR ALL NOTES, REVISIONS AND TOLERANCES"


def selected(s):
    return bool(LC_PATTERN.fullmatch(s) or s in (*FINISH, SEE))


def build(folder):
    import fitz

    if __package__:
        from .drawing_checks import MATERIALS
    else:
        from drawing_checks import MATERIALS

    refs = json.loads((HERE / "references.json").read_text(encoding="utf8"))
    out = {}
    for case, ref in refs.items():
        if not case.startswith("LC") or "url" not in ref:
            continue
        data = (folder / (case + ".pdf")).read_bytes()
        if hashlib.sha256(data).hexdigest() != ref["sha256"]:
            raise ValueError(case + " PDF hash")
        with fitz.open(stream=data, filetype="pdf") as doc:
            if len(doc) != ref["pages"]:
                raise ValueError(case + " PDF pages")
            pages = []
            for page in doc:
                lines = [s.strip() for s in page.get_text().splitlines()]
                if not pages:
                    material = ["MATERIAL", *MATERIALS[case].splitlines()]
                    if [s for s in lines if s in material] != material:
                        raise ValueError(case + " material differs")
                counts = Counter(s for s in lines if selected(s))
                if not counts or not any(s.endswith(".SLDDRW") for s in counts):
                    raise ValueError(case + " empty PDF text layer")
                pages.append(dict(sorted(counts.items())))
        out[case] = {"pdf_sha256": ref["sha256"], "pages": pages}
    return out


if __name__ == "__main__":
    import sys

    labels = build(Path(sys.argv[1]))
    if "--print" in sys.argv:
        print(json.dumps(labels, indent=2, sort_keys=True))
    elif labels != json.loads((HERE / "lc_labels.json").read_text(encoding="utf8")):
        raise SystemExit("PDF labels differ")
    else:
        print("Verified against all 10 PDF files")
