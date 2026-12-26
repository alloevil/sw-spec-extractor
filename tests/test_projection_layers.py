"""Projection attribution must be local to the style and independent of layer order."""

import struct
import unittest

from test_source_evidence import display, operation, string

from sw_spec_extractor.drawing import iter_display_items
from sw_spec_extractor.projection import projection_layers

FIRST = "FIRST ANGLE PROJECTION"
THIRD = "THIRD ANGLE PROJECTION"
MARKER = b"\xff\xff\x01\x00\x0c\x00uiLayerMgr_c"


def directory(names=((8, "图层甲"), (51, "Layer B")), masks=((51, 0), (8, 17))):
    data = MARKER + struct.pack("<I", len(names))
    for number, name in names:
        data += struct.pack("<I", number) + string(name)
    return data + struct.pack("<I", len(masks)) + b"".join(struct.pack("<II", *p) for p in masks)


def style(number):
    return struct.pack("<II10xI4x", 70, 12, number) + string("CENTER")


def font(name):
    return struct.pack("<II32x", 98 + 2 * len(name), 10) + string(name) + bytes(16)


def layers(data):
    doc = display(data)
    return projection_layers(doc, list(iter_display_items(doc, ["Sheet A"])))


class ProjectionLayersTests(unittest.TestCase):
    def test_use_last_contiguous_style_and_join_masks_by_id(self):
        prefix = directory() + style(51)
        a = style(8) + font("Arial") + font("宋体")
        prefix_b = prefix + a + operation(FIRST)
        b = style(51) + font("Times New Roman")
        data = prefix_b + b + operation(THIRD) + style(8) + font("Arial") + operation("MATERIAL")
        common = {"sheet_name": "Sheet A", "stream": "Contents/DisplayLists"}
        self.assertEqual(
            layers(data),
            [
                dict(
                    **common,
                    text=FIRST,
                    style_offset=len(prefix),
                    offset=len(prefix + a),
                    layer_id=8,
                    layer_name="图层甲",
                    mask=17,
                ),
                dict(
                    **common,
                    text=THIRD,
                    style_offset=len(prefix_b),
                    offset=len(prefix_b + b),
                    layer_id=51,
                    layer_name="Layer B",
                    mask=0,
                ),
            ],
        )

    def test_damaged_or_ambiguous_directory_gives_no_layer_claim(self):
        suffix = style(8) + font("Arial") + operation(FIRST)
        for table in (
            b"",
            MARKER + b"\xff" * 4,
            directory() + directory(),
            directory(masks=((8, 3),)),
            directory(names=((8, "a"), (8, "b"))),
            directory(masks=((8, 1), (8, 0))),
            directory(masks=((8, 3), (42, 1))),
            directory(names=((8, ""), (51, "b"))),
        ):
            with self.subTest(table=table):
                self.assertEqual(layers(table + suffix), [])
        # A table may itself be the last object in a truncated stream.
        for end in range(len(directory())):
            self.assertEqual(layers(suffix + directory()[:end]), [])

    def test_malformed_style_or_font_cannot_bind(self):
        prefix = style(8) + font("ABC")
        for at in (0, 30, len(style(8)), len(style(8)) + 44):
            with self.subTest(offset=at):
                broken = prefix[:at] + b"\x00\xd8" + prefix[at + 2 :]
                self.assertEqual(layers(directory() + broken + operation(FIRST)), [])

    def test_never_cross_unknown_operations_or_inherit_an_old_style(self):
        before = directory() + style(8) + font("Arial")
        for gap in (b"?", style(11), font("ABC")[:-1], operation("other"), style(8)[:-1]):
            with self.subTest(gap=gap):
                self.assertEqual(layers(before + gap + operation(THIRD)), [])
