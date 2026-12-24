"""Clean-room 2D .SLDDRW text, paragraph, and technical requirement extractor (MIT)."""

from __future__ import annotations

import re
import struct
from typing import Any

from .container import Container
from .notes import read_mfc_cstring

SPEC_KEYWORDS_RE = re.compile(
    r"(技术要求|技术说明|技术条件|注意事项|表面处理|热处理|未注公差|倒角|去毛刺|"
    r"notes?\s*\(|notes?\s*:|unless\s+otherwise|comments?\s*:|uniform|all\s+units|applicable\s+standards)",
    re.IGNORECASE,
)
CLAUSE_PREFIX_RE = re.compile(r"^(?:\d+[.、\)]|\(\d+\)|（\d+）|-\s+)")


def read_sheet_names(container: Container) -> list[str]:
    """Read sheet names from SheetPreviews/SheetNames."""
    blob = container.get("SheetPreviews/SheetNames")
    if blob is None or len(blob.data) < 2:
        return []
    data = blob.data
    count = struct.unpack_from("<H", data, 0)[0]
    pos = 2
    names: list[str] = []
    for _ in range(count):
        name, next_pos = read_mfc_cstring(data, pos)
        if name is None:
            break
        names.append(name)
        pos = next_pos
    return names


def extract_displaylist_texts(container: Container) -> list[dict[str, Any]]:
    """Extract all text items (type=18) and nearby font heights (type=10) from DisplayLists."""
    blob = container.get("Contents/DisplayLists")
    if blob is None:
        return []
    dl = blob.data
    items: list[dict[str, Any]] = []

    # Locate type=18 text records: [code u32][18 u32][x f64][y f64][z f64][d3 f64][d4 f64][ff fe ff ...]
    pos = dl.find(b"\xff\xfe\xff")
    while pos != -1:
        if pos >= 48:
            code, rec_type, x_m, y_m, _z_m, _d3, _d4 = struct.unpack_from("<II5d", dl, pos - 48)
            if (
                rec_type == 18
                and 16 <= code <= 4096
                and -50.0 <= x_m <= 50.0
                and -50.0 <= y_m <= 50.0
            ):
                txt, end_pos = read_mfc_cstring(dl, pos)
                if txt is not None:
                    clean = txt.replace("\r\n", "\n").strip()
                    if clean:
                        font_h_mm = _find_preceding_font_height(dl, pos - 48)
                        items.append(
                            {
                                "x_mm": round(x_m * 1000.0, 2),
                                "y_mm": round(y_m * 1000.0, 2),
                                "font_height_mm": font_h_mm,
                                "text": clean,
                            }
                        )
                    pos = dl.find(b"\xff\xfe\xff", end_pos)
                    continue
        pos = dl.find(b"\xff\xfe\xff", pos + 3)
    return items


def _find_preceding_font_height(dl: bytes, text_rec_off: int) -> float | None:
    """Look shortly before a text record for a type=10 font height (meters -> mm)."""
    window_start = max(0, text_rec_off - 160)
    chunk = dl[window_start:text_rec_off]
    idx = chunk.rfind(b"\x0a\x00\x00\x00")
    if idx != -1 and idx + 12 <= len(chunk):
        h_m = struct.unpack_from("<d", chunk, idx + 4)[0]
        if 0.0003 <= h_m <= 0.2:
            return round(h_m * 1000.0, 2)
    return None


def merge_text_paragraphs(texts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge multi-line drawing notes that share left-alignment and descending y."""
    if not texts:
        return []

    ordered = sorted(texts, key=lambda t: (-t["y_mm"], t["x_mm"]))
    used = [False] * len(ordered)
    blocks: list[dict[str, Any]] = []

    for i, head in enumerate(ordered):
        if used[i]:
            continue
        used[i] = True
        lines = [head]
        cur = head
        for j in range(i + 1, len(ordered)):
            if used[j]:
                continue
            cand = ordered[j]
            dx = abs(cand["x_mm"] - head["x_mm"])
            dy = cur["y_mm"] - cand["y_mm"]
            h = head.get("font_height_mm") or 3.0
            max_step = max(6.5, h * 2.4)
            if dx <= 3.0 and 0.5 <= dy <= max_step:
                # Avoid merging unrelated same-size title block fields unless line starts like continuation
                lines.append(cand)
                used[j] = True
                cur = cand

        merged_text = "\n".join(line["text"] for line in lines)
        is_spec = bool(SPEC_KEYWORDS_RE.search(merged_text)) or (
            len(lines) >= 2 and any(CLAUSE_PREFIX_RE.match(line["text"]) for line in lines)
        )
        blocks.append(
            {
                "x_mm": head["x_mm"],
                "y_mm": head["y_mm"],
                "line_count": len(lines),
                "is_spec_candidate": is_spec,
                "text": merged_text,
            }
        )
    return blocks


def extract_drawing_info(container: Container) -> dict[str, Any]:
    """Extract sheet names, raw display texts, merged paragraphs, and spec candidates."""
    sheets = read_sheet_names(container)
    raw_texts = extract_displaylist_texts(container)
    paragraphs = merge_text_paragraphs(raw_texts)
    spec_candidates = [p for p in paragraphs if p["is_spec_candidate"]]
    return {
        "sheet_names": sheets,
        "text_count": len(raw_texts),
        "raw_texts": raw_texts,
        "merged_blocks": paragraphs,
        "spec_candidates": spec_candidates,
    }
