"""Geometry guards for three manual readings on hash-verified NIST PDFs.

These annotations are paths, not searchable text. The geometry guards check
location, symbols and grouping. They neither recognize digits nor infer PMI.
"""

from math import sqrt

# Page numbers are one-based. Rectangles use displayed page coordinates in points.
_MARKS = {
    "ctc_02": (1, (605, 461, 678, 518), "LineProfile 0.25 A B C", "open_arc"),
    "ftc_10": (1, (599, 219, 637, 255), "Flatness 0.2", "parallelogram"),
    "ftc_11": (2, (565, 266, 625, 282), "1.93±0.08", "plus_minus"),
}


def _groups(paths):
    # Each outlined character can consist of several filled paths.
    import fitz

    groups = []
    for path in sorted(paths, key=lambda p: p["box"].x0):
        box = path["box"]
        if path["fill"] is None:
            continue
        if not groups or groups[-1][0].x1 < box.x0:
            groups.append((fitz.Rect(box), [path]))
        else:
            groups[-1][0].include_rect(box)
            groups[-1][1].append(path)
    return groups


def _plus_minus(groups):
    if len(groups) != 9:
        raise ValueError("expected four nominal and four tolerance characters around ±")
    _, parts = groups[4]
    if len(parts) != 2:
        raise ValueError("missing plus or minus")
    plus, minus = sorted(parts, key=lambda p: p["box"].y0)
    a, b = plus["box"], minus["box"]
    if not (
        a.y1 < b.y0
        and abs(a.x0 - b.x0) < 0.1
        and abs(a.x1 - b.x1) < 0.1
        and b.width > 4 * b.height
        and abs(a.width - a.height) < 0.2
        and len(plus["items"]) == 12
        and all(item[0] == "l" for item in plus["items"])
    ):
        raise ValueError("invalid stacked plus and minus")
    return [1, 6]


def _frame(paths, groups, matrix, arc):
    # Undo the isometric frame slope. In the flattened projection the full
    # height vertical rules separate symbol, magnitude and any datum cells.
    import fitz

    flat = matrix * fitz.Matrix(1, (-1 if arc else 1) / sqrt(3), 0, 1, 0, 0)
    strokes = [(p["box"], p["items"]) for p in paths if p["type"] == "s" and p["items"]]
    frames = [ops[0][1] for box, ops in strokes if box.width > 30 and ops[0][0] == "qu"]
    if len(frames) != 1:
        raise ValueError("missing or ambiguous feature control frame")
    frame = (frames[0] * flat).rect
    dividers = sorted(
        box.x0
        for box, ops in strokes
        if box.width < 0.1 and abs(box.height - frame.height) < 0.2 and ops[0][0] == "l"
    )
    sizes = [4, 1, 1, 1] if arc else [3]
    if not 13 < frame.height < 14 or len(dividers) != len(sizes):
        raise ValueError("invalid frame or cell dividers")
    bounds = dividers + [frame.x1]
    if len(groups) != sum(sizes) or any(
        sum(a < box.x0 and box.x1 < b for box, _ in groups) != n for a, b, n in zip(bounds, bounds[1:], sizes)
    ):
        raise ValueError("missing or misplaced magnitude or datum characters")
    symbols = [p for p in paths if p["type"] == "s" and frame.x0 < p["box"].x0 < p["box"].x1 < dividers[0]]
    if len(symbols) != 1:
        raise ValueError("expected one symbol in the first cell")
    symbol = symbols[0]["items"]
    if arc:
        if symbols[0]["closePath"] or not symbol or any(item[0] not in ("c", "l") for item in symbol):
            raise ValueError("invalid line profile path")
        start = symbol[0][1] * flat
        end = symbol[-1][-1] * flat
        if (
            not any(op[0] == "c" for op in symbol)
            or abs(start.y - end.y) > 0.2
            or abs(start.x - end.x) < 10
            or start.y - min((op[-1] * flat).y for op in symbol) < 6
        ):
            raise ValueError("expected open line profile arc")
    else:
        if len(symbol) != 1 or symbol[0][0] != "qu":
            raise ValueError("expected flatness quadrilateral")
        a, b, c, d = sorted(symbol[0][1] * flat, key=lambda p: (round(p.y), p.x))
        if not (abs(a.y - b.y) < 0.2 and abs(c.y - d.y) < 0.2 and 3 < a.x - c.x < 4 and 3 < b.x - d.x < 4):
            raise ValueError("expected slanted parallel sides")
    return [1]


def check_graphic(key, doc):
    import fitz

    if key not in _MARKS:
        raise ValueError("no reviewed NIST graphic")
    number, clip, label, shape = _MARKS[key]
    if len(doc) < number:
        raise ValueError("missing NIST graphic page")
    page = doc[number - 1]
    matrix = page.rotation_matrix
    region = fitz.Rect(clip)
    paths = []
    for path in page.get_drawings():
        box = path["rect"] * matrix
        if region.contains(box) and (path["fill"] or path["color"]) == (0, 0, 1):
            paths.append({**path, "box": box})
    groups = _groups(paths)
    dots = (
        _plus_minus(groups) if shape == "plus_minus" else _frame(paths, groups, matrix, shape == "open_arc")
    )
    if [i for i, (box, _) in enumerate(groups) if box.width < 2 and box.height < 2] != dots:
        raise ValueError("misplaced decimal point")
    return {
        "page": number,
        "rect_pt": list(clip),
        "manual_reading": label,
        "geometry": shape,
        "glyph_groups": len(groups),
    }
