"""Clean-room 2D .SLDDRW text, paragraph, and technical requirement extractor (MIT)."""

from __future__ import annotations

import re
import struct
from typing import Any

from .container import Container
from .notes import read_mfc_cstring

_HEADING = re.compile(
    r"(?:技术(?:要求|说明|条件)|注意事项|工艺要求|除非另(?:有规定|有说明|外指定)|"
    r"(?:(?:general\s+)?notes?|comments?)(?:\s*[:：(]?\s*unless\s+otherwise\s+specified\)?)?|"
    r"unless\s+otherwise\s+specified)\s*[:：]?", re.I,
)
_LABEL = re.compile(
    r"(?:材料|比例|重量|数量|设计|审核|批准|签名|日期|图号|公差|表面粗糙度|"
    r"未注(?:线性|角度)?(?:尺寸|形位)?公差|表面处理|热处理|"
    r"drawn|checked|approved|reviewed|date|title|material|finish|tolerances?|"
    r"(?:eng|mfg) appr\.?|q\.a\.|dwg\.?\s*no\.?|name|size|angle|angular|fractional|"
    r"machined surface finishes|part number|description|scale|rev\.?|sheet|weight)\s*[:：]?", re.I,
)
# A decimal point inside a dimension is not a clause separator.
_MARKER = r"(?:\d{1,3}(?:[.．](?!\s*\d)|[、)）])|[(（]\d{1,3}[)）]|[•●]|-(?=\s))"
CLAUSE_PREFIX_RE = re.compile(r"^" + _MARKER + r"\s*")
_DETACHED_MARKER = re.compile(_MARKER)
_WORDS = re.compile(r"[\u3400-\u9fff]|[a-z]{2,}", re.I)
_DIMENSION = re.compile(
    r"(?:\d+\s*[x×]\s*)?(?:[Ø⌀ΦRM]\s*)?[+\-±]?(?:\d+(?:[.．]\d+)?|\.\d+)"
    r"(?:\s*(?:[x×±+\-]\s*[\d.]+h?|mm|cm|in|毫米|°|(?:完全)?贯穿|通孔|thru|through|deep))*", re.I,
)
SPEC_KEYWORDS_RE = re.compile(
    r"技术(?:要求|说明|条件)|注意事项|工艺要求|表面处理|热处理|阳极氧化|硬质氧化|"
    r"喷砂|喷塑|喷粉|电镀|镀[锌镍铬锡]|钝化|发黑|淬火|回火|退火|正火|渗碳|氮化|"
    r"去除?毛刺|清除毛刺|倒钝|倒角|未注(?:线性)?(?:尺寸|形位|角度)?公差|二次加工(?=[\u3400-\u9fff])|"
    r"(?:须|需|应|要|请|禁止|不得)(?:进行)?(?:加工|攻丝|钻孔|焊接|打磨|抛光)|"
    r"表面粗糙度|膜厚|盐雾(?:试验|测试|要求)|尺寸(?:单位|使用)|不调整工程图比例|"
    r"\b(?:deburr(?:ed|ing)?|remove (?:all )?burrs?|break (?:all )?sharp edges?|"
    r"anodi[sz]\w*|heat[ -]treat\w*|powder coat\w*|surface finish(?:es)?|"
    r"(?:uniform|machined) fillets?|after plating|interpret drawing per|"
    r"(?:all )?dimensions (?:are )?in|all units|applicable standards|do not scale|"
    r"shall (?:be|not)|holes are to be|unless otherwise specified)\b|"
    r"^(?:general )?(?:notes?|comments?)\s*[:：(]", re.I,
)


def _is_prose(text: str) -> bool:
    return bool(_WORDS.search(text) and not _LABEL.fullmatch(text) and not _DIMENSION.fullmatch(text))


def is_spec_text(text: str) -> bool:
    """Recognize substantive notes, including instructions split over several lines."""
    lines = [s.strip() for s in text.splitlines() if s.strip()]
    body = [s for s in lines if not _HEADING.fullmatch(s) and _is_prose(s)]
    if not body:
        return False
    if _HEADING.fullmatch(lines[0]):
        return True
    # Keep English word boundaries while joining wrapped Chinese words.
    prose = re.sub(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])", "", " ".join(body))
    if _HEADING.fullmatch(prose):
        return False
    if SPEC_KEYWORDS_RE.search(prose):
        return True
    return sum(bool(CLAUSE_PREFIX_RE.match(s)) for s in body) >= 2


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


def _sheet_ends(dl: bytes, names: list[str]) -> list[tuple[int, str]]:
    """Locate the trailers of sheet-level display lists, before the view records."""
    if len(names) < 2:
        return []
    ends = []
    expected = set(names)
    if len(expected) != len(names):
        return []
    for marker in re.finditer(b"\xff\xfe\xff", dl):
        pos = marker.start()
        if pos < 16:
            continue
        # Sheet dimensions in metres, MFC sheet name, then two flags. A sheet
        # name printed in the title block alone is not a reliable boundary.
        width, height = struct.unpack_from("<dd", dl, pos - 16)
        if not (0.01 <= width <= 50 and 0.01 <= height <= 50):
            continue
        name, end = read_mfc_cstring(dl, pos)
        if not name or not dl.startswith(struct.pack("<II", 1, 1), end):
            continue
        if name not in expected:
            name = name.removesuffix("-Active")
        if name in expected:
            ends.append((pos, name))
    # A missing trailer makes positional assignment ambiguous.
    if len(ends) != len(names) or {name for _, name in ends} != expected:
        return []
    return ends


def extract_displaylist_texts(
    container: Container, *, sheet_names: list[str] | None = None
) -> list[dict[str, Any]]:
    """Extract all text items (type=18) and nearby font heights (type=10) from DisplayLists."""
    blob = container.get("Contents/DisplayLists")
    if blob is None:
        return []
    dl = blob.data
    items: list[dict[str, Any]] = []
    names = read_sheet_names(container) if sheet_names is None else sheet_names
    ends = iter(_sheet_ends(dl, names))
    single_sheet = names[0] if len(names) == 1 else None
    boundary, sheet = next(ends, (len(dl), single_sheet))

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
                        while pos > boundary:
                            boundary, sheet = next(ends, (len(dl), None))
                        items.append(
                            {
                                **({"sheet_name": sheet} if names else {}),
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


def _join_markers(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach separately drawn list numbers to the nearest prose on the same baseline."""
    rows = rows.copy()
    joined = set()
    for i, mark in enumerate(rows):
        if not _DETACHED_MARKER.fullmatch(mark["text"]):
            continue
        h = mark.get("font_height_mm") or 3.0
        matches = (
            (row["x_mm"] - mark["x_mm"], j)
            for j, row in enumerate(rows)
            if abs(row["y_mm"] - mark["y_mm"]) <= h * 0.15
            and 0 < row["x_mm"] - mark["x_mm"] <= h * 4
            and _is_prose(row["text"]) and not CLAUSE_PREFIX_RE.match(row["text"])
        )
        nearest = min(matches, default=None)
        if nearest:
            _, j = nearest
            rows[j] = {**rows[j], "text": mark["text"] + " " + rows[j]["text"]}
            joined.add(i)
    return [row for i, row in enumerate(rows) if i not in joined]


def _merge_sheet(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered = sorted(_join_markers(rows), key=lambda t: (-t["y_mm"], t["x_mm"]))
    prose = [_is_prose(t["text"]) for t in ordered]
    used = [False] * len(ordered)
    blocks: list[dict[str, Any]] = []

    for i, head in enumerate(ordered):
        if used[i]:
            continue
        used[i] = True
        lines = [head]
        cur = head
        h = head.get("font_height_mm") or 3.0
        max_step = max(6.5, h * 2.4)
        heading = _HEADING.fullmatch(head["text"])
        left = head["x_mm"]
        for j in range(i + 1, len(ordered)):
            if not prose[i]:
                break
            if used[j]:
                continue
            cand = ordered[j]
            dy = cur["y_mm"] - cand["y_mm"]
            if dy > max_step:
                break
            dx = cand["x_mm"] - left
            indent = heading and len(lines) == 1 and 0 < dx <= 3.5 * h
            if dy < 0.5 or (abs(dx) > 3.0 and not indent):
                continue
            if not prose[j] or _HEADING.fullmatch(cand["text"]):
                break
            if indent:
                left = cand["x_mm"]
            lines.append(cand)
            used[j] = True
            cur = cand

        merged_text = "\n".join(line["text"] for line in lines)
        blocks.append(
            {
                **({"sheet_name": head["sheet_name"]} if "sheet_name" in head else {}),
                "x_mm": head["x_mm"],
                "y_mm": head["y_mm"],
                "line_count": len(lines),
                "is_spec_candidate": is_spec_text(merged_text),
                "text": merged_text,
            }
        )
    return blocks


def merge_text_paragraphs(texts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Merge each sheet separately. Without sheet metadata, keep single-sheet behavior."""
    groups: dict[str | int, list[dict[str, Any]]] = {}
    for i, item in enumerate(texts):
        # Unassigned views in a multi-sheet document must not be combined by XY.
        sheet = item.get("sheet_name", "")
        groups.setdefault(i if sheet is None else sheet, []).append(item)
    return [block for rows in groups.values() for block in _merge_sheet(rows)]


def extract_drawing_info(container: Container) -> dict[str, Any]:
    """Extract sheet names, raw display texts, merged paragraphs, and spec candidates."""
    sheets = read_sheet_names(container)
    raw_texts = extract_displaylist_texts(container, sheet_names=sheets)
    paragraphs = merge_text_paragraphs(raw_texts)
    spec_candidates = [p for p in paragraphs if p["is_spec_candidate"]]
    return {
        "sheet_names": sheets,
        "text_count": len(raw_texts),
        "raw_texts": raw_texts,
        "merged_blocks": paragraphs,
        "spec_candidates": spec_candidates,
    }
