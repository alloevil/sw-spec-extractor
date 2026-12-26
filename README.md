<p align="center">
  <img src="./assets/readme/hero.svg" width="100%" alt="sw-spec-extractor: MIT-licensed pure-Python extractor for SolidWorks technical requirements, 3D notes, DimXpert PMI, 2D drawing texts, custom properties, and preview PNGs">
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.1.0-38bdf8.svg?style=flat-square" alt="Version 0.1.0">
  <img src="https://img.shields.io/badge/Python-3.10+-3776AB.svg?style=flat-square" alt="Python 3.10+">
  <img src="https://img.shields.io/badge/license-MIT-34d399.svg?style=flat-square" alt="MIT License">
  <img src="https://img.shields.io/badge/SolidWorks-not%20required-0284c7.svg?style=flat-square" alt="No SolidWorks Required">
</p>

<p align="center">
  <strong>Extract technical requirements, notes, custom properties, DimXpert PMI, and preview images from SolidWorks <code>.sldprt</code> and <code>.slddrw</code> files — no SolidWorks installation required.</strong>
</p>

<p align="center">
  <a href="#why-sw-spec-extractor">Why sw-spec-extractor</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#repository-structure">Repository Structure</a>
</p>

---

## Why sw-spec-extractor

Most open-source SolidWorks readers either focus on full B-rep CAD geometry under copyleft (`AGPL-3.0`) / non-commercial licenses or require a licensed Windows SolidWorks / Document Manager SDK. **sw-spec-extractor** is a clean-room **MIT-licensed** pure-Python package built specifically for specification, metadata, and engineering-note extraction:

- **Both Container Generations**: Reads SolidWorks **2015+ proprietary block-stream containers** (`14 00 06 00 08 00`, bit-rotated stream names, raw DEFLATE payloads) as well as **pre-2015 OLE2 / CFB** files (including embedded Excel design tables).
- **2D Engineering Drawings (`.slddrw`)**: Extracts all `Contents/DisplayLists` text records with sheet coordinates (`x_mm`, `y_mm`) and font heights, automatically merges left-aligned multi-line paragraphs, and highlights technical requirement candidates (`技术要求`, `NOTES`, `UNLESS OTHERWISE SPECIFIED`, numbered clauses).
- **3D Parts (`.sldprt`)**: Extracts 3D Notes (`moGenericText_c`), user comments (`moComment`), summary & custom/configuration properties, `MATERIALTREE` materials & mass properties, `SWIFT/` DimXpert PMI tolerances/datums, and `PMISemanticDataDB` records.
- **Local Web UI & CLI**: Drag-and-drop multiple files or scan a local directory, filter drawing text by keyword, copy unified technical requirements in one click, inspect embedded `PreviewPNG` / `ModelBasedImages` / `Images/Sheet_*` previews, and export structured JSON.

<p align="center">
  <img src="./assets/readme/webui-preview.png" width="100%" alt="sw-spec-extractor local Web UI showing extracted 2D drawing technical requirement blocks, file list, and tabs">
</p>

---

## Architecture

<p align="center">
  <img src="./assets/readme/architecture.svg" width="100%" alt="sw-spec-extractor architecture showing SolidWorks containers, pure-Python parser modules, local Web UI, CLI, and preview PNG extraction">
</p>

---

## Quick Start

### Prerequisites

- **Python `>= 3.10`**
- **`olefile >= 0.47`** (installed automatically)

### 1. Clone and Install

```powershell
git clone git@github.com:alloevil/sw-spec-extractor.git
cd sw-spec-extractor
pip install -e .
```

### 2. Launch the Local Web UI

```powershell
python run_webui.py
```

Opens `http://127.0.0.1:8788/` in your browser. Drag and drop `.sldprt` / `.slddrw` files directly onto the page, or enter a local folder path and click **Scan** to batch-extract specifications.

- Optional: point `SW_SAMPLES_DIR` to a folder of `.sldprt` / `.slddrw` files to enable the **Load Built-in Demo** button:

```powershell
$env:SW_SAMPLES_DIR = "path\to\your\samples"
python run_webui.py
```

### 3. Use the CLI

```powershell
sw-spec-cli path\to\part.sldprt path\to\drawing.slddrw
```

Outputs structured JSON containing `technical_requirements`, `custom_properties`, `configurations`, `notes_3d`, `dimxpert_pmi`, `pmi_semantic_db`, and `drawing` text blocks.

### Extract source records before interpreting requirements

```powershell
sw-spec-cli --raw path\to\drawing.slddrw path\to\part.sldprt
```

The Python equivalent is `extract_bytes(data, filename)`. This mode preserves display text and symbols, transforms, repeated strings, whitespace, offsets and unrounded coordinates. It also exposes XML elements, linked annotation objects, possible feature strings, decoded DimXpert entities and document properties. It runs without paragraph grouping or requirement classification.

`stream_audit` checks the directory, stream lengths and CRCs for recognized block containers. To retain all decoded stream bytes, including uninterpreted data, use `sw-spec-cli --raw --include-streams FILE` or `extract_bytes(data, filename, include_streams=True)`. These large exports may contain private metadata. Retain the original CAD file as well. See the [field and verification guide](tests/cad/README.md).

### Reading drawing notes

`drawing.raw_texts` preserves individual text records and their coordinates. The extractor groups nearby lines on the same sheet, joins detached list numbers to their text and looks for Chinese and English manufacturing instructions. It keeps dimensions and empty title fields out of note paragraphs. Check `drawing.spec_candidates` against the original drawing before using the results for manufacturing.

When the file supplies sheet names, look for `sheet_name` on text records, merged blocks and drawing requirements. Some multi-sheet files store view annotations after the sheet lists. If the extractor cannot identify their sheet, it returns `null` and keeps those records separate. Without sheet metadata it uses the original single-sheet layout. An incomplete or ambiguous directory keeps annotations isolated. For verified multi-sheet views, normalized records carry the display offset and view trailer location. The drawing tab shows symbols separately from text.

Check `drawing.material_evidence` for supported material labels and alloy declarations. A `grade` or `temper` conflict flags different source strings for engineering review. The UI shows the original values and offsets. These fields never override the part material or add a new manufacturing instruction.

---

## Source evidence

Both raw and analyzed JSON include `swift_prefix` for display frames preceding the serialized DimXpert root. These may overlap typed annotations. Keep the two populations separate. Part analysis includes `dimension_evidence` for XML dimensions and displayed ± strings with no inferred association. The PMI tab shows these records separately. `binary_values` retains repeated D/TXD names with stream offsets and unrounded scalars. `compound_widths` follows explicit dimension and geometry references. Raw scalars and geometry widths can use different units.

Overlapping first-angle and third-angle labels are reported in `drawing.projection_review`. `drawing.projection_layers` records the layer name, raw mask and style offset when an uninterrupted display sequence links them. Check the intended projection in the original drawing before using it.

`drawing.sources` keeps unassigned material cache records and flags selected inconsistencies with engineering notes, empty property links and mismatched model references. Review these separately from the extracted instructions. A cached material may belong to a different view or configuration.

The requirements list can also contain numbered notes confirmed by matching XML and feature text, and drawing finish labels paired with an adjacent value. Use their stream and `offsets` to inspect the original records. A bare finish value carries no inferred unit.

## CAD regression

```console
python tests/cad/run.py --fetch --raw-only
python tests/cad/run.py
```

The [corpus and review guide](tests/cad/README.md) covers 11 NIST parts and 30 drawings. The first command downloads missing fixtures into `.cad-cache/` and checks extraction. The second runs offline and checks both the historical output and the current default analysis. A passing regression means the reviewed baseline is stable. Open questions about completeness appear separately in `cad-report.json`. Use `--strict` to fail on open reviews or missing external PDF coverage.

The [Windows and offline instructions](tests/cad/README.md#windows-verification) cover installation and the optional PDF probes. CI checks both Windows and Linux. The [NIST probe](tests/cad/nist_pdf.py) and [LC comparison](tests/cad/pdf_text.py) require PyMuPDF only for testing. Each reports its own sample population.

## Repository Structure

| Path | Purpose | Committed to Git |
| --- | --- | --- |
| `src/sw_spec_extractor/container.py` | SolidWorks 2015+ block & pre-2015 OLE2 container parser | Yes |
| `src/sw_spec_extractor/properties.py` | Summary, custom/config properties, materials, mass, embeddings | Yes |
| `src/sw_spec_extractor/notes.py` | 3D Notes (`moGenericText_c`), `PMISemanticDataDB`, DimXpert PMI | Yes |
| `src/sw_spec_extractor/dimensions.py` | Unrounded dimension records and width references | Yes |
| `src/sw_spec_extractor/swift.py` | Pre-root SWIFT display frames and diagnostic strings | Yes |
| `src/sw_spec_extractor/evidence.py` | Stream audit, XML inventory and linked annotation objects | Yes |
| `src/sw_spec_extractor/drawing.py` | `.slddrw` `DisplayLists` text extraction & paragraph merging | Yes |
| `src/sw_spec_extractor/images.py` | Embedded PNG extraction (`PreviewPNG`, `ModelBasedImages`, sheets) | Yes |
| `src/sw_spec_extractor/analyzer.py` | Unified extraction pipeline & `sw-spec-cli` entrypoint | Yes |
| `src/sw_spec_extractor/webui.py` | Local HTTP server & API (`/api/analyze-upload`, `/api/scan-path`) | Yes |
| `src/sw_spec_extractor/static/index.html` | Drag-and-drop Web UI frontend | Yes |
| `tests/test_extractor.py` | Unit tests & integration test suite | Yes |
| `tests/test_drawing.py` | Drawing note, title field and sheet attribution tests | Yes |
| `tests/cad/` | Pinned sample manifest, extraction checks, PDF references and regression snapshots | Yes |
| `assets/readme/` | Project-native SVG hero, architecture diagram & UI screenshot | Yes |
| `samples/`, `preview_pngs/` | Local sample CAD files & exported PNGs | **No (`.gitignore`)** |

> [!NOTE]
> `sw-spec-extractor` is a clean-room **MIT-licensed** implementation using only the Python standard library and `olefile`. Binary `.sldprt` / `.slddrw` sample files under `samples/` are excluded by `.gitignore`.
