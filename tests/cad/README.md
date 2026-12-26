# SolidWorks CAD regression

Run from the repository root with Python 3.10+ and `olefile` installed. The suite uses 11 SolidWorks MBD 2018 parts from [NIST](https://www.nist.gov/ctl/smart-connected-systems-division/smart-connected-manufacturing-systems-group/mbe-pmi-0) and 30 public drawings from MasonVB/LC, HighTorque-Robotics/Panthera-HT_Model, painezeng/CSharpAndSolidWorks and fyjgtddco/DSH-SW-and-CAD. [manifest.json](manifest.json) records exact sources, Git revisions, archive members, sizes and SHA-256 values. CAD and PDF files stay outside Git.

```console
python tests/cad/run.py --fetch --raw-only --report .cad-cache/extraction.json
python tests/cad/run.py --report .cad-cache/regression.json
python tests/cad/pinned_recovery.py -v
python tests/cad/run.py --raw-only --strict --report .cad-cache/review.json
```

- The first run fetches missing files. Subsequent runs can be fully offline. For a different cache use `--cache DIR` with `nist-cad.zip` and the 30 `<case ID>.slddrw` files. Missing, modified or unreadable inputs fail the run. A corrupt cache entry must be inspected and replaced explicitly.
- Normal runs fail on changes, exceptions and any unregistered or unexpectedly resolved discrepancy. Review items remain visible, including in GitHub Actions artifacts. `--strict` also returns 1 for any known open item. Both modes report completeness as unverified.
- `--raw-only` never calls `analyze_bytes`. The full run also checks both historical and current analysis. Set the CAD_CACHE environment variable for pinned_recovery.py if the cache is outside the default directory. The 41 cases are mandatory and separate from the optional `samples/` demo tests.
- For one file use `sw-spec-cli --raw FILE`. `offset` and exclusive `end` in raw records are byte offsets in the named **decompressed** stream. Recover the referenced bytes with `parse_container_bytes(data).get(record["stream"]).data[record["offset"]:record["end"]]` for records with a valid end. Record IDs are meaningful only with the same file hash.

## Evidence and limits

| Evidence | What is checked | Limit |
| --- | --- | --- |
| Stream inventory and field fingerprints | Named streams, decoded fields, order, repetitions, coordinates, sheet attribution, parsed entity trees and original text | A snapshot can preserve pre-existing omissions. |
| Native records | A second scanner starts at the operation header for display text and symbols. Short SWIFT reference tables give IDs and types. Datum identifiers, XML notes, dimensions, cells and property dictionaries are cross-checked. | These checks share container decoding. Other encodings, unknown record types or image-only text may be invisible to both. |
| PMI mapping | Names, linked features and three tolerance fields are checked against the decoded tree and the historical 423-row snapshot. | This checks projection. It cannot independently certify every source entity or feature association. |
| External references | First-page checks from 11 NIST PDFs and 10 companion LC PDFs, plus view text from both pages of LC1 and LC2. See [references.json](references.json). | These are fixed observations. Twenty drawings have no external PDF checks. CN6 has a separate visual check against the two embedded previews. |
| Legacy analysis | Compare all candidate groups and 66 previously selected paragraphs by text hash, sheet and multiplicity. | The 66 selections came from historical normalized text. They cannot measure recall. An empty selection does not prove absence of instructions. |

## Independent checks for recovered records

The runner replays extraction and analysis with `include_recovery=False` against the unchanged hashes and issue codes. It then runs the default API. The complete default raw result must equal the replay plus separately checked SWIFT evidence. The complete default analysis must equal the replay plus precisely enumerated additions from source records and references. A dropped, reordered or unexpected row fails. No matching entries are removed from the actual output before comparison. The original PDF check runs again for changed requirements. Per-case `legacy_review` and `resolved_legacy_issues` record the difference. Strict mode fails if any of `review`, `native_review`, `material_review`, `projection_review`, `source_review` or `without_external_pdf` is nonempty.

- For CTC-02 and FTC-11 check both source offsets, one recovered block in each analysis view and the original punctuation. The PDF comparison still reports FTC-11 clause 4. A separate test demonstrates that inserting one hyphen on a comparison copy accounts for the discrepancy.
- For the 10 LC drawings with PDFs, [lc_labels.json](lc_labels.json) is a count of full lines selected from the PDF text layers by [pdf_labels.py](pdf_labels.py). It covers LC identifiers, drawing filenames, the finish label and value, and a continuation notice. Match the multiset of (sheet, trimmed text), including duplicates. The 180 occurrences define a narrow subset of 12 pages. To verify the labels, install PyMuPDF separately and run `python tests/cad/pdf_labels.py PDF_DIR` with files named LC1.pdf, LC2.pdf, etc. The script checks hashes and page counts and never reads CAD output.
- LC35 has the same split label and value supported by native text and geometry only. The report lists all 20 drawings without an external PDF. For all 30 drawings check directory entries, sheet attribution and every physical preview, including PNG chunk CRCs, IDAT decompression, row lengths, filter bytes and IEND. The decoder targets the 8-bit non-interlaced layouts in this sample set. These internal checks cannot verify visual content or recall.
- Compare literal UTF-16 GTOL symbols before the SWIFT root with the parser inventory and read decoded tokens back from their offsets. Check known compound datums, modifiers, projected zones and unequal tolerances in the pinned tests. A frame is presentation evidence. Repeated or inactive frames can exist. Never add this count to the 423 typed annotations.
- Reject omissions, extra requirements, bad offsets, altered source fields and unsupported frame layouts in the test corpus. The supplementary tests require the verified CAD cache. Regular unittest discovery remains independent of these fixtures.

## Full LC PDF text comparison

[The PDF text runner](pdf_text.py) loads the ten reference PDFs directly. The existing 180-occurrence probe remains unchanged. The new population is every nonempty whitespace token in the selectable text on all twelve pages. The runner checks PDF and drawing hashes, verifies raw to normalized text and sheet consistency, and compares multisets per page. Each occurrence can be credited once. Totals are micro-averaged, with missing and extra tokens retained. An absent or unreadable input fails the run. Coverage totals are withheld if any page is missing.

| Comparison | Matched | Missing | Extra | Recall | Precision |
| --- | ---: | ---: | ---: | ---: | ---: |
| Literal | 3,420 | 30 | 120 | 99.13% | 96.61% |
| Split standalone `+-` and `-+` only | 3,480 | 0 | 60 | 100% | 98.31% |

The second comparison keeps signed numbers and the ± character intact. Each pinned first sheet has two overlapping projection labels in the display stream. Both are absent from the PDF text layer. Their six words per sheet still count as extras. Ordinary mode requires that precise discrepancy and rejects other differences. Strict mode fails on the remaining extras. LC35 has the same competing labels but no companion PDF and receives no PDF credit.

These figures describe selectable text only. Word order within a page, visible layers, graphic symbols, complete notes, object associations and the other 31 CAD files are outside this measure. The sign split was chosen after inspecting the differences. This is a diagnostic comparison on known files. Corpus recall stays null.

### Projection evidence

The extractor follows a continuous style, font and text sequence to a layer ID and joins the ID to the names and masks in `Contents/DisplayLists`. The independent check uses a separate layer table in `Contents/Definition`, the observed title block layout and XML notes. All 11 LC drawings have FirstAngle and ThirdAngle labels. Their masks are 1 and 0 for LC9, LC11 and LC14, and 1 and 1 for the other eight. Keep the original review open regardless of mask.

For the ten first pages with PDFs, [the region check](projection_checks.py) reads the saved coordinates, font height and individual character widths from the display stream. At 144 dpi both overlapping label rectangles on each page contain only white pixels. Three nearby controls per page have dark pixels and the expected selectable words. The 20 rectangles represent ten locations. This verifies blank space in these exports only. All 60 extra words remain in the comparison. Fault injection covers ink added without text, covered control text and a reported height that would shrink the probe.

### Reproduction on Windows

The normal extractor and 41-file suite do not require PyMuPDF. For the additional comparison, after populating the CAD cache, run the following once on a connected machine. Use Python 3.12 to match CI.

```powershell
python -m pip install PyMuPDF==1.26.6
python tests/cad/pdf_text.py --fetch --report .cad-cache/pdf-text.json
python tests/cad/pdf_labels.py .cad-cache/pdf
python tests/cad/pinned_projection.py -v
python tests/cad/nist_pdf.py --fetch --report .cad-cache/nist-pdf.json
python tests/cad/pinned_graphics.py -v
```

For an offline workstation transfer the complete cache and matching Windows wheels. Install with `python -m pip install --no-index --find-links .\wheels PyMuPDF==1.26.6`. Omit `--fetch` and use `--pdfs DIR` for an alternate PDF directory. Run `python tests/cad/pdf_text.py --strict --report .cad-cache/pdf-strict.json` to reproduce the open difference. Its expected exit code is 1. The original PDF files and local analysis stay outside Git.

## Direct NIST PDF checks

[nist_pdf.py](nist_pdf.py) verifies the seven publisher PDFs with numbered note references against their existing SHA-256 values. It checks the first-page prose and independently compares the CAD output to the same 37 reviewed clauses. Report the two comparisons separately.

| Comparison | Matches | Exception |
| --- | ---: | --- |
| PDF text vs reviewed clauses, ignoring whitespace | 36/37 | FTC-07 clause 5 has a question mark in the text layer where the reviewer read the statistical ST symbol. Its manual transcription is checked separately. |
| CAD vs reviewed clauses | 36/37 | FTC-11 clause 4 preserves DIRECTLYTOLERANCED. The PDF has a hyphen at the line break. |

The [graphic probes](nist_graphics.py) check three manually transcribed regions on hash-verified PDFs. Each report gives the page, displayed point rectangle, manual reading, geometry and glyph count. Vector paths verify the open arc or parallelogram, cell divisions, decimal positions and stacked plus/minus where applicable. The digits and datum letters were read by a reviewer. The probes neither perform OCR nor certify object ownership.

FTC-11 **page 2** shows **1.93±0.08** in the reviewed region. The native display at offset 53543 reads **1.92±0.08**. TXD3 and Sketch1/D4 differ too. Preserve this discrepancy independently of the clause 4 punctuation issue. Strict NIST mode returns 1 while native associations remain open. No drawing gains external PDF coverage from these part checks.

## Raw output

- `stream_audit` compares block directory entries with payload offsets, names, lengths and CRCs. Unsupported layouts, including OLE2, remain explicitly unchecked. The optional flag `--raw --include-streams` puts decoded bytes in each `streams[].base64` value. They may contain sensitive metadata. Preserve the native file for container-level inspection.
- `display_records` and `display_symbols` hold type-18 text and paired type-19 tokens, respectively. Sort the two lists together by `offset` to inspect drawing order. `transform` preserves four or thirteen doubles when present. Coordinates remain in their native frame. Nearby font height is an estimate. For multi-sheet views, the reader validates all sheet trailers, the declared view count and the indices. Missing or inconsistent evidence leaves the sheet unknown. The historical replay retains its previous grouping behavior. Default analysis carries verified view ownership and source offsets into normalized rows and blocks. Each view annotation remains isolated so that overlapping local coordinates cannot merge text across views.
- `xml_streams` preserves XML nodes from swXmlContents in source order, with attributes, text, tail and zero-based parent indices. XML text follows standard XML decoding. The original bytes remain available through the optional stream export.
- `feature_strings` lists possible MFC CStrings. Prefixes can occur in unrelated binary data. Failed lengths or decoding are reported with offsets. Neither a match nor a decoding failure establishes a note count. `embedded_objects` preserves the original reference location and links a unique object ID within the same stream. Supported display operations are decoded in declared order. Broken references and unsupported operations carry errors.
- `dimxpert_entities` includes the parsed SWIFT tree before field selection and reports errors on recognized but unreadable roots. The legacy semantic database heuristic, note selection, paragraph merging and keyword rules are excluded from raw mode.

## Reference review

NIST revision and page are tied to the PDF URL and hash. Numbered note prose was transcribed from page 1. Each clause digest uses the JSON string of the text without its number or whitespace. The test removes native formatting tags on a comparison copy only. FTC-07's statistical symbol was read visually as ST. Embedded control frames are outside the prose comparison. A matching tolerance requires a matching kind and value anywhere in the part after inch-to-mm conversion. This checks presence only. The paired LC PDFs provide page counts and six literal first-sheet text fragments including two separate finish records. The basic 41-file runner uses the frozen references. The separate PDF probes require the original PDFs.

The four embedded frames from FTC-06, 07, 08 and 10 have independent expectations for the symbol, value and datum tokens. All seven literal references must resolve to the correct object within their own stream. Fifty-seven view records are checked against per-page counts and text. The multi-sheet cases also have immutable per-record fingerprints.

Open reviews are tracked separately.

- CTC-02 shows line profile 0.25 (open arc, `LPROF`). The earlier transcription called it surface profile. FTC-10 shows flatness 0.2 (`FLAT`). Both symbol/value pairs are present in the display stream. Neither has a corresponding typed row in the SWIFT projection. Keep the display evidence and the structured association separate.
- FTC-11 clause 4 differs by a hyphen between the PDF and the native records. LC9 has a second sheet preview containing a template despite one sheet in the directory and PDF.
- The two missing general notes and ten PDF-backed finish pairs are present in the default analysis. The historical replay continues to reproduce those omissions. Raw extraction keeps the label and number independently.

### Evidence for the four open cases

- CTC-02 and FTC-10 require exact agreement between the PDF probe, display sequence and SWIFT frame for the selected tolerance. CTC-02 includes all three datum tokens. The stored warning at 129494 concerns line profile. FTC-10 has separate Flatness1 and Straightness1 names. Its warning at 249364 explicitly concerns straightness. The straightness frame reads 0.2/15. No warning is assigned to an object by proximity.
- FTC-11 has a typed path from Width2 through Width1 to NomCompoundWidth. Its stored geometry width is about 1.924996912. The scalar at byte 23891 under TXD3 agrees after multiplying by 1,000 for this metric example. This value falls just below 1.925. The six D4 records include two values on or near that boundary. Retain every occurrence and the differing XML and PDF labels. Neither the rounding rule nor a D4-to-TXD3 identity follows from these observations. The clause 4 hyphen occurs at a PDF line break. Do not silently change the native prose.
- For LC9 require one directory sheet, one PDF page and both PNG streams. Validate the extra template but leave it unassigned. It cannot create another sheet. Native validation must determine the active projection and annotation state.

`dimension_evidence.binary_values` uses an observed CString and fixed-header double layout. It records the byte offset of each value with no generic unit conversion. Equal local names in different records need not denote the same object. `compound_widths` requires complete ID and type tables, and resolves supported open and closed slots including direct pattern members. A repeated member invalidates that pattern. Both PMI name resolution and width recovery reject incompatible types and conflicting explicit assembly names. An omitted qualifier cannot override a conflict between the table and the annotation. For an ambiguous feature link the annotation keeps its original ID. The 15 width paths are evidence for existing annotations and must not increase the PMI count.

## Drawing acceptance beyond the snapshots

| Evidence | Scope | Gate |
| --- | --- | --- |
| View directory and previously checked pages | LC1, LC2 and CN6 | Match all 57 annotations by original order, coordinates, text, offsets and sheet in raw and merged drawing views. Keep identical strings on different pages distinct. |
| Display symbols | All 30 drawings | Require all 236 source tokens in analysis in raw order, including separate diameter and plus/minus tokens. Never bind a symbol to a dimension from adjacency alone. |
| Material notes | 10 LC PDFs, LC35 and 8 HT drawings | Check a unique same-sheet label and complete XML-backed text, or a numbered alloy clause and a separate grade note. The PDF verifier also checks first-page material labels and lines. LC35 has internal support only. The same-revision laser DXF has educational notices but no corresponding material note. |
| Companion DWG exports | DS0, DS1 and DS4 | Compare 62 nonempty top-level MTEXT occurrences per file, trimmed with duplicates retained, on 图纸1. The three preview PNGs are identical. Their DWG texts differ at the numeric weight field. |
| Embedded previews | CN0, CN1, CN5 and CN8 | Check selected readable labels, repeats and diameter counts. CN3 shows geometry without visible labels and is a negative control. CN6 retains its separate two-page checks. |
| Internal XML | 10 HT files | Compare the entire technical note once per sheet against the analysis. Count 97 printed numbered lines and preserve numbering gaps. This is a consistency check only. |

The new counters overlap earlier populations. Do not sum them to estimate corpus recall. Twenty drawings still lack a companion PDF, including the three with DWG text checks. The UI reports the LC9 preview discrepancy without inferring a second page.

Two material discrepancies require a drawing owner. HT0 has 5052-H32 in its instruction and 6061 in the separate note. HT20 has 5052-32H and 5052-H32. Keep spelling and order unchanged. An omitted temper alone does not establish a contradiction. The rules are conservative and cover selected labels and alloy formats only.

### Unassigned cache records and review items

The default analysis adds `drawing.sources.material_records` for 44 ordered material strings in `Contents/VBLists` across the ten HT files. A separate scan checks the library marker, CString boundaries, original text and multiplicity. Mixed caches such as HT12 (6061 and ABS) remain unassigned. A finish value shared by overlapping labels and an alloy entry shared by competing numbered instructions cannot establish unique pairs.

The `source_review` list is separate from `material_review`. The lists overlap on HT0 and HT20. Keep the six new observations open for drawing-owner review. The cache alone cannot establish the material, part, configuration or revision in force.

| Drawings | Observation | Follow-up |
| --- | --- | --- |
| HT0, HT18 | 5052-H32 instruction and 6061 cache | Confirm target model and configuration. |
| HT20, HT22 | 5052-32H instruction and 5052-H32 cache | Confirm temper spelling before any correction. |
| HT33 | The displayed heat-treatment line is empty, as is the linked XML cache. The property expression occurs at Definition offset 20611. | Check the referenced configuration and property value. |
| HT4 | The quoted STEP name says V3.0 while the linked model name says V3.1. | Confirm the intended export revision. |

### Recheck the DWG references

The default offline regression reads [dwg_text.json](dwg_text.json), derived solely from three same-revision DWG exports. The common list represents the multiset intersection. Each source adds its remaining occurrence. [verify_dwg.mjs](verify_dwg.mjs) rechecks all entries from the DWG bytes without loading the extractor. It checks top-level MTEXT only, excluding block contents, geometry and any hidden or non-text data.

For optional verification in a disposable checkout, download the three pinned URLs from that file into a directory as DS0.dwg, DS1.dwg and DS4.dwg. With Node.js 20+ and the indicated package available at the repository root, run the following. The ordinary Windows run requires neither Node nor DWG files.

```console
npm install --no-save --package-lock=false --ignore-scripts @mlightcad/libredwg-web@0.10.1
node tests/cad/verify_dwg.mjs DWG_DIR
```

## Windows verification

Use a checkout with Python 3.10+ and olefile 0.47. For an offline workstation transfer the verified cache and a local wheel directory. From PowerShell at the repository root run the following, checking each exit code. Expect 0 except for the last command, which must return 1 while the reviews above remain open.

```powershell
$env:PYTHONUTF8 = "1"
$env:PYTHONPATH = "src"
python -m pip install --no-index --find-links .\wheels olefile==0.47
python -m unittest discover -s tests -v
python tests/cad/run.py --raw-only --report .cad-cache/extraction.json
python tests/cad/run.py --report .cad-cache/regression.json
python tests/cad/pinned_recovery.py -v
python tests/cad/run.py --strict --report .cad-cache/review.json
```

On a connected Windows staging machine with matching Python and architecture, prepare the wheel directory with `python -m pip wheel --wheel-dir wheels . olefile==0.47 PyMuPDF==1.26.6`. Transfer the checkout, wheels and populated cache together. Run `python tests/verify_wheel.py wheels` after installing olefile. The probe installs the project wheel in a temporary directory and checks the HTTP response against the source HTML. Use the [PDF commands](#reproduction-on-windows) without `--fetch` for offline validation. The cache should contain ten LC and seven NIST PDFs. Both PDF runners accept `--strict`. Inspect errors before interpreting exit code 1 as an open review.

For independent native acceptance, use read-only copies and record hashes, SolidWorks version, configuration, rebuild state and load warnings. Enumerate annotations and DimXpert features independently of this parser, recording object identifiers, status, attached geometry, values and units. Check Line Profile6 (CTC-02) and Flatness1 (FTC-10) for suppression, invalid references or presentation-only status. For FTC-11 compare the displayed 1.92±0.08, Annotations/TXD3 and Sketch1/D4 (1.93) by object association. Their identity remains unresolved. For LC9 compare the native sheet list with the two preview streams and export all real sheets. For each drawing lacking a PDF, retain a reviewed per-sheet export and object inventory with source revision before claiming external coverage. Report unmatched and extra objects separately. No full-corpus recall follows from the frozen output or the PDF subset.

## Reviewing changes

1. Check the source hash and inspect the named stream at the reported offsets. Obtain an independent reference where possible, including the specific sheet, object, units and source revision. For full coverage, compare a separately enumerated SolidWorks object list and rendered pages, recording omissions and extras.
2. Inspect `changed_groups` in the report and compare the original and proposed raw JSON. `checks.snapshot` computes SHA-256 over UTF-8 compact JSON with keys sorted and list order preserved. The baseline uses previous analysis results and the new raw inventory. PMI columns are `id, kind, name, features, tolerance, plus_tol, minus_tol, datum_label`. Historical paragraph indices refer to zero-based normalized `drawing.raw_texts`.
3. After review, update only affected rows, hashes and scoped issue codes in [baseline.json](baseline.json). Document why in the change and rerun both stages. Reference changes need their own source evidence. The runner never rewrites the baseline.
