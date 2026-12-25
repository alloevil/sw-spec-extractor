# SolidWorks CAD regression

Run from the repository root with Python 3.10+ and `olefile` installed. The suite uses 11 SolidWorks MBD 2018 parts from [NIST](https://www.nist.gov/ctl/smart-connected-systems-division/smart-connected-manufacturing-systems-group/mbe-pmi-0) and 30 public drawings from MasonVB/LC, HighTorque-Robotics/Panthera-HT_Model, painezeng/CSharpAndSolidWorks and fyjgtddco/DSH-SW-and-CAD. [manifest.json](manifest.json) records exact sources, Git revisions, archive members, sizes and SHA-256 values. CAD and PDF files stay outside Git.

```console
python tests/cad/run.py --fetch --raw-only --report .cad-cache/extraction.json
python tests/cad/run.py --report .cad-cache/regression.json
python tests/cad/run.py --raw-only --strict --report .cad-cache/review.json
```

- The first run fetches missing files. Subsequent runs can be fully offline. For a different cache use `--cache DIR` with `nist-cad.zip` and the 30 `<case ID>.slddrw` files. Missing, modified or unreadable inputs fail the run. A corrupt cache entry must be inspected and replaced explicitly.
- Normal runs fail on changes, exceptions and any unregistered or unexpectedly resolved discrepancy. Review items remain visible, including in GitHub Actions artifacts. `--strict` also returns 1 for any known open item. Both modes report completeness as unverified.
- `--raw-only` never calls `analyze_bytes`. The full run checks the existing output as an additional step. The 41 cases are mandatory and separate from the optional `samples/` demo tests.
- For one file use `sw-spec-cli --raw FILE`. `offset` and exclusive `end` in raw records are byte offsets in the named **decompressed** stream. Recover the referenced bytes with `parse_container_bytes(data).get(record["stream"]).data[record["offset"]:record["end"]]` for records with a valid end. Record IDs are meaningful only with the same file hash.

## Evidence and limits

| Evidence | What is checked | Limit |
| --- | --- | --- |
| Stream inventory and field fingerprints | Named streams, decoded fields, order, repetitions, coordinates, sheet attribution, parsed entity trees and original text | A snapshot can preserve pre-existing omissions. |
| Native records | A second scanner starts at the operation header for display text and symbols. Short SWIFT reference tables give IDs and types. Datum identifiers, XML notes, dimensions, cells and property dictionaries are cross-checked. | These checks share container decoding. Other encodings, unknown record types or image-only text may be invisible to both. |
| PMI mapping | Names, linked features and three tolerance fields are checked against the decoded tree and the historical 423-row snapshot. | This checks projection. It cannot independently certify every source entity or feature association. |
| External references | First-page checks from 11 NIST PDFs and 10 companion LC PDFs, plus view text from both pages of LC1 and LC2. See [references.json](references.json). | These are fixed observations. Twenty drawings have no external PDF checks. CN6 has a separate visual check against the two embedded previews. |
| Legacy analysis | Compare all candidate groups and 66 previously selected paragraphs by text hash, sheet and multiplicity. | The 66 selections came from historical normalized text. They cannot measure recall. An empty selection does not prove absence of instructions. |

## Raw output

- `stream_audit` compares block directory entries with payload offsets, names, lengths and CRCs. Unsupported layouts, including OLE2, remain explicitly unchecked. The optional flag `--raw --include-streams` puts decoded bytes in each `streams[].base64` value. They may contain sensitive metadata. Preserve the native file for container-level inspection.
- `display_records` and `display_symbols` hold type-18 text and paired type-19 tokens, respectively. Sort the two lists together by `offset` to inspect drawing order. `transform` preserves four or thirteen doubles when present. Coordinates remain in their native frame. Nearby font height is an estimate. For multi-sheet views, the reader validates all sheet trailers, the declared view count and the indices. Missing or inconsistent evidence leaves the sheet unknown. The legacy normalized drawing interface retains its previous grouping behavior.
- `xml_streams` preserves XML nodes from swXmlContents in source order, with attributes, text, tail and zero-based parent indices. XML text follows standard XML decoding. The original bytes remain available through the optional stream export.
- `feature_strings` lists possible MFC CStrings. Prefixes can occur in unrelated binary data. Failed lengths or decoding are reported with offsets. Neither a match nor a decoding failure establishes a note count. `embedded_objects` preserves the original reference location and links a unique object ID within the same stream. Supported display operations are decoded in declared order. Broken references and unsupported operations carry errors.
- `dimxpert_entities` includes the parsed SWIFT tree before field selection and reports errors on recognized but unreadable roots. The legacy semantic database heuristic, note selection, paragraph merging and keyword rules are excluded from raw mode.

## Reference review

NIST revision and page are tied to the PDF URL and hash. Numbered note prose was transcribed from page 1. Each clause digest uses the JSON string of the text without its number or whitespace. The test removes native formatting tags on a comparison copy only. FTC-07's statistical symbol was read visually as ST. Embedded control frames are outside the prose comparison. A matching tolerance requires a matching kind and value anywhere in the part after inch-to-mm conversion. This checks presence only. The paired LC PDFs provide page counts and six literal first-sheet text fragments including two separate finish records. The PDF files are unnecessary at test time.

The four embedded frames from FTC-06, 07, 08 and 10 have independent expectations for the symbol, value and datum tokens. All seven literal references must resolve to the correct object within their own stream. Fifty-seven view records are checked against per-page counts and text. The multi-sheet cases also have immutable per-record fingerprints.

Open reviews are tracked separately.

- CTC-02 shows line profile 0.25 (open arc, `LPROF`). The earlier transcription called it surface profile. FTC-10 shows flatness 0.2 (`FLAT`). Both symbol/value pairs are present in the display stream. Neither has a corresponding typed row in the SWIFT projection. Keep the display evidence and the structured association separate.
- FTC-11 clause 4 differs by a hyphen between the PDF and the native records. LC9 has a second sheet preview containing a template despite one sheet in the directory and PDF.
- The legacy note view omits general notes from CTC-02 and FTC-11. Ten legacy drawing views lack a combined finish label and value. Raw extraction keeps the label and number independently.

## Reviewing changes

1. Check the source hash and inspect the named stream at the reported offsets. Obtain an independent reference where possible, including the specific sheet, object, units and source revision. For full coverage, compare a separately enumerated SolidWorks object list and rendered pages, recording omissions and extras.
2. Inspect `changed_groups` in the report and compare the original and proposed raw JSON. `checks.snapshot` computes SHA-256 over UTF-8 compact JSON with keys sorted and list order preserved. The baseline uses previous analysis results and the new raw inventory. PMI columns are `id, kind, name, features, tolerance, plus_tol, minus_tol, datum_label`. Historical paragraph indices refer to zero-based normalized `drawing.raw_texts`.
3. After review, update only affected rows, hashes and scoped issue codes in [baseline.json](baseline.json). Document why in the change and rerun both stages. Reference changes need their own source evidence. The runner never rewrites the baseline.
