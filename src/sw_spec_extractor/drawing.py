"""Clean-room 2D .SLDDRW text, paragraph, and technical requirement extractor (MIT)."""

from __future__ import annotations

import math
import re
import struct
from collections import Counter
from collections.abc import Iterator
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
        if not name or name in names or "\ufffd" in name:
            return []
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


def _view_ends(dl: bytes, sheets: list[tuple[int, str]]) -> list[tuple[int, str]]:
    """Validate a complete view directory before using its zero-based sheet indices."""
    if not sheets:
        return []
    _, end = read_mfc_cstring(dl, sheets[-1][0])
    if end + 46 > len(dl):
        return []
    # The final sheet trailer includes flags and four doubles before the view count.
    count, = struct.unpack_from("<I", dl, end + 42)
    if not count:
        return []
    start = end + 46
    ends = []
    marker = dl.find(b"\xff\xfe\xff", start)
    while marker >= 0:
        # The state name is preceded by a fixed view descriptor. Its text varies
        # with the model and language and is never used to guess the sheet.
        if marker >= start + 335 and dl[marker-4:marker] == b"\x01\0\0\0":
            state, after = read_mfc_cstring(dl, marker)
            if state and dl.startswith(b"\0\0\0\0\xff\xff\xff\xff", after + 4):
                index, kind = struct.unpack_from("<II", dl, marker - 335)
                if index >= len(sheets) or kind not in (2, 3):
                    return []
                ends.append((marker, sheets[index][1]))
                start = after + 12
        marker = dl.find(b"\xff\xfe\xff", marker + 3)
    return ends if len(ends) == count else []


def _display_header(data: bytes, pos: int) -> tuple[int, int] | None:
    """Match the CString to a plain, translated or oriented display record."""
    for kind, size in ((18, 48), (19, 52)):
        # A transform carries two flags and either 4 or 13 doubles.
        for extra, prefix in ((0, b"\0\0\0\0"), (34, b"\1\0\0\0\0"), (106, b"\1\0\0\0\1")):
            start = pos - size - extra
            if start >= 0 and struct.unpack_from("<I", data, start + 4)[0] == kind:
                if data.startswith(prefix, start + 32):
                    return start, kind
    return None


def iter_display_items(
    container: Container, names: list[str], *, legacy: bool = False
) -> Iterator[dict[str, Any]]:
    """Read text (18) and paired symbol names (19) in native stream order."""
    blob = container.get("Contents/DisplayLists")
    if blob is None:
        return
    dl = blob.data
    sheets = _sheet_ends(dl, names)
    aligned = [name for _, name in sheets] == names
    views = _view_ends(dl, sheets) if aligned and not legacy else []
    ends = iter(sheets + views)
    single_sheet = names[0] if len(names) == 1 else None
    boundary, sheet = next(ends, (len(dl), single_sheet))
    cursor = 0
    while (pos := dl.find(b"\xff\xfe\xff", cursor)) >= 0:
        cursor = pos + 3
        header = _display_header(dl, pos)
        if header is None:
            continue
        start, kind = header
        code, _, x, y, z = struct.unpack_from("<II3d", dl, start)
        if legacy and (kind != 18 or not (16 <= code <= 4096 and -50 <= x <= 50 and -50 <= y <= 50)):
            continue
        while pos > boundary:
            boundary, sheet = next(ends, (len(dl), None))
        first, end = read_mfc_cstring(dl, pos)
        record: dict[str, Any] = {
            "stream": blob.name,
            "offset": start,
            "code": code,
            "sheet_name": sheet,
            "x_m": x if math.isfinite(x) else None,
            "y_m": y if math.isfinite(y) else None,
            "z_m": z if math.isfinite(z) else None,
            "font_height_mm": _find_preceding_font_height(dl, start),
        }
        if views and pos > sheets[-1][0] and boundary < len(dl):
            record["view_trailer_offset"] = boundary
            record["sheet_index_offset"] = boundary - 335
        if dl[start + 32]:
            n = 13 if dl[start + 36] else 4
            values = struct.unpack_from(f"<{n}d", dl, start + 37)
            record["transform"] = [v if math.isfinite(v) else None for v in values]
            record["string_offset"] = pos
        if kind == 19:
            second, end = read_mfc_cstring(dl, end) if first is not None else (None, end)
            record.update(family=first, symbol=second)
            strings = (first, second)
        else:
            record["text"] = first
            strings = (first,)
        if None in strings:
            if not legacy:
                yield {**record, "end": None, "error": "invalid length"}
            continue
        if any("\ufffd" in s for s in strings if s):
            record["warning"] = "replacement character"
        record["end"] = end
        yield record
        cursor = end


def iter_display_records(
    container: Container, names: list[str], *, legacy: bool = False
) -> Iterator[dict[str, Any]]:
    """Select text records while keeping the normalized drawing interface stable."""
    for record in iter_display_items(container, names, legacy=legacy):
        if "text" in record:
            yield record


def _view_source(record: dict) -> dict:
    if "view_trailer_offset" not in record:
        return {}
    return {k: record[k] for k in ("offset", "view_trailer_offset", "sheet_index_offset")}


def extract_displaylist_texts(
    container: Container, *, sheet_names: list[str] | None = None, resolve_views: bool = True
) -> list[dict[str, Any]]:
    """Preserve the normalized filters and carry verified view ownership into analysis."""
    names = read_sheet_names(container) if sheet_names is None else sheet_names
    has_directory = bool(names or container.get("SheetPreviews/SheetNames"))
    items = []
    for rec in iter_display_records(container, names, legacy=not resolve_views):
        if (not rec.get("text") or not 16 <= rec["code"] <= 4096
                or any(rec[k] is None or abs(rec[k]) > 50 for k in ("x_m", "y_m"))):
            continue
        clean = rec["text"].replace("\r\n", "\n").strip()
        if clean:
            items.append({
                **({"sheet_name": rec["sheet_name"]} if has_directory else {}),
                **_view_source(rec),
                "x_mm": round(rec["x_m"] * 1000.0, 2),
                "y_mm": round(rec["y_m"] * 1000.0, 2),
                "font_height_mm": rec["font_height_mm"],
                "text": clean,
            })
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
                **_view_source(head),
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
        # View coordinates are local. Keep each annotation isolated as in the historical output.
        sheet = item.get("sheet_name", "")
        groups.setdefault(i if sheet is None or "view_trailer_offset" in item else sheet, []).append(item)
    return [block for rows in groups.values() for block in _merge_sheet(rows)]


def extract_drawing_info(container: Container, *, resolve_views: bool = True) -> dict[str, Any]:
    """Extract sheet names, raw display texts, merged paragraphs, and spec candidates."""
    sheets = read_sheet_names(container)
    raw_texts = extract_displaylist_texts(container, sheet_names=sheets, resolve_views=resolve_views)
    paragraphs = merge_text_paragraphs(raw_texts)
    spec_candidates = [p for p in paragraphs if p["is_spec_candidate"]]
    return {
        "sheet_names": sheets,
        "text_count": len(raw_texts),
        "raw_texts": raw_texts,
        "merged_blocks": paragraphs,
        "spec_candidates": spec_candidates,
    }


def finish_pairs(items: list[dict], xml_notes: set[str]) -> list[dict]:
    """Join split title-block notes only with independent text and layout evidence."""
    if not xml_notes:
        return []
    candidates = []
    owners: Counter[int] = Counter()
    for i, label in enumerate(items):
        title = (label.get("text") or "").strip()
        if not re.fullmatch(r"(?:machined )?surface finish(?:es)?\s*[:：]?|表面粗糙度\s*[:：]?", title, re.I):
            continue
        sheet, height = label.get("sheet_name"), label.get("font_height_mm")
        if not sheet or not height or "transform" in label:
            continue
        if label.get("x_m") is None or label.get("y_m") is None:
            continue

        # A value immediately to the right, within one text height vertically.
        # Count competing labels and numbers before using XML or stream adjacency.
        nearby = []
        for j, row in enumerate(items):
            if not _same_space(label, row) or row.get("x_m") is None or row.get("y_m") is None:
                continue
            if not re.fullmatch(r"(?:Ra\s*)?\d+(?:[.,]\d+)?", (row.get("text") or "").strip(), re.I):
                continue
            dx = (row["x_m"] - label["x_m"]) * 1000 / height
            dy = abs(row["y_m"] - label["y_m"]) * 1000 / height
            if 0.4 * len(title) <= dx <= len(title) + 2 and dy <= 1.05:
                nearby.append(j)
                owners[j] += 1
        if nearby != [i + 1] or title not in xml_notes:
            continue
        value = items[i + 1]
        text = value["text"].strip()
        if text in xml_notes and value.get("font_height_mm") == height:
            pair = {
                "source": "Drawing finish pair",
                "sheet_name": sheet,
                "text": title + "\n" + text,
                "stream": "Contents/DisplayLists",
                "offsets": [label["offset"], value["offset"]],
            }
            candidates.append((i + 1, pair))
    return [pair for j, pair in candidates if owners[j] == 1]


# Title block material entries are distinct from instructions and BOM rows.
_MATERIAL_VALUE = re.compile(
    r"\b(?:alumin(?:um|ium)|steel|titanium|acrylic|polymer|thermoplastic|brass|"
    r"see bill of materials)\b|铝合金|不锈钢|合金钢|黄铜|尼龙",
    re.I,
)
_ALLOY = r"(?P<grade>[1-8]\d{3})(?:-(?P<temper>[A-Z]\d{1,3}|\d{1,3}[A-Z]))?"
_ALLOY_CLAUSE = re.compile(r"\d+[.、]\s*材料(?:及成型工艺)?[:：]\s*铝合金\s*" + _ALLOY + r"(?=[ +;；，,]|$)")
_ALLOY_ENTRY = re.compile(_ALLOY + r"(?:\s*(?:铝)?合金)?")


def _same_space(a: dict, b: dict) -> bool:
    # Saved title blocks have sub-picometre roundoff in the drawing plane.
    az, bz = a.get("z_m", 0), b.get("z_m", 0)
    if az is None or bz is None or not math.isclose(az, bz, abs_tol=1e-12, rel_tol=0):
        return False
    return bool(
        a.get("sheet_name")
        and all(a.get(k) == b.get(k) for k in ("sheet_name", "view_trailer_offset"))
        and "transform" not in a
        and "transform" not in b
    )


def _material_record(rows: list[dict], conflict: str | None = None) -> dict:
    return {
        "sheet_name": rows[0]["sheet_name"],
        "stream": "Contents/DisplayLists",
        "offsets": [r["offset"] for r in rows],
        "text": "\n".join(r["text"].strip() for r in rows),
        "conflict": conflict,
    }


def _under_label(label: dict, group: list[dict]) -> bool:
    height = (label.get("font_height_mm") or 0) / 1000
    if height <= 0 or label.get("x_m") is None or label.get("y_m") is None:
        return False
    last = label["y_m"]
    for row in group:
        if not _same_space(label, row) or row.get("x_m") is None or row.get("y_m") is None:
            return False
        if not (
            -height <= row["x_m"] - label["x_m"] <= 18 * height
            and 0.5 * height <= last - row["y_m"] <= 3 * height
        ):
            return False
        last = row["y_m"]
    return True


def drawing_materials(items: list[dict], xml_notes: set[str]) -> list[dict]:
    """Pair complete XML notes with explicit labels or numbered alloy instructions."""
    if not xml_notes:
        return []
    texts = [(r.get("text") or "").strip() for r in items]
    candidates = {}
    clauses = set()
    for note in xml_notes:
        lines = tuple(line.strip() for line in note.splitlines() if line.strip())
        if lines and _MATERIAL_VALUE.search(lines[0]):
            candidates.setdefault(lines[0], []).append(lines)
        if lines and _HEADING.fullmatch(lines[0]):
            clauses.update(lines[1:])
    values = []
    entries = []
    instructions = {}
    for i, text in enumerate(texts):
        for lines in candidates.get(text, ()):
            if tuple(texts[i : i + len(lines)]) == lines:
                values.append(items[i : i + len(lines)])
        if text in xml_notes and (match := _ALLOY_ENTRY.fullmatch(text)):
            # A bare four-digit number can be a year or dimension.
            if match["temper"] or "合金" in text:
                entries.append((items[i], match))
        if text in clauses and (spec := _ALLOY_CLAUSE.match(text)):
            instructions[i] = spec

    material_label = re.compile(r"(?:material|材料)\s*[:：]?", re.I)
    labels = [r for r, t in zip(items, texts) if material_label.fullmatch(t)]
    result = []
    for i, (row, text) in enumerate(zip(items, texts)):
        if material_label.fullmatch(text):
            options = [group for group in values if _under_label(row, group)]
            if len(options) == 1 and sum(_under_label(other, options[0]) for other in labels) == 1:
                result.append(_material_record([row, *options[0]]))
        elif i in instructions:
            matches = [(r, m) for r, m in entries if _same_space(row, r)]
            if len(matches) != 1:
                continue
            entry, grade = matches[0]
            if sum(_same_space(items[j], entry) for j in instructions) != 1:
                continue
            spec = instructions[i]
            conflict = None
            if grade["grade"] != spec["grade"]:
                conflict = "grade"
            elif grade["temper"] and spec["temper"] and grade["temper"] != spec["temper"]:
                conflict = "temper"
            result.append(_material_record([row, entry], conflict))
    return result


def projection_review(items: list[dict]) -> list[dict]:
    """Report overlapping label alternatives without choosing a visible projection."""
    labels = {"FIRST ANGLE PROJECTION", "THIRD ANGLE PROJECTION"}
    candidates = [
        r
        for r in items
        if (r.get("text") or "").strip().upper() in labels
        and r.get("x_m") is not None
        and r.get("y_m") is not None
        and (r.get("font_height_mm") or 0) > 0
    ]
    issues = []
    for i, a in enumerate(candidates):
        for b in candidates[i + 1 :]:
            if not _same_space(a, b) or a["text"].strip().upper() == b["text"].strip().upper():
                continue
            limit = min(a["font_height_mm"], b["font_height_mm"]) / 4000
            if math.hypot(a["x_m"] - b["x_m"], a["y_m"] - b["y_m"]) <= limit:
                issues.append(
                    {
                        "sheet_name": a["sheet_name"],
                        "stream": "Contents/DisplayLists",
                        "offsets": [a["offset"], b["offset"]],
                        "labels": [a["text"], b["text"]],
                    }
                )
    return issues
